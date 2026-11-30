"""Portál (18. 11. 2026, src/modules/portal.py):
  GET  /api/portal                 dlaždice prihláseného používateľa + jeho úvodná stránka
  POST /api/portal {"uvod": id}    úvodná stránka po prihlásení (id dlaždice časti alebo modulu; prázdne = Portál) → nový prehľad"""
import json

from src.store import db
from src.modules import portal

PATH = "/api/portal"


def handle_get(h, path):
    if path != PATH:
        return False
    conn = db.get_conn()
    try:
        out = portal.prehlad(conn, h._auth_user()["id"])
    finally:
        conn.close()
    h._send(json.dumps(out, ensure_ascii=False), "application/json; charset=utf-8")
    return True


def handle_post(h, path, payload):
    if path != PATH:
        return False
    p = payload if isinstance(payload, dict) else {}
    conn = db.get_conn()
    try:
        try:
            out = portal.nastav_uvod(conn, h._auth_user()["id"], p.get("uvod"))
            conn.commit()
        except ValueError as e:
            conn.rollback()
            h._send(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False), "application/json; charset=utf-8", code=400)
            return True
    finally:
        conn.close()
    h._send(json.dumps(out, ensure_ascii=False), "application/json; charset=utf-8")
    return True
