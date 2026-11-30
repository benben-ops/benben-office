#!/usr/bin/env python3
"""
LIDA v3 schema migration — additive, idempotent.

Pridá nové tabuľky (devices, imprints_v3, warnings, errors_log) BEZ porušenia
existujúcich (imprints, sessions, patterns, interactions). Old data zostáva
plne funkčné. Backfill je separátny script (backfill_v3.py).

Beží:
  python3 migrate_v3.py [--db PATH] [--dry-run]
"""

import sys
import sqlite3
import argparse
from pathlib import Path

DEFAULT_DB = "/opt/office/lida-v2/data/imprints.db"


SCHEMA_V3 = [
    # Devices registry
    """CREATE TABLE IF NOT EXISTS devices (
        device_id TEXT PRIMARY KEY,
        hostname TEXT,
        username TEXT,
        os TEXT,
        claude_projects_root TEXT NOT NULL,
        lida_db_path TEXT NOT NULL,
        first_seen TEXT,
        last_seen TEXT,
        notes TEXT
    )""",

    # Imprints v3 — slim with full provenance + per-record error fields + content fields (v3.2)
    """CREATE TABLE IF NOT EXISTS imprints_v3 (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        ts_utc TEXT,
        device_id TEXT NOT NULL,
        cwd TEXT NOT NULL,
        cc_session_id TEXT,
        cc_user_event_uuid TEXT,
        cc_assistant_event_uuid TEXT,
        ctx TEXT NOT NULL,
        forma TEXT NOT NULL,
        zamer TEXT NOT NULL,
        kontext_zmeny INTEGER DEFAULT 0,
        pred TEXT NOT NULL,
        istota REAL NOT NULL,
        pred_hit TEXT,
        error_status TEXT DEFAULT 'OK',
        error_codes TEXT,
        error_detail TEXT,
        error_action TEXT,
        error_logged_at TEXT,
        ai_model TEXT,
        notes TEXT,
        legacy_imprint_id TEXT,
        lida_session_id TEXT,
        turn_number INTEGER,
        kontext TEXT,
        nove TEXT,
        user_input TEXT,
        agent_summary TEXT,
        FOREIGN KEY (device_id) REFERENCES devices(device_id)
    )""",

    # Warnings — temporal audit log
    """CREATE TABLE IF NOT EXISTS warnings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        level TEXT NOT NULL CHECK(level IN ('INFO','WARN','ERROR')),
        code TEXT NOT NULL,
        message TEXT,
        detail TEXT,
        related_imprint_id INTEGER,
        device_id TEXT,
        resolved INTEGER DEFAULT 0,
        resolved_ts TEXT
    )""",

    # Errors log — refused saves + critical errors (orphan records)
    """CREATE TABLE IF NOT EXISTS errors_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        device_id TEXT NOT NULL,
        cwd TEXT,
        cc_session_id TEXT,
        error_code TEXT NOT NULL,
        error_status TEXT NOT NULL CHECK(error_status IN ('WARN','ERROR','CRITICAL')),
        error_detail TEXT,
        error_context TEXT,
        error_action TEXT,
        related_imprint_id INTEGER,
        resolved INTEGER DEFAULT 0,
        resolved_ts TEXT,
        resolved_by TEXT,
        resolution_note TEXT
    )""",

    # Indexes
    "CREATE INDEX IF NOT EXISTS idx_v3_device ON imprints_v3(device_id)",
    "CREATE INDEX IF NOT EXISTS idx_v3_session ON imprints_v3(cc_session_id)",
    "CREATE INDEX IF NOT EXISTS idx_v3_uuid ON imprints_v3(cc_user_event_uuid)",
    "CREATE INDEX IF NOT EXISTS idx_v3_ctx ON imprints_v3(ctx)",
    "CREATE INDEX IF NOT EXISTS idx_v3_ts ON imprints_v3(ts)",
    "CREATE INDEX IF NOT EXISTS idx_v3_error ON imprints_v3(error_status)",
    "CREATE INDEX IF NOT EXISTS idx_v3_legacy ON imprints_v3(legacy_imprint_id)",
    "CREATE INDEX IF NOT EXISTS idx_v3_ts_utc ON imprints_v3(ts_utc)",
    "CREATE INDEX IF NOT EXISTS idx_v3_lida_sess ON imprints_v3(lida_session_id)",
    "CREATE INDEX IF NOT EXISTS idx_warnings_unresolved ON warnings(resolved, level)",
    "CREATE INDEX IF NOT EXISTS idx_warnings_ts ON warnings(ts)",
    "CREATE INDEX IF NOT EXISTS idx_errors_unresolved ON errors_log(resolved, error_status)",
    "CREATE INDEX IF NOT EXISTS idx_errors_device_ts ON errors_log(device_id, ts)",
    "CREATE INDEX IF NOT EXISTS idx_errors_code ON errors_log(error_code)",
]


def _idempotent_alter(c, table, col_name, col_type):
    """Add column if missing (sqlite has no IF NOT EXISTS for ALTER COLUMN)."""
    existing = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
    if col_name not in existing:
        try:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}")
            return True
        except __import__('sqlite3').OperationalError:
            pass
    return False


def migrate(db_path, dry_run=False):
    print(f"DB: {db_path}")
    print(f"Dry-run: {dry_run}")
    print()

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    c = conn.cursor()

    # Check current version
    current_version = c.execute("PRAGMA user_version").fetchone()[0]
    print(f"Current user_version: {current_version}")

    if current_version >= 3:
        print("⚠️  user_version is already >= 3. Migration may be redundant.")
        print("    All CREATE statements use IF NOT EXISTS — safe to re-run.")

    # Verify existing tables present (don't break old)
    existing_tables = {row[0] for row in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    required_old = {'imprints', 'sessions', 'patterns'}
    missing_old = required_old - existing_tables
    if missing_old:
        print(f"❌ Required old tables missing: {missing_old}")
        print("   ABORT — refuse to migrate on inconsistent state")
        conn.close()
        return False

    print(f"✅ Old tables present: {sorted(required_old)}")
    print()

    # Apply schema changes
    print("=== APPLYING SCHEMA V3 ===")
    for stmt in SCHEMA_V3:
        snippet = stmt.split('\n')[0][:80]
        if dry_run:
            print(f"  [DRY] {snippet}")
        else:
            try:
                c.execute(stmt)
                print(f"  ✅ {snippet}")
            except sqlite3.Error as e:
                print(f"  ❌ {snippet}")
                print(f"     ERROR: {e}")
                if not dry_run:
                    conn.rollback()
                    conn.close()
                    return False

    if not dry_run:
        # Idempotent ALTER pre v3.1+v3.2 columns na existing DB (CREATE IF NOT EXISTS skip-safe)
        print()
        print("=== APPLYING IDEMPOTENT ALTERS (v3.1 + v3.2) ===")
        v3_alters = [
            ("imprints_v3", "ts_utc", "TEXT"),
            ("imprints_v3", "lida_session_id", "TEXT"),
            ("imprints_v3", "turn_number", "INTEGER"),
            ("imprints_v3", "kontext", "TEXT"),
            ("imprints_v3", "nove", "TEXT"),
            ("imprints_v3", "user_input", "TEXT"),
            ("imprints_v3", "agent_summary", "TEXT"),
        ]
        for tbl, col, typ in v3_alters:
            added = _idempotent_alter(c, tbl, col, typ)
            print(f"  {'✅ ADDED' if added else '⏭  exists'} {tbl}.{col} {typ}")

        c.execute("PRAGMA user_version = 3")
        conn.commit()
        print()
        print("✅ Schema migrated to v3 (incl. v3.1 + v3.2 fields)")
        print(f"✅ user_version = {c.execute('PRAGMA user_version').fetchone()[0]}")
    else:
        print()
        print("ℹ️  Dry-run complete. No changes committed.")

    # Verify final state
    print()
    print("=== POST-MIGRATION STATE ===")
    final_tables = sorted({row[0] for row in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()})
    print(f"Tables: {final_tables}")

    new_tables = ['devices', 'imprints_v3', 'warnings', 'errors_log']
    for t in new_tables:
        cnt = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        print(f"  {t}: {cnt} rows")

    conn.close()
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not Path(args.db).exists():
        print(f"❌ DB not found: {args.db}")
        sys.exit(1)

    success = migrate(args.db, dry_run=args.dry_run)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
