#!/usr/bin/env bash
# 40-admin.sh - step C7 of INSTALL.md: set the administrator's password. Run by the USER in their own terminal
# (the password is typed here and never shown to Claude Code). Safe to run again: an account that already has a password is not changed.
# Usage: install/40-admin.sh
#   Name and e-mail come from core/config/local-defaults.json (written by 20-core.sh from the questionnaire).
#   At the end it runs 45-modules.sh: the basic modules are turned on and granted to the administrator.
#   For automated tests only: ADMIN_PW_FILE=<file with the password, mode 600> skips the prompt.
set -eu
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"; cd "$HERE/../core"
modules() { bash "$HERE/45-modules.sh" || echo "ATTENTION: the basic modules could not be granted (see the message above) - run install/45-modules.sh again"; }
[ -f config/local-defaults.json ] || { echo "core/config/local-defaults.json is missing - run 20-core.sh with --admin-name and --admin-email first"; exit 2; }
python3 - <<'PY'
import getpass, json, os, sys
from src.store import db
from src.modules import auth
d = json.load(open("config/local-defaults.json"))
name, mail = d.get("seed.admin_name"), d.get("seed.admin_email")
if not name or not mail:
    sys.exit("administrator name or e-mail is missing in config/local-defaults.json")
db.init_db()
conn = db.get_conn()
row = conn.execute("SELECT id, pw_hash FROM users WHERE email=?", (mail,)).fetchone()
conn.close()
if row and row["pw_hash"]:
    print("administrator already has a password - nothing changed")
    sys.exit(0)   # the modules below are still checked (a grant missing after an older installation is added)
pw_file = os.environ.get("ADMIN_PW_FILE")
if pw_file:
    if os.stat(pw_file).st_mode & 0o077:
        sys.exit("ADMIN_PW_FILE must not be readable by other users (mode 600)")
    pw = open(pw_file, encoding="utf-8").read().strip()
else:
    pw = getpass.getpass("New administrator password (at least 8 characters): ")
    if pw != getpass.getpass("Repeat the password: "):
        sys.exit("passwords do not match - nothing changed")
res = auth.register(name, mail, pw)
if not res.get("ok"):
    sys.exit("could not set the password: " + str(res.get("error")))
print("administrator account ready:", mail)
PY
modules
