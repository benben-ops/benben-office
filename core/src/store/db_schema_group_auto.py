"""F5c (5. 11. 2026, plán plans/plan-skupiny-automatika-v1-2026-11-05.md §4): automatika skupín — tabuľky
group_automations (pravidlo používateľa per skupina) + group_automation_runs (záznam každého behu).

Add-only (CREATE IF NOT EXISTS), volané z db_schema_v6.ensure (hook 2 riadky) a lazy z groups_auto.ensure.
Všetky automatiky sú predvolene mode='off' — bez výslovného zapnutia používateľom sa nič nevykoná.
"""

SCHEMA_GROUP_AUTO = """
CREATE TABLE IF NOT EXISTS group_automations (       -- F5c: pravidlo automatiky per skupina (zapína používateľ)
    id TEXT PRIMARY KEY,                              -- uuid
    user_id INTEGER NOT NULL,
    group_id TEXT NOT NULL UNIQUE,                    -- mail_groups.id (1 automatika per skupina)
    mode TEXT NOT NULL DEFAULT 'off',                 -- off | preview | on
    scope TEXT NOT NULL DEFAULT 'new',                -- new = len maily prijaté po enabled_at | all = aj existujúce
    action TEXT NOT NULL DEFAULT 'mark_read',         -- mark_read | archive | delete | done | case | policy | ai_proposals
    action2 TEXT,                                     -- voliteľná druhá akcia po odklade (napr. archive)
    action2_after_days INTEGER DEFAULT 0,             -- odklad druhej akcie v dňoch od prijatia mailu bez reakcie usera
    params TEXT,                                      -- JSON {policy_verdict:"noise"} pre action=policy
    exceptions TEXT NOT NULL DEFAULT '{}',            -- JSON {unread_manual, open_case_action, starred, attachment, verdict_do_wait, policy_watch, keywords[]}
    daily_limit INTEGER DEFAULT 200,
    created_at TEXT, updated_at TEXT,
    enabled_at INTEGER                                -- epoch: od kedy platí rozsah „nové" (čas posledného zapnutia preview/on)
);
CREATE INDEX IF NOT EXISTS idx_group_automations_user ON group_automations(user_id, mode);
CREATE TABLE IF NOT EXISTS group_automation_runs (   -- F5c: každý beh (náhľad aj ostrý)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    automation_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    group_id TEXT NOT NULL,
    ts INTEGER,
    mode TEXT,                                        -- preview | on
    action TEXT,
    matched INTEGER DEFAULT 0,                        -- kandidáti pred výnimkami
    applied INTEGER DEFAULT 0,                        -- vykonané (IMAP OK / DB)
    skipped TEXT,                                     -- JSON {dôvod: počet}
    bulk_log_id INTEGER,                              -- bulk_log.id (Späť / Audit vrátiť)
    audit_id INTEGER,                                 -- súhrnný audit riadok bulk_<akcia>
    undo_of INTEGER,
    actor TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_group_automation_runs_user ON group_automation_runs(user_id, ts);
"""


def ensure(conn):
    """Vytvorí tabuľky (idempotentné). Bez commitu — commit robí volajúci (db_schema_v6.ensure)."""
    conn.executescript(SCHEMA_GROUP_AUTO)
    return True


def has_tables(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='group_automations'").fetchone() is not None
