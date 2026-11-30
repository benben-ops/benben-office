"""F2 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §6) HTTP routy hromadných akcií,
Späť a Auditu — mimo app.py (limit 800 riadkov; app.py má 2-riadkový hook pred actions_done).

handle_get / handle_post vracajú True, ak cestu obslúžili; volajú sa AŽ PO overení prihlásenia (owner = h._auth_user()).
  GET  /api/bulk/<id>                      stav hromadného behu (bulk_log) — UI po /api/run_status
  GET  /api/audit/recent?limit=50          Audit stránka: mutácie s príznakmi revertable/reverted_by
  GET  /api/tasks                          úlohy otvorené + hotové (email_rowid, ai_auto)
  POST /api/batch        {action, ids[], undo_of?, undo_target?{action,id}, aj_chranene?}  VŠETKY akcie (mark_read|mark_unread|flag|unflag|
                         archive|delete|restore|purge|done|undone) → actions_bulk.start (bulk_log + audit);
                         pôvodná vetva v app.py ostáva, ale už sa nevolá (ZERO CHANGE kódu).
  POST /api/audit/revert {id}              inverzia podľa audit riadku (403 cudzí)
  POST /api/case_action  {type:'action_status_bulk', ids, status, kind}  → cases_bulk (403 cudzie id)
  POST /api/task_action  {type:'bulk', op, ids}                          → tasks_bulk (403 cudzie id)
  POST /api/draft_action {action:'bulk_dismiss'|'bulk_send', ids}        → drafts_bulk (403 cudzie id)
Ostatné typy/akcie týchto ciest nechávajú False → app.py ako doteraz.
"""
import json
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import actions_bulk, audit_revert, cases_bulk, drafts_bulk, tasks_bulk
from src.i18n import Tx


def _json(h, obj, code=None):
    if code is None:
        code = obj.pop("code", 200) if isinstance(obj, dict) and not obj.get("ok", True) else 200
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def handle_get(h, path):
    uid = h._auth_user()["id"]
    if path.startswith("/api/bulk/"):
        bid = path.rsplit("/", 1)[-1]
        if not bid.isdigit():
            return _json(h, {"ok": False, "error": Tx("zlé id")}, 400)
        conn = db.get_conn()
        try:
            b = actions_bulk.get(conn, uid, int(bid))
        finally:
            conn.close()
        if not b:
            return _json(h, {"ok": False, "error": Tx("beh nenájdený")}, 404)
        return _json(h, {"ok": True, "bulk": b})
    if path == "/api/audit/recent":
        q = parse_qs(urlparse(h.path).query)
        try:
            limit = max(1, min(200, int(q.get("limit", ["50"])[0])))
        except ValueError:
            limit = 50
        conn = db.get_conn()
        try:
            return _json(h, {"ok": True, "items": audit_revert.recent(conn, uid, limit)})
        finally:
            conn.close()
    if path == "/api/tasks":
        conn = db.get_conn()
        try:
            return _json(h, tasks_bulk.list_all(conn, uid))
        finally:
            conn.close()
    return False


def handle_post(h, path, payload):
    uid = h._auth_user()["id"]
    payload = payload or {}
    if path == "/api/batch":
        action = payload.get("action")
        if action not in actions_bulk.MAIL_ACTIONS:
            return False
        ids = payload.get("ids") or []
        if not isinstance(ids, list):
            return _json(h, {"ok": False, "error": Tx("ids musí byť zoznam")}, 400)
        undo_of = payload.get("undo_of")
        ut = payload.get("undo_target")
        if not undo_of and isinstance(ut, dict) and ut.get("action") and ut.get("id") is not None:
            conn = db.get_conn()
            try:
                undo_of = actions_bulk.resolve_undo_target(conn, uid, str(ut["action"]), ut["id"])
            except (TypeError, ValueError):
                undo_of = None
            finally:
                conn.close()
        try:
            undo_of = int(undo_of) if undo_of else None
        except (TypeError, ValueError):
            undo_of = None
        res = actions_bulk.start(uid, action, ids, actor="ui", undo_of=undo_of,
                                 aj_chranene=payload.get("aj_chranene") is True)   # 25. 11. 2026: druhé potvrdenie „Zmazať aj chránené?“
        return _json(h, res)
    if path == "/api/audit/revert":
        return _json(h, audit_revert.revert(uid, payload.get("id"), actor="ui"))
    if path == "/api/case_action" and payload.get("type") == "action_status_bulk":
        return _json(h, cases_bulk.action_status_bulk(uid, payload.get("ids"), payload.get("status"),
                                                      kind=payload.get("kind"), note=payload.get("note")))
    if path == "/api/task_action" and payload.get("type") == "bulk":
        return _json(h, tasks_bulk.bulk(uid, payload.get("op"), payload.get("ids")))
    if path == "/api/draft_action" and payload.get("action") in ("bulk_dismiss", "bulk_send"):
        if payload.get("action") == "bulk_send":   # O5 (30. 11. 2026): hromadné odoslanie konceptov len človek v prehliadači; kľúč API posiela po jednom cez poistku
            from src.api import routes_v6b
            if routes_v6b.len_relacia(h):
                return True
        fn = drafts_bulk.bulk_dismiss if payload.get("action") == "bulk_dismiss" else drafts_bulk.bulk_send
        return _json(h, fn(uid, payload.get("ids")))
    return False
