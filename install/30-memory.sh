#!/usr/bin/env bash
# 30-memory.sh - step C10 of INSTALL.md: prepare the memory server (LIDA) without root. Safe to run again.
# Usage: install/30-memory.sh     creates memory/data (mode 700), memory/config/identity.json (never overwrites) and the database.
set -eu
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"; MEM="$HERE/../memory"
[ -f "$MEM/scripts/imprint_mcp_server.py" ] || { echo "memory/scripts not found next to install/"; exit 2; }
cd "$MEM"
mkdir -p data && chmod 700 data
if [ -f config/identity.json ]; then
  echo "config/identity.json exists - kept as is"
else
  python3 - <<'PY'
import getpass, json, socket
d = json.load(open("config/identity.example.json"))
d["device_id"], d["user_id"] = socket.gethostname(), getpass.getuser()
json.dump(d, open("config/identity.json", "w"), ensure_ascii=False, indent=2)
print("config/identity.json written")
PY
  chmod 600 config/identity.json
fi
python3 - <<'PY'
import sys
sys.path.insert(0, "scripts")
import imprint_mcp_server as m
m.load_identity(); m.init_db(); m.migrate_db()
r = m.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
print("memory database ready:", m.DB_PATH, "- tools:", len(r["result"]["tools"]))
PY
