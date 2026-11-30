"""F3 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §5): automatické skupiny — tabuľka mail_groups.

Skupina = uložený filter nad parametrami mailu (pohľad; nikdy nemení stav mailu). Add-only (CREATE IF NOT EXISTS),
volané z db_schema_v6.ensure (hook 2 riadky). Testy volajú ensure(conn) priamo nad dočasnou DB.
"""

SCHEMA_GROUPS = """
CREATE TABLE IF NOT EXISTS mail_groups (          -- F3: automatické / používateľské skupiny mailov (plán ux-audit §5)
    id TEXT PRIMARY KEY,                           -- uuid (ako tasks/decisions)
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    icon TEXT,
    sort INTEGER DEFAULT 0,
    rules TEXT NOT NULL,                           -- JSON {senders:[], domains:[], subject_prefixes:[], subject_regex:"", accounts:[], ai_kind:[], has_attachment:null, case_id:""}
    source TEXT NOT NULL DEFAULT 'auto',           -- auto | user (auto = vytvoril detektor; úprava userom → edited=1, source ostáva)
    edited INTEGER DEFAULT 0,
    hidden INTEGER DEFAULT 0,
    triage_hint TEXT,                              -- voliteľne "info" = odporúčanie pre triage ({{LEARNING}}), nikdy nevykoná
    default_action TEXT,                           -- voliteľne mark_read|archive|done (len predvolená voľba hromadnej akcie)
    merged_into TEXT,                              -- id skupiny po zlúčení
    created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_mail_groups_user ON mail_groups(user_id, hidden);
"""


def ensure(conn):
    """Vytvorí tabuľku mail_groups (idempotentné). Bez commitu — commit robí volajúci (db_schema_v6.ensure)."""
    conn.executescript(SCHEMA_GROUPS)
    return True


def has_groups(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_groups'").fetchone() is not None
