#!/usr/bin/env bash
# 45-modules.sh - turn on the basic modules and grant them to every administrator. No root. Safe to run again.
# Usage: install/45-modules.sh
#   Called at the end of 40-admin.sh (so the administrator has the modules as soon as the account exists) and by
#   55-timers.sh during installation - the order of those steps therefore does not matter. An update (update.sh)
#   does not run it: modules of an existing installation are the administrator's decision (Settings).
# Modules: Automatizácia (the screen of the routines), Výsledky (its daily timer counts for nobody otherwise), Projekty,
#   Dokumenty. The module Správy is turned on by the core itself. Other modules stay off until the administrator turns them on.
# What a later run keeps:
#   - a module that somebody already has a grant row for (written here or in Settings) is NOT turned on again - if the
#     administrator turned it off in Settings, it stays off;
#   - a grant the administrator took away in Settings stays taken away (the row exists, nothing is overwritten).
#   Not distinguishable: a module turned off in Settings while nobody had any grant row for it yet is turned on again.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; CORE="$(cd "$HERE/../core" && pwd)"
[ -f "$CORE/config/settings.json" ] || { echo "core/config/settings.json is missing - run 20-core.sh first"; exit 2; }
cd "$CORE"
python3 - <<'PY_EOF'
import contextlib, io
from src.store import db
MODULES = ("automatizacia", "vysledky", "projekty", "dokumenty")   # HARDCODED: basic modules of the product (keys of core/src/mods)


def shown(key, name):
    """Name of the module in the language of the installation (the database keeps the Slovak name; the core translates it
    when it lists the modules). Slovak installation: the name unchanged. A missing translation: the key of the module."""
    try:
        from src import i18n
        if i18n.jazyk_instalacie() == i18n.ZDROJOVY:
            return name
        with contextlib.redirect_stdout(io.StringIO()):        # a missing translation prints a warning - not for this output
            text = i18n.Txi(name)
        return key if (not text or text.startswith("[")) else text
    except Exception:                                           # noqa: BLE001 - the name only decorates the line
        return name


conn = db.get_conn()
try:
    admins = [r[0] for r in conn.execute("SELECT id FROM users WHERE role='admin'")]
    for key in MODULES:
        row = conn.execute("SELECT name, enabled FROM modules WHERE key=?", (key,)).fetchone()
        if not row:
            print("module %s: not registered yet - run 20-core.sh and this script again" % key)
            continue
        handled = conn.execute("SELECT 1 FROM user_modules WHERE module_key=? LIMIT 1", (key,)).fetchone()
        if not handled and not row["enabled"]:
            conn.execute("UPDATE modules SET enabled=1, updated_at=? WHERE key=? AND enabled=0", (db._now(), key))
        new = 0
        for uid in admins:
            new += conn.execute("INSERT INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?, ?, 1, ?) "
                                "ON CONFLICT(user_id, module_key) DO NOTHING", (uid, key, db._now())).rowcount
        on = conn.execute("SELECT enabled FROM modules WHERE key=?", (key,)).fetchone()[0]
        print("module %s (%s): %s, newly granted to %d of %d administrator(s)"
              % (key, shown(key, row["name"]), "on" if on else "OFF - turned off in Settings, kept as is", new, len(admins)))
    conn.commit()
    if not admins:
        print("no administrator account yet - 40-admin.sh grants the modules when it creates the account")
finally:
    conn.close()
PY_EOF
