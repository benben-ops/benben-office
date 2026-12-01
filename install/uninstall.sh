#!/usr/bin/env bash
# uninstall.sh - remove the automatic start. Data and settings are KEPT unless --purge is given and confirmed by typing the word.
# Usage: install/uninstall.sh [--purge]
#   Removes the user units of THIS installation: the Controller service (benben-office-controller.service - only when its
#   file starts the controller-setup of this folder; it is stopped and turned off first, which ends its tmux session),
#   the timers of 55-timers.sh and the core service - each only when its unit works in this folder (WorkingDirectory=
#   <this folder>/core); a unit of another folder is kept and named. The names of the units are fixed, so one system
#   account holds one installation. Deletes files only inside this installation folder and the units and timer stamps
#   of this installation; the settings folder of the program Claude (~/.claude: Telegram key, plugin) is not touched.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; R="$(cd "$HERE/.." && pwd)"; PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1
UNIT_DIR="$HOME/.config/systemd/user"
UNIT="$UNIT_DIR/benben-office-core.service"
CTRL_UNIT="$UNIT_DIR/benben-office-controller.service"   # HARDCODED: written by controller-setup/zapni-centralu.sh --priprav
TIMERS="office-core-backup office-mailbox-clean office-machine-scan office-results office-backup-check"   # routines written by 55-timers.sh
CTRL_PREPARED=0   # the Controller was prepared here (zapni-centralu.sh --priprav) - then files outside this folder are named at the end
if [ -e "$R/controller/CLAUDE.md" ] || [ -d "$R/controller/.claude" ] || [ -f "$CTRL_UNIT" ]; then CTRL_PREPARED=1; fi
# 1) the Controller first (it works with the core); a unit of another installation of this account stays
if [ -f "$CTRL_UNIT" ]; then
  if grep -qF "$R/install/controller-setup/start-controller.sh" "$CTRL_UNIT"; then
    systemctl --user disable --now benben-office-controller.service 2>/dev/null || true
    rm -f "$CTRL_UNIT"
    systemctl --user daemon-reload 2>/dev/null || true
    echo "controller service removed"
  else
    echo "kept: $CTRL_UNIT starts the Controller of another folder (not $R)"
  fi
fi
# 2) timers and the core service: the names of the units are fixed (one installation per system account), so a unit is
#    removed only when it works in THIS folder (WorkingDirectory=<this folder>/core, written by 50-service.sh and
#    55-timers.sh); a unit of another folder, or one this script cannot check, stays and is named (0.18.8, finding R7).
CORE_L="$R/core"; CORE_P="$(cd "$R/core" 2>/dev/null && pwd -P || echo "$R/core")"
ours() {   # ours <unit file>: 0 when the unit works in the core of this folder
  [ -f "$1" ] && { grep -qxF "WorkingDirectory=$CORE_L" "$1" || grep -qxF "WorkingDirectory=$CORE_P" "$1"; }
}
REMOVED_TIMERS=""; KEPT_TIMERS=""
for t in $TIMERS; do
  if [ -f "$UNIT_DIR/$t.timer" ] || [ -f "$UNIT_DIR/$t.service" ]; then
    if ours "$UNIT_DIR/$t.service"; then
      systemctl --user disable --now "$t.timer" 2>/dev/null || true
      rm -f "$UNIT_DIR/$t.timer" "$UNIT_DIR/$t.service"
      REMOVED_TIMERS="$REMOVED_TIMERS $t"
      echo "timer $t removed"
    elif [ -f "$UNIT_DIR/$t.service" ]; then
      KEPT_TIMERS="$KEPT_TIMERS $t"
      echo "kept: timer $t - $UNIT_DIR/$t.service works in another folder (not $R/core)"
    else
      KEPT_TIMERS="$KEPT_TIMERS $t"
      echo "kept: timer $t - $UNIT_DIR/$t.service is missing, so it cannot be checked that the timer belongs to $R"
    fi
  fi
done
if [ -f "$UNIT" ]; then
  if ours "$UNIT"; then
    systemctl --user disable --now benben-office-core.service 2>/dev/null || true
    rm -f "$UNIT"
    REMOVED_CORE=1
    echo "service removed"
  else
    echo "kept: $UNIT runs the core of another folder (not $R/core)"
  fi
else
  echo "no service file found"
fi
if [ -n "$REMOVED_TIMERS" ] || [ "${REMOVED_CORE:-0}" -eq 1 ]; then systemctl --user daemon-reload 2>/dev/null || true; fi
if [ "$PURGE" -eq 1 ]; then
  echo "This deletes ALL data: mail database, attachments, memory, the stored mailbox passwords and keys (core/config/secrets), the list of mailboxes (core/config/accounts.json), settings (also their backups, the questionnaire answers and the installation log), machine profile and scans, the Controller files of this installation (instructions controller/CLAUDE.md and their backups, permissions controller/.claude, controller/logs, controller/handoffs) and the compiled Python files (__pycache__). It cannot be undone."
  printf 'Type DELETE to continue: '
  read -r answer
  if [ "$answer" = "DELETE" ]; then
    # shipped profile texts (core/data/charaktery) are part of the product and stay
    find "$R/core/data" -mindepth 1 -maxdepth 1 -not -name charaktery -exec rm -rf {} + 2>/dev/null || true
    # passwords of the mailboxes and keys in readable form, and the list of the mailboxes (0.19.2: they used to stay on the disk)
    rm -rf "$R/core/config/secrets" "$R/core/config/accounts.json"
    rm -f "$R/core/config"/accounts.json.bak-*
    rm -rf "$R/core/logs" "$R/core/config/settings.json" "$R/core/config/local-defaults.json" "$R/memory/data" "$R/memory/config/identity.json"
    # machine profile and scans (they contain the name of the machine); the instruction machine/CLAUDE.md is part of the product and stays
    find "$R/machine" -mindepth 1 -maxdepth 1 -not -name CLAUDE.md -exec rm -rf {} + 2>/dev/null || true
    # settings and notes of the installation that carry names: backups of the installation settings written by 55-timers.sh
    # (administrator name and e-mail), settings of the controller scripts, questionnaire answers and the installation log
    rm -f "$R/core/config"/local-defaults.json.bak-* "$R/core/config"/settings.json.bak-* "$R/controller/config/centrala.json" "$R/install/answers.json" "$R/install/INSTALL-LOG.md"
    # files of the Controller written by controller-setup and by the Controller itself (they carry the names filled in on the
    # card, the permissions and the work records); controller/docs, skripty, hooks and config/centrala.example.json are part
    # of the product and stay
    rm -f "$R/controller/CLAUDE.md" "$R/controller"/CLAUDE.md.bak-* "$R/controller"/CLAUDE.md.tmp
    rm -rf "$R/controller/.claude" "$R/controller/logs" "$R/controller/handoffs"
    # "last run" stamps that systemd keeps for the timers of 55-timers.sh (Persistent=true), outside the installation folder
    # - not of a timer kept above (it belongs to another folder, or could not be checked): that one keeps its stamp
    for t in $TIMERS; do
      case " $KEPT_TIMERS " in *" $t "*) continue ;; esac
      rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/systemd/timers/stamp-$t.timer"
    done
    # compiled Python files written while the product ran (folders __pycache__): they carry the path of the installation
    find "$R" -name .git -prune -o -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
    # _hlasenia: a folder next to core/ that the core creates while it runs (state files of the routines), not part of the
    # product. Removed only when it holds no file; with files it stays and is named.
    if [ -d "$R/_hlasenia" ]; then
      find "$R/_hlasenia" -depth -type d -empty -delete 2>/dev/null || true
      [ -d "$R/_hlasenia" ] && echo "kept: $R/_hlasenia is not empty - it holds files this script does not know; delete it yourself if they are not needed" \
        || echo "empty folder _hlasenia removed"
    fi
    echo "The passwords of the mailboxes were stored on this machine in readable form: cancel them at the mail provider (application passwords) or change them, and cancel any API key issued for this installation."
    echo "data and settings deleted"
    if [ "$CTRL_PREPARED" -eq 1 ]; then
      echo "kept outside this folder: the Telegram key, the plugin and the pairing in the settings folder of the program Claude (~/.claude) - remove them there if they are not needed"
    fi
  else
    echo "not confirmed - nothing deleted"
  fi
else
  echo "data and settings kept in core/data, core/config, memory/data, memory/config, machine"
fi
