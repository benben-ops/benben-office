#!/usr/bin/env bash
# 90-verify.sh - step C12 of INSTALL.md: verification after installation. Read-only except one start check of the core
# (when the core already runs as a service, the running service is asked instead and nothing is started).
# Prints a table; anything not checked is listed as "not verified". Exit code 0 only when every check passed.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"; R="$HERE/.."; bad=0
row() { printf '%-34s %s\n' "$1" "$2"; [ "$3" = ok ] || bad=1; }
mode() { stat -c '%a' "$1" 2>/dev/null; }
[ -f "$R/core/config/settings.json" ] && row "core settings" "present" ok || row "core settings" "MISSING (run 20-core.sh)" bad
[ "$(mode "$R/core/data")" = 700 ] && row "core data folder" "mode 700" ok || row "core data folder" "wrong mode or missing" bad
# the folders of the settings and of the logs come from git with the rights of the clone; 20-core.sh narrows them (0.19.2)
[ "$(mode "$R/core/config")" = 700 ] && row "core settings folder" "mode 700" ok || row "core settings folder" "wrong mode or missing (run 20-core.sh)" bad
[ "$(mode "$R/core/logs")" = 700 ] && row "core logs folder" "mode 700" ok || row "core logs folder" "wrong mode or missing (run 20-core.sh)" bad
[ -f "$R/core/data/emailtasks.db" ] && row "core database" "present" ok || row "core database" "MISSING" bad
if systemctl --user is-active --quiet benben-office-core.service 2>/dev/null; then
  # the service already holds the port: a second start could not come up, so the running service itself is asked
  if (cd "$R/core" && python3 -c 'import json, urllib.request; p = json.load(open("config/settings.json"))["server"]["port"]; raise SystemExit(0 if urllib.request.urlopen("http://127.0.0.1:%d/api/health" % int(p), timeout=5).status == 200 else 1)' 2>/dev/null); then
    row "core runs as a service" "answers" ok; else row "core runs as a service" "DOES NOT ANSWER (see core/logs/server.log)" bad; fi
elif bash "$HERE/20-core.sh" --check-start >/dev/null 2>&1; then row "core starts and answers" "yes" ok; else row "core starts and answers" "NO" bad; fi
if (cd "$R/core" && python3 -c 'from src.store import db; c = db.get_conn(); r = c.execute("SELECT 1 FROM users WHERE role=? AND pw_hash IS NOT NULL AND pw_hash != ?", ("admin", "")).fetchone(); raise SystemExit(0 if r else 1)' 2>/dev/null); then
  row "administrator account" "has a password" ok; else row "administrator account" "NOT SET (run 40-admin.sh)" bad; fi
[ -f "$R/memory/data/imprints.db" ] && row "memory database" "present" ok || row "memory database" "MISSING (run 30-memory.sh)" bad
[ "$(mode "$R/memory/config/identity.json")" = 600 ] && row "memory identity" "mode 600" ok || row "memory identity" "wrong mode or missing" bad
others="$(find "$R/core/config/settings.json" "$R/core/data" "$R/memory/config/identity.json" "$R/memory/data" -perm /o+r -type f \
  -not -path '*/charaktery/*' 2>/dev/null | wc -l)"   # settings, databases and identity only; shipped profile texts are not secret
[ "$others" = 0 ] && row "files readable by other users" "none" ok || row "files readable by other users" "$others file(s)" bad
note() { printf '%-34s %s\n' "$1" "$2"; }   # information only - does not fail the verification
# files of the Controller and notes of the installation (names, permissions, work records): information only, because the
# scripts of this folder do not write them all; the command narrows them
open_files="$(find "$R/controller/.claude" "$R/controller/logs" "$R/controller/handoffs" "$R/controller/CLAUDE.md" "$HERE/answers.json" "$HERE/INSTALL-LOG.md" \
  -perm /o+r -type f 2>/dev/null | wc -l)"
[ "$open_files" = 0 ] || note "controller files, installation notes" "$open_files file(s) READABLE BY OTHER ACCOUNTS of this machine - narrow them: chmod -R go-rwx controller/.claude controller/logs controller/handoffs controller/CLAUDE.md install/answers.json install/INSTALL-LOG.md"
# Lingering is a change of the system: the one script that makes it is sys01-system.sh (step C3 of INSTALL.md). It reads
# install/answers.json; an installation older than the questionnaire has no such file and the script would refuse to run
# there, so only in that case the command itself is named.
if [ -f "$HERE/answers.json" ]; then
  LINGER_HOW="check (changes nothing, no rights needed):  bash $HERE/sys01-system.sh --linger  - then the system administrator runs once:  sudo bash $HERE/sys01-system.sh --apply --linger"
else
  LINGER_HOW="the system administrator turns it on once:  sudo loginctl enable-linger $(id -un)"
fi
loginctl show-user "$(id -un)" -p Linger 2>/dev/null | grep -q 'Linger=yes' && note "start after machine restart" "lingering on" || note "start after machine restart" "LINGERING OFF - $LINGER_HOW"
systemctl --user is-enabled office-core-backup.timer >/dev/null 2>&1 && note "daily database backup" "timer on" || note "daily database backup" "TIMER OFF (run 55-timers.sh --enable)"
systemctl --user is-enabled office-mailbox-clean.timer >/dev/null 2>&1 && note "daily mailbox cleaning" "timer on" || note "daily mailbox cleaning" "TIMER OFF (run 55-timers.sh --enable)"
systemctl --user is-enabled office-results.timer >/dev/null 2>&1 && note "daily results summary" "timer on" || note "daily results summary" "TIMER OFF (run 55-timers.sh --enable)"
systemctl --user is-enabled office-machine-scan.timer >/dev/null 2>&1 && note "daily machine scan" "timer on" || note "daily machine scan" "TIMER OFF (run 55-timers.sh --enable)"
systemctl --user is-enabled office-backup-check.timer >/dev/null 2>&1 && note "weekly backup check" "timer on" || note "weekly backup check" "TIMER OFF (run 55-timers.sh --enable)"
[ -f "$R/machine/PROFIL.md" ] && note "machine profile" "present (machine/PROFIL.md)" || note "machine profile" "MISSING (run 01-analyze.sh)"
if [ -f "$R/core/config/local-defaults.json" ] && python3 -c 'import json, sys; d = json.load(open(sys.argv[1], encoding="utf-8")); raise SystemExit(0 if d.get("stroj.priecinok") else 1)' "$R/core/config/local-defaults.json" 2>/dev/null; then
  note "machine scan setting" "set (stroj.priecinok)"; else note "machine scan setting" "NOT SET (run 55-timers.sh; the screen shows the scan as not set up)"; fi
# Installation settings written by 25-settings.sh and the command of the AI engine written by 20-core.sh - information only.
# The program of the AI engine is only looked at (does the file exist, may it be run); it is never started here.
python3 - "$R/core/config" <<'PY_EOF' 2>/dev/null || note "installation settings" "COULD NOT BE READ (core/config/settings.json or local-defaults.json)"
import json, os, shlex, shutil, sys
cfg = sys.argv[1]


def note(a, b):
    print("%-34s %s" % (a, b))


def load(name):
    p = os.path.join(cfg, name)
    return json.load(open(p, encoding="utf-8")) if os.path.isfile(p) else {}


d, s = load("local-defaults.json"), load("settings.json")
again = "run 25-settings.sh"
note("installation name", d.get("instalacia.nazov") or "not set - the general name of the product applies (%s)" % again)
note("organisation name", "set" if d.get("org.name") else "NOT SET (%s)" % again)
note("address for links", d.get("server.public_base") or "not set - this machine only (the password link works only here)")
note("allowed request origins", d.get("auth.allowed_origins") or "NOT SET - the general default applies (%s)" % again)
firmy = d.get("dokumenty.firmy")
note("companies of Dokumenty", "%d set" % len(firmy) if isinstance(firmy, dict) and firmy else "NOT SET - the module says the companies are not set (%s)" % again)
note("card Settings > AI engine", "active" if d.get("ai.motor_ui") == "1" else "display only (ai.motor_ui is not \"1\"; %s)" % again)
note("offer of the mobile view", "on" if d.get("ui.mobile_offer") == "1" else "off (ui.mobile_offer is not \"1\"; %s)" % again)
ai = s.get("ai") if isinstance(s.get("ai"), dict) else {}
spec = str(ai.get("engine") or "").strip()
try:
    first = (shlex.split(spec) or [""])[0]
except ValueError:
    first = ""
if not spec:
    note("AI engine", "NOT SET - AI tasks end with a clear error; install Claude (Part 1 of INSTALL.md) and run 20-core.sh again")
elif not first:
    note("AI engine", "the command cannot be read: %s" % spec)
elif os.path.isabs(first):
    if os.path.isfile(first) and os.access(first, os.X_OK):
        note("AI engine", "command set, program present: %s (model %s; sign-in not verified here)" % (first, ai.get("model") or "NOT SET"))
    else:
        note("AI engine", "THE COMMAND POINTS TO A PROGRAM THAT DOES NOT EXIST: %s" % first)
else:
    found = shutil.which(first)
    note("AI engine", "command set: %s (%s)" % (spec, "found at " + found if found else "PROGRAM %s NOT FOUND on this machine" % first))
PY_EOF
echo "not verified here: administrator sign-in in the browser, mailbox synchronisation, outbound firewall, Telegram, log rotation, memory registration in Claude Code"
exit $bad
