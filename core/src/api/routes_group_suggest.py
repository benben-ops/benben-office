"""F5b (5. 11. 2026, plán plans/plan-skupiny-automatika-v1-2026-11-05.md §4): HTTP routy odporúčania pre skupinu —
hook 2 + 2 riadky v routes_group_auto.handle_get / handle_post (po overení prihlásenia v app.py). Owner-scoped: cudzia 403, neexistuje 404.

  GET  /api/groups/<id>/suggest?force=1        odporúčanie (cache 24 h; force = prepočítať) + stav dismissed / accepted
  POST /api/groups/<id>/suggest {op: dismiss|accept|refresh}   zamietnuť (30 d) / prijať (záznam) / prepočítať; audit group_suggest_<op>
Nič z toho nemení maily ani automatiku — „Nastaviť ako automatiku" je len predvyplnenie karty v UI (uloží až POST …/automation).
"""
import json
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import groups_suggest
from src.i18n import Tx


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def _group_code(conn, gid):
    exists = conn.execute("SELECT 1 FROM mail_groups WHERE id=?", (str(gid),)).fetchone()
    return ({"ok": False, "error": Tx("skupina je cudzia")}, 403) if exists else ({"ok": False, "error": Tx("skupina nenájdená")}, 404)


def handle_get(h, path):
    parts = path.split("/")          # ['', 'api', 'groups', '<id>', 'suggest']
    if not (len(parts) == 5 and parts[4] == "suggest"):
        return False
    uid = h._auth_user()["id"]
    q = parse_qs(urlparse(h.path).query)
    force = (q.get("force", ["0"])[0] or "0") not in ("0", "", "false")
    conn = db.get_conn()
    try:
        r = groups_suggest.get(conn, uid, parts[3], force=force)
        if r is None:
            body, code = _group_code(conn, parts[3])
            return _json(h, body, code)
        conn.commit()
        return _json(h, {"ok": True, "suggest": r, "labels": groups_suggest.nazvy(groups_suggest.LABEL),
                         "ai_enabled": str(db.get_setting(conn, groups_suggest.SETTING_AI, uid) or "0") == "1"})
    finally:
        conn.close()


def handle_post(h, path, payload):
    parts = path.split("/")
    if not (len(parts) == 5 and parts[4] == "suggest"):
        return False
    uid = h._auth_user()["id"]
    op = (payload or {}).get("op")
    if op not in groups_suggest.STATES:
        return _json(h, {"ok": False, "error": Tx("op musí byť dismiss|accept|refresh")}, 400)
    conn = db.get_conn()
    try:
        r = groups_suggest.set_state(conn, uid, parts[3], op)
        if r is None:
            body, code = _group_code(conn, parts[3])
            return _json(h, body, code)
        conn.commit()
        return _json(h, {"ok": True, "op": op, "suggest": r, "labels": groups_suggest.nazvy(groups_suggest.LABEL)})
    finally:
        conn.close()
