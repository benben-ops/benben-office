#!/usr/bin/env bash
# 20-core.sh - step C6 of INSTALL.md: prepare the core (Email-Cal-Tasks) without root. Safe to run again.
# Usage: install/20-core.sh [--port N] [--admin-name NAME --admin-email EMAIL] [--language sk|en] [--check-start]
#   creates core/data and core/logs (mode 700), narrows core/config to mode 700, core/config/settings.json from the example (never overwrites), the database,
#   config/local-defaults.json with the administrator's name and e-mail from the questionnaire (step C2; never overwrites),
#   with --language en also the language of the installation (ui.language = en) in that new file - BEFORE the database is
#   created, so that its first filling (communication profiles, mail rules, the register of automations) is in English;
#   sk or no option = nothing is written (Slovak is the default of the product); an existing file never gets a new language
#   (with --language sk or en a line says so when the file says otherwise; no ui.language in the file = sk).
#   With --check-start it starts the server once, waits for /api/health and stops it again (a core that already runs
#   on that port is only asked - no second server is started and nothing is stopped).
#   AI engine: the program Claude is looked up (on PATH, then ~/.local/bin/claude) WITHOUT running it and its full path
#   is written as the command of the AI engine (settings "ai" > "engine"). Not found = the command stays empty and a
#   line says so; the service then answers every AI task with a clear error instead of trying anything else. When the
#   settings already exist, only an EMPTY command is filled in (after a backup of the file); a command that is set is
#   never changed. Signing in with an account stays with the user (Part 1 of INSTALL.md or Settings > AI engine).
set -eu
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"; CORE="$HERE/../core"; PORT=""; CHECK=0; ANAME=""; AMAIL=""; ILANG=""
while [ $# -gt 0 ]; do case "$1" in --port) PORT="$2"; shift 2 ;; --check-start) CHECK=1; shift ;; --admin-name) ANAME="$2"; shift 2 ;; --admin-email) AMAIL="$2"; shift 2 ;; --language) ILANG="$2"; shift 2 ;; *) echo "unknown option: $1"; exit 2 ;; esac; done
case "$ILANG" in ""|sk|en) ;; *) echo "unknown language: $ILANG (expected sk or en) - nothing done"; exit 2 ;; esac
[ -d "$CORE/src" ] || { echo "core/src not found next to install/"; exit 2; }
cd "$CORE"
mkdir -p data logs && chmod 700 data logs
# the folders come from git with the rights of the clone (group may write): nobody but this account may replace a file in them
chmod go-w . && chmod 700 config
python3 - "$PORT" <<'PY'
import json, os, shlex, shutil, sys, time
MODEL = "sonnet"   # HARDCODED default of the product: name of the model family (the program picks its current version)
PATH = "config/settings.json"


def find_claude():
    """Full path of the program Claude, or "" - the file is only looked at, never run."""
    for c in (shutil.which("claude") or "", os.path.expanduser("~/.local/bin/claude")):
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return os.path.abspath(c)
    return ""


def write(s):
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600); os.replace(tmp, PATH)


prog = find_claude()
cmd = (shlex.quote(prog) + " -p") if prog else ""
if os.path.isfile(PATH):
    s = json.load(open(PATH, encoding="utf-8"))
    ai = s.get("ai") if isinstance(s.get("ai"), dict) else None
    old = str(ai.get("engine") or "").strip() if ai is not None else ""
    try:
        first = shlex.split(old)[0] if old else ""
    except ValueError:
        first = ""
    # clean installs up to 0.18.1 wrote the command "npx ..." from the example file; where npx is not on the machine it never
    # worked, so it is treated as empty. Any other command the administrator wrote is never changed.
    dead = first == "npx" and not shutil.which("npx")
    if ai is None or (old and not (dead and cmd)):
        print("config/settings.json exists - kept as is")
        if dead:
            print("AI engine: the written command needs the program npx, which is not on this machine, and the program Claude was not found")
    elif not cmd:
        print("config/settings.json exists - kept as is")
        print("AI engine: NOT SET and the program Claude was not found - install it (Part 1 of INSTALL.md) and run this script again")
    else:
        bak, n = PATH + ".bak-" + time.strftime("%Y%m%d-%H%M%S"), 1
        while os.path.exists(bak):   # an older backup is never overwritten
            n += 1
            bak = "%s.bak-%s-%d" % (PATH, time.strftime("%Y%m%d-%H%M%S"), n)
        shutil.copy2(PATH, bak); os.chmod(bak, 0o600)
        ai["engine"] = cmd
        if not str(ai.get("model") or "").strip():
            ai["model"] = MODEL
        write(s)
        print("config/settings.json exists - only the %s command of the AI engine was replaced: %s (backup %s)" % ("unusable (%s)" % first if dead else "empty", cmd, os.path.basename(bak)))
else:
    s = json.load(open("config/settings.example.json", encoding="utf-8"))
    if sys.argv[1]:
        s["server"]["port"] = int(sys.argv[1])
    s.setdefault("ai", {})["engine"] = cmd
    s["ai"]["model"] = MODEL
    write(s)
    print("config/settings.json written (host %s, port %s)" % (s["server"]["host"], s["server"]["port"]))
    if cmd:
        print("AI engine: program Claude found - command written: %s (model %s); sign-in with an account is done by the user" % (cmd, MODEL))
    else:
        print("AI engine: program Claude NOT FOUND - the command is left empty and AI tasks end with a clear error; "
              "install Claude (Part 1 of INSTALL.md) and run this script again")
PY
if [ -f config/local-defaults.json ]; then
  echo "config/local-defaults.json exists - kept as is"
  if [ -n "$ILANG" ]; then   # an existing installation keeps its language; the line says so only when it differs (sk = not set)
    python3 - "$ILANG" <<'PY'
import json, sys
lang = sys.argv[1]
try:
    v = str(json.load(open("config/local-defaults.json", encoding="utf-8")).get("ui.language") or "").strip().lower()
except (OSError, ValueError, AttributeError):
    v = "?"
if (v or "sk") != lang:
    print("language %s: NOT written - the existing settings say ui.language = %s; the language of an installation is never changed "
          "by this script (the administrator changes ui.language in core/config/local-defaults.json)" % (lang, v or "sk (not set)"))
PY
  fi
elif [ -n "$ANAME" ] && [ -n "$AMAIL" ]; then
  python3 - "$ANAME" "$AMAIL" "$ILANG" <<'PY'
import json, sys
name, mail, lang = sys.argv[1], sys.argv[2].strip().lower(), sys.argv[3]
if "@" not in mail:
    sys.exit("administrator e-mail is not valid")
d = {"_popis": "Installation-specific defaults (private). See local-defaults.example.json for all keys.",
     "seed.admin_name": name, "seed.admin_email": mail, "ui.me_name": name, "ui.me_init": name[:2].upper(), "admin.cc_email": mail}
if lang == "en":
    d["ui.language"] = "en"   # before the database is created: its first filling follows the language of the installation
json.dump(d, open("config/local-defaults.json", "w"), ensure_ascii=False, indent=1)
print("config/local-defaults.json written (administrator name and e-mail%s)" % (", language of the installation: en" if lang == "en" else ""))
PY
  chmod 600 config/local-defaults.json
else
  echo "no administrator name/e-mail given - config/local-defaults.json not created (general defaults apply)"
  [ "$ILANG" = en ] && echo "language en: NOT written - without config/local-defaults.json the database is filled in Slovak; give --admin-name and --admin-email"
fi
python3 -c 'from src.store import db; db.init_db(); print("database ready:", db.db_path())'
if [ "$CHECK" -eq 1 ]; then
  P="$(python3 -c 'import json; print(json.load(open("config/settings.json"))["server"]["port"])')"
  # the core already runs (as a service) and holds the port: a second start could not come up and nothing would be stopped,
  # so the running core itself is asked and no second server is started (the same rule as in 90-verify.sh)
  if python3 -c "import urllib.request, sys
try: sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:$P/api/health', timeout=2).status == 200 else 1)
except Exception: sys.exit(1)"; then
    echo "start check: the core already runs and answers on port $P - no second start, nothing was stopped"
    exit 0
  fi
  python3 -m src.api.app > logs/install-check.log 2>&1 &
  PID=$!
  code=000
  for _ in $(seq 1 30); do
    code="$(python3 -c "import urllib.request,sys
try: print(urllib.request.urlopen('http://127.0.0.1:$P/api/health', timeout=2).status)
except Exception: print('000')")"
    [ "$code" = "200" ] && break
    kill -0 "$PID" 2>/dev/null || break
    sleep 1
  done
  kill "$PID" 2>/dev/null || true; wait "$PID" 2>/dev/null || true
  [ "$code" = "200" ] && echo "start check: server answered on port $P and was stopped again" || { echo "start check FAILED - see core/logs/install-check.log"; exit 1; }
fi
