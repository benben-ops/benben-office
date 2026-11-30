"""Údržba schránky (V6 F4) — report (read-only), cleanup (dry-run / ostrý s mbox zálohou), kvóta.

Spec docs/V6-SPEC.md §3/F4 bod 4. Konfigurácia per účet v tabuľke `mailbox_maintenance` (enabled, max_age_days,
quota_warn_mb, last_run, last_result); V5 `config/mailbox_autoclean.json` sa jednorazovo importuje (import_v5_config).
  report(conn, user_id, account_id)   priečinky (LIST) + počty + MB (RFC822.SIZE, do SIZE_FETCH_CAP správ/priečinok),
                                      top 10 odosielateľov INBOXu podľa MB, kvóta vs quota_warn_mb — EXAMINE (readonly).
  cleanup(conn, user_id, account_id, dry_run=True, max_age_days=None, actor)
                                      kandidáti = INBOX ∧ FROM ∈ sender_policy verdict noise|block usera ∧ BEFORE now-max_age_days
                                      ∧ UNFLAGGED. dry_run → len počty/MB per odosielateľ. Ostrý → mbox záloha
                                      data/backups/mbox/<účet>-<YYYYMMDD-HHMM>.mbox (musí byť úplná, inak sa nemaže) →
                                      STORE \\Deleted + EXPUNGE (natrvalo) → audit `mailbox_cleanup` → last_run/last_result
                                      → udalosť cleanup_report (notify_matrix).
  quota_check(conn) / quota_tick()    raz denne (scheduler app.py): INBOX MB > quota_warn_mb → udalosť quota_warn.
Owner-scoped: účet musí patriť user_id. Funkcie s IMAP chyby vracajú {ok:false, error} — nikdy nepadajú.
"""
import email
import email.utils
import json
import mailbox
import os
import re
import time
from datetime import datetime

from src.store import db
from src.connectors import imap_client
from src.modules import audit, policy
from src.i18n import Tx, Txi

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BACKUP_DIR = os.path.join(BASE_DIR, "data", "backups", "mbox")
DEFAULT_MAX_AGE_DAYS = 30
DEFAULT_QUOTA_WARN_MB = 250
TOP_SENDERS = 10
SIZE_FETCH_CAP = 5000      # priečinok s viac správami: len počet (mb=None) — ochrana pred minútovým FETCH
FETCH_CHUNK = 500
BACKUP_CHUNK = 50
STORE_CHUNK = 200
CLEAN_VERDICTS = ("noise", "block")
EVENT_QUOTA = "quota_warn"
EVENT_CLEANUP = "cleanup_report"
ACTOR_EVENT = "maintenance"
QUOTA_CHECK_SEC = 86400
_last_quota_check = None   # scheduler: prvý beh až po uplynutí intervalu (ako fetch/sync)

_SIZE_RE = re.compile(rb"RFC822\.SIZE (\d+)")
_UID_RE = re.compile(rb"UID (\d+)")


def _now():
    return int(time.time())


def _mb(nbytes):
    return round((nbytes or 0) / 1e6, 2)


# ── konfigurácia (mailbox_maintenance) ───────────────────────────────────────
def get_config(conn, account_id):
    r = conn.execute("SELECT * FROM mailbox_maintenance WHERE account_id=?", (account_id,)).fetchone()
    return dict(r) if r else None


def list_config(conn, user_id):
    """Riadky pre všetky účty usera (chýbajúce = predvolené, enabled=0)."""
    out = []
    for a in db.list_accounts(conn, user_id):
        c = get_config(conn, a["id"]) or {}
        out.append({"account_id": a["id"], "email": a["email"], "enabled": bool(c.get("enabled")),
                    "max_age_days": int(c.get("max_age_days") or DEFAULT_MAX_AGE_DAYS),
                    "quota_warn_mb": int(c.get("quota_warn_mb") or DEFAULT_QUOTA_WARN_MB),
                    "last_run": c.get("last_run"), "last_result": c.get("last_result")})
    return out


def set_config(conn, user_id, account_id, enabled=None, max_age_days=None, quota_warn_mb=None):
    """Upsert (bez commitu). ValueError pri cudzom účte / neplatných hodnotách."""
    acc = db.get_account(conn, account_id, user_id)
    if not acc:
        raise ValueError(Tx("účet nenájdený alebo cudzí"))
    cur = get_config(conn, account_id) or {}
    en = int(bool(enabled)) if enabled is not None else int(cur.get("enabled") or 0)
    days = int(max_age_days if max_age_days is not None else (cur.get("max_age_days") or DEFAULT_MAX_AGE_DAYS))
    quota = int(quota_warn_mb if quota_warn_mb is not None else (cur.get("quota_warn_mb") or DEFAULT_QUOTA_WARN_MB))
    if not (1 <= days <= 3650):
        raise ValueError(Tx("max_age_days musí byť 1–3650"))
    if not (1 <= quota <= 1_000_000):
        raise ValueError(Tx("quota_warn_mb musí byť 1–1000000"))
    conn.execute(
        """INSERT INTO mailbox_maintenance(account_id, user_id, enabled, max_age_days, quota_warn_mb, last_run, last_result)
           VALUES (?,?,?,?,?,NULL,NULL)
           ON CONFLICT(account_id) DO UPDATE SET user_id=excluded.user_id, enabled=excluded.enabled,
             max_age_days=excluded.max_age_days, quota_warn_mb=excluded.quota_warn_mb""",
        (account_id, int(user_id), en, days, quota))
    return get_config(conn, account_id)


def _record_run(conn, account_id, result):
    slim = {k: result.get(k) for k in ("ok", "dry_run", "candidates", "deleted", "mb", "backup", "error", "inbox_after")}
    conn.execute("UPDATE mailbox_maintenance SET last_run=?, last_result=? WHERE account_id=?",
                 (_now(), json.dumps(slim, ensure_ascii=False)[:500], account_id))


def import_v5_config(conn, path):
    """Jednorazový, idempotentný import V5 config/mailbox_autoclean.json: riadok mailbox_maintenance (enabled=1)
    + `from_contains` → sender_policy verdict=noise source=user scope=me pre user z configu (INSERT OR IGNORE —
    existujúce policy sa neprepisujú). Bez commitu. → {imported, account_id, config_added, policies_added, reason}."""
    out = {"imported": False, "account_id": None, "config_added": 0, "policies_added": 0, "reason": None}
    if not path or not os.path.exists(path):
        out["reason"] = Tx("config neexistuje")
        return out
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        out["reason"] = Tx("config nečitateľný: {type(e).__name__}", **{"type(e).__name__": type(e).__name__})
        return out
    acc_id, uid = cfg.get("account_id"), int(cfg.get("user_id") or 1)
    out["account_id"] = acc_id
    if not acc_id or not db.get_account(conn, acc_id, uid):
        out["reason"] = Tx("účet {acc_id} usera {uid} nie je v DB", acc_id=repr(acc_id), uid=uid)
        return out
    cur = conn.execute(
        """INSERT OR IGNORE INTO mailbox_maintenance(account_id, user_id, enabled, max_age_days, quota_warn_mb, last_run, last_result)
           VALUES (?,?,1,?,?,NULL,NULL)""",
        (acc_id, uid, int(cfg.get("max_age_days") or DEFAULT_MAX_AGE_DAYS), int(cfg.get("quota_warn_mb") or DEFAULT_QUOTA_WARN_MB)))
    out["config_added"] = cur.rowcount
    now = _now()
    for needle in cfg.get("from_contains") or []:
        try:
            key = policy.norm_key(str(needle))
        except ValueError:
            continue
        cur = conn.execute(
            """INSERT OR IGNORE INTO sender_policy(user_id, scope, key, verdict, source, force, reason, hits, updated_at)
               VALUES (?, 'me', ?, 'noise', 'user', 0, 'import mailbox_autoclean.json (V5)', 0, ?)""", (uid, key, now))
        out["policies_added"] += cur.rowcount
    out["imported"] = True
    return out


# ── IMAP pomocníci (read-only) ───────────────────────────────────────────────
def _folders(imapc):
    typ, data = imapc.list()
    names = []
    for line in data or []:
        s = line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line)
        m = re.match(r'\((?P<flags>[^)]*)\)\s+"?[^"\s]*"?\s+(?P<name>"(?:[^"]*)"|\S+)$', s)
        if not m or "\\Noselect" in m.group("flags"):
            continue
        names.append(m.group("name").strip('"'))
    if "INBOX" in names:
        names.remove("INBOX")
        names.insert(0, "INBOX")
    return names


def _select_count(imapc, folder, readonly=True):
    """SELECT/EXAMINE → počet správ (EXISTS) alebo None ak sa priečinok neotvoril."""
    try:
        typ, data = imapc.select('"%s"' % folder if " " in folder else folder, readonly=readonly)
    except Exception:
        return None
    if typ != "OK":
        return None
    try:
        return int((data[0] or b"0").decode() if isinstance(data[0], bytes) else data[0])
    except (TypeError, ValueError, IndexError):
        return 0


def _from_addr(header_bytes):
    try:
        msg = email.message_from_bytes(header_bytes or b"")
        _, addr = email.utils.parseaddr(msg.get("From", ""))
        return (addr or "").strip().lower()
    except Exception:
        return ""


def _fetch_sizes(imapc, uids, with_from=False):
    """{uid: (size_bytes, from_addr|None)} — BODY.PEEK (nemení \\Seen)."""
    out = {}
    spec = "(RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM)])" if with_from else "(RFC822.SIZE)"
    for chunk in imap_client._chunked(uids, FETCH_CHUNK):
        typ, data = imapc.uid("FETCH", ",".join(map(str, chunk)), spec)
        if typ != "OK" or not data:
            continue
        for item in data:
            meta, payload = (item[0], item[1]) if isinstance(item, tuple) else (item, None)
            if not isinstance(meta, (bytes, bytearray)):
                continue
            mu, ms = _UID_RE.search(meta), _SIZE_RE.search(meta)
            if not mu or not ms:
                continue
            out[int(mu.group(1))] = (int(ms.group(1)), _from_addr(payload) if with_from else None)
    return out


def _connect(acc):
    try:
        return imap_client.connect(acc), None
    except Exception as e:
        return None, Tx("IMAP pripojenie zlyhalo: {type(e).__name__}: {str(e)[:120]}", **{"type(e).__name__": type(e).__name__, "str(e)[:120]": str(e)[:120]})


# ── report ───────────────────────────────────────────────────────────────────
def report(conn, user_id, account_id):
    acc = db.get_account(conn, account_id, user_id)
    if not acc:
        return {"ok": False, "error": Tx("účet nenájdený alebo cudzí"), "account_id": account_id}
    cfg = get_config(conn, account_id) or {}
    quota = DEFAULT_QUOTA_WARN_MB if cfg.get("quota_warn_mb") is None else int(cfg["quota_warn_mb"])
    imapc, err = _connect(acc)
    if not imapc:
        return {"ok": False, "error": err, "account_id": account_id}
    folders, total, inbox, senders = [], 0, None, {}
    try:
        for name in _folders(imapc) or ["INBOX"]:
            n = _select_count(imapc, name, readonly=True)
            if n is None:
                continue
            size = 0 if n == 0 else None
            if 0 < n <= SIZE_FETCH_CAP:
                is_inbox = name.upper() == "INBOX"
                meta = _fetch_sizes(imapc, imap_client._search(imapc, "ALL"), with_from=is_inbox)
                size = sum(s for s, _ in meta.values())
                if is_inbox:
                    for s, frm in meta.values():
                        agg = senders.setdefault(frm or "?", [0, 0])
                        agg[0] += 1
                        agg[1] += s
            row = {"folder": name, "count": n, "mb": _mb(size) if size is not None else None}
            folders.append(row)
            total += size or 0
            if name.upper() == "INBOX":
                inbox = row
    finally:
        imap_client._safe_logout(imapc)
    top = [{"from": k, "count": v[0], "mb": _mb(v[1])} for k, v in
           sorted(senders.items(), key=lambda kv: (-kv[1][1], -kv[1][0], kv[0]))[:TOP_SENDERS]]   # podľa bajtov (nie zaokrúhlených MB)
    inbox_mb = (inbox or {}).get("mb") or 0
    return {"ok": True, "account_id": account_id, "email": acc["email"], "folders": folders, "total_mb": _mb(total),
            "inbox": inbox, "top_senders": top, "quota_warn_mb": quota, "over_quota": inbox_mb > quota, "ts": _now()}


# ── cleanup ──────────────────────────────────────────────────────────────────
def noise_needles(conn, user_id):
    """[(policy_key, needle)] z sender_policy usera (me/all/roly) s verdiktom noise|block; needle = adresa alebo doména."""
    out, seen = [], set()
    for p in policy.list_policies(conn, user_id, policy.user_roles(conn, user_id), include_sent=False):
        if p["verdict"] not in CLEAN_VERDICTS:
            continue
        val = p["key"].partition(":")[2]
        if val and val not in seen:
            seen.add(val)
            out.append((p["key"], val))
    return out


def _backup(imapc, uids, account_id, backup_dir=None):
    """mbox záloha správ pred mazaním. → (path, added). Volajúci maže len ak added == len(uids)."""
    d = backup_dir or BACKUP_DIR
    os.makedirs(d, mode=0o700, exist_ok=True)
    path = os.path.join(d, f"{account_id}-{datetime.now().strftime('%Y%m%d-%H%M')}.mbox")
    box, added = mailbox.mbox(path), 0
    try:
        for chunk in imap_client._chunked(uids, BACKUP_CHUNK):
            typ, data = imapc.uid("FETCH", ",".join(map(str, chunk)), "(BODY.PEEK[])")
            if typ != "OK":
                continue
            for item in data or []:
                if isinstance(item, tuple) and item[1]:
                    box.add(item[1])
                    added += 1
        box.flush()
    finally:
        box.close()
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path, added


_MID_RE = re.compile(rb"^message-id:\s*(.+?)\s*$", re.I | re.M)


def _chranene_uids(conn, imapc, user_id, account_id, uids):
    """25. 11. 2026: UID kandidátov čistenia, ktoré sú chránené (ochrana.chranene). Správa v DB sa nájde podľa Message-ID
    (FETCH hlavičky, BODY.PEEK nemení \\Seen) aj podľa uloženého UID účtu (emails.raw_uid, email_locations) – stačí jedna zhoda.
    Správa, ktorú DB nepozná, chránená nie je (hviezdičku vylučuje už hľadanie UNFLAGGED). → set(uid)."""
    from src.modules import ochrana
    uid_mid = {}
    for chunk in imap_client._chunked(uids, FETCH_CHUNK):
        typ, data = imapc.uid("FETCH", ",".join(map(str, chunk)), "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
        if typ != "OK" or not data:
            continue
        for item in data:
            if not isinstance(item, tuple) or not isinstance(item[0], (bytes, bytearray)):
                continue
            mu, mm = _UID_RE.search(item[0]), _MID_RE.search(item[1] or b"")
            if mu and mm:
                uid_mid[int(mu.group(1))] = mm.group(1).decode("utf-8", "replace")
    rowid_uid = {}
    for ch in imap_client._chunked(uids, FETCH_CHUNK):
        q = ",".join("?" * len(ch))
        mids = [uid_mid[u] for u in ch if u in uid_mid]
        for r in conn.execute(f"SELECT rowid, id FROM emails WHERE user_id=? AND id IN ({','.join('?' * len(mids)) or 'NULL'})",
                              (int(user_id), *mids)):
            rowid_uid.setdefault(r["rowid"], set()).update(u for u in ch if uid_mid.get(u) == r["id"])
        for r in conn.execute(
                f"SELECT e.rowid, e.raw_uid AS u FROM emails e WHERE e.user_id=? AND e.account_id=? AND e.raw_uid IN ({q}) "
                f"AND COALESCE(e.folder,'') NOT IN ('archived','trash') "
                f"UNION SELECT e.rowid, l.raw_uid AS u FROM email_locations l JOIN emails e ON e.id=l.email_id AND e.user_id=l.user_id "
                f"WHERE l.user_id=? AND l.account_id=? AND l.raw_uid IN ({q}) AND COALESCE(e.folder,'') NOT IN ('archived','trash')",
                (int(user_id), account_id, *ch, int(user_id), account_id, *ch)):
            rowid_uid.setdefault(r["rowid"], set()).add(int(r["u"]))
    chr_ = ochrana.chranene(conn, user_id, list(rowid_uid))
    return {u for rid in chr_ for u in rowid_uid[rid]}


def cleanup(conn, user_id, account_id, dry_run=True, max_age_days=None, actor="timer", backup_dir=None):
    acc = db.get_account(conn, account_id, user_id)
    if not acc:
        return {"ok": False, "error": Tx("účet nenájdený alebo cudzí"), "account_id": account_id}
    cfg = get_config(conn, account_id) or {}
    try:
        days = int(max_age_days if max_age_days is not None else (cfg.get("max_age_days") or DEFAULT_MAX_AGE_DAYS))
    except (TypeError, ValueError):
        return {"ok": False, "error": Tx("max_age_days musí byť celé číslo")}
    if not (1 <= days <= 3650):
        return {"ok": False, "error": Tx("max_age_days musí byť 1–3650")}
    before = imap_client._date_imap(days)
    res = {"ok": True, "dry_run": bool(dry_run), "account_id": account_id, "email": acc["email"], "max_age_days": days,
           "before": before, "candidates": 0, "mb": 0.0, "per_sender": [], "deleted": 0, "backup": None}
    needles = noise_needles(conn, user_id)
    if not needles:
        res["note"] = Tx("žiadna sender_policy noise|block — nič na mazanie")
        return res
    imapc, err = _connect(acc)
    if not imapc:
        return {"ok": False, "error": err, "account_id": account_id}
    try:
        n0 = _select_count(imapc, "INBOX", readonly=bool(dry_run))
        if n0 is None:
            return {"ok": False, "error": "SELECT INBOX zlyhal", "account_id": account_id}
        res["inbox_before"] = n0
        najdene, vsetky = [], set()
        for key, needle in needles:
            uids = imap_client._search(imapc, "UNFLAGGED", "FROM", f'"{needle}"', "BEFORE", before)
            if uids:
                najdene.append((key, uids, _fetch_sizes(imapc, uids)))
                vsetky.update(uids)
        # 25. 11. 2026: chránené správy (ochrana.py – prípad, sledovaný odosielateľ, otvorená akcia/úloha; hviezdičku vylúči už UNFLAGGED)
        # sa natrvalo nemažú ani pri automatickom čistení – vypadnú z kandidátov, výsledok nesie ich počet (chranene)
        chr_ = _chranene_uids(conn, imapc, user_id, account_id, sorted(vsetky)) if vsetky else set()
        if chr_:
            res["chranene"] = len(chr_)
        sizes = {}
        for key, uids, meta in najdene:
            uids = [u for u in uids if u not in chr_]
            if not uids:
                continue
            tot = sum(meta.get(u, (0, None))[0] for u in uids)
            res["per_sender"].append({"key": key, "count": len(uids), "mb": _mb(tot)})
            for u in uids:
                sizes[u] = meta.get(u, (0, None))[0]
        res["per_sender"].sort(key=lambda x: (-x["mb"], -x["count"]))
        res["candidates"], res["mb"] = len(sizes), _mb(sum(sizes.values()))
        if dry_run or not sizes:
            res["inbox_after"] = res.get("inbox_before")   # F0 6. 11. 2026: bez kandidátov sa nič nemaže → stav INBOX = pred (log „INBOX ? správ“)
            return res
        uids = sorted(sizes)
        path, added = _backup(imapc, uids, account_id, backup_dir)
        if added != len(uids):
            raise RuntimeError(Tx("mbox záloha neúplná ({added}/{len(uids)}) — nič sa nezmazalo", added=added, **{"len(uids)": len(uids)}))
        for chunk in imap_client._chunked(uids, STORE_CHUNK):
            typ, _ = imapc.uid("STORE", ",".join(map(str, chunk)), "+FLAGS.SILENT", "(\\Deleted)")
            if typ != "OK":
                raise RuntimeError(Tx("STORE \\Deleted zlyhal — časť správ mohla ostať označená (záloha existuje)"))
        imapc.expunge()
        res["deleted"] = len(uids)
        res["backup"] = os.path.relpath(path, BASE_DIR) if path.startswith(BASE_DIR) else path
        res["inbox_after"] = _select_count(imapc, "INBOX", readonly=True)
    except Exception as e:
        res.update(ok=False, error=f"{type(e).__name__}: {str(e)[:160]}")
        audit.log(conn, user_id, actor, "mailbox_cleanup", account_id, account_id, ok=False, detail=res["error"])
        if get_config(conn, account_id):
            _record_run(conn, account_id, res)
        conn.commit()
        return res
    finally:
        imap_client._safe_logout(imapc)
    audit.log(conn, user_id, actor, "mailbox_cleanup", account_id, account_id, ok=True,
              detail=f"deleted={res['deleted']} mb={res['mb']} days={days} backup={os.path.basename(path)}")
    if get_config(conn, account_id):
        _record_run(conn, account_id, res)
    top = ", ".join(f"{p['key']} {p['count']}×" for p in res["per_sender"][:5])
    emit_user_event(conn, user_id, EVENT_CLEANUP, account_id,
                    Txi("🧹 {1}: zmazaných {2} správ ({3} MB) starších ako {days} d · {top}", days=days, top=top, **{"1": acc['email'], "2": res['deleted'], "3": res['mb']}))
    conn.commit()
    return res


# ── udalosti (quota_warn / cleanup_report) ───────────────────────────────────
def emit_user_event(conn, user_id, event, target, text):
    """Udalosť údržby → notify_matrix (roly usera × kanál); web = riadok audit_log (event:<event>),
    telegram = notify.send_telegram (len ak notify.enabled). → [(user_id, channel)]. Bez commitu."""
    from src.modules import notify, notify_matrix
    out = []
    for uid, channel, chat_id in notify_matrix.recipients(conn, event, "noise", None, user_ids=[int(user_id)]):
        audit.log(conn, uid, ACTOR_EVENT, "event:" + event, target, target, ok=True, detail=text[:300])
        if channel == "telegram" and notify.enabled(conn, uid):
            notify.send_telegram(text, uid, conn, chat_id=chat_id)
        out.append((uid, channel))
    return out


def quota_check(conn, user_id=None):
    """Pre účty s mailbox_maintenance.enabled=1 (voliteľne len usera): report → INBOX MB > quota_warn_mb → quota_warn.
    → [{account_id, inbox_mb, quota_warn_mb, over, error}]. Commit po každom účte."""
    q, args = "SELECT account_id, user_id, quota_warn_mb FROM mailbox_maintenance WHERE enabled=1", []
    if user_id is not None:
        q += " AND user_id=?"
        args.append(int(user_id))
    out = []
    for r in conn.execute(q, args).fetchall():
        rep = report(conn, r["user_id"], r["account_id"])
        item = {"account_id": r["account_id"], "user_id": r["user_id"], "quota_warn_mb": r["quota_warn_mb"],
                "inbox_mb": None, "over": False, "error": rep.get("error")}
        if rep.get("ok"):
            item["inbox_mb"] = (rep.get("inbox") or {}).get("mb")
            item["over"] = bool(rep.get("over_quota"))
            if item["over"]:
                emit_user_event(conn, r["user_id"], EVENT_QUOTA, r["account_id"],
                                Txi("⚠️ {1}: INBOX {2} MB > limit {3} MB — kvóta sa plní", **{"1": rep['email'], "2": item['inbox_mb'], "3": r['quota_warn_mb']}))
                conn.commit()
        out.append(item)
    return out


def quota_tick(now=None):
    """Volané zo scheduler slučky app.py (každých 30 s). Raz za QUOTA_CHECK_SEC spustí quota_check (vlastné spojenie);
    prvý beh až po uplynutí intervalu od štartu. → výsledok alebo None."""
    global _last_quota_check
    now = time.time() if now is None else now
    if _last_quota_check is None:
        _last_quota_check = now
        return None
    if now - _last_quota_check < QUOTA_CHECK_SEC:
        return None
    _last_quota_check = now
    conn = db.get_conn()
    try:
        out = quota_check(conn)
    finally:
        conn.close()
    if out:
        print(f"⏱ quota_check: {[(q['account_id'], q['inbox_mb'], q['over'], q['error']) for q in out]}")
    return out
