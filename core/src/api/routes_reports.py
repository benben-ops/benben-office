"""Ranný súhrn (6. 11. 2026) — HTTP routy stránky Hlásenia
a náhľadu, mimo app.py (hook 2 + 2 riadky v do_GET / do_POST po overení prihlásenia).

  GET  /api/reports/overview                 sekcie (režim report.<kluc>, posledný stav, čaká na údaje), nastavenia, odkaz, chyby nastavenia sekcií
  GET  /api/reports/preview?weekly=0|1       kontroly služby + compose() → text správy (nič neposiela, nič neloguje)
  GET  /api/reports/history?days=30          reports_log (odoslané/neúspešné správy)
  POST /api/reports/send {weekly?: bool}     pošle teraz cez notify.send_telegram (HTML); OFFICE_AI_NOTIFY=0 → neodošle
25. 11. 2026: všetky adresy /api/reports/* (GET aj POST) len správca – nesprávca dostane 403 (súhrn obsahuje stav stroja, diskov, záloh).
Nastavenia report.* idú cez existujúci POST /api/settings (data-set v UI; prefix report. je v auth.admin_keys → len admin).
"""
import json
import time
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import users_admin
from src.modules import reports
from src.i18n import Tx


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def handle_get(h, path):
    if not path.startswith("/api/reports/"):
        return False
    actor = h._auth_user()
    if not users_admin._is_admin(actor):
        return _json(h, {"ok": False, "error": "forbidden"}, 403)
    uid = actor["id"]
    q = parse_qs(urlparse(h.path).query)
    conn = db.get_conn()
    try:
        if path == "/api/reports/overview":
            return _json(h, {"ok": True, **reports.overview(conn, uid)})
        if path == "/api/reports/preview":
            weekly = (q.get("weekly", ["0"])[0] or "0") == "1"
            text, kind = reports.build(conn, uid, time.time(), weekly=weekly)
            return _json(h, {"ok": True, "kind": kind, "text": text, "length": len(text), "limit": reports.LIMIT})
        if path == "/api/reports/history":
            try:
                days = max(1, min(365, int(q.get("days", ["30"])[0])))
            except ValueError:
                days = 30
            return _json(h, {"ok": True, "rows": reports.history(conn, days)})
        return _json(h, {"ok": False, "error": Tx("neznáma cesta")}, 404)
    finally:
        conn.close()


def handle_post(h, path, payload):
    if not path.startswith("/api/reports/"):
        return False
    actor = h._auth_user()
    if not users_admin._is_admin(actor):
        return _json(h, {"ok": False, "error": "forbidden"}, 403)
    if path != "/api/reports/send":
        return False
    payload = payload or {}
    weekly = payload.get("weekly")
    conn = db.get_conn()
    try:
        res = reports.send_now(conn, actor["id"], time.time(), weekly=(bool(weekly) if weekly is not None else None))
        return _json(h, res, 200 if res["ok"] else 409)
    finally:
        conn.close()
