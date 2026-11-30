#!/usr/bin/env bash
# update.sh - update an existing installation. Settings and data are never overwritten.
# Usage: install/update.sh [--no-pull]
#   1. git pull --ff-only (skipped with --no-pull or when this folder is not a git checkout)
#   2. 20-core.sh and 30-memory.sh again (they keep existing settings; database changes are applied at start)
#   3. 55-timers.sh again: unit files of the daily routines and missing installation settings (existing entries are kept).
#      With --enable when the core runs as a user service - a routine added by the new version starts, and a timer that
#      was turned off by hand is turned on again. Without user services the files and settings are only written.
#   4. the unit file of the user service is written again (if it is installed) and files in core/data and core/logs are made
#      private to this account; then restart of the user service if it is active
#   5. machine scan (core/scripts/stroj_sken.py --zdroj aktualizacia), so the Hardware and system tile shows the new version
#      at once. Read-only; a scan that is not set up or fails never stops the update.
#   6. 90-verify.sh
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; R="$(cd "$HERE/.." && pwd)"; PULL=1
[ "${1:-}" = "--no-pull" ] && PULL=0
if [ "$PULL" -eq 1 ] && [ -d "$R/.git" ]; then
  git -C "$R" pull --ff-only
else
  echo "git pull skipped"
fi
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
