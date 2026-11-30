"""F7 (kontext prípadu, 24. 9. 2026 — docs/plans/case-context-v2.md): case_context, case_context_log, case_links, case_parties.
Idempotentné (CREATE IF NOT EXISTS). Volá sa z db_schema_v6.ensure(); testy môžu volať ensure(conn) priamo.
"""

SECTIONS = ("instructions", "tone", "goals", "strategy", "tactics", "facts", "notes")
RELATIONS = ("same_person", "child_of")
GOAL_STATUSES = ("identified", "assumed")
GLOBAL_CASE = "*"                      # globálny profil užívateľa (vrstva pod všetkými prípadmi)

SCHEMA_CTX = """
CREATE TABLE IF NOT EXISTS case_context (          -- aktuálna verzia sekcie kontextu prípadu
    user_id INTEGER NOT NULL,
    case_id TEXT NOT NULL,                          -- cases.id (doména | e-mail) alebo '*' = globálny profil užívateľa
    section TEXT NOT NULL,                          -- instructions|tone|goals|strategy|tactics|facts|notes
    content TEXT NOT NULL DEFAULT '',
    version INTEGER DEFAULT 1,
    updated_at TEXT, updated_by TEXT,               -- actor: user|claude|ai|chat|telegram|mcp
    lida_session_id TEXT, lida_imprint_id TEXT,     -- prepojenie na LIDA históriu (session, číslo odtlačku)
    PRIMARY KEY (user_id, case_id, section)
);
CREATE TABLE IF NOT EXISTS case_context_log (      -- každá zmena sekcie (append-only história)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL, case_id TEXT NOT NULL, section TEXT NOT NULL,
    content TEXT, version INTEGER,
    mode TEXT,                                      -- replace | append
    reason TEXT,
    changed_at TEXT, changed_by TEXT,
    lida_session_id TEXT, lida_imprint_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_case_context_log_case ON case_context_log(user_id, case_id, id DESC);

CREATE TABLE IF NOT EXISTS case_links (            -- vzťahy prípadov: same_person (dve adresy tej istej osoby), child_of (adresa → doména)
    user_id INTEGER NOT NULL, case_id TEXT NOT NULL, related_case_id TEXT NOT NULL,
    relation TEXT NOT NULL,
    created_at TEXT, created_by TEXT,
    PRIMARY KEY (user_id, case_id, related_case_id, relation)
);

CREATE TABLE IF NOT EXISTS case_parties (          -- účastníci prípadu (protistrana) a ich ciele
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL, case_id TEXT NOT NULL,
    name TEXT NOT NULL,
    addresses TEXT,                                 -- JSON zoznam e-mailov
    role TEXT,                                      -- napr. účtovníčka, dodávateľ, zákazník
    style TEXT,                                     -- ako komunikuje / ako s ňou komunikovať
    goals TEXT,                                     -- JSON zoznam [{"goal","status":identified|assumed,"evidence","date"}]
    notes TEXT,
    updated_at TEXT, updated_by TEXT,
    lida_session_id TEXT, lida_imprint_id TEXT,
    UNIQUE (user_id, case_id, name)
);
"""


def ensure(conn):
    conn.executescript(SCHEMA_CTX)
    conn.commit()
