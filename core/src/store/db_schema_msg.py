"""V6 F8 (30. 9. 2026) — schéma modulu „Správy" (chat-office). Samostatné tabuľky s prefixom msg_ (chats/mail_chats = AI chat,
nedotknuté). Volané z db_schema_v6.ensure(). Plán: plans/plan-chat-office-v1.md.
Väzba na prípad: msg_threads.case_owner_user_id + case_id + case_kind (prípad vlastníka podľa protistrany), NIE cez emails."""
from src.i18n import Txi

SCHEMA_MSG = """
CREATE TABLE IF NOT EXISTS msg_threads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  subject TEXT,
  created_by INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  last_msg_at TEXT,
  status TEXT NOT NULL DEFAULT 'open',
  case_owner_user_id INTEGER,
  case_id TEXT,
  case_kind TEXT
);
CREATE TABLE IF NOT EXISTS msg_members (
  thread_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  joined_at TEXT NOT NULL,
  last_read_msg_id INTEGER NOT NULL DEFAULT 0,
  muted INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (thread_id, user_id)
);
CREATE TABLE IF NOT EXISTS msg_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  thread_id INTEGER NOT NULL,
  sender_user_id INTEGER NOT NULL,
  body TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'text',
  reply_to_id INTEGER,
  created_at TEXT NOT NULL,
  deleted_at TEXT,
  mailed_at TEXT
);
CREATE TABLE IF NOT EXISTS msg_attachments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  thread_id INTEGER NOT NULL,
  message_id INTEGER,
  user_id INTEGER NOT NULL,
  filename TEXT NOT NULL,
  mime_type TEXT,
  size_bytes INTEGER,
  sha256 TEXT,
  file_path TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_msg_messages_thread ON msg_messages(thread_id, id);
CREATE INDEX IF NOT EXISTS ix_msg_members_user ON msg_members(user_id);
CREATE INDEX IF NOT EXISTS ix_msg_threads_case ON msg_threads(case_owner_user_id, case_id);
CREATE INDEX IF NOT EXISTS ix_msg_att_msg ON msg_attachments(message_id);
"""

MODULE_KEY = "msg"


def ensure(conn):
    """Idempotentne: tabuľky + registrácia modulu 'msg' (enabled) + grant adminom (users.role='admin')."""
    conn.executescript(SCHEMA_MSG)
    # E1b (30. 9. 2026): e-maily ako položky vlákna + hlavné vlákno prípadu (add-only ALTER, idempotentne)
    mcols = {r[1] for r in conn.execute("PRAGMA table_info(msg_messages)")}
    for col, ddl in (("ext_ref", "TEXT"), ("direction", "TEXT"), ("sender_label", "TEXT"), ("meta", "TEXT")):
        if col not in mcols:
            conn.execute(f"ALTER TABLE msg_messages ADD COLUMN {col} {ddl}")
    tcols = {r[1] for r in conn.execute("PRAGMA table_info(msg_threads)")}
    if "kind" not in tcols:
        conn.execute("ALTER TABLE msg_threads ADD COLUMN kind TEXT NOT NULL DEFAULT 'topic'")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_msg_ext_ref ON msg_messages(ext_ref) WHERE ext_ref IS NOT NULL")
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
    conn.execute("INSERT OR IGNORE INTO modules(key, name, description, enabled, config, version, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                 (MODULE_KEY, Txi("Správy"), Txi("Chat-office: rýchle správy medzi používateľmi aplikácie, viazané na prípady (F8)."), 1, "{}", "1", now, now))
    for (uid,) in conn.execute("SELECT id FROM users WHERE role='admin'").fetchall():
        conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,?)", (uid, MODULE_KEY, now))
