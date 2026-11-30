"""V6 F8 E1b (30. 9. 2026) — Správy ako nadradený komunikačný denník: e-maily (prijaté aj odoslané) sa zapisujú do
HLAVNÉHO VLÁKNA prípadu (msg_threads.kind='case') ako záznamy (msg_messages.kind='email', direction in|out, ext_ref =
Message-ID, meta JSON: from, to, subject, snippet, attachments, email_owner_user_id, email_rowid). Mailový tok sa nemení —
toto je iba zrkadlenie po fetch (hook v pipeline/run._auto_analyze_cases) a po odoslaní (hook v smtp_client.send_mail).
Viditeľnosť pre používateľa bez prístupu k schránke rieši messages.get_thread (len maily, kde je odosielateľ/príjemca;
odkaz „otvoriť mail" iba pre vlastníka schránky). Rozhodnutie 30. 9. 2026: spätné naplnenie 90 dní, predmet + úryvok 300."""
import json
from datetime import datetime, timezone, timedelta

from src.store import db
from src.modules import audit, messages

SNIPPET = 300
RECENT_DAYS = 2


def _now():
    return datetime.now(timezone.utc).isoformat()


def _iso(ts):
    try:
        return datetime.fromtimestamp(int(ts), timezone.utc).isoformat()
    except Exception:  # noqa: BLE001
        return _now()


def _users_for_case(conn, case_id, kind):
    if kind == "email":
        return [r["id"] for r in conn.execute("SELECT id FROM users WHERE lower(email)=?", (case_id.lower(),))]
    return [r["id"] for r in conn.execute("SELECT id FROM users WHERE lower(email) LIKE ?", ("%@" + case_id.lower(),))]


def case_thread(conn, owner_uid, case_id, kind):
    """Hlavné vlákno prípadu (kind='case') — vytvorí, ak chýba; členovia = vlastník + používatelia office.local patriaci k prípadu."""
    t = conn.execute("SELECT id FROM msg_threads WHERE case_owner_user_id=? AND case_id=? AND kind='case'", (owner_uid, case_id)).fetchone()
    if t:
        for u in _users_for_case(conn, case_id, kind):
            conn.execute("INSERT OR IGNORE INTO msg_members(thread_id, user_id, joined_at) VALUES (?,?,?)", (t["id"], u, _now()))
        return t["id"]
    now = _now()
    cur = conn.execute("INSERT INTO msg_threads(subject, created_by, created_at, last_msg_at, status, case_owner_user_id, case_id, case_kind, kind) "
                       "VALUES (?,?,?,?,'open',?,?,?,'case')", (case_id, owner_uid, now, None, owner_uid, case_id, kind))
    tid = cur.lastrowid
    for u in {owner_uid, *_users_for_case(conn, case_id, kind)}:
        conn.execute("INSERT OR IGNORE INTO msg_members(thread_id, user_id, joined_at) VALUES (?,?,?)", (tid, u, now))
    audit.log(conn, owner_uid, "system", "msg_case_thread", str(tid), None, ok=True, detail=f"case={case_id}")
    return tid


def _record(direction, frm, to, subject, snippet, attachments, when_iso):
    arrow = "prijatý" if direction == "in" else "odoslaný"
    body = f"✉️ E-mail ({arrow}) · {when_iso[:16].replace('T', ' ')}\nOd: {frm}\nKomu: {to}\nPredmet: {subject or '(bez predmetu)'}"
    if snippet:
        body += "\n\n" + snippet[:SNIPPET]
    if attachments:
        body += "\n\nPrílohy: " + ", ".join(attachments)
    return body


def _insert(conn, tid, sender_uid, sender_label, direction, ext_ref, body, meta, when_iso):
    if conn.execute("SELECT 1 FROM msg_messages WHERE ext_ref=?", (ext_ref,)).fetchone():
        return None
    cur = conn.execute("INSERT INTO msg_messages(thread_id, sender_user_id, body, kind, created_at, ext_ref, direction, sender_label, meta) "
                       "VALUES (?,?,?,'email',?,?,?,?,?)", (tid, sender_uid or 0, body, when_iso, ext_ref, direction, sender_label, json.dumps(meta, ensure_ascii=False)))
    conn.execute("UPDATE msg_threads SET last_msg_at=MAX(COALESCE(last_msg_at,''), ?) WHERE id=?", (when_iso, tid))
    return cur.lastrowid


def mirror_case(conn, owner_uid, case_id, kind, since_ts):
    """Zrkadlí prijaté maily prípadu (emails vlastníka, podľa adresy/domény ako cases._case_match) do hlavného vlákna. → počet nových."""
    from src.modules import cases as cases_mod
    m = cases_mod._case_match(kind)
    rows = conn.execute(f"SELECT rowid, id, user_id, from_addr, from_name, to_addr, subject, ts, snippet, attachment_count, folder FROM emails "
                        f"WHERE {m} AND user_id=? AND ts>=? AND COALESCE(folder,'') NOT IN ('trash') ORDER BY ts", (case_id, owner_uid, int(since_ts))).fetchall()
    if not rows:
        return 0
    tid = case_thread(conn, owner_uid, case_id, kind)
    n = 0
    for e in rows:
        u = conn.execute("SELECT id FROM users WHERE lower(email)=?", ((e["from_addr"] or "").lower(),)).fetchone()
        when = _iso(e["ts"])
        att = []
        try:
            att = [a["filename"] for a in db.get_attachments(conn, e["id"], owner_uid) if not a["is_inline"]][:8]
        except Exception:  # noqa: BLE001
            pass
        meta = {"from": e["from_addr"], "from_name": e["from_name"], "to": e["to_addr"], "subject": e["subject"], "email_id": e["id"], "email_rowid": e["rowid"],
                "email_owner_user_id": e["user_id"], "attachments": att, "attachment_count": e["attachment_count"]}
        body = _record("in", f"{e['from_name'] or ''} <{e['from_addr']}>".strip(), e["to_addr"] or "", e["subject"], e["snippet"] or "", att, when)
        if _insert(conn, tid, u["id"] if u else 0, e["from_name"] or e["from_addr"], "in", e["id"], body, meta, when):
            n += 1
    return n


def mirror_all(conn, owner_uid=1, since_days=RECENT_DAYS):
    """Všetky sledované (neblokované) prípady vlastníka → zrkadlenie mailov od since_days. → {case_id: n}."""
    since = int((datetime.now(timezone.utc) - timedelta(days=since_days)).timestamp())
    out = {}
    for c in conn.execute("SELECT id, kind FROM cases WHERE user_id=? AND watched=1 AND blocked=0", (owner_uid,)).fetchall():
        try:
            n = mirror_case(conn, owner_uid, c["id"], c["kind"] or "domain", since)
            if n:
                out[c["id"]] = n
        except Exception as e:  # noqa: BLE001 — zrkadlenie nikdy nezhodí pipeline
            audit.log(conn, owner_uid, "system", "msg_mirror_error", c["id"], None, ok=False, detail=str(e)[:200])
    return out


def mirror_recent(user_ids=(1,), since_days=RECENT_DAYS):
    """Hook po fetch (pipeline/run): vlastné spojenie + commit; chyby len do auditu."""
    conn = db.get_conn()
    try:
        total = 0
        for uid in user_ids:
            r = mirror_all(conn, uid, since_days); total += sum(r.values())
        conn.commit()
        return total
    except Exception as e:  # noqa: BLE001
        conn.rollback(); print(f"  ⚠️ msg zrkadlenie mailov: {type(e).__name__}: {e}"); return 0
    finally:
        conn.close()


def record_sent(conn, owner_uid, from_email, to_addrs, subject, body, msg_id):
    """Odoslaný mail → záznam (direction out) do hlavného vlákna každého sledovaného prípadu medzi príjemcami. → počet."""
    n = 0
    for addr in [a.strip().lower() for a in (to_addrs or "").replace(";", ",").split(",") if a.strip()]:
        cid, kind = messages.resolve_case(conn, addr)
        if not cid:
            continue
        c = db.get_case(conn, cid, owner_uid)
        if not c or not c["watched"]:
            continue
        tid = case_thread(conn, owner_uid, cid, kind)
        when = _now()
        meta = {"from": from_email, "to": addr, "subject": subject, "email_id": msg_id, "email_owner_user_id": owner_uid, "attachments": [], "snippet": (body or "")[:SNIPPET]}
        rec = _record("out", from_email, addr, subject, (body or "")[:SNIPPET], [], when)
        if _insert(conn, tid, owner_uid, None, "out", f"{msg_id}#{cid}", rec, meta, when):
            n += 1
    return n


def record_sent_auto(account, to_addr, cc, subject, body, msg_id):
    """Hook zo smtp_client.send_mail (po odoslaní): vlastné spojenie, nikdy nevyhodí výnimku."""
    try:
        conn = db.get_conn()
        try:
            owner = int((account or {}).get("user_id") or 1)
            n = record_sent(conn, owner, (account or {}).get("email") or "", ", ".join(x for x in (to_addr, cc) if x), subject, body, msg_id)
            conn.commit()
            return n
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ msg záznam odoslaného mailu: {type(e).__name__}: {e}")
        return 0
