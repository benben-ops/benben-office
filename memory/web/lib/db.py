"""Read-only DB access — uses SQLite URI mode=ro to physically prevent writes.

Žiadny ALTER, INSERT, UPDATE — fyzicky znemožnené cez URI flag.
Žiadne CREATE INDEX (nemení DB súbor).
Žiadny PRAGMA journal_mode flip (read-only mode pre to nestačí).
"""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB_PATH = Path(__file__).parent.parent.parent / "data" / "imprints.db"
DB_URI = f"file:{DB_PATH}?mode=ro"


@contextmanager
def ro_conn():
    conn = sqlite3.connect(DB_URI, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def query(sql: str, params: tuple = ()) -> list[dict]:
    with ro_conn() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def query_one(sql: str, params: tuple = ()) -> dict | None:
    with ro_conn() as c:
        row = c.execute(sql, params).fetchone()
        return dict(row) if row else None


def query_scalar(sql: str, params: tuple = ()):
    with ro_conn() as c:
        row = c.execute(sql, params).fetchone()
        return row[0] if row else None


def db_size_mb() -> float:
    return DB_PATH.stat().st_size / (1024 * 1024) if DB_PATH.exists() else 0.0


def db_exists() -> bool:
    return DB_PATH.exists()


IMPRINTS_V3_COLUMNS = [
    "id", "ts_utc", "ts", "device_id", "cwd",
    "cc_session_id", "cc_user_event_uuid", "cc_assistant_event_uuid",
    "ctx", "forma", "zamer", "kontext", "nove",
    "kontext_zmeny", "pred", "istota", "pred_hit",
    "user_input", "agent_summary",
    "error_status", "error_codes", "error_detail", "error_action", "error_logged_at",
    "ai_model", "notes",
    "legacy_imprint_id", "lida_session_id", "turn_number",
    "navrh_akcie", "ciel",
]

DEFAULT_VISIBLE_COLUMNS = [
    "id", "ts_utc", "ctx", "forma", "zamer", "kontext", "nove", "istota", "pred_hit",
]
