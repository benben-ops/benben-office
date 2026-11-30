#!/usr/bin/env bash
# 50-service.sh - automatic start of the core as a systemd USER service (no root). Safe to run again.
# Usage: install/50-service.sh [--enable]
#   Without --enable it only writes ~/.config/systemd/user/benben-office-core.service and shows it.
#   With --enable it also runs: systemctl --user daemon-reload, enable --now, and checks that the service is active.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; CORE="$(cd "$HERE/../core" && pwd)"; ENABLE=0
[ "${1:-}" = "--enable" ] && ENABLE=1
[ -f "$CORE/config/settings.json" ] || { echo "core/config/settings.json is missing - run 20-core.sh first"; exit 2; }
UNIT_DIR="$HOME/.config/systemd/user"; UNIT="$UNIT_DIR/benben-office-core.service"
mkdir -p "$UNIT_DIR"
cat > "$UNIT" <<UNIT_EOF
[Unit]
Description=BenBen Office core (mail, tasks, calendar, cases)
After=network-online.target

[Service]
WorkingDirectory=$CORE
ExecStart=/usr/bin/env python3 -m src.api.app
# files the service creates (databases, attachments, logs) are readable only by this account
UMask=0077
Restart=on-failure
RestartSec=5
StandardOutput=append:$CORE/logs/server.log
StandardError=append:$CORE/logs/server.log

[Install]
WantedBy=default.target
UNIT_EOF
echo "written: $UNIT"
if [ "$ENABLE" -eq 1 ]; then
  systemctl --user daemon-reload
  systemctl --user enable --now benben-office-core.service
  sleep 2
  systemctl --user is-active benben-office-core.service
  # Lingering is a change of the system: the one script that makes it is sys01-system.sh (step C3 of INSTALL.md). It reads
  # install/answers.json; an installation older than the questionnaire has no such file and the script would refuse to run
  # there, so only in that case the command itself is named.
  if [ -f "$HERE/answers.json" ]; then
    LINGER_HOW="check (changes nothing, no rights needed):  bash $HERE/sys01-system.sh --linger  - then the system administrator runs once:  sudo bash $HERE/sys01-system.sh --apply --linger"
  else
    LINGER_HOW="the system administrator turns it on once:  sudo loginctl enable-linger $(id -un)"
  fi
  loginctl show-user "$(id -un)" -p Linger 2>/dev/null | grep -q 'Linger=yes' \
    || echo "ATTENTION: lingering is OFF - after a restart of the machine the core does not start until this account signs in. To turn it on - $LINGER_HOW"
else
  echo "not enabled - run again with --enable to start it now and at every sign-in"
fi
