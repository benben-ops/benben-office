"""V6 schéma — F0 (integrita): pending_writes, audit_log + stĺpce emails.starred / policy_verdict.
F1 (policy): sender_policy + migrácia sender_rules → sender_policy (idempotentná) + mail_proposals.kind.
F2 (roly): mail_roles, user_roles, mail_relevance, notify_rules + seed (roles.seed, notify_matrix.seed).
F3 (prípady): cases.level / cases.owner_role_id + case_followers.

Zdroj pravdy: docs/V6-SPEC.md §2. Všetko idempotentné (CREATE IF NOT EXISTS + add-only ALTER).
Volá sa z db.init_db(); testy volajú ensure(conn) priamo nad dočasnou DB.
"""
from src.i18n import Txi

SCHEMA_V6 = """
CREATE TABLE IF NOT EXISTS pending_writes (       -- IMAP zápis, ktorý zlyhal → retry (F0.2)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    email_id TEXT NOT NULL,                        -- emails.id (Message-ID)
    account_id TEXT NOT NULL,
    op TEXT NOT NULL,                              -- seen|unseen|flag|unflag|archive|trash
    attempts INTEGER DEFAULT 0,
    last_error TEXT,
    created_at INTEGER, updated_at INTEGER,
    UNIQUE(user_id, email_id, account_id, op)
);
CREATE INDEX IF NOT EXISTS idx_pending_writes_acc ON pending_writes(account_id);

CREATE TABLE IF NOT EXISTS audit_log (            -- každá mutácia schránky (F0.4)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER,
    user_id INTEGER,
    actor TEXT,                                    -- ui|chat|telegram|mcp|timer|sync
    action TEXT,
    target TEXT,                                   -- emails.id / rowid / skupina
    account_id TEXT,
    ok INTEGER,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_log_ts ON audit_log(ts DESC);

CREATE TABLE IF NOT EXISTS sender_policy (        -- F1: politika odosielateľa (spec §2)
    user_id INTEGER NOT NULL,
    scope TEXT NOT NULL DEFAULT 'me',              -- me | role:<role_id> | all
    key TEXT NOT NULL,                             -- email:<addr> | domain:<dom>
    verdict TEXT NOT NULL,                         -- case|watch|normal|noise|block
    source TEXT NOT NULL,                          -- user|star|ai|learned|sent
    force INTEGER DEFAULT 0,
    reason TEXT,
    hits INTEGER DEFAULT 0,
    updated_at INTEGER,
    PRIMARY KEY(user_id, scope, key)
);
CREATE INDEX IF NOT EXISTS idx_sender_policy_key ON sender_policy(key);

CREATE TABLE IF NOT EXISTS mail_roles (           -- F2: roly schránky (spec Q2)
    id TEXT PRIMARY KEY,
    name TEXT,
    description TEXT,
    examples TEXT,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS user_roles (           -- F2: priradenie rolí userom
    user_id INTEGER,
    role_id TEXT,
    PRIMARY KEY(user_id, role_id)
);
CREATE TABLE IF NOT EXISTS mail_relevance (       -- F2: relevancia mailu per rola (z triage)
    email_id TEXT,
    user_id INTEGER,
    role_id TEXT,
    level TEXT,                                    -- crit|high|act|info|noise
    reason TEXT,
    ts INTEGER,
    PRIMARY KEY(email_id, user_id, role_id)
);
CREATE INDEX IF NOT EXISTS idx_mail_relevance_user ON mail_relevance(user_id, email_id);
CREATE TABLE IF NOT EXISTS notify_rules (         -- F2: notifikačná matica rola × udalosť × kanál
    user_id INTEGER,
    role_id TEXT,
    event TEXT,                                    -- new_mail_case|new_mail_watch|reply_due|quota_warn|cleanup_report
    channel TEXT DEFAULT 'telegram',               -- telegram|web|none
    min_level TEXT DEFAULT 'act',
    quiet_from TEXT, quiet_to TEXT,
    PRIMARY KEY(user_id, role_id, event)
);
CREATE TABLE IF NOT EXISTS case_followers (      -- F3: sledovatelia prípadu (dostávajú udalosti prípadu)
    case_id TEXT,
    user_id INTEGER,
    PRIMARY KEY(case_id, user_id)
);
CREATE TABLE IF NOT EXISTS api_tokens (          -- F4: Bearer tokeny (MCP/CLI) — len SHA-256 hash, plaintext raz pri vytvorení
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER,
    label TEXT,
    scopes TEXT,                                   -- CSV: read | read,write
    created_at INTEGER,
    last_used INTEGER,
    revoked INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mailbox_maintenance ( -- F4: údržba schránky per účet (autoclean + kvóta), config z V5 JSON sa importuje
    account_id TEXT PRIMARY KEY,
    user_id INTEGER,
    enabled INTEGER DEFAULT 0,
    max_age_days INTEGER DEFAULT 30,
    quota_warn_mb INTEGER DEFAULT 250,
    last_run INTEGER,
    last_result TEXT
);
"""

# F1.6: sender_rules (V5 autoproc) → sender_policy; 'none' = multi-option návrh, nemigruje sa
RULE_ACTION_TO_VERDICT = {"delete": "noise", "archive": "noise", "mark_read": "normal"}

# add-only stĺpce (table → [(name, decl)])
COLUMNS_V6 = {
    "emails": [("starred", "INTEGER DEFAULT 0"),     # odvodené z flags '\Flagged'
               ("policy_verdict", "TEXT"),           # cache posledného rozhodnutia (F1)
               ("automat", "INTEGER DEFAULT 0"),     # A11 (1. 12. 2026): správu podľa hlavičiek poslal automat (src/modules/automaty.py) – do režimu Auto sa nepustí
               ("overenie", "TEXT"),                 # B1 (1. 12. 2026): pass | fail | chyba z hlavičky Authentication-Results (src/modules/overenie_odosielatela.py); NULL = správa spred zmeny
               ("overenie_server", "TEXT")],         # B1: ktorý server hlavičku pripísal (authserv-id)
    "mail_proposals": [("kind", "TEXT DEFAULT 'action'")],   # F1.3: action | policy (návrh policy odosielateľa)
    "cases": [("level", "INTEGER DEFAULT 1"),         # F3: 1 = sledovaná doména/prípad, 2 = hviezdička
              ("owner_role_id", "TEXT")],             # F3: rola s najvyššou relevanciou (notifikačná matica)
    "sessions": [("last_seen", "TEXT")],             # F5b: idle timeout (NULL = created_at); add-only, authgate/ekoauth kompatibilné
    "case_followers": [("owner_user_id", "INTEGER")],   # A8 (1. 12. 2026): vlastník prípadu, ktorý sledovateľa pridal (NULL = záznam spred zmeny – platí pre všetkých vlastníkov)
    "chat_proposals": [("actor", "TEXT")],           # O6 (30. 11. 2026): aktér, ktorý návrh vytvoril (NULL = návrh spred zmeny) – potvrdí ten istý aktér alebo človek
}


def _columns(conn, table):
    return {c[1] for c in conn.execute(f"PRAGMA table_info({table})")}


def ensure_columns(conn):
    """Doplní chýbajúce add-only stĺpce COLUMNS_V6 (dá sa volať opakovane) → zoznam pridaných. Volá ho `ensure` pri štarte služby a
    orchestrátor pred prácou s návrhmi (skript centrály beží nad databázou bežiacej služby aj skôr, než ju reštart prevedie)."""
    added = []
    for table, cols in COLUMNS_V6.items():
        existing = _columns(conn, table)
        for name, decl in cols:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                added.append(f"{table}.{name}")
    if "emails.overenie" in added:   # B1 (1. 12. 2026): existujúca inštalácia po aktualizácii = len záznam (nová inštalácia: predvolené „vynucovat“)
        existujuca_instalacia_overenie(conn)
    return added


def existujuca_instalacia_overenie(conn):
    """B1: stĺpec overenia sa práve pridal do databázy, ktorá už má používateľa (= inštalácia spred zmeny) a nastavenie v nej nie je →
    zapíše sa `zaznam`, aby aktualizácia nezačala sama zastavovať automatické odpovede. Čerstvá databáza (používateľ vzniká až po
    schéme) nastavenie nedostane a platí predvolené `vynucovat`. → True, ak sa zapísalo."""
    from src.modules import overenie_odosielatela as oo
    if not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        return False
    if conn.execute("SELECT 1 FROM settings WHERE user_id=1 AND key=? AND COALESCE(value,'')<>''", (oo.KEY,)).fetchone():
        return False
    from src.store.db import _now
    conn.execute("INSERT OR REPLACE INTO settings(user_id, key, value, updated_at) VALUES (1, ?, ?, ?)", (oo.KEY, oo.ZAZNAM, _now()))
    return True


def ensure(conn):
    """Vytvorí V6 tabuľky + doplní stĺpce. Vracia zoznam pridaných stĺpcov (pre log)."""
    conn.executescript(SCHEMA_V6)
    added = ensure_columns(conn)
    if "emails.starred" in added:
        conn.execute("UPDATE emails SET starred=1 WHERE flags LIKE '%\\Flagged%'")
    migrate_sender_rules(conn)
    from src.store import db_schema_ctx            # F7 (24. 9. 2026): kontext prípadu — case_context, _log, case_links, case_parties
    db_schema_ctx.ensure(conn)
    from src.store import db_schema_msg            # F8 (30. 9. 2026): modul Správy — msg_* tabuľky + modul msg
    db_schema_msg.ensure(conn)
    from src.modules import messages_tg            # F10 (12. 10. 2026): Telegram kanál prípadu — tg_outbox
    messages_tg.ensure(conn)
    from src.modules import triage_examples        # F13 (14. 10. 2026): potvrdené verdikty (vzory) + pravidlo impersonation
    triage_examples.ensure(conn)
    from src.store import db_schema_groups         # F3 (5. 11. 2026): automatické skupiny — mail_groups (plán ux-audit §5)
    db_schema_groups.ensure(conn)
    from src.store import db_schema_group_auto    # F5c (5. 11. 2026): automatika skupín — group_automations + _runs (plán skupiny-automatika §4)
    db_schema_group_auto.ensure(conn)
    from src.modules import reports               # F1 ranný súhrn (6. 11. 2026): reports_log (história odoslaných súhrnov)
    reports.ensure(conn)
    from src.modules import roles, notify_matrix   # lazy: F2 seed (moduly importujú db)
    roles.seed(conn)
    notify_matrix.seed(conn)
    conn.commit()
    return added


def migrate_sender_rules(conn):
    """F1.6: sender_rules → sender_policy (scope me, source learned). Idempotentné: INSERT OR IGNORE,
    existujúca policy (vrátane už migrovanej) sa nikdy neprepíše. Vracia počet pridaných riadkov."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "sender_rules" not in tables:
        return 0
    n = 0
    for r in conn.execute("SELECT user_id, sender_key, action, confidence, hits, updated_at FROM sender_rules"):
        verdict = RULE_ACTION_TO_VERDICT.get(r[2])
        if not verdict or not r[1] or ":" not in r[1]:
            continue
        cur = conn.execute(
            """INSERT OR IGNORE INTO sender_policy(user_id, scope, key, verdict, source, force, reason, hits, updated_at)
               VALUES (?, 'me', ?, ?, 'learned', 0, ?, ?, ?)""",
            (r[0], r[1].strip().lower(), verdict, Txi("migrované zo sender_rules ({r[2]}, conf={round(r[3] or 0, 2)})", **{"r[2]": r[2], "round(r[3] or 0, 2)": round(r[3] or 0, 2)}),
             int(r[4] or 0), int(r[5] or 0)))
        n += cur.rowcount
    return n


def has_v6(conn):
    """True ak DB už má F0 schému (pre backfill dry-run bez zápisu)."""
    t = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return {"pending_writes", "audit_log"} <= t and "starred" in _columns(conn, "emails")
