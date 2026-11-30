"""V6 HTTP routy (F0) — držané mimo app.py, aby nerástol nad 800 riadkov.

handle_get/handle_post vracajú True, ak cestu obslúžili. Volajú sa AŽ PO overení prihlásenia
(owner-scoping cez h._auth_user()["id"]).
"""
import json
import threading
import time
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import audit, pending, povod

DISMISS_DEFAULT_DAYS = 30


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)


def handle_get(h, path):
    uid = h._auth_user()["id"]
    if path == "/api/pending_writes":          # „Nedoručené zmeny" (F0.2)
        conn = db.get_conn()
        try:
            _json(h, {"ok": True, "count": pending.count(conn, uid), "items": pending.list_pending(conn, uid)})
        finally:
            conn.close()
        return True
    if path == "/api/audit":                   # posledné mutácie schránky (F0.4)
        q = parse_qs(urlparse(h.path).query)
        try:
            limit = max(1, min(500, int(q.get("limit", ["50"])[0])))
        except ValueError:
            limit = 50
        conn = db.get_conn()
        try:
            _json(h, {"ok": True, "items": audit.recent(conn, uid, limit)})
        finally:
            conn.close()
        return True
    return False


def handle_post(h, path, payload):
    uid = h._auth_user()["id"]
    if path == "/api/pending_retry":           # manuálne „skúsiť znova" (inak scheduler každých 5 min)
        threading.Thread(target=povod.bez(pending.retry_all), kwargs={"now": None, "actor": "ui"}, daemon=True).start()   # 23. 11. 2026: opakovanie zápisov robí služba – bez značky pôvodu
        _json(h, {"ok": True, "started": True})
        return True
    if path == "/api/proposals_dismiss_old":   # „Zahodiť staré návrhy (> N dní)" (F0.6)
        try:
            days = int(payload.get("days", DISMISS_DEFAULT_DAYS))
        except (TypeError, ValueError):
            days = DISMISS_DEFAULT_DAYS
        days = max(1, min(3650, days))
        cutoff = int(time.time()) - days * 86400
        conn = db.get_conn()
        try:
            cur = conn.execute(
                "UPDATE mail_proposals SET status='dismissed', decided_ts=? "
                "WHERE user_id=? AND status='pending' AND COALESCE(created_ts, 0) < ?",
                (int(time.time()), uid, cutoff))
            audit.log(conn, uid, "ui", "proposals_dismiss_old", f">{days}d", None, ok=True,
                      detail=f"dismissed={cur.rowcount}")
            conn.commit()
            _json(h, {"ok": True, "dismissed": cur.rowcount, "days": days})
        finally:
            conn.close()
        return True
    return False
