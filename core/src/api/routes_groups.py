"""F3 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §5) HTTP routy automatických skupín —
mimo app.py (limit 800 riadkov; app.py má 2-riadkový hook GET + POST za routes_bulk).

handle_get / handle_post vracajú True, ak cestu obslúžili; volajú sa AŽ PO overení prihlásenia (owner = h._auth_user()).
  GET  /api/groups                              zoznam skupín (aj skryté, bez zlúčených) + počty celkom/nepreč./otvorené + nastavenie groups.auto
  GET  /api/groups/<id>/mails?state=&limit=     rowid-y mailov skupiny (Doručené; state all|unread|read|open) → UI použije MAILS/viewList
  POST /api/groups          {op: create|update|hide|unhide|merge|delete, group_id?, name?, …pravidlá, merge_into?}  owner-scoped, audit group_set
  POST /api/groups/preview  {rules|…pravidlá}   počet + 10 ukážok (bez tela), nič nezapisuje
  POST /api/groups/detect   {dry_run?}          ručné spustenie detekcie (owner), audit group_auto_create pri vytvorení
403 = cudzia skupina, 404 = neexistuje, 400 = zlé vstupy; 401 bez cookie rieši app.py pred volaním.
"""
import json
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import groups
from src.i18n import Tx

STATES = ("all", "unread", "read", "open")
LIMIT_DEFAULT, LIMIT_MAX = 500, 5000


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def handle_get(h, path):
    if not (path == "/api/groups" or path.startswith("/api/groups/")):
        return False
    from src.api import routes_group_auto   # F5a/F5c (5. 11. 2026): /api/groups/automation/runs, /api/groups/<id>/automation
    if routes_group_auto.handle_get(h, path): return True
    uid = h._auth_user()["id"]
    conn = db.get_conn()
    try:
        if path == "/api/groups":
            items = groups.counts(conn, uid)
            return _json(h, {"ok": True, "auto": groups.auto_enabled(conn, uid), "items": items,
                             "limits": {"max_auto": groups.MAX_AUTO, "min_mails": groups.MIN_MAILS, "min_days": groups.MIN_DAYS,
                                        "window_days": groups.WINDOW_DAYS}})
        parts = path.split("/")          # ['', 'api', 'groups', '<id>', 'mails']
        if len(parts) == 5 and parts[4] == "mails":
            q = parse_qs(urlparse(h.path).query)
            state = (q.get("state", ["all"])[0] or "all")
            if state not in STATES:
                return _json(h, {"ok": False, "error": Tx("state musí byť all|unread|read|open")}, 400)
            try:
                limit = max(1, min(LIMIT_MAX, int(q.get("limit", [str(LIMIT_DEFAULT)])[0])))
            except ValueError:
                limit = LIMIT_DEFAULT
            ids = groups.group_mails(conn, uid, parts[3], state=state, limit=limit)
            if ids is None:
                exists = conn.execute("SELECT 1 FROM mail_groups WHERE id=?", (parts[3],)).fetchone()
                return _json(h, {"ok": False, "error": Tx("skupina je cudzia") if exists else Tx("skupina nenájdená")}, 403 if exists else 404)
            return _json(h, {"ok": True, "id": parts[3], "state": state, "ids": ids, "count": len(ids)})
        return _json(h, {"ok": False, "error": Tx("neznáma cesta")}, 404)
    finally:
        conn.close()


def handle_post(h, path, payload):
    if not (path == "/api/groups" or path.startswith("/api/groups/")):
        return False
    from src.api import routes_group_auto   # F5a/F5c (5. 11. 2026): /api/groups/<id>/process, /automation, /automation/preview
    if routes_group_auto.handle_post(h, path, payload): return True
    uid = h._auth_user()["id"]
    payload = payload or {}
    if path == "/api/groups":
        res = groups.set_op(uid, payload, actor="ui")
        return _json(h, res, res.pop("code", 200) if not res.get("ok") else 200)
    if path == "/api/groups/preview":
        conn = db.get_conn()
        try:
            rules = payload.get("rules") if isinstance(payload.get("rules"), (dict, str)) else payload
            try:
                return _json(h, {"ok": True, **groups.preview(conn, uid, rules)})     # žiadny zápis, žiadny audit
            except Exception as e:   # zlý regex a pod.
                return _json(h, {"ok": False, "error": Tx("neplatné pravidlá: {str(e)[:160]}", **{"str(e)[:160]": str(e)[:160]})}, 400)
        finally:
            conn.close()
    if path == "/api/groups/detect":
        dry = bool(payload.get("dry_run"))
        conn = db.get_conn()
        try:
            try:
                res = groups.detect(conn, uid, dry_run=dry, actor="ui")
            except Exception as e:
                conn.rollback()
                return _json(h, {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}, 500)
            return _json(h, {"ok": True, **res})
        finally:
            conn.close()
    return _json(h, {"ok": False, "error": Tx("neznáma cesta")}, 404)
