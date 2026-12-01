#!/usr/bin/env bash
# update.sh - update an existing installation. Settings and data are never overwritten.
# Usage: install/update.sh [--no-pull]
#   0. backup BEFORE anything is changed: the database of the core (core/scripts/db_backup.py), the settings
#      (core/config/settings.json, local-defaults.json, accounts.json - not the mailbox passwords) and the database of the
#      memory go to core/data/backups/update/update-<time>/ (folder 700, files 600; the newest 5 such folders are kept).
#      The folder holds RESTORE.txt with the exact commands that put the files back. A backup that fails stops the update
#      before anything is changed.
#   1. download: the newest RELEASE TAG vX.Y.Z of the repository, never the last commit of a branch (git fetch --tags, then
#      git merge --ff-only <tag>); skipped with --no-pull or when this folder is not a git checkout. The signature of the
#      tag is NOT verified (the publisher has no signing key yet) - the update trusts the repository it was cloned from.
#      A folder that is ahead of the newest tag, or has no tag at all, is not moved.
#   2. 20-core.sh and 30-memory.sh again (they keep existing settings; database changes are applied at start)
#   3. 55-timers.sh again: unit files of the daily routines and missing installation settings (existing entries are kept).
#      With --enable when the core runs as a user service - a routine added by the new version starts, and a timer that
#      was turned off by hand is turned on again. Without user services the files and settings are only written.
#   4. the unit file of the user service is written again (if it is installed) and files in core/data and core/logs are made
#      private to this account; then restart of the user service if it is active
#   5. machine scan (core/scripts/stroj_sken.py --zdroj aktualizacia), so the Hardware and system tile shows the new version
#      at once. Read-only; a scan that is not set up or fails never stops the update.
#   6. 90-verify.sh
#   When a step from 2 on or the verification fails, the script prints the exact commands that return the installation to
#   the previous version and put the backup back. Nothing is returned automatically.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; R="$(cd "$HERE/.." && pwd)"; PULL=1
[ "${1:-}" = "--no-pull" ] && PULL=0
KEEP=5   # HARDCODED: how many backups made before an update are kept
BKROOT="$R/core/data/backups/update"; BK="$BKROOT/update-$(date '+%Y%m%d-%H%M%S')"
PREV=""; MOVED=0; STARTED=0

copy_db() {   # copy_db <database> <copy>: a consistent copy of a running SQLite database, checked before it is kept
  python3 -I - "$1" "$2" <<'PY_EOF'
import os, sqlite3, sys
src, dst = sqlite3.connect("file:%s?mode=ro" % sys.argv[1], uri=True), sqlite3.connect(sys.argv[2] + ".part")
try:
    src.backup(dst)
    ok = dst.execute("PRAGMA quick_check").fetchone()[0] == "ok"
finally:
    dst.close(); src.close()
if not ok:
    os.remove(sys.argv[2] + ".part"); sys.exit("the copy of %s did not pass the check" % sys.argv[1])
os.chmod(sys.argv[2] + ".part", 0o600); os.replace(sys.argv[2] + ".part", sys.argv[2])
PY_EOF
}
backup() (   # runs in a subshell: the narrow umask and a failure stay inside; exit code 1 = the update must not start
  umask 077
  [ -d "$R/core/data" ] || { echo "backup before the update: core/data is missing - nothing to back up"; exit 0; }
  mkdir -p "$BK" && chmod 700 "$BKROOT" "$BK" || exit 1
  : > "$BK/RESTORE.txt"
  DBP="$(cd "$R/core" && python3 -c 'from src.store import db; print(db.db_path())' 2>/dev/null || true)"
  if [ -n "$DBP" ] && [ -f "$DBP" ]; then
    if [ -f "$R/core/scripts/db_backup.py" ]; then
      (cd "$R/core" && python3 scripts/db_backup.py --dest "$BK" >/dev/null 2>&1) || { echo "backup of the core database FAILED (see core/logs/db_backup.log)"; exit 1; }
    else
      copy_db "$DBP" "$BK/emailtasks-copy.db" || { echo "backup of the core database FAILED"; exit 1; }
    fi
    COPY="$(find "$BK" -maxdepth 1 -type f -name 'emailtasks-*.db' | head -n 1)"
    [ -n "$COPY" ] || { echo "backup of the core database FAILED (no copy was written)"; exit 1; }
    printf 'rm -f "%s-wal" "%s-shm" && cp -p "%s" "%s"\n' "$DBP" "$DBP" "$COPY" "$DBP" >> "$BK/RESTORE.txt"
  fi
  for f in settings.json local-defaults.json accounts.json; do
    [ -f "$R/core/config/$f" ] || continue
    cp -p "$R/core/config/$f" "$BK/$f" && chmod 600 "$BK/$f" || { echo "backup of core/config/$f FAILED"; exit 1; }
    printf 'cp -p "%s" "%s"\n' "$BK/$f" "$R/core/config/$f" >> "$BK/RESTORE.txt"
  done
  MDB="$R/memory/data/imprints.db"
  if [ -f "$MDB" ]; then
    copy_db "$MDB" "$BK/imprints.db" || { echo "backup of the memory database FAILED"; exit 1; }
    printf 'rm -f "%s-wal" "%s-shm" && cp -p "%s" "%s"\n' "$MDB" "$MDB" "$BK/imprints.db" "$MDB" >> "$BK/RESTORE.txt"
  fi
  if [ -s "$BK/RESTORE.txt" ]; then
    echo "backup before the update: $BK (how to put it back: RESTORE.txt in that folder)"
  else
    rm -f "$BK/RESTORE.txt"; rmdir "$BK"; echo "backup before the update: no database and no settings found - nothing to back up"
  fi
  # the newest $KEEP backups stay; the names are written by this script only (update-<time>)
  find "$BKROOT" -mindepth 1 -maxdepth 1 -type d -name 'update-[0-9]*' | sort | head -n -"$KEEP" | while IFS= read -r old; do rm -rf "$old"; done
)
how_back() {   # printed when the update stops after it started to change the installation; nothing is returned automatically
  code=$?
  if [ "$code" -ne 0 ] && [ "$STARTED" -eq 1 ]; then
    echo
    echo "THE UPDATE DID NOT FINISH (exit code $code). Nothing is returned automatically. To return to the state before the update, run:"
    echo "  systemctl --user stop benben-office-core.service"
    [ "$MOVED" -eq 1 ] && echo "  git -C \"$R\" checkout $PREV"
    if [ -s "$BK/RESTORE.txt" ]; then sed 's/^/  /' "$BK/RESTORE.txt"; else echo "  (no backup was written before this update - there was nothing to back up)"; fi
    echo "  bash \"$HERE/update.sh\" --no-pull"
  fi
  exit "$code"
}
trap how_back EXIT
backup || { echo "the update did not start - nothing changed"; exit 1; }
if [ "$PULL" -eq 1 ] && [ -d "$R/.git" ]; then
  PREV="$(git -C "$R" rev-parse HEAD)"
  git -C "$R" fetch --tags --quiet
  TAG="$(git -C "$R" tag -l 'v[0-9]*' --sort=-v:refname | grep -E -x 'v[0-9]+\.[0-9]+\.[0-9]+' | head -n 1 || true)"
  [ -n "$TAG" ] || { echo "the repository has no release tag of the form vX.Y.Z - nothing changed (files placed by hand: run with --no-pull)"; exit 1; }
  if [ "$(git -C "$R" rev-parse "$TAG^{commit}")" = "$PREV" ]; then
    echo "already at the newest release $TAG - nothing downloaded"
  else
    echo "newest release: $TAG - commits it adds to this folder:"
    git -C "$R" log --oneline "HEAD..$TAG" | head -n 30
    git -C "$R" merge --ff-only "$TAG" || { echo "this folder cannot be moved to $TAG (it has its own commits or changed files, see the message above) - nothing changed"; exit 1; }
    [ "$(git -C "$R" rev-parse HEAD)" = "$PREV" ] || MOVED=1
  fi
else
  echo "git pull skipped"
fi
STARTED=1
bash "$HERE/20-core.sh"
bash "$HERE/30-memory.sh"
if systemctl --user show-environment >/dev/null 2>&1 && [ -f "$HOME/.config/systemd/user/benben-office-core.service" ]; then
  OFFICE_UPDATE=1 bash "$HERE/55-timers.sh" --enable || echo "ATTENTION: the daily routines could not be updated (see the message above); the update continues"
else
  echo "the core does not run as a user service here - daily routines are written but not turned on"
  OFFICE_UPDATE=1 bash "$HERE/55-timers.sh" || echo "ATTENTION: the daily routines could not be written (see the message above); the update continues"
fi
if [ -f "$HOME/.config/systemd/user/benben-office-core.service" ]; then
  # the unit file is written again, so a change of the unit (0.18.2: UMask=0077) reaches installations that already run
  bash "$HERE/50-service.sh" >/dev/null && systemctl --user daemon-reload 2>/dev/null \
    && echo "service unit refreshed" || echo "ATTENTION: the service unit could not be refreshed; the update continues"
fi
# files the service created before 0.18.2 could be readable by other accounts (the folder itself was not) - narrowed once more here
for d in "$R/core/data" "$R/core/logs"; do
  [ -d "$d" ] && chmod -R go-rwx "$d" 2>/dev/null || true
done
if systemctl --user is-active benben-office-core.service >/dev/null 2>&1; then
  systemctl --user restart benben-office-core.service
  echo "service restarted"
  # wait until the core listens again (at most 20 s) - a scan taken right after the restart reported "the port does not listen"
  python3 - "$R/core/config/settings.json" <<'PY_EOF' || true
import json, socket, sys, time
try:
    port = int(json.load(open(sys.argv[1], encoding="utf-8"))["server"]["port"])
except Exception:
    sys.exit(0)
for _ in range(40):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        break
    except OSError:
        time.sleep(0.5)
PY_EOF
else
  echo "service not active - not restarted"
fi
if command -v python3 >/dev/null 2>&1 && [ -f "$R/core/scripts/stroj_sken.py" ]; then
  python3 "$R/core/scripts/stroj_sken.py" --zdroj aktualizacia --ticho && echo "machine scan refreshed" \
    || echo "ATTENTION: the machine scan after the update did not run (not set up yet, or it failed); the update itself is complete"
else
  echo "machine scan skipped (python3 or the scan program is missing)"
fi
bash "$HERE/90-verify.sh"
