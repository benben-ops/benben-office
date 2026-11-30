"""Hľadanie vo všetkých priečinkoch (25. 11. 2026) – HTTP routa, mimo app.py (limit 800 riadkov). Logika: src/modules/hladanie.py.
  GET /api/hladaj?q=<text>                         všetky sekcie (Doručené · Čaká sa na odpoveď · Navrhnuté odpovede · Odoslaná pošta ·
                                                   Správy · Archív · Kôš), v každej najviac 50 najnovších + celkový počet
  GET /api/hladaj?q=<text>&sekcia=<kľúč>&od=<n>    „zobraziť ďalšie“ jednej sekcie
Len čítanie, len položky prihláseného používateľa. Volá sa až po overení prihlásenia."""
import json
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import hladanie
from src.i18n import Tx


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def handle_get(h, path):
    if path != "/api/hladaj":
        return False
    q = {k: v[0] for k, v in parse_qs(urlparse(h.path).query).items()}
    sekcia = q.get("sekcia") or None
    if sekcia and sekcia not in hladanie.SEKCIE:
        return _json(h, {"ok": False, "error": Tx("neznáma sekcia hľadania")}, 400)
    try:
        od = int(q.get("od") or 0)
        limit = int(q.get("limit") or hladanie.LIMIT)
    except ValueError:
        return _json(h, {"ok": False, "error": Tx("neplatné číslo v hľadaní")}, 400)
    conn = db.get_conn()
    try:
        return _json(h, hladanie.hladaj(conn, h._auth_user()["id"], q.get("q") or "", sekcia, od, limit))
    finally:
        conn.close()
