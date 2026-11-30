#!/usr/bin/env bash
# 55-timers.sh - daily routines of the core as systemd USER timers (no root). Safe to run again.
# Usage: install/55-timers.sh [--enable]
#   Without --enable it only writes the unit files into ~/.config/systemd/user/ and lists them.
#   With --enable it also runs: systemctl --user daemon-reload, enable --now for the timers, and shows their next run.
# Routines:
#   database backup   daily 03:15   core/scripts/db_backup.py        (copies kept 14 days, own log with rotation)
#   mailbox cleaning  daily 06:30   core/scripts/mailbox_autoclean.py (acts only on mailboxes where the administrator
#                                                                      turned maintenance on; does nothing otherwise)
#   machine scan      daily 05:45   core/scripts/stroj_sken.py        (read-only scan of this machine for the screen
#                                                                      "Hardvér a systém"; writes only into machine/,
#                                                                      daily files kept 90 days, own log with rotation)
#   results summary   daily 00:20   core/scripts/vysledky_den.py      (closes yesterday for the module "Výsledky"; counts only;
#                                                                      a missed run is made up by the next one)
#   backup check      weekly Sun 04:30  core/scripts/zaloha_overenie.py (opens the newest database backup READ-ONLY and runs
#                                                                      the integrity check; never changes the backup; the
#                                                                      result goes into machine/ and the Automation records;
#                                                                      it is not a restore test)
# It also writes the missing installation settings of the scan (folder machine/, names of the units) - see below -
# and runs 45-modules.sh (basic modules on and granted to the administrators) - not during an update (OFFICE_UPDATE=1).
# With --enable, outside an update, it ends with one machine scan (core/scripts/stroj_sken.py --zdroj instalator), so the
# screen "Hardvér a systém" shows the installed service, the timers and the port at once and not the scan of step C1.
# The times are fixed here (HARDCODED below); change them in the written *.timer files and run: systemctl --user daemon-reload
# Routines that run inside the core itself (mail fetch, daily checks, morning summary, ...) need no timer.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; CORE="$(cd "$HERE/../core" && pwd)"; ENABLE=0
[ "${1:-}" = "--enable" ] && ENABLE=1
[ -f "$CORE/config/settings.json" ] || { echo "core/config/settings.json is missing - run 20-core.sh first"; exit 2; }
BACKUP_AT="*-*-* 03:15:00"     # HARDCODED: time of the daily database backup
CLEAN_AT="*-*-* 06:30:00"      # HARDCODED: time of the daily mailbox cleaning
SCAN_AT="*-*-* 05:45:00"       # HARDCODED: time of the daily machine scan (after the backup, before the morning summary)
RESULTS_AT="*-*-* 00:20:00"    # HARDCODED: time of the daily summary of the module "Výsledky" (just after midnight)
VERIFY_AT="Sun *-*-* 04:30:00" # HARDCODED: time of the weekly check of the newest database backup (after the Sunday backup)
ROOT="$(cd "$HERE/.." && pwd)"; MACHINE="$ROOT/machine"   # folder of the machine profile and scans (written by 01-analyze.sh)
TIMERS="office-core-backup.timer office-mailbox-clean.timer office-machine-scan.timer office-results.timer office-backup-check.timer"
UNIT_DIR="$HOME/.config/systemd/user"; mkdir -p "$UNIT_DIR"

unit() {   # unit <name> <description> <script with its parameters> <needs network: 0|1>
  local net=""
  [ "$4" = 1 ] && net=$'After=network-online.target\nWants=network-online.target\n'
  cat > "$UNIT_DIR/$1.service" <<UNIT_EOF
[Unit]
Description=$2
$net
[Service]
Type=oneshot
WorkingDirectory=$CORE
ExecStart=/usr/bin/env python3 scripts/$3
# files the routine creates (database backups, logs) are readable only by this account - the same as the core service
UMask=0077
Nice=10
UNIT_EOF
  echo "written: $UNIT_DIR/$1.service"
}
timer() {  # timer <name> <description> <OnCalendar>
  cat > "$UNIT_DIR/$1.timer" <<UNIT_EOF
[Unit]
Description=$2

[Timer]
OnCalendar=$3
Persistent=true
RandomizedDelaySec=120

[Install]
WantedBy=timers.target
UNIT_EOF
  echo "written: $UNIT_DIR/$1.timer"
}

unit  office-core-backup    "BenBen Office: daily database backup" db_backup.py 0
timer office-core-backup    "BenBen Office: daily database backup" "$BACKUP_AT"
unit  office-mailbox-clean "BenBen Office: daily mailbox cleaning (only where turned on)" mailbox_autoclean.py 1
timer office-mailbox-clean "BenBen Office: daily mailbox cleaning" "$CLEAN_AT"
# The cleaning script ends with code 2 when no mailbox has cleaning turned on - the normal state after installation, not a failure.
sed -i 's/^\[Service\]$/[Service]\nSuccessExitStatus=2/' "$UNIT_DIR/office-mailbox-clean.service"
unit  office-machine-scan  "BenBen Office: daily machine scan (read-only)" "stroj_sken.py --zdroj casovac" 0
timer office-machine-scan  "BenBen Office: daily machine scan" "$SCAN_AT"
unit  office-results       "BenBen Office: daily summary of the module Results (counts only)" "vysledky_den.py --ticho" 0
timer office-results       "BenBen Office: daily summary of the module Results" "$RESULTS_AT"
unit  office-backup-check  "BenBen Office: weekly check of the newest database backup (read-only)" zaloha_overenie.py 0
timer office-backup-check  "BenBen Office: weekly check of the newest database backup" "$VERIFY_AT"
# The check ends with code 2 when there is no backup yet - the normal state right after installation, not a failure.
# Code 1 (the backup is damaged) stays a failure of the unit; the screen "Hardvér a systém" shows it in red after the next scan.
sed -i 's/^\[Service\]$/[Service]\nSuccessExitStatus=2/' "$UNIT_DIR/office-backup-check.service"

if [ "$ENABLE" -eq 1 ]; then
  systemctl --user daemon-reload
  # shellcheck disable=SC2086
  systemctl --user enable --now $TIMERS
  systemctl --user list-timers --no-pager 'office-*' | sed -n '1,6p'
else
  echo "not enabled - run again with --enable to turn the timers on"
fi

# Installation settings (core/config/local-defaults.json). Only missing keys are written; existing entries are never
# changed; the file is backed up before writing.
#   1. Automation screen: the core watches the logs of the routines ("automatizacia" > "logy": key -> [log file,
#      expected period in seconds, name on the screen]). The name is written in the language of the installation
#      (ui.language = en -> English, otherwise Slovak); an entry already written keeps its name - except a name that
#      is exactly the name of this script in the other language (written by an older installer, e.g. Slovak names of
#      0.18.6 on an English installation): that one is changed to the language of the installation (0.18.8).
#      A name the administrator chose is never changed.
#   2. Machine scan: "stroj.priecinok" = folder of the scans (machine/ in the root of the installation) and
#      "stroj.jednotky" = names of the units of this installation that the scan watches. An existing list of watched
#      timers ("casovace") only gets the MISSING own timers of this script appended (a routine added by a newer version
#      would otherwise run without being watched); names already listed - also foreign ones - and their order stay.
#      "stroj.upozornenia" = "1": after the daily scan the administrator gets a message for every red row (the same
#      thing once a day at most, three messages a day at most; "0" turns it off). Without the key nothing is sent.
#      "stroj.overenie_verzii" = "1": once a day after the daily scan the versions of the programs Claude and bun are
#      compared with the public lists of releases (a plain request, no data about the installation; "0" turns it off).
#      Without the key nothing is checked. The same switch covers the certificate of the web: only when the
#      administrator has set "server.public_base" to an https address, the daily check also opens an encrypted
#      connection to that own address and reads the expiry date of the certificate (nothing is sent; no new key).
python3 - "$CORE" "$MACHINE" $TIMERS <<'PY_EOF'
import json, os, shutil, sys, time
core, machine, timers = sys.argv[1], sys.argv[2], sys.argv[3:]
path = os.path.join(core, "config", "local-defaults.json")
d = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
# Names on the screen are stored as written (the core does not translate them later), so they follow the language of the
# installation (ui.language, written by 20-core.sh / 25-settings.sh): en -> English, anything else -> Slovak as before.
NAMES = {"sk": ("Záloha databázy", "Čistenie schránok", "Sken stroja"),                                         # HARDCODED: names
         "en": ("Database backup", "Mailbox cleaning", "Machine scan")}                                         # of the routines
lang = "en" if str(d.get("ui.language") or "").strip().lower() == "en" else "sk"
n_backup, n_clean, n_scan = NAMES[lang]
want = {"zaloha-databazy": [os.path.join(core, "logs", "db_backup.log"), 86400, n_backup],                      # HARDCODED: key ->
        "cistenie-schranok": [os.path.join(core, "logs", "mailbox_autoclean.log"), 86400, n_clean],            # [log, daily period, name on the screen]
        "sken-stroja": [os.path.join(machine, "sken.log"), 86400, n_scan]}
scan = {"stroj.priecinok": machine,                                                                              # HARDCODED: names of the units
        "stroj.jednotky": {"sluzba": "benben-office-core.service", "casovace": timers, "zaloha": timers[0]},     # written by 50-service.sh and above
        "stroj.upozornenia": "1",                                                                                # HARDCODED default of the product: warnings on
        "stroj.overenie_verzii": "1"}                                                                            # HARDCODED default of the product: daily check of newer versions on
folder = d.get("stroj.priecinok")
if isinstance(folder, str) and os.path.isabs(folder):      # the scan already writes elsewhere - its log is there too
    want["sken-stroja"][0] = os.path.join(folder, "sken.log")
logy = d.setdefault("automatizacia", {}).setdefault("logy", {})
new = [k for k in want if k not in logy or logy[k] == want[k][:2]]   # missing, or written by an older version without the name
# 0.18.8 (finding R3 of the repeated test of 0.18.7): an older version wrote the names in Slovak also on an English
# installation. A name that is exactly the name this script writes in the OTHER language, under the same key, was
# written by the installer - it follows the language of the installation now. Any other name (the administrator's own) stays.
other = NAMES["sk" if lang == "en" else "en"]
renamed = []
for i, k in enumerate(("zaloha-databazy", "cistenie-schranok", "sken-stroja")):
    e = logy.get(k)
    if k not in new and isinstance(e, list) and len(e) >= 3 and e[2] == other[i]:
        renamed.append((k, e[2], NAMES[lang][i]))
new_scan = [k for k in scan if k not in d]
units = d.get("stroj.jednotky")
watched = units.get("casovace") if isinstance(units, dict) else None
new_timers = [t for t in timers if t not in watched] if isinstance(watched, list) else []   # own timers missing in an existing list
for k in scan:
    if k == "stroj.jednotky" and new_timers:
        continue                                               # reported below as "added to the watched timers"
    if k in d and d[k] != scan[k]:
        print("Machine scan: setting %s already exists with another value - kept as is" % k)
if not new and not new_scan and not new_timers and not renamed:
    print("Installation settings: all routines and the machine scan already listed")
else:
    if os.path.exists(path):
        stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
        bak = path + ".bak-" + stamp
        while os.path.exists(bak):   # an older backup is never overwritten
            n += 1
            bak = "%s.bak-%s-%d" % (path, stamp, n)
        shutil.copy2(path, bak); os.chmod(bak, 0o600)
    for k in new:
        logy[k] = want[k]
    for k, _old, name in renamed:
        logy[k][2] = name                                      # only the name; the log file and the period stay as they are
    for k in new_scan:
        d[k] = scan[k]
    if new_timers:
        watched.extend(new_timers)
    tmp = path + ".tmp"
    json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.chmod(tmp, 0o600); os.replace(tmp, path)
    if new:
        print("Automation screen: added " + ", ".join(new))
    if renamed:
        print("Automation screen: names written by an older installer now follow the language of the installation: "
              + ", ".join("%s \"%s\" -> \"%s\"" % r for r in renamed)
              + " (a row already in the records of the Automation screen can still show its old name)")
    if new_scan:
        print("Machine scan: added " + ", ".join(new_scan))
    if new_timers:
        print("Machine scan: added to the watched timers: " + ", ".join(new_timers) + " (the names already listed are kept)")
    print("restart the core to apply them (settings are read at start)")
PY_EOF

# Basic modules (Automatizácia - the screen of these routines, Výsledky - the daily summary above counts for it, Projekty,
# Dokumenty): turned on and granted to every administrator by 45-modules.sh. The same script runs at the end of
# 40-admin.sh, so it does not matter whether the administrator account or the timers come first.
# During an update (update.sh sets OFFICE_UPDATE=1) the modules are NOT touched: an update cannot tell "the administrator
# did not want the module" from "the module was not there yet", so turning modules on stays the administrator's decision.
if [ "${OFFICE_UPDATE:-0}" = "1" ]; then
  echo "modules: left as they are (update) - new modules are turned on in Settings"
else
  bash "$HERE/45-modules.sh" || echo "ATTENTION: the basic modules could not be turned on (see the message above); the timers themselves are not affected"
fi

# Timers and the core start without a signed-in user only when the account has lingering turned on.
# Lingering is a change of the system: the one script that makes it is sys01-system.sh (step C3 of INSTALL.md). It reads
# install/answers.json; an installation older than the questionnaire has no such file and the script would refuse to run
# there, so only in that case the command itself is named.
if [ -f "$HERE/answers.json" ]; then
  LINGER_HOW="check (changes nothing, no rights needed):  bash $HERE/sys01-system.sh --linger  - then the system administrator runs once:  sudo bash $HERE/sys01-system.sh --apply --linger"
else
  LINGER_HOW="the system administrator turns it on once:  sudo loginctl enable-linger $(id -un)"
fi
if loginctl show-user "$(id -un)" -p Linger 2>/dev/null | grep -q 'Linger=yes'; then
  echo "lingering: on - the core and the timers run after a restart of the machine without anyone signing in"
else
  echo "ATTENTION: lingering is OFF - after a restart of the machine nothing starts until this account signs in."
  echo "           To turn it on - $LINGER_HOW"
fi

# A fresh machine scan at the end of the installation: the last scan is the one of step C1 (01-analyze.sh), taken before
# the service, the timers and the database existed - the screen "Hardvér a systém" would show that old state as fresh
# until the daily scan. Read-only; writes only into the folder of the scans. Not during an update (update.sh scans itself,
# after the restart of the service) and not without --enable (nothing was turned on; the scan then runs on request).
if [ "$ENABLE" -eq 1 ] && [ "${OFFICE_UPDATE:-0}" != "1" ]; then
  # names of the screen and its button as the administrator sees them: language of the installation (ui.language; en or Slovak)
  SCREEN="Hardvér a systém"; BUTTON="Skenovať teraz"   # HARDCODED: texts of the screen in Slovak (core/src/i18n has the English ones)
  if [ "$(python3 -c 'import json,sys
try: print(str(json.load(open(sys.argv[1], encoding="utf-8")).get("ui.language") or "").strip().lower())
except Exception: print("")' "$CORE/config/local-defaults.json" 2>/dev/null)" = en ]; then
    SCREEN="Hardware & System"; BUTTON="Scan now"     # HARDCODED: the same texts in English
  fi
  if (cd "$CORE" && python3 scripts/stroj_sken.py --zdroj instalator --ticho); then
    echo "machine scan refreshed - the screen \"$SCREEN\" shows the state after this step"
  else
    echo "ATTENTION: the machine scan after the installation did not run (see the message above); the timers and the installation are not affected - the administrator uses the button \"$BUTTON\" or waits for the daily scan"
  fi
fi
