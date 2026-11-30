# Machine profile and scans - instructions for Claude

This folder (`machine/` in the root of the installation) holds what is known about the computer the office runs on.
Read it before you install, adapt or diagnose anything. All paths below are relative to the root of the installation.

Exactly one program writes here: the machine scan `core/scripts/stroj_sken.py`. It is read-only towards the system -
it reads system files and runs a fixed list of harmless commands, without administrator rights. It is started by
`install/01-analyze.sh` (first step of the installation), by the daily timer `office-machine-scan` (05:45), and by the
button "Skenovať teraz" on the screen "Hardvér a systém" (administrator only).

## Files

| File | Content |
|---|---|
| `PROFIL.md` | the machine for a human and for you: verdict, adaptations of the installation, machine, system, programs, what could not be determined |
| `profil.json` | the same as data; rewritten only when the machine changed |
| `profil-zmeny.jsonl` | what changed in the profile and when (new kernel, more memory, ...); at most 200 lines |
| `posledny.json` | the last full scan with its evaluation: disk space, memory, load, units, backups - each row has a value, a state and a sentence |
| `skeny/sken-YYYY-MM-DD.json` | one file per day, kept 90 days, older ones are deleted by the scan itself |
| `sken.log` | one line per run (time, who started it, state); rotated by the scan |
| `sken.zamok` | empty lock file - two scans never run at once |

The data files (`profil.json`, `profil-zmeny.jsonl`, `posledny.json`, `skeny/`, `sken.log`) are always written in Slovak - the Slovak text is what
the program compares. `PROFIL.md` and the sentences the scan prints follow the language of the installation (`ui.language`). The first profile is
written in step C1, before the language is chosen, so it stays Slovak until the next scan rewrites it in the language of the installation - the
scan at the end of step C7 (`55-timers.sh --enable`) or the button "Skenovať teraz" / "Scan now". The data files stay the same. The words you need:

| In the files | Meaning |
|---|---|
| `Verdikt`: `Podporované` / `Neskúšané` / `Nepodporované` | supported / not tested / not supported |
| `Prispôsobenia inštalácie` | adaptations of the installation that follow from this machine |
| `Čo sa nedalo zistiť`, `nedá sa zistiť` | what could not be determined |
| state `ok` | fine |
| state `pozor` | attention (orange) |
| state `zle` | action needed (red) |
| state `neviem` | could not be determined - **never treat it as fine** |
| state `info` | a value without a threshold (model of the processor, version, ...) |
| `cas`, `cas_ts` in `posledny.json` | time of the scan (text, seconds) |

## What you may do
- Read every file in this folder.
- Run the scan when you need a fresh state (it takes about a second and changes nothing on the system):
  - before the core is installed: `bash install/01-analyze.sh`
  - on a working installation: `python3 core/scripts/stroj_sken.py --zdroj rucne` (run it in the folder `core/`, or give the full path)

## What you must not do
- Change the system on the basis of a scan: no `sudo`, no packages, no system settings. What needs the system
  administrator you prepare as a script or a single command that the user reads and runs.
- Delete or edit the profile, the scans or the log by hand.
- Run the program `claude` (not even for its version) - the scan never does it either.
- Send these files, or quote them in full, to anyone but the administrator: they contain the name of the machine and the
  names of the units of the account.

## How to use it
1. **Before a question about the state of the machine** check the age of the scan (`cas` in `posledny.json`). Older than
   a day: run a new one first. Never present old values as today's.
2. **During installation** every step respects `PROFIL.md`:
   - verdict not tested - continue only after the user agrees;
   - verdict not supported, or something required is missing - stop and say why;
   - user services not available - the core and the timers do not start by themselves: write the unit files only,
     do not use `--enable`, and tell the user how to start the core by hand; the scan then runs only on request;
   - `tmux`, `unzip` or `bun` missing - the core can be installed, the controller cannot be turned on yet: `tmux` and
     `unzip` are added by the system administrator (`install/sys01-system.sh --programs`); `bun` is not a system package -
     the user installs it into the home folder of the account, without administrator rights (INSTALL.md, C5);
   - the program `claude` missing - the AI engine stays not set up; say so, do not hide it;
   - lingering of the account off - nothing starts after a restart of the machine; give the user the one command for
     the system administrator;
   - container - memory and disk belong to the host, the limits of the container apply;
   - Linux inside Windows (WSL) - nothing runs while Windows is off;
   - little memory or little free disk - warn the user before continuing.
3. **What could not be determined stays "could not be determined"** - with the reason. Without administrator rights the
   scan cannot see the health of the disks (SMART), serial numbers, the state of the system firewall, failed services
   of the whole system in full, or pending system updates.
4. The thresholds in force (disk, memory, load, age of the backup and of the scan) are listed in `posledny.json`
   (`prahy`) and on the screen. They can be changed only in the installation settings `core/config/local-defaults.json`
   (`stroj.prahy`) - after the administrator agrees.
