#!/usr/bin/env python3
"""Export LIDA imprints to lightweight CSV.gz snapshot for cross-machine sync.

Output: snapshots/<hostname>/imprints-YYYY-MM-DD.csv.gz (also imprints_v3-YYYY-MM-DD.csv.gz)

Usage:
    python3 scripts/export_snapshot.py [--dry-run]
"""
import csv
import gzip
import json
import os
import socket
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "imprints.db"
SNAPSHOTS_DIR = ROOT / "snapshots"


def _read_identity():
    """Prefer config/identity.json device_id, fallback to socket.gethostname()."""
    id_path = ROOT / "config" / "identity.json"
    if id_path.exists():
        try:
            return json.loads(id_path.read_text()).get("device_id") or socket.gethostname()
        except Exception:
            pass
    return socket.gethostname()


def export_table(con, table, out_path, columns_subset=None):
    """Dump table to gzipped CSV. Returns (rows, bytes)."""
    cur = con.cursor()
    if columns_subset:
        cols = columns_subset
    else:
        cols = [r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()]
    cur.execute(f"SELECT {', '.join(cols)} FROM {table}")
    n = 0
    # mtime=0 → deterministic gzip output (same input = same bytes; avoids spurious git diffs)
    import io
    with open(out_path, "wb") as raw_f, gzip.GzipFile(filename="", mode="wb", fileobj=raw_f, mtime=0) as gz_f, io.TextIOWrapper(gz_f, encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for row in cur:
            w.writerow(row)
            n += 1
    return n, out_path.stat().st_size


def main():
    dry = "--dry-run" in sys.argv
    if not DB_PATH.exists():
        print(f"❌ DB not found: {DB_PATH}", file=sys.stderr)
        sys.exit(1)

    hostname = _read_identity()
    today = datetime.now(__import__("datetime").timezone.utc).strftime("%Y-%m-%d")
    target_dir = SNAPSHOTS_DIR / hostname
    target_dir.mkdir(parents=True, exist_ok=True)

    print(f"Machine: {hostname}")
    print(f"Date:    {today} UTC")
    print(f"Source:  {DB_PATH} ({DB_PATH.stat().st_size // 1024} KB)")
    print(f"Target:  {target_dir}/")
    print()

    if dry:
        print("(dry-run — no files written)")
        sys.exit(0)

    con = sqlite3.connect(str(DB_PATH))
    try:
        # Imprints (legacy)
        imp_path = target_dir / f"imprints-{today}.csv.gz"
        n, sz = export_table(con, "imprints", imp_path)
        print(f"  ✓ imprints: {n} rows → {imp_path.name} ({sz // 1024} KB)")

        # Imprints v3
        v3_path = target_dir / f"imprints_v3-{today}.csv.gz"
        try:
            n, sz = export_table(con, "imprints_v3", v3_path)
            print(f"  ✓ imprints_v3: {n} rows → {v3_path.name} ({sz // 1024} KB)")
        except sqlite3.OperationalError:
            print(f"  ⊘ imprints_v3: table missing (no v3 migration applied)")

        # Patterns (optional, useful for cross-machine analysis)
        try:
            pat_path = target_dir / f"patterns-{today}.csv.gz"
            n, sz = export_table(con, "patterns", pat_path)
            if n > 0:
                print(f"  ✓ patterns: {n} rows → {pat_path.name} ({sz // 1024} KB)")
            else:
                pat_path.unlink()  # don't keep empty file
        except sqlite3.OperationalError:
            pass

    finally:
        con.close()

    print()
    print(f"Snapshot complete: {target_dir}/")


if __name__ == "__main__":
    main()
