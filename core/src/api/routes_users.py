"""F22 (8. 11. 2026) HTTP routy — správa používateľov (admin), mimo app.py kvôli limitu riadkov.

handle_get/handle_post vracajú True ak cestu obslúžili; volajú sa AŽ PO overení prihlásenia.
  GET  /api/admin/users          admin: zoznam používateľov + počty (účty, maily, moduly)
  POST /api/admin/users/delete   admin: {user_id} → zmaže používateľa + účty/heslá (pošta ostáva)
Bearer tokeny: cesty sú v routes_v6b.TOKEN_NEVER (len prihlásená session).
"""
import json

from src.store import db
from src.modules import users_admin


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def handle_get(h, path):
    if path != "/api/admin/users":
        return False
    actor = h._auth_user()
    if not users_admin._is_admin(actor):
        return _json(h, {"ok": False, "error": "forbidden"}, 403)
    conn = db.get_conn()
    try:
        return _json(h, {"ok": True, "users": users_admin.list_users(conn), "me": int(actor["id"])})
    finally:
        conn.close()


def handle_post(h, path, payload):
    if path != "/api/admin/users/delete":
        return False
    actor = h._auth_user()
    if not users_admin._is_admin(actor):
        return _json(h, {"ok": False, "error": "forbidden"}, 403)
    conn = db.get_conn()
    try:
        res = users_admin.delete_user(conn, actor, (payload or {}).get("user_id"))
    finally:
        conn.close()
    return _json(h, res, 200 if res.get("ok") else 400)
