"""pending_writes — IMAP zápisy, ktoré zlyhali, a ich retry (V6 F0.2).

- enqueue(): po zlyhaní IMAP (transientnom) sa akcia zapíše sem; DB stav mailu sa NEMENÍ.
- retry_all(): volá scheduler (app.py) každých 5 min. Exponenciálny odstup 60 s × 2^attempts
  (strop 1 h), max 10 pokusov; po vyčerpaní riadok ostáva s last_error („Nedoručené zmeny" v UI).
- pending_uids(): sync._resync_flags preskočí maily s čakajúcim zápisom (server ešte nemá náš stav).
"""
import time

from src.store import db
from src.connectors import imap_client
from src.modules import audit, mail_state
from src.i18n import Txi

MAX_ATTEMPTS = 10
BASE_DELAY_SEC = 60
MAX_DELAY_SEC = 3600

# op → hromadná IMAP funkcia (acc, uids) → (applied:set, failed:{uid: err})
_OP_IMAP = {
    "seen":    lambda acc, uids: imap_client.bulk_store_detail(acc, uids, "\\Seen", True),
    "unseen":  lambda acc, uids: imap_client.bulk_store_detail(acc, uids, "\\Seen", False),
    "flag":    lambda acc, uids: imap_client.bulk_store_detail(acc, uids, "\\Flagged", True),
    "unflag":  lambda acc, uids: imap_client.bulk_store_detail(acc, uids, "\\Flagged", False),
    "archive": lambda acc, uids: imap_client.bulk_archive_detail(acc, uids),
    "trash":   lambda acc, uids: imap_client.bulk_delete_detail(acc, uids),
}


def enqueue(conn, user_id, email_id, account_id, op, error):
    """Zapíše/aktualizuje čakajúci zápis (idempotentné podľa UNIQUE). Bez commitu."""
    now = int(time.time())
    conn.execute(
        """INSERT INTO pending_writes(user_id, email_id, account_id, op, attempts, last_error, created_at, updated_at)
           VALUES (?,?,?,?,0,?,?,?)
           ON CONFLICT(user_id, email_id, account_id, op) DO UPDATE SET
             last_error=excluded.last_error, updated_at=excluded.updated_at""",
        (user_id, email_id, account_id, op, (str(error) or "")[:300], now, now))


def pending_uids(conn, account_id):
    """UID (primárneho účtu) mailov s čakajúcim zápisom — resync ich nesmie prepísať."""
    rows = conn.execute(
        """SELECT e.raw_uid FROM pending_writes p
           JOIN emails e ON e.id = p.email_id AND e.user_id = p.user_id
           WHERE p.account_id=? AND e.raw_uid IS NOT NULL""", (account_id,)).fetchall()
    return {r["raw_uid"] for r in rows}


def count(conn, user_id):
    return conn.execute("SELECT COUNT(*) FROM pending_writes WHERE user_id=?", (user_id,)).fetchone()[0]


def list_pending(conn, user_id, limit=100):
    rows = conn.execute(
        """SELECT p.id, p.email_id, p.account_id, p.op, p.attempts, p.last_error, p.created_at, p.updated_at,
                  e.rowid AS mail_rowid, e.subject, e.from_addr
           FROM pending_writes p
           LEFT JOIN emails e ON e.id = p.email_id AND e.user_id = p.user_id
           WHERE p.user_id=? ORDER BY p.id DESC LIMIT ?""", (user_id, int(limit))).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["action"] = mail_state.OP_TO_ACTION.get(r["op"], r["op"])
        d["exhausted"] = (r["attempts"] or 0) >= MAX_ATTEMPTS
        out.append(d)
    return out


def _delay(attempts):
    return min(MAX_DELAY_SEC, BASE_DELAY_SEC * (2 ** int(attempts or 0)))


def due_rows(conn, now=None):
    """Riadky, ktorým uplynul odstup a nevyčerpali pokusy."""
    now = int(now or time.time())
    rows = conn.execute(
        """SELECT p.*, e.rowid AS mail_rowid, e.raw_uid FROM pending_writes p
           LEFT JOIN emails e ON e.id = p.email_id AND e.user_id = p.user_id
           WHERE p.attempts < ?""", (MAX_ATTEMPTS,)).fetchall()
    return [r for r in rows if (r["updated_at"] or 0) + _delay(r["attempts"]) <= now]


def retry_all(now=None, actor="timer"):
    """Jeden retry prechod. Vracia {processed, applied, failed, exhausted, skipped}."""
    stats = {"processed": 0, "applied": 0, "failed": 0, "exhausted": 0, "skipped": 0}
    conn = db.get_conn()
    try:
        rows = due_rows(conn, now)
        accs = {a["id"]: a for a in db.list_accounts(conn)}
    finally:
        conn.close()
    if not rows:
        return stats
    groups = {}   # (account_id, op) → [rows]
    for r in rows:
        groups.setdefault((r["account_id"], r["op"]), []).append(r)
    ts = int(now or time.time())
    for (acc_id, op), grp in groups.items():
        acc = accs.get(acc_id)
        fn = _OP_IMAP.get(op)
        valid = [r for r in grp if r["mail_rowid"] is not None and r["raw_uid"] is not None]
        conn = db.get_conn()
        try:
            for r in grp:   # mail už v DB nie je / bez uid → zápis nemá čo aplikovať
                if r not in valid:
                    conn.execute("DELETE FROM pending_writes WHERE id=?", (r["id"],))
                    stats["skipped"] += 1
            if not valid:
                conn.commit()
                continue
            stats["processed"] += len(valid)
            if not acc or not fn:
                err = Txi("účet nenájdený") if not acc else Txi("neznáma operácia {op}", op=op)
                applied, failed = set(), {r["raw_uid"]: err for r in valid}
            else:
                try:
                    applied, failed = fn(acc, [r["raw_uid"] for r in valid])
                except Exception as e:   # login/sieť → celá skupina zlyhala, skúsi sa neskôr
                    applied, failed = set(), {r["raw_uid"]: f"{type(e).__name__}: {str(e)[:120]}" for r in valid}
            for r in valid:
                if r["raw_uid"] in applied:
                    mail_state.apply_db(conn, r["user_id"], r["mail_rowid"], r["email_id"], op)
                    conn.execute("DELETE FROM pending_writes WHERE id=?", (r["id"],))
                    audit.log(conn, r["user_id"], actor, mail_state.OP_TO_ACTION[op], r["email_id"], acc_id,
                              ok=True, detail=Txi("retry ok po {1}. pokuse", **{"1": r['attempts'] + 1}))
                    stats["applied"] += 1
                else:
                    err = failed.get(r["raw_uid"], Txi("neznáma chyba"))
                    attempts = (r["attempts"] or 0) + 1
                    conn.execute("UPDATE pending_writes SET attempts=?, last_error=?, updated_at=? WHERE id=?",
                                 (attempts, err[:300], ts, r["id"]))
                    audit.log(conn, r["user_id"], actor, mail_state.OP_TO_ACTION[op], r["email_id"], acc_id,
                              ok=False, detail=f"retry {attempts}/{MAX_ATTEMPTS}: {err}")
                    stats["failed"] += 1
                    if attempts >= MAX_ATTEMPTS:
                        stats["exhausted"] += 1
            conn.commit()
        finally:
            conn.close()
    return stats
