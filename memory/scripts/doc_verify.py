#!/usr/bin/env python3
"""LIDA doc-verify — drift check medzi lida-install.md a live systémom.

Kontroluje:
  • Existence kritických súborov (scripts/, data/, config/identity.json)
  • MCP registration v ~/.claude.json (imprint-server entry)
  • Cron entry pre backup_db.sh (uses absolute path)
  • DB schema verzia = expected (5 ku 2026-05-23)
  • snapshots/<hostname>/ aktuálny (snapshot < 48h old)
  • Python version >= 3.10
  • Git remote pointuje na github.com/example-org-ops/Lida

Exit code 0 = OK, 1 = drift detected (with details).

Usage:
    python3 scripts/doc_verify.py [--quiet]
"""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_SCHEMA_VERSION = 7
EXPECTED_MIN_PYTHON = (3, 10)
SNAPSHOT_MAX_AGE_HOURS = 48  # warning if last snapshot older
EXPECTED_REPO_URL_SUBSTR = "example-org-ops/Lida"

QUIET = "--quiet" in sys.argv
GREEN = "\033[92m" if sys.stdout.isatty() else ""
RED = "\033[91m" if sys.stdout.isatty() else ""
YELLOW = "\033[93m" if sys.stdout.isatty() else ""
RESET = "\033[0m" if sys.stdout.isatty() else ""

issues = []   # list[tuple[severity, msg]] where severity in {"FAIL","WARN"}


def ok(msg):
    if not QUIET:
        print(f"  {GREEN}✓{RESET} {msg}")


def fail(msg):
    issues.append(("FAIL", msg))
    print(f"  {RED}✗{RESET} {msg}")


def warn(msg):
    issues.append(("WARN", msg))
    print(f"  {YELLOW}⚠{RESET} {msg}")


def section(title):
    if not QUIET:
        print(f"\n── {title} ──")


def check_python_version():
    section("Python version")
    cur = sys.version_info[:2]
    if cur >= EXPECTED_MIN_PYTHON:
        ok(f"Python {'.'.join(map(str, cur))} (>= {'.'.join(map(str, EXPECTED_MIN_PYTHON))})")
    else:
        fail(f"Python {'.'.join(map(str, cur))} too old; need >= {'.'.join(map(str, EXPECTED_MIN_PYTHON))}")


def check_critical_files():
    section("Critical files")
    files = [
        ("scripts/imprint_mcp_server.py", "MCP server entry"),
        ("scripts/migrate_v3.py", "Migration helper"),
        ("scripts/export_snapshot.py", "Snapshot exporter"),
        ("scripts/backup_db.sh", "Cron wrapper"),
        ("config/identity.example.json", "Identity template (committed)"),
    ]
    for rel, desc in files:
        path = ROOT / rel
        if path.exists():
            ok(f"{rel} — {desc}")
        else:
            fail(f"MISSING: {rel} — {desc}")


def check_identity():
    section("Identity per-machine (gitignored)")
    id_path = ROOT / "config" / "identity.json"
    if not id_path.exists():
        fail(f"config/identity.json NEEXISTUJE — cp config/identity.example.json config/identity.json + edit")
        return None
    try:
        ident = json.loads(id_path.read_text())
        device = ident.get("device_id")
        if not device:
            fail("identity.json chýba device_id")
            return None
        ok(f"device_id={device!r}, user_id={ident.get('user_id')!r}")
        return device
    except Exception as e:
        fail(f"identity.json invalid JSON: {e}")
        return None


def check_data_dir():
    section("Data directory + DB")
    data = ROOT / "data"
    if not data.exists():
        warn(f"data/ neexistuje (vytvor mkdir -p data); DB sa vytvorí pri prvom MCP volaní")
        return
    ok(f"data/ exists")
    db = data / "imprints.db"
    if not db.exists():
        warn(f"data/imprints.db neexistuje (vytvorí sa pri prvom MCP volaní)")
        return
    sz = db.stat().st_size // 1024
    ok(f"data/imprints.db exists ({sz} KB)")
    try:
        con = sqlite3.connect(str(db))
        v = con.execute("PRAGMA user_version").fetchone()[0]
        if v == EXPECTED_SCHEMA_VERSION:
            ok(f"PRAGMA user_version = {v}")
        else:
            fail(f"PRAGMA user_version = {v}, expected {EXPECTED_SCHEMA_VERSION}; run migrate_db()")
        # Check ts_utc in imprints (added v5)
        cols = [r[1] for r in con.execute("PRAGMA table_info(imprints)").fetchall()]
        if "ts_utc" in cols:
            ok(f"imprints.ts_utc column present ({len(cols)} cols)")
        else:
            fail(f"imprints.ts_utc MISSING (migration v5 not applied!)")
        # Counts
        for t in ("imprints", "imprints_v3", "patterns"):
            try:
                n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                if not QUIET:
                    print(f"      {t}: {n} rows")
            except sqlite3.OperationalError:
                warn(f"table {t} missing")
        con.close()
    except Exception as e:
        fail(f"DB error: {e}")


def check_mcp_registration():
    section("MCP registration (~/.claude.json)")
    home = Path.home()
    config = home / ".claude.json"
    if not config.exists():
        warn(f"~/.claude.json neexistuje — Claude Code never run? Skip.")
        return
    try:
        data = json.loads(config.read_text())
        mcps = data.get("mcpServers", {})
        if "imprint-server" not in mcps:
            # Check project-scoped
            for path, proj in data.get("projects", {}).items():
                if "imprint-server" in proj.get("mcpServers", {}):
                    warn(f"imprint-server v project scope ({path}), nie user scope — registrácia per-project")
                    return
            fail("imprint-server NOT registered v ~/.claude.json — run: claude mcp add -s user imprint-server -- python3 $REPO/scripts/imprint_mcp_server.py")
            return
        entry = mcps["imprint-server"]
        args = entry.get("args", [])
        if args:
            server_path = Path(args[0])
            expected = ROOT / "scripts" / "imprint_mcp_server.py"
            if server_path.resolve() == expected.resolve():
                ok(f"imprint-server registered → {server_path}")
            else:
                warn(f"imprint-server pointuje na {server_path}, expected {expected} (drift?)")
        else:
            warn(f"imprint-server registered, ale chýbajú args")
    except Exception as e:
        fail(f"~/.claude.json read error: {e}")


def check_cron():
    section("Cron entry pre backup_db.sh")
    try:
        out = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=5)
        if out.returncode != 0:
            warn(f"crontab -l failed (no crontab? exit {out.returncode})")
            return
        lines = [l for l in out.stdout.splitlines() if "backup_db.sh" in l]
        if not lines:
            fail("NO cron entry obsahuje backup_db.sh — pridať: 0 22 * * * bash $REPO/scripts/backup_db.sh >> $REPO/logs/cron.log 2>&1")
            return
        for line in lines:
            expected_path = str(ROOT / "scripts" / "backup_db.sh")
            if expected_path in line:
                ok(f"cron entry: {line.strip()[:80]}")
            else:
                warn(f"cron entry exists but path drift: {line.strip()[:80]}")
    except FileNotFoundError:
        warn("crontab command not found — install cron?")
    except subprocess.TimeoutExpired:
        warn("crontab -l timeout")


def check_snapshots(device):
    section("Snapshots aktuálnosť (< 48h old)")
    if not device:
        warn("Skip — chýba device_id")
        return
    snap_dir = ROOT / "snapshots" / device
    if not snap_dir.exists():
        warn(f"snapshots/{device}/ neexistuje — beh: bash scripts/backup_db.sh")
        return
    # Find latest imprints-*.csv.gz
    latest = sorted(snap_dir.glob("imprints-*.csv.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not latest:
        warn(f"snapshots/{device}/ existuje ale žiadne imprints-*.csv.gz — beh: bash scripts/backup_db.sh")
        return
    age_hours = (time.time() - latest[0].stat().st_mtime) / 3600
    if age_hours < SNAPSHOT_MAX_AGE_HOURS:
        ok(f"latest snapshot: {latest[0].name} (~{age_hours:.1f}h old)")
    else:
        warn(f"latest snapshot {latest[0].name} is {age_hours:.1f}h old (> {SNAPSHOT_MAX_AGE_HOURS}h) — cron broken?")


def check_git_remote():
    section("Git remote")
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=5
        )
        if out.returncode != 0:
            warn(f"git remote get-url failed: {out.stderr.strip()}")
            return
        url = out.stdout.strip()
        if EXPECTED_REPO_URL_SUBSTR in url:
            ok(f"origin = {url}")
        else:
            warn(f"origin = {url} (expected substring {EXPECTED_REPO_URL_SUBSTR!r})")
    except Exception as e:
        warn(f"git remote check error: {e}")


def check_global_claude_md():
    section("Global ~/.claude/CLAUDE.md — LIDA section")
    p = Path.home() / ".claude" / "CLAUDE.md"
    if not p.exists():
        fail(f"~/.claude/CLAUDE.md NEEXISTUJE — vlož LIDA blok (viď lida-install.md sekcia 7)")
        return
    txt = p.read_text()
    markers = [
        ("LIDA", "LIDA section marker"),
        ("PRAVIDLO B", "save_imprint mandatory rule"),
        ("imprint-server", "MCP name reference"),
    ]
    missing = [m for m, _ in markers if m not in txt]
    if not missing:
        ok(f"~/.claude/CLAUDE.md obsahuje LIDA pravidlá ({len(txt) // 1024} KB)")
    else:
        fail(f"~/.claude/CLAUDE.md missing markers: {missing}")


def main():
    print(f"{'═' * 60}")
    print(f"  LIDA doc-verify — drift check")
    print(f"  Repo: {ROOT}")
    print(f"  Host: {socket.gethostname()}")
    print(f"{'═' * 60}")

    check_python_version()
    check_critical_files()
    device = check_identity()
    check_data_dir()
    check_mcp_registration()
    check_cron()
    check_snapshots(device)
    check_git_remote()
    check_global_claude_md()

    print(f"\n{'═' * 60}")
    fails = [m for s, m in issues if s == "FAIL"]
    warns = [m for s, m in issues if s == "WARN"]
    if fails:
        print(f"  {RED}{len(fails)} FAIL{RESET}, {YELLOW}{len(warns)} WARN{RESET}")
        sys.exit(1)
    elif warns:
        print(f"  All checks OK ({YELLOW}{len(warns)} WARN{RESET})")
        sys.exit(0)
    else:
        print(f"  {GREEN}All checks PASS ✓{RESET}")
        sys.exit(0)


if __name__ == "__main__":
    main()
