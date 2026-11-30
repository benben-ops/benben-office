#!/usr/bin/env bash
# 01-analyze.sh - step C1 of INSTALL.md: identify and analyse the machine. Read-only: the only thing it writes is the
# machine profile in the folder machine/ next to install/ (PROFIL.md, profil.json, posledny.json, skeny/, sken.log).
# Usage: install/01-analyze.sh            Safe to run again (the profile is rewritten only when the machine changed).
# Exit code: 0 supported · 1 something required is missing · 3 system not supported · 4 not tested · 2 the scan failed.
# It runs before the core is installed: it needs nothing but this unpacked repository. It never runs the program claude.
set -u
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"; R="$(cd "$HERE/.." && pwd)"; M="$R/machine"; SCAN="$R/core/scripts/stroj_sken.py"
row() { printf '%-34s %s\n' "$1" "$2"; }
val() { if [ -n "$1" ]; then echo "$1"; else echo "could not be determined"; fi; }   # an empty value is never shown as fine
short_profile() {   # short_profile <verdict line> - plain-text profile for the cases where the scan cannot run
  mkdir -p "$M" && chmod 700 "$M" || { echo "cannot create $M"; return 1; }
  {
    echo "# Machine profile (short)"
    echo
    echo "Written by install/01-analyze.sh on $(date '+%Y-%m-%d %H:%M'). The full scan could not run here."
    echo
    echo "## Verdict"
    echo
    echo "$1"
    echo
    echo "## Machine"
    echo
    echo "- System family: $FAMILY"
    echo "- Kernel: $(val "$(uname -sr 2>/dev/null)")"
    echo "- Architecture: $(val "$(uname -m 2>/dev/null)")"
    if [ "$FAMILY" = linux ]; then
      echo "- Distribution: $(val "$(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-}")")"
      echo "- Processor cores: $(val "$(nproc 2>/dev/null)")"
      echo "- Memory: $(val "$(awk '/MemTotal/ {printf "%.1f GB", $2/1048576}' /proc/meminfo 2>/dev/null)")"
      echo "- Free disk (installation folder): $(val "$(df -h --output=avail "$R" 2>/dev/null | tail -1 | tr -d ' ')")"
      echo "- python3: $PYTHON_STATE"
    fi
    echo
    echo "Everything not listed here could not be determined by this short profile."
  } > "$M/PROFIL.md"
  echo "short profile written: machine/PROFIL.md"
}

# 1) system family - without Python
KERNEL="$(uname -s 2>/dev/null || echo unknown)"
case "$KERNEL" in
  Linux) FAMILY=linux ;;
  Darwin) FAMILY=macos ;;
  MINGW*|MSYS*|CYGWIN*|Windows*) FAMILY=windows ;;
  *) FAMILY="other ($KERNEL)" ;;
esac
row "system family" "$FAMILY"
if [ "$FAMILY" != linux ]; then
  V="Not supported: BenBen Office installs only on Linux with systemd today (tested: Ubuntu 24.04)."
  short_profile "$V"
  echo
  echo "VERDICT: $V"
  echo "  Nothing was installed and nothing will be: no install script works on this system."
  echo "  Options: a computer or a rented server with Ubuntu 24.04; Linux inside Windows (WSL) is not tested."
  exit 3
fi
grep -qi microsoft /proc/version 2>/dev/null && row "environment" "Linux inside Windows (WSL) - not tested; nothing runs while Windows is off"

# 2) python3 - the scan needs it; without it only the short profile is written
PYTHON_STATE="missing"
if command -v python3 >/dev/null 2>&1; then
  PYTHON_STATE="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo unknown)"
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null || PYTHON_STATE="$PYTHON_STATE - too old (3.10 or newer is needed)"
fi
case "$PYTHON_STATE" in
  missing|unknown|*old*)
    row "python3" "$PYTHON_STATE"
    V="Something required is missing: python3 3.10 or newer (found: $PYTHON_STATE). The installation cannot continue until the system administrator adds it."
    short_profile "$V"
    echo
    echo "VERDICT: $V"
    exit 1 ;;
esac
[ -f "$SCAN" ] || { echo "the scan program is missing: core/scripts/stroj_sken.py - this folder is not a complete copy of the product"; exit 2; }

# 3) the scan in profile mode: writes machine/ and prints the machine, the verdict and the adaptations
#    (the scan prints in the language of the application - Slovak; the same text is in machine/PROFIL.md)
echo
PYTHONDONTWRITEBYTECODE=1 python3 "$SCAN" --profil --dir "$M" --zdroj instalator
RC=$?
echo
[ "$RC" -eq 2 ] && { echo "VERDICT: could not be determined - the scan failed (see the message above). Nothing else was changed."; exit 2; }

# 4) what the scan does not look at before installation
if python3 -c 'import sqlite3' 2>/dev/null; then row "python sqlite3" "ok"; else row "python sqlite3" "MISSING"; [ "$RC" -eq 3 ] || RC=1; fi
# A later run on a finished installation: the port is held by the core of THIS installation, not by a foreign program.
# OWN_PORT is set only when all of this holds: the settings of this folder exist, the user service of the core is active,
# the service runs from this very folder, and the core answers on the port written in the settings. Anything else that
# listens on a port stays "IN USE".
UNIT="benben-office-core.service"; OWN_PORT=""
if [ -f "$R/core/config/settings.json" ] && systemctl --user is-active --quiet "$UNIT" 2>/dev/null \
   && [ "$(systemctl --user show -p WorkingDirectory --value "$UNIT" 2>/dev/null)" = "$R/core" ]; then
  OWN_PORT="$(python3 - "$R/core/config/settings.json" <<'PY_OWN' 2>/dev/null || true
import json, sys, urllib.request
port = int(json.load(open(sys.argv[1], encoding="utf-8"))["server"]["port"])
if urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port, timeout=2).status == 200:
    print(port)
PY_OWN
)"
fi
while read -r port part purpose; do
  case "$port" in ''|\#*) continue ;; esac
  if python3 - "$port" <<'PY' 2>/dev/null
import socket, sys
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # a port just released by a stopped server is free; a listening one still fails
try:
    s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    s.close()
PY
  then row "port $port" "free ($part)"
  elif [ "$port" = "$OWN_PORT" ]; then row "port $port" "used by the core of THIS installation ($UNIT is active and answers) - nothing to change"
  else row "port $port" "IN USE ($part) - choose another port in step C2"; fi
done < "$HERE/ports.txt"
if [ -n "$OWN_PORT" ]; then row "previous installation" "this installation is already installed and its core runs (core/config/settings.json, $UNIT) - the install scripts are safe to run again, nothing is overwritten"
elif [ -f "$R/core/config/settings.json" ]; then row "previous installation" "FOUND core/config/settings.json - stop and ask the user"
else row "previous installation" "none"; fi
[ -f "$M/PROFIL.md" ] && row "machine profile" "machine/PROFIL.md (read it together with machine/CLAUDE.md)" || row "machine profile" "NOT WRITTEN"
# the program of the AI engine: only looked up (on PATH, then in the home folder), never run; information, the verdict does not depend on it
CLAUDE_BIN="$(command -v claude 2>/dev/null || true)"
[ -n "$CLAUDE_BIN" ] || { [ -x "$HOME/.local/bin/claude" ] && CLAUDE_BIN="$HOME/.local/bin/claude"; }
if [ -n "$CLAUDE_BIN" ]; then row "AI engine (program Claude)" "found: $CLAUDE_BIN - 20-core.sh writes it as the command of the AI engine"
else row "AI engine (program Claude)" "NOT FOUND - the AI engine stays not set until Claude is installed (Part 1 of INSTALL.md)"; fi

# 5) the verdict in one line
echo
case "$RC" in
  0) echo "VERDICT: supported - continue with the next step, adapted to the profile." ;;
  1) echo "VERDICT: something required is missing - stop; the installation cannot continue until it is added (see the list above)." ;;
  3) echo "VERDICT: not supported - stop; BenBen Office installs only on Linux with systemd today (tested: Ubuntu 24.04)." ;;
  4) echo "VERDICT: not tested - continue only after the user agrees; adapt the later steps as listed above." ;;
  *) echo "VERDICT: could not be determined (unexpected result $RC of the scan)." ;;
esac
exit "$RC"
