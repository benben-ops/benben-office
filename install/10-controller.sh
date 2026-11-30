#!/usr/bin/env bash
# 10-controller.sh - step C5 of INSTALL.md (first part): settings of the controller scripts. No root. Safe to run again.
# Usage: install/10-controller.sh
#   Writes controller/config/centrala.json (never overwrites) with the path of the core next to it. Optional keys
#   (voice queue, quiz, register of projects) are written EMPTY: the parts they point to are not supplied by the product,
#   and the example paths do not exist here. A script that needs an empty key ends with a clear error naming the key
#   (skripty/nastavenia.py) - fill the key in when that part is installed.
#   Not done here (planned): instructions, permissions and hooks of the Claude Code project.
set -eu
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"; R="$(cd "$HERE/.." && pwd)"
[ -f "$R/controller/skripty/nastavenia.py" ] || { echo "controller/skripty not found next to install/"; exit 2; }
cd "$R/controller"
if [ -f config/centrala.json ]; then
  echo "config/centrala.json exists - kept as is"
else
  python3 - "$R/core" <<'PY'
import json, sys
d = json.load(open("config/centrala.example.json"))
d["v6_dir"] = sys.argv[1]
d["_popis"] = "Settings of the controller scripts (private). Read by skripty/nastavenia.py."
OPTIONAL = ("hlas_queue_dir", "kviz_bot_dir", "kviz_default_json", "projekty_register")   # HARDCODED: paths to parts outside the product
emptied = [k for k in OPTIONAL if d.get(k)]
for k in emptied:
    d[k] = ""
json.dump(d, open("config/centrala.json", "w"), ensure_ascii=False, indent=1)
print("config/centrala.json written (core path set)")
if emptied:
    print("optional keys left empty (parts not supplied by the product): " + ", ".join(emptied))
PY
fi
python3 skripty/nastavenia.py > /dev/null && echo "controller settings readable"
