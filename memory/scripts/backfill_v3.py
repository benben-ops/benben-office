#!/usr/bin/env python3
"""
LIDA v3 backfill — prenesie záznamy z imprints (v1/v2) do imprints_v3 s pointers do .jsonl.

Logika:
  1. Register current device (one-time)
  2. Pre každý imprint v starej tabuľke:
     a. Get cwd (z sessions JOIN alebo fallback)
     b. Locate .jsonl directory + files
     c. Find matching user event by ts ± WINDOW_SEC
     d. INSERT INTO imprints_v3 with appropriate flags

Generuje migration report (JSON + Markdown).
"""

import os
import sys
import json
import sqlite3
import socket
import getpass
import platform
import argparse
from pathlib import Path
from datetime import datetime, timedelta, timezone
try:
    from zoneinfo import ZoneInfo  # Python 3.9+
    LIDA_LOCAL_TZ = ZoneInfo("Europe/Bratislava")
    HAVE_ZONEINFO = True
except ImportError:
    LIDA_LOCAL_TZ = None
    HAVE_ZONEINFO = False

DEFAULT_DB = "/opt/office/lida-v2/data/imprints.db"
WINDOW_SEC = 120  # 0..120 sec PRED LIDA ts (user msg → AI processing → save_imprint)
                   # Directional: user prompt must come BEFORE LIDA save (positive lag only)
DEFAULT_CWD_FALLBACK = "/opt/office/lida-v2"


def detect_device():
    """Detect current device characteristics."""
    return {
        "device_id": socket.gethostname() + "-" + platform.system().lower(),
        "hostname": socket.gethostname(),
        "username": getpass.getuser(),
        "os": platform.system().lower(),
        "claude_projects_root": str(Path.home() / ".claude" / "projects"),
        "lida_db_path": str(Path("/opt/office/lida-v2/data/imprints.db")),
    }


def register_device(conn, device_info):
    """Register device if not already present."""
    c = conn.cursor()
    existing = c.execute(
        "SELECT device_id FROM devices WHERE device_id = ?",
        (device_info["device_id"],)
    ).fetchone()
    if existing:
        c.execute(
            "UPDATE devices SET last_seen = ? WHERE device_id = ?",
            (datetime.now().isoformat(), device_info["device_id"])
        )
        return False  # already exists

    c.execute("""INSERT INTO devices
        (device_id, hostname, username, os, claude_projects_root, lida_db_path,
         first_seen, last_seen, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (device_info["device_id"], device_info["hostname"], device_info["username"],
         device_info["os"], device_info["claude_projects_root"],
         device_info["lida_db_path"],
         datetime.now().isoformat(), datetime.now().isoformat(),
         "Auto-registered during v3 backfill"))
    return True  # newly registered


def load_jsonl_user_events(jsonl_path):
    """Load REAL user prompt events from .jsonl (NOT tool_result wrappers).

    User type events in .jsonl include both:
      (a) Real user prompts: content=string or content=[{'type':'text', ...}]
      (b) Tool result wrappers: content=[{'type':'tool_result', ...}]

    We MUST filter out (b) — those have ts=when MCP tool returned, NOT when user typed.
    Matching against (b) produces false matches.
    """
    events = []
    try:
        with open(jsonl_path, 'r') as f:
            for line in f:
                try:
                    d = json.loads(line)
                    if d.get('type') != 'user':
                        continue
                    uuid = d.get('uuid')
                    ts = d.get('timestamp')
                    if not uuid or not ts:
                        continue

                    msg = d.get('message', {})
                    if not isinstance(msg, dict):
                        continue
                    c = msg.get('content', '')

                    # Determine if this is a REAL user prompt or tool_result wrapper
                    is_real_prompt = False
                    content = ''
                    if isinstance(c, str):
                        # String content → real user prompt
                        is_real_prompt = bool(c.strip())
                        content = c
                    elif isinstance(c, list):
                        has_text = False
                        has_tool_result = False
                        text_parts = []
                        for blk in c:
                            if not isinstance(blk, dict):
                                continue
                            if blk.get('type') == 'text':
                                has_text = True
                                text_parts.append(blk.get('text', ''))
                            elif blk.get('type') == 'tool_result':
                                has_tool_result = True
                        # Real prompt: at least one text block AND no tool_result blocks
                        is_real_prompt = has_text and not has_tool_result
                        content = ' '.join(text_parts)

                    if not is_real_prompt:
                        continue

                    # Skip system reminders + command tags (those are real but not user-typed)
                    if '<system-reminder>' in content or content.startswith('<command-'):
                        continue

                    events.append({
                        'uuid': uuid,
                        'ts': ts,
                        'session_id': d.get('sessionId'),
                        'cwd': d.get('cwd'),
                        'content': content[:200],
                    })
                except (json.JSONDecodeError, KeyError):
                    continue
    except FileNotFoundError:
        pass
    return events


def parse_ts_utc(ts_str, assume_local_if_naive=False):
    """Parse ISO timestamp and return as TZ-aware UTC datetime.

    Args:
      ts_str: ISO 8601 string (with or without Z/timezone)
      assume_local_if_naive: if True and no TZ in string, assume LIDA_LOCAL_TZ (CET/CEST DST-aware)
                              if False and no TZ, assume UTC

    Returns: datetime with tzinfo=UTC, or None on parse failure.
    """
    if not ts_str:
        return None
    s = ts_str.replace('Z', '+00:00')
    try:
        dt = datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None

    if dt.tzinfo is None:
        # Naive datetime — treat per assume_local_if_naive flag
        if assume_local_if_naive and HAVE_ZONEINFO:
            dt = dt.replace(tzinfo=LIDA_LOCAL_TZ)
        else:
            dt = dt.replace(tzinfo=timezone.utc)

    return dt.astimezone(timezone.utc)


def find_matching_event(user_events, target_ts, window_sec=WINDOW_SEC):
    """Find user event closest to target_ts within window. Returns (event, ambiguous).
    target_ts is LIDA local time (treated as Europe/Bratislava); event ts is UTC."""
    target = parse_ts_utc(target_ts, assume_local_if_naive=True)  # LIDA = local CET/CEST
    if not target:
        return None, False

    candidates = []
    for ev in user_events:
        ev_ts = parse_ts_utc(ev['ts'], assume_local_if_naive=False)  # .jsonl = UTC
        if not ev_ts:
            continue
        diff_sec = abs((ev_ts - target).total_seconds())
        if diff_sec <= window_sec:
            candidates.append((diff_sec, ev))

    if not candidates:
        return None, False
    if len(candidates) == 1:
        return candidates[0][1], False

    candidates.sort(key=lambda x: x[0])
    closest = candidates[0]
    runner_up = candidates[1] if len(candidates) > 1 else None
    if runner_up and runner_up[0] < 2.0:
        return closest[1], True
    return closest[1], False


def get_cwd_for_imprint(c, imprint_row):
    """Resolve cwd for an old imprint. Try session table first, fallback to default."""
    session_id = imprint_row['session_id']
    if session_id:
        row = c.execute("SELECT cwd FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row and row['cwd']:
            return row['cwd']
    return DEFAULT_CWD_FALLBACK


def encode_cwd(cwd):
    """Encode cwd to .jsonl directory name."""
    return cwd.replace('/', '-')


def list_jsonl_files(claude_projects_root, encoded_cwd):
    """List all .jsonl files for given encoded cwd."""
    p = Path(claude_projects_root) / encoded_cwd
    if not p.exists():
        return []
    return sorted(p.glob('*.jsonl'))


def backfill(db_path, dry_run=False, limit=None):
    print(f"DB: {db_path}")
    print(f"Dry-run: {dry_run}")
    print(f"Limit: {limit if limit else 'no limit'}")
    print()

    # Register device
    device_info = detect_device()
    print(f"Device detected: {device_info['device_id']}")
    print(f"  claude_projects_root: {device_info['claude_projects_root']}")
    print()

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")

    if not dry_run:
        new_device = register_device(conn, device_info)
        if new_device:
            print(f"✅ Device registered: {device_info['device_id']}")
        else:
            print(f"ℹ️  Device already registered: {device_info['device_id']}")
        conn.commit()

    # GLOBAL index of all user events across ALL cwd directories
    # (legacy sessions don't reliably have cwd, so we search globally)
    print("Loading all .jsonl user events from all cwd directories...")
    all_events_global = []
    projects_root = Path(device_info['claude_projects_root'])
    if projects_root.exists():
        for project_dir in sorted(projects_root.iterdir()):
            if not project_dir.is_dir():
                continue
            cwd_decoded = '/' + project_dir.name.lstrip('-').replace('-', '/')
            for jsonl_file in sorted(project_dir.glob('*.jsonl')):
                events = load_jsonl_user_events(jsonl_file)
                for ev in events:
                    # Inject cwd from directory name (override possibly-stale cwd in event)
                    ev['cwd_resolved'] = ev.get('cwd') or cwd_decoded
                all_events_global.extend(events)
    print(f"  Total user events loaded: {len(all_events_global)}")
    print()

    def find_match_global(target_ts, window_sec=WINDOW_SEC, user_input_hint=None):
        """Find best matching user prompt event globally.
        DIRECTIONAL: user msg must come BEFORE LIDA save (positive lag only).
        TZ-aware: LIDA = local, .jsonl = UTC.
        Optional content-aware: if user_input_hint provided, prefer events with text match."""
        target = parse_ts_utc(target_ts, assume_local_if_naive=True)
        if not target:
            return None, False

        candidates = []
        for ev in all_events_global:
            ev_ts = parse_ts_utc(ev['ts'], assume_local_if_naive=False)
            if not ev_ts:
                continue
            lag_sec = (target - ev_ts).total_seconds()  # positive if event is BEFORE target
            if 0 <= lag_sec <= window_sec:
                candidates.append((lag_sec, ev))

        if not candidates:
            return None, False

        # Sort by closeness in time (ascending lag)
        candidates.sort(key=lambda x: x[0])

        # If user_input hint provided, try content-based pick
        if user_input_hint and len(user_input_hint) > 15:
            hint_norm = user_input_hint.lower().strip()[:40]
            # Strip diacritics for fuzzy match
            import unicodedata
            def norm(s):
                return ''.join(c for c in unicodedata.normalize('NFD', s.lower()) if unicodedata.category(c) != 'Mn').strip()[:40]
            hint_n = norm(user_input_hint)
            for lag, ev in candidates:
                if ev.get('content') and (norm(ev['content']) in hint_n or hint_n[:25] in norm(ev['content'])):
                    return ev, False  # content match — definitive
            # No content match — fall through to time-based

        if len(candidates) == 1:
            return candidates[0][1], False
        # Ambiguous if 2+ candidates within 5 sec of each other
        ambiguous = len(candidates) >= 2 and abs(candidates[0][0] - candidates[1][0]) < 5.0
        return candidates[0][1], ambiguous

    # Fetch all old imprints
    c = conn.cursor()
    old_imprints = c.execute("""
        SELECT * FROM imprints
        WHERE id NOT IN (SELECT legacy_imprint_id FROM imprints_v3 WHERE legacy_imprint_id IS NOT NULL)
        ORDER BY ts ASC
        """ + (f" LIMIT {limit}" if limit else "")
    ).fetchall()
    print(f"Old imprints to backfill: {len(old_imprints)}")
    print()

    stats = {
        "total": len(old_imprints),
        "matched": 0,           # cc_user_event_uuid found
        "no_reconstruct": 0,    # no matching event
        "ambiguous": 0,         # multiple candidates within 2sec
        "skip_dry": 0,
        "insert_error": 0,
        "by_ctx": {},
        "samples_no_reconstruct": [],
    }

    for i, imp in enumerate(old_imprints):
        # Find matching .jsonl event GLOBALLY (across all cwd dirs)
        # Pass user_input as content hint for better disambiguation
        matched, ambiguous = find_match_global(imp['ts'], user_input_hint=imp['user_input'])
        # Resolve cwd: from matched event if found, else from sessions JOIN, else fallback
        if matched:
            cwd = matched.get('cwd_resolved') or get_cwd_for_imprint(c, imp)
        else:
            cwd = get_cwd_for_imprint(c, imp)

        # Determine error_status + flags
        error_status = 'OK'
        error_codes = None
        error_detail = None
        error_action = None
        cc_user_event_uuid = None
        cc_session_id = imp['session_id']  # fallback to LIDA session_id (may be NULL)

        if matched:
            cc_user_event_uuid = matched['uuid']
            cc_session_id = matched['session_id'] or cc_session_id  # prefer real CC sid
            if ambiguous:
                error_status = 'WARN'
                error_codes = 'AMBIGUOUS_BACKFILL'
                error_detail = 'Multiple .jsonl events within 2sec — closest chosen'
                error_action = 'Manual verification recommended for this record'
                stats["ambiguous"] += 1
            else:
                stats["matched"] += 1
        else:
            error_status = 'ERROR'
            error_codes = 'NO_RECONSTRUCT'
            error_detail = f'No .jsonl event found in {cwd} within ±{WINDOW_SEC}s of {imp["ts"]}'
            error_action = 'Reconstruction unavailable; classification + pred fields valid'
            stats["no_reconstruct"] += 1
            if len(stats["samples_no_reconstruct"]) < 5:
                stats["samples_no_reconstruct"].append({
                    "id": imp['id'], "ts": imp['ts'], "ctx": imp['ctx'], "cwd": cwd
                })

        # Track ctx distribution
        ctx = imp['ctx'] or 'unknown'
        stats["by_ctx"][ctx] = stats["by_ctx"].get(ctx, 0) + 1

        if dry_run:
            stats["skip_dry"] += 1
            continue

        # INSERT into imprints_v3
        try:
            conn.execute("""INSERT INTO imprints_v3
                (ts, device_id, cwd, cc_session_id, cc_user_event_uuid,
                 ctx, forma, zamer, kontext_zmeny,
                 pred, istota, pred_hit,
                 error_status, error_codes, error_detail, error_action,
                 error_logged_at, ai_model, legacy_imprint_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (imp['ts'], device_info['device_id'], cwd, cc_session_id, cc_user_event_uuid,
                 imp['ctx'], imp['forma'], imp['zamer'], imp['kontext_zmeny'],
                 imp['pred'], imp['istota'], imp['pred_hit'],
                 error_status, error_codes, error_detail, error_action,
                 datetime.now().isoformat() if error_status != 'OK' else None,
                 imp['ai_model'], imp['id']))
        except sqlite3.Error as e:
            stats["insert_error"] += 1
            print(f"  ❌ INSERT error for imprint {imp['id']}: {e}")
            continue

        if (i+1) % 100 == 0:
            print(f"  Progress: {i+1}/{len(old_imprints)}")

    if not dry_run:
        conn.commit()

    # Final report
    print()
    print("=" * 60)
    print("BACKFILL REPORT")
    print("=" * 60)
    print(f"Total processed:     {stats['total']}")
    print(f"  ✅ Matched (OK):    {stats['matched']}")
    print(f"  ⚠️  Ambiguous:       {stats['ambiguous']}")
    print(f"  ❌ No reconstruct:  {stats['no_reconstruct']}")
    print(f"  ⚠️  Insert errors:   {stats['insert_error']}")
    if dry_run:
        print(f"  ℹ️  Dry-run skipped: {stats['skip_dry']}")
    print()
    print("Top 5 ctx by count:")
    for ctx, cnt in sorted(stats['by_ctx'].items(), key=lambda x: -x[1])[:5]:
        print(f"  {ctx}: {cnt}")

    if stats['samples_no_reconstruct']:
        print()
        print("Samples NO_RECONSTRUCT (first 5):")
        for s in stats['samples_no_reconstruct']:
            print(f"  {s['id'][:12]}... ts={s['ts'][:19]} ctx={s['ctx'][:30]} cwd={s['cwd']}")

    # Write JSON report
    if not dry_run:
        report_path = f"/opt/office/lida-v2/docs/backfill-report-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        with open(report_path, 'w') as f:
            json.dump({
                "timestamp": datetime.now().isoformat(),
                "device": device_info,
                "stats": stats,
                "window_sec": WINDOW_SEC,
            }, f, indent=2, ensure_ascii=False, default=str)
        print(f"\n📄 Report saved: {report_path}")

    conn.close()
    return stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=None, help="Limit for testing")
    args = parser.parse_args()

    if not Path(args.db).exists():
        print(f"❌ DB not found: {args.db}")
        sys.exit(1)

    backfill(args.db, dry_run=args.dry_run, limit=args.limit)


if __name__ == "__main__":
    main()
