"""V6 — Odoslaná pošta (23. 10. 2026): schéma + dotazy nad tabuľkou sent_emails.

Tabuľka je ODDELENÁ od `emails` (emails = doručené/INBOX stav, Triage, AI triage, policy, autoproc — nič z toho sa
na odoslané maily nevzťahuje). Samostatná tabuľka = nulová zmena existujúcich pohľadov (Triage/Treba odpovedať/
Archív/Kôš čítajú len `emails`) aj triage dotazu `WHERE ai_done=0`.

Zdroje riadkov:
  source='imap'  priečinok Sent/Odoslané každého účtu (len čítanie: EXAMINE + BODY.PEEK), raw_uid = UID v Sent
  source='app'   doplnok: maily odoslané aplikáciou, ktoré server do Sent neuložil (SMTP bez IMAP APPEND) —
                 zdroj msg_messages kind='email' direction='out' (ext_ref = Message-ID#prípad), raw_uid NULL
origin: 'app' = odoslané aplikáciou/Claudom (Message-ID hostiteľ tohto stroja alebo záznam v msg_messages),
        'client' = odoslané z poštového klienta.
Kľúč UNIQUE(user_id, account_id, message_id): ak IMAP sync nájde Message-ID, ktorý už máme ako 'app',
riadok sa POVÝŠI na source='imap' (doplní raw_uid/folder) — žiadne duplicity.
Volá sa z db.init_db(); testy ensure(conn) nad dočasnou DB.
"""
import json
from datetime import datetime, timezone

SCHEMA_SENT = """
CREATE TABLE IF NOT EXISTS sent_emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    account_id TEXT NOT NULL,
    message_id TEXT NOT NULL,                      -- RFC822 Message-ID
    raw_uid INTEGER,                               -- UID v Sent priečinku; NULL = len záznam aplikácie
    folder TEXT,                                   -- názov Sent priečinka na serveri (napr. INBOX.Sent)
    source TEXT NOT NULL,                          -- imap | app
    origin TEXT NOT NULL,                          -- app | client
    thread_ref TEXT,                               -- In-Reply-To / References root
    from_addr TEXT, to_addr TEXT, cc_addr TEXT,    -- to/cc = všetci adresáti, oddelení ', '
    subject TEXT, date TEXT, ts INTEGER,
    snippet TEXT, body TEXT, body_fetched INTEGER DEFAULT 0,
    has_attachment INTEGER DEFAULT 0,
    attachments_json TEXT,                         -- metadáta príloh po lazy fetchi (bez obsahu)
    flags TEXT,
    synced_at TEXT,
    UNIQUE(user_id, account_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_sent_user_ts ON sent_emails(user_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_sent_account_uid ON sent_emails(account_id, raw_uid);

CREATE TABLE IF NOT EXISTS sent_sync_state (      -- stav syncu Sent priečinka per účet
    account_id TEXT PRIMARY KEY,
    folder TEXT,
    uidvalidity INTEGER,
    last_sync TEXT,
    last_count INTEGER,
    last_error TEXT
);
"""

SETTING_WINDOW_DAYS = "sent.window_days"   # default v db.APP_DEFAULTS ("90")


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure(conn):
    conn.executescript(SCHEMA_SENT)
    conn.commit()


# ── stav syncu ───────────────────────────────────────────────────────────────
def get_state(conn, account_id):
    r = conn.execute("SELECT * FROM sent_sync_state WHERE account_id=?", (account_id,)).fetchone()
    return dict(r) if r else {"account_id": account_id, "folder": None, "uidvalidity": None,
                              "last_sync": None, "last_count": None, "last_error": None}


def set_state(conn, account_id, folder, uidvalidity, last_count, last_error=None):
    conn.execute(
        """INSERT INTO sent_sync_state(account_id, folder, uidvalidity, last_sync, last_count, last_error)
           VALUES (?,?,?,?,?,?)
           ON CONFLICT(account_id) DO UPDATE SET folder=excluded.folder, uidvalidity=excluded.uidvalidity,
             last_sync=excluded.last_sync, last_count=excluded.last_count, last_error=excluded.last_error""",
        (account_id, folder, uidvalidity, _now(), last_count, last_error))


# ── zápis ────────────────────────────────────────────────────────────────────
def known_uids(conn, account_id):
    return {r["raw_uid"] for r in conn.execute(
        "SELECT raw_uid FROM sent_emails WHERE account_id=? AND raw_uid IS NOT NULL", (account_id,))}


def exists(conn, user_id, account_id, message_id):
    return conn.execute("SELECT id FROM sent_emails WHERE user_id=? AND account_id=? AND message_id=?",
                        (user_id, account_id, message_id)).fetchone() is not None


def upsert_imap(conn, e):
    """Riadok z IMAP Sent (source='imap'). Existujúci riadok (aj 'app') sa povýši a doplní; telo ostáva.
    Vracia True, ak vznikol nový riadok."""
    new = not exists(conn, e["user_id"], e["account_id"], e["message_id"])
    conn.execute(
        """INSERT INTO sent_emails(user_id, account_id, message_id, raw_uid, folder, source, origin, thread_ref,
                from_addr, to_addr, cc_addr, subject, date, ts, snippet, body, body_fetched, has_attachment, flags, synced_at)
           VALUES (?,?,?,?,?,'imap',?,?,?,?,?,?,?,?,'','',0,0,?,?)
           ON CONFLICT(user_id, account_id, message_id) DO UPDATE SET
             raw_uid=excluded.raw_uid, folder=excluded.folder, source='imap',
             origin=CASE WHEN sent_emails.origin='app' THEN 'app' ELSE excluded.origin END,
             thread_ref=COALESCE(excluded.thread_ref, sent_emails.thread_ref),
             from_addr=excluded.from_addr, to_addr=excluded.to_addr, cc_addr=excluded.cc_addr,
             subject=excluded.subject, date=excluded.date,
             ts=CASE WHEN excluded.ts>0 THEN excluded.ts ELSE sent_emails.ts END,
             flags=excluded.flags, synced_at=excluded.synced_at""",
        (e["user_id"], e["account_id"], e["message_id"], e.get("raw_uid"), e.get("folder"), e.get("origin", "client"),
         e.get("thread_ref"), e.get("from_addr"), e.get("to_addr"), e.get("cc_addr"), e.get("subject"),
         e.get("date"), int(e.get("ts") or 0), e.get("flags") or "", _now()))
    return new


def insert_app(conn, e):
    """Záznam aplikácie (source='app', raw_uid NULL). Nikdy neprepíše existujúci riadok. Vracia True ak vložený."""
    cur = conn.execute(
        """INSERT OR IGNORE INTO sent_emails(user_id, account_id, message_id, raw_uid, folder, source, origin, thread_ref,
                from_addr, to_addr, cc_addr, subject, date, ts, snippet, body, body_fetched, has_attachment, flags, synced_at)
           VALUES (?,?,?,NULL,NULL,'app','app',NULL,?,?,?,?,?,?,?,'',0,0,'',?)""",
        (e["user_id"], e["account_id"], e["message_id"], e.get("from_addr"), e.get("to_addr"), e.get("cc_addr"),
         e.get("subject"), e.get("date"), int(e.get("ts") or 0), e.get("snippet") or "", _now()))
    return cur.rowcount == 1


def reset_imap_rows(conn, account_id):
    """UIDVALIDITY zmena → riadky zo Sent účtu sa stiahnu znova (zmažú sa len source='imap')."""
    return conn.execute("DELETE FROM sent_emails WHERE account_id=? AND source='imap'", (account_id,)).rowcount


def delete_missing(conn, account_id, current_uids, window_start_ts):
    """Riadky v okne, ktorých UID už v Sent nie je (zmazané na serveri) → zmazať z DB. Vracia počet."""
    rows = conn.execute(
        "SELECT id, raw_uid FROM sent_emails WHERE account_id=? AND source='imap' AND ts>=?",
        (account_id, int(window_start_ts))).fetchall()
    gone = [r["id"] for r in rows if r["raw_uid"] not in current_uids]
    for i in gone:
        conn.execute("DELETE FROM sent_emails WHERE id=?", (i,))
    return len(gone)


def set_has_attachment(conn, account_id, flags_map):
    n = 0
    for uid, has in (flags_map or {}).items():
        conn.execute("UPDATE sent_emails SET has_attachment=? WHERE account_id=? AND raw_uid=?",
                     (1 if has else 0, account_id, uid))
        n += 1
    return n


def set_body(conn, sent_id, body, snippet, attachments):
    """Lazy doplnenie tela + metadát príloh (bez obsahu) po BODY.PEEK[] fetchi."""
    conn.execute(
        "UPDATE sent_emails SET body=?, snippet=?, body_fetched=1, attachments_json=?, has_attachment=? WHERE id=?",
        (body or "", snippet or "", json.dumps(attachments or [], ensure_ascii=False),
         1 if any(not a.get("is_inline") for a in (attachments or [])) else 0, sent_id))
    conn.commit()


# ── čítanie (owner-scoped: vždy user_id) ─────────────────────────────────────
LIST_COLS = """id, user_id, account_id, message_id, raw_uid, folder, source, origin, thread_ref, from_addr, to_addr, cc_addr,
               subject, date, ts, snippet, body_fetched, has_attachment"""


def list_sent(conn, user_id, account_id=None, q=None, since_ts=None, limit=500):
    sql = f"SELECT {LIST_COLS} FROM sent_emails WHERE user_id=?"
    args = [user_id]
    if account_id:
        sql += " AND account_id=?"; args.append(account_id)
    if since_ts:
        sql += " AND ts>=?"; args.append(int(since_ts))
    if q:
        like = f"%{q.strip().lower()}%"
        sql += (" AND (lower(COALESCE(to_addr,'')) LIKE ? OR lower(COALESCE(cc_addr,'')) LIKE ? OR lower(COALESCE(subject,'')) LIKE ?"
                " OR lower(COALESCE(snippet,'')) LIKE ? OR lower(COALESCE(body,'')) LIKE ? OR lower(COALESCE(from_addr,'')) LIKE ?)")
        args += [like] * 6
    sql += " ORDER BY ts DESC, id DESC LIMIT ?"
    args.append(int(limit))
    return conn.execute(sql, args).fetchall()


def count_sent(conn, user_id, since_ts=None):
    """{total, by_account:{account_id: n}} za okno (since_ts) — pre počet v ľavom paneli."""
    sql = "SELECT account_id, COUNT(*) n FROM sent_emails WHERE user_id=?"
    args = [user_id]
    if since_ts:
        sql += " AND ts>=?"; args.append(int(since_ts))
    rows = conn.execute(sql + " GROUP BY account_id", args).fetchall()
    by = {r["account_id"]: r["n"] for r in rows}
    return {"total": sum(by.values()), "by_account": by}


def get_sent(conn, user_id, sent_id):
    return conn.execute("SELECT * FROM sent_emails WHERE id=? AND user_id=?", (int(sent_id), user_id)).fetchone()


def states(conn, account_ids):
    out = {}
    for a in account_ids:
        out[a] = get_state(conn, a)
    return out
