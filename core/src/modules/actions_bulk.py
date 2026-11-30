"""F2 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §6): hromadné akcie nad výberom mailov
+ záznam behu (tabuľka bulk_log) pre Späť / Audit „vrátiť".

Jeden vstup pre VŠETKY akcie /api/batch (routes_bulk): mark_read | mark_unread | flag | unflag | archive | delete
| restore | purge | done | undone.
  - IMAP-first akcie bežia na pozadí pod zámkom run._lock (rovnako ako run.run_batch_action; UI sleduje /api/run_status
    a potom GET /api/bulk/<id>); done/undone sú DB-only → synchrónne (actions_done.batch).
  - restore = obnova z Archívu/Koša do Doručených (imap_bulk podľa Message-ID; op `inbox` v mail_state).
  - purge   = trvalé vymazanie vybraných z Koša (NEZVRATNÉ, bez inverzie) — len folder='trash'.
  - Každý beh: riadok bulk_log (ids, applied, failed, status) + JEDEN súhrnný audit riadok
    action=bulk_<akcia> target=bulk#<id> detail="bulk n=… [undo_of=<audit id>]"; per-mail audit riadky
    píše _batch_exec ako doteraz ("bulk uid=…").
  - Späť: inverzná akcia s rovnakými id a undo_of=<audit id pôvodného behu> (INVERSE nižšie).
  - 25. 11. 2026: delete vynechá chránené správy (src/modules/ochrana.py) – start vráti chranene/chranene_n; všetky chránené
    → ok False + len_chranene; druhé potvrdenie obrazovky pošle aj_chranene=True (audit „ aj_chranene=1“, „ chranene=N“).
    Rovnako purge (trvalé vymazanie z Koša): chránené ostanú v Koši, odpoveď nesie aj sprava_chranene (ochrana.veta_kos).
Owner-scoping: cudzie rowid → failed (batch_action vyberá len user_id). Schéma bulk_log = add-only, zakladá sa lazy
(ensure) — db.py sa nemení.
"""
import json
import re
import threading
import time

from src.store import db
from src.modules import actions_done, actions_flags, audit, mail_state, povod
from src.connectors import imap_bulk
from src.pipeline import run as _run
from src.i18n import Tx, Txi, Tx_

SCHEMA = """CREATE TABLE IF NOT EXISTS bulk_log (          -- F2: hromadný beh (Späť / Audit vrátiť)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    ts INTEGER,
    actor TEXT,
    action TEXT NOT NULL,
    ids TEXT NOT NULL,            -- JSON [rowid…] požadované
    applied TEXT,                 -- JSON [rowid…] potvrdené (IMAP OK / DB)
    failed TEXT,                  -- JSON [{id, error}]
    status TEXT DEFAULT 'running',-- running | done | error
    audit_id INTEGER,             -- súhrnný riadok audit_log
    undo_of INTEGER,              -- audit_log.id behu, ktorý tento beh vracia
    error TEXT
)"""

MAIL_ACTIONS = ("mark_read", "mark_unread", "flag", "unflag", "archive", "delete", "restore", "purge", "done", "undone")
SYNC_ACTIONS = ("done", "undone")
INVERSE = {"mark_read": "mark_unread", "mark_unread": "mark_read", "flag": "unflag", "unflag": "flag",
           "archive": "restore", "delete": "restore", "done": "undone", "undone": "done"}
LABEL = {"mark_read": Tx_("prečítané"), "mark_unread": Tx_("neprečítané"), "flag": Tx_("hviezdička"), "unflag": Tx_("bez hviezdičky"),
         "archive": Tx_("archív"), "delete": Tx_("kôš"), "restore": Tx_("obnovené do Doručených"), "purge": Tx_("natrvalo vymazané"),
         "done": Tx_("hotovo"), "undone": Tx_("vrátené medzi otvorené")}
MAX_IDS = 5000
SYNC_FOR_TESTS = False   # tests/test_f16_bulk.py: beh inline namiesto vlákna (deterministické asserty)
CHRANENE_AKCIE = ("delete", "purge")   # 25. 11. 2026: akcie, pri ktorých hromadný výber vynechá chránené správy (ochrana.py); purge = chránené ostanú v Koši
_ZNAK_CHRANENE = re.compile(r" (?:chranene|aj_chranene)=\d+")


def _znak_chranene(chranene, aj_chranene):
    """Technická značka do detailu súhrnného auditu (prežije prepis v _finish)."""
    return (" aj_chranene=1" if aj_chranene else "") + (f" chranene={len(chranene)}" if chranene else "")


def ensure(conn):
    conn.execute(SCHEMA)


def _ids(ids):
    try:
        out = [int(x) for x in (ids or [])]
    except (TypeError, ValueError):
        return None
    return out[:MAX_IDS]


def get(conn, user_id, bulk_id):
    ensure(conn)
    r = conn.execute("SELECT * FROM bulk_log WHERE id=? AND user_id=?", (int(bulk_id), user_id)).fetchone()
    if not r:
        return None
    d = dict(r)
    for k in ("ids", "applied", "failed"):
        try:
            d[k] = json.loads(d[k]) if d[k] else []
        except (ValueError, TypeError):
            d[k] = []
    d["n"] = len(d["ids"])
    d["affected"] = len(d["applied"])
    d["label"] = Tx(LABEL[d["action"]]) if d["action"] in LABEL else d["action"]
    d["inverse"] = INVERSE.get(d["action"])
    return d


def _finish(bulk_id, user_id, res, error=None):
    conn = db.get_conn()
    try:
        ensure(conn)
        applied = res.get("applied") or []
        failed = res.get("failed") or []
        conn.execute("UPDATE bulk_log SET applied=?, failed=?, status=?, error=? WHERE id=? AND user_id=?",
                     (json.dumps(applied), json.dumps(failed, ensure_ascii=False), "error" if error else "done",
                      error, bulk_id, user_id))
        row = conn.execute("SELECT audit_id, ids, undo_of FROM bulk_log WHERE id=?", (bulk_id,)).fetchone()
        if row and row["audit_id"]:
            n = len(json.loads(row["ids"] or "[]"))
            prev = conn.execute("SELECT detail FROM audit_log WHERE id=?", (row["audit_id"],)).fetchone()
            znak = "".join(_ZNAK_CHRANENE.findall((prev["detail"] if prev else "") or ""))   # 25. 11. 2026: počet vynechaných chránených ostáva
            det = f"bulk n={len(applied)}/{n}" + (f" zlyhalo={len(failed)}" if failed else "") + \
                  (f" undo_of={row['undo_of']}" if row["undo_of"] else "") + znak + (f" chyba={error}" if error else "")
            conn.execute("UPDATE audit_log SET ok=?, detail=? WHERE id=? AND user_id=?",
                         (0 if error or not applied else 1, det[:500], row["audit_id"], user_id))
        conn.commit()
    finally:
        conn.close()


def _execute(bulk_id, user_id, action, ids, actor):
    """Beh na pozadí pod zámkom run._lock (rovnaký zámok ako fetch/sync/run_batch_*; run.py sa nemení)."""
    if not _run._lock.acquire(blocking=False):
        _finish(bulk_id, user_id, {}, error=Txi("beh už prebieha"))
        return
    try:
        _run._status["running"] = f"batch:{action}"
        try:
            res = run_action(user_id, action, ids, actor)
            _finish(bulk_id, user_id, res, error=None if res.get("ok") else res.get("error"))
        except Exception as e:   # noqa: BLE001 — chyba behu nesmie nechať bulk_log v 'running'
            _finish(bulk_id, user_id, {}, error=f"{type(e).__name__}: {str(e)[:160]}")
        _run._status["last_delete"] = _run._now()
    finally:
        _run._status["running"] = None
        _run._lock.release()


def run_action(user_id, action, ids, actor="ui"):
    """Synchrónne vykoná hromadnú akciu (volá _execute na pozadí; testy priamo)."""
    if action in SYNC_ACTIONS:
        return actions_done.batch(user_id, action, ids, actor)
    if action == "restore":
        return batch_restore(user_id, ids, actor)
    if action == "purge":
        return batch_purge(user_id, ids, actor)
    if action == "flag":
        return batch_flag(user_id, ids, actor)
    return actions_flags.batch_action(user_id, action, ids, actor)


def _vynechaj_chranene(user_id, action, ids, aj_chranene):
    """25. 11. 2026 (src/modules/ochrana.py): hromadné „Kôš“ vynechá chránené správy (hviezdička, prípad, sledovaný odosielateľ,
    otvorená akcia prípadu alebo úloha). aj_chranene=True = druhé potvrdenie používateľa („Zmazať aj chránené?“) → nič sa nevynechá.
    → (ids na vykonanie, [rowid chránených])."""
    if action not in CHRANENE_AKCIE or aj_chranene:
        return ids, []
    from src.modules import ochrana
    conn = db.get_conn()
    try:
        chr_ = ochrana.chranene(conn, user_id, ids)
    finally:
        conn.close()
    return [i for i in ids if i not in chr_], [i for i in ids if i in chr_]


def start(user_id, action, ids, actor="ui", undo_of=None, aj_chranene=False, sync=False):
    """Založí bulk_log + súhrnný audit a spustí beh. → {ok, bulk_id, audit_id, started|done, chranene, chranene_n, …}.
    undo_of = audit_log.id pôvodného behu (Späť / Audit vrátiť) → do audit detailu.
    delete: chránené správy sa vynechajú (chranene = ich rowid); keď sú chránené všetky → ok False + len_chranene True
    (obrazovka sa môže spýtať „Zmazať aj chránené?“ a poslať aj_chranene=True)."""
    if action not in MAIL_ACTIONS:
        return {"ok": False, "error": Tx("neznáma akcia: {action}", action=action), "code": 400}
    ids = _ids(ids)
    if ids is None:
        return {"ok": False, "error": Tx("neplatné id v zozname"), "code": 400}
    if not ids:
        return {"ok": False, "error": Tx("prázdny zoznam správ", _kontext="sluzba_pripady_ukony"), "code": 400}
    if action not in SYNC_ACTIONS and _run.status()["running"]:
        return {"ok": False, "error": Tx("beh už prebieha: ") + str(_run.status()["running"]), "busy": True}
    ids, chranene = _vynechaj_chranene(user_id, action, ids, aj_chranene)
    if not ids:
        return {"ok": False, "len_chranene": True, "chranene": chranene, "chranene_n": len(chranene),
                "error": Tx("Všetky vybrané správy sú chránené – majú hviezdičku, prípad alebo otvorenú úlohu. Nič sa natrvalo nevymazalo.")
                if action == "purge" else Tx("Všetky vybrané správy sú chránené – majú hviezdičku, prípad alebo otvorenú úlohu. Nič sa nepresunulo.")}
    conn = db.get_conn()
    try:
        ensure(conn)
        cur = conn.execute("INSERT INTO bulk_log(user_id, ts, actor, action, ids, status, undo_of) VALUES (?,?,?,?,?,?,?)",
                           (user_id, int(time.time()), actor, action, json.dumps(ids), "running", undo_of))
        bulk_id = cur.lastrowid
        audit.log(conn, user_id, actor, f"bulk_{action}", f"bulk#{bulk_id}", None, ok=True,
                  detail=Txi("bulk n=0/{len(ids)} beží", **{"len(ids)": len(ids)}) + (f" undo_of={undo_of}" if undo_of else "")
                  + _znak_chranene(chranene, aj_chranene))
        audit_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute("UPDATE bulk_log SET audit_id=? WHERE id=?", (audit_id, bulk_id))
        conn.commit()
    finally:
        conn.close()
    out = {"ok": True, "bulk_id": bulk_id, "audit_id": audit_id, "action": action, "n": len(ids),
           "inverse": INVERSE.get(action), "label": Tx(LABEL[action]) if action in LABEL else action,
           "chranene": chranene, "chranene_n": len(chranene)}
    if action == "purge" and chranene:   # 25. 11. 2026: veta pre výsledok trvalého mazania (ochrana.veta_kos)
        from src.modules import ochrana
        out["sprava_chranene"] = ochrana.veta_kos(len(chranene))
    if action in SYNC_ACTIONS:
        res = run_action(user_id, action, ids, actor)
        _finish(bulk_id, user_id, res)
        return {**out, "done": True, "affected": res.get("affected", 0), "applied": res.get("applied", []),
                "failed": res.get("failed", [])}
    if sync:   # 25. 11. 2026: akcia centrály (restore_mail) – skript je samostatný proces, vlákno by s ním skončilo
        _execute(bulk_id, user_id, action, ids, actor)
        conn = db.get_conn()
        try:
            b = get(conn, user_id, bulk_id) or {}
        finally:
            conn.close()
        if b.get("status") == "error":
            return {**out, "ok": False, "error": b.get("error") or Tx("beh zlyhal")}
        return {**out, "done": True, "affected": b.get("affected", 0), "applied": b.get("applied", []), "failed": b.get("failed", [])}
    if SYNC_FOR_TESTS:
        _execute(bulk_id, user_id, action, ids, actor)
    else:
        threading.Thread(target=povod.vlakno(_execute), args=(bulk_id, user_id, action, ids, actor), daemon=True).start()   # 23. 11. 2026: hromadný úkon z obrazovky nesie značku pôvodu
    return {**out, "started": True}


# ── akcie, ktoré _batch_exec nepokrýva ───────────────────────────────────────
def batch_flag(user_id, ids, actor="ui"):
    """Hromadná hviezdička = IMAP \\Flagged (batch_action) + pre prechod starred 0→1 policy.on_star
    (rovnako ako jednotlivé actions_flags.flag: policy watch/star + prípad úrovne 2)."""
    ids = _ids(ids) or []
    conn = db.get_conn()
    try:
        qm = ",".join("?" * len(ids)) or "NULL"
        before = {r["rowid"]: r for r in conn.execute(
            f"SELECT rowid, * FROM emails WHERE user_id=? AND rowid IN ({qm}) AND COALESCE(starred,0)=0", (user_id, *ids))}
    finally:
        conn.close()
    res = actions_flags.batch_action(user_id, "flag", ids, actor)
    if res.get("ok") and res.get("applied"):
        from src.modules import policy
        conn = db.get_conn()
        try:
            for rid in res["applied"]:
                if rid in before:
                    try:
                        policy.on_star(conn, user_id, before[rid])
                    except Exception as e:   # noqa: BLE001 — policy/prípad nesmie zhodiť hromadnú akciu
                        print(f"  ⚠️ bulk flag on_star {rid}: {type(e).__name__}: {str(e)[:120]}")
            conn.commit()
        finally:
            conn.close()
    return res


def _folder_rows(conn, user_id, ids, folders):
    qm = ",".join("?" * len(ids))
    return conn.execute(
        f"SELECT rowid, id, account_id, folder FROM emails WHERE user_id=? AND folder IN ({','.join('?' * len(folders))}) "
        f"AND rowid IN ({qm})", (user_id, *folders, *ids)).fetchall()


def _by_message_id(user_id, ids, folders, op, actor):
    """Spoločné jadro restore/purge: per (účet, priečinok) jedno IMAP spojenie, DB len pre potvrdené."""
    out = {"ok": True, "affected": 0, "by_account": {}, "applied": [], "failed": []}
    ids = _ids(ids) or []
    if not ids:
        return out
    conn = db.get_conn()
    try:
        rows = _folder_rows(conn, user_id, ids, folders)
    finally:
        conn.close()
    found = {r["rowid"] for r in rows}
    for rid in ids:
        if rid not in found:
            out["failed"].append({"id": rid, "error": Tx("správa nenájdená v ") + (Tx("Koši") if folders == ("trash",) else Tx("Archíve/Koši"))})
    accs = actions_flags._accounts()
    groups = {}
    for r in rows:
        groups.setdefault((r["account_id"], r["folder"]), []).append(r)
    for (acc_id, folder), grp in groups.items():
        acc = accs.get(acc_id)
        items = [(r["rowid"], r["id"]) for r in grp]
        if not acc:
            applied, failed = {}, {k: Tx("účet nenájdený") for k, _ in items}
        else:
            try:
                applied, failed = imap_bulk.bulk_by_message_id(acc, items, folder, op)
            except Exception as e:   # noqa: BLE001 — login/sieť: celý účet zlyhal
                applied, failed = {}, {k: f"{type(e).__name__}: {str(e)[:120]}" for k, _ in items}
        conn = db.get_conn()
        try:
            n_ok = 0
            for r in grp:
                rid = r["rowid"]
                if rid in applied:
                    if op == "purge":
                        conn.execute("DELETE FROM emails WHERE rowid=? AND user_id=?", (rid, user_id))
                        mail_state.drop_locations(conn, user_id, r["id"])
                        audit.log(conn, user_id, actor, "purge", r["id"], acc_id, ok=True, detail="bulk z trash (natrvalo)")
                    else:
                        new_uid = applied[rid]
                        mail_state.apply_db(conn, user_id, rid, r["id"], "inbox")
                        conn.execute("UPDATE emails SET raw_uid=? WHERE rowid=? AND user_id=?", (new_uid, rid, user_id))
                        if new_uid is not None:
                            db.upsert_location(conn, user_id, r["id"], acc_id, new_uid)
                        audit.log(conn, user_id, actor, "restore", r["id"], acc_id, ok=True,
                                  detail=f"bulk z {folder} uid={new_uid if new_uid is not None else Txi('? (po sync)')}")
                    out["applied"].append(rid)
                    n_ok += 1
                else:
                    err = failed.get(rid, Tx("neznáma chyba"))
                    # restore/purge sa neopakujú cez pending_writes (op nie je v pending._OP_IMAP) — chyba ide userovi
                    audit.log(conn, user_id, actor, op, r["id"], acc_id, ok=False, detail=f"bulk z {folder}: {err}")
                    out["failed"].append({"id": rid, "error": err})
            conn.commit()
        finally:
            conn.close()
        out["affected"] += n_ok
        out["by_account"][acc_id] = n_ok if not failed else Tx("{n_ok} ok, {len(failed)} zlyhalo", n_ok=n_ok, **{"len(failed)": len(failed)})
    return out


def batch_restore(user_id, ids, actor="ui"):
    """Obnoví vybrané z Archívu/Koša do Doručených (IMAP-first podľa Message-ID; op inbox)."""
    return _by_message_id(user_id, ids, ("archived", "trash"), "restore", actor)


def batch_purge(user_id, ids, actor="ui"):
    """NATRVALO vymaže vybrané správy z Koša (IMAP \\Deleted+EXPUNGE, potom DELETE v DB). NEZVRATNÉ."""
    return _by_message_id(user_id, ids, ("trash",), "purge", actor)


def resolve_undo_target(conn, user_id, action, rowid):
    """Späť po JEDNOTLIVEJ akcii z karty/modalu: nájde posledný audit riadok (action, target=emails.id) → audit id."""
    r = conn.execute("SELECT id FROM emails WHERE rowid=? AND user_id=?", (int(rowid), user_id)).fetchone()
    if not r:
        return None
    a = conn.execute("SELECT id FROM audit_log WHERE user_id=? AND action=? AND target=? AND ok=1 ORDER BY id DESC LIMIT 1",
                     (user_id, action, r["id"])).fetchone()
    return a["id"] if a else None
