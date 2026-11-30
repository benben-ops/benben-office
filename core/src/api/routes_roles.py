"""V6 F2 HTTP routy — roly, relevancia, notifikačná matica (mimo app.py kvôli limitu 800 riadkov).

handle_get/handle_post vracajú True ak cestu obslúžili; volajú sa AŽ PO overení prihlásenia.
  GET  /api/roles                 zoznam rolí + moje roly (+ pre admina: users, assignments)
  POST /api/roles/save|delete     admin: CRUD roly
  POST /api/roles/assign          admin: {user_id, role_ids[]}
  GET  /api/relevance?email_id=   owner: relevancia jedného mailu (rowid alebo Message-ID)
  GET  /api/notify_rules          moja matica (rola × udalosť × kanál, min_level)
  POST /api/notify_rules          {rules:[{role_id, event, channel, min_level, quiet_from, quiet_to}]} — len vlastné roly
Owner-scoping cez h._auth_user()["id"]; každý zápis → audit (actor "ui").
"""
import json
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import audit, relevance, roles, notify_matrix
from src.i18n import Tx


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def _is_admin(user):
    return (user or {}).get("role") == "admin"


def _roles_payload(conn, user):
    uid = user["id"]
    out = {"ok": True, "roles": roles.list_roles(conn), "my_roles": list(roles.role_ids_for_user(conn, uid)),
           "levels": list(relevance.LEVELS), "is_admin": _is_admin(user)}
    if _is_admin(user):
        out["users"] = [{"id": r["id"], "name": r["name"], "email": r["email"]}
                        for r in conn.execute("SELECT id, name, email FROM users ORDER BY id")]
        out["assignments"] = {str(k): v for k, v in roles.assignments(conn).items()}
    return out


def _rules_payload(conn, uid):
    return {"ok": True, "rules": notify_matrix.rules_for_user(conn, uid), "events": list(notify_matrix.EVENTS),
            "channels": list(notify_matrix.CHANNELS), "levels": list(relevance.LEVELS),
            "roles": list(roles.role_ids_for_user(conn, uid)),
            "include_summary": (db.get_setting(conn, "notify.include_summary", uid) or "0") == "1",
            "telegram_chat_id": notify_matrix.chat_id_for(conn, uid) or ""}


def handle_get(h, path):
    user = h._auth_user()
    uid = user["id"]
    if path == "/api/roles":
        conn = db.get_conn()
        try:
            return _json(h, _roles_payload(conn, user))
        finally:
            conn.close()
    if path == "/api/notify_rules":
        conn = db.get_conn()
        try:
            res = _rules_payload(conn, uid)
            conn.commit()   # rules_for_user dopĺňa chýbajúce defaulty
            return _json(h, res)
        finally:
            conn.close()
    if path == "/api/relevance":
        q = parse_qs(urlparse(h.path).query)
        eid = (q.get("email_id") or [""])[0].strip()
        if not eid:
            return _json(h, {"ok": False, "error": Tx("chýba email_id")}, 400)
        conn = db.get_conn()
        try:
            if eid.isdigit():   # rowid → Message-ID (owner-scoped)
                r = conn.execute("SELECT id FROM emails WHERE rowid=? AND user_id=?", (int(eid), uid)).fetchone()
            else:
                r = conn.execute("SELECT id FROM emails WHERE id=? AND user_id=?", (eid, uid)).fetchone()
            if not r:
                return _json(h, {"ok": False, "error": Tx("mail nenájdený")}, 404)
            return _json(h, {"ok": True, "email_id": r["id"], "relevance": relevance.for_email(conn, uid, r["id"]),
                             "roles": roles.roles_for_user(conn, uid)})
        finally:
            conn.close()
    return False


def handle_post(h, path, payload):
    if path not in ("/api/roles/save", "/api/roles/delete", "/api/roles/assign", "/api/notify_rules"):
        return False
    user = h._auth_user()
    uid = user["id"]
    payload = payload or {}
    conn = db.get_conn()
    try:
        if path.startswith("/api/roles/"):
            if not _is_admin(user):
                return _json(h, {"ok": False, "error": Tx("len admin")}, 403)
            op = path[len("/api/roles/"):]
            try:
                if op == "save":
                    row = roles.save_role(conn, payload.get("id"), payload.get("name"), payload.get("description"),
                                          payload.get("examples"))
                    audit.log(conn, uid, "ui", "role_save", row["id"], None, ok=True, detail=f"name={row['name']}")
                    conn.commit()
                    return _json(h, {"ok": True, "role": row, **_roles_payload(conn, user)})
                if op == "delete":
                    rid = (payload.get("id") or "").strip().lower()
                    n = roles.delete_role(conn, rid)
                    audit.log(conn, uid, "ui", "role_delete", rid, None, ok=bool(n), detail=f"deleted={n}")
                    conn.commit()
                    return _json(h, {"ok": bool(n), "deleted": n, **_roles_payload(conn, user)}, 200 if n else 404)
                if op == "assign":
                    target = int(payload.get("user_id") or 0)
                    added, removed = roles.assign(conn, target, payload.get("role_ids") or [])
                    for rid in added:
                        notify_matrix.ensure_defaults(conn, target, rid)
                    audit.log(conn, uid, "ui", "role_assign", f"user:{target}", None, ok=True,
                              detail=f"added={','.join(added) or '-'} removed={','.join(removed) or '-'}")
                    conn.commit()
                    return _json(h, {"ok": True, "added": added, "removed": removed, **_roles_payload(conn, user)})
            except (ValueError, TypeError) as e:
                return _json(h, {"ok": False, "error": str(e)}, 400)
            return False
        # POST /api/notify_rules — vlastná matica
        rules = payload.get("rules")
        if not isinstance(rules, list):
            return _json(h, {"ok": False, "error": Tx("chýba rules[]")}, 400)
        saved = []
        try:
            for r in rules:
                r = r or {}
                saved.append(notify_matrix.set_rule(conn, uid, (r.get("role_id") or "").strip().lower(), r.get("event"),
                                                    r.get("channel"), r.get("min_level"), r.get("quiet_from"), r.get("quiet_to")))
        except ValueError as e:
            conn.rollback()
            return _json(h, {"ok": False, "error": str(e)}, 400)
        if "include_summary" in payload:
            db.set_settings(conn, {"notify.include_summary": "1" if payload.get("include_summary") else "0"}, uid)
        audit.log(conn, uid, "ui", "notify_rules_set", f"user:{uid}", None, ok=True, detail=f"rules={len(saved)}")
        conn.commit()
        return _json(h, {"saved": saved, **_rules_payload(conn, uid)})
    finally:
        conn.close()
