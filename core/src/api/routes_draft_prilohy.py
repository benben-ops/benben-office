"""PUT /api/draft/upload?id=<návrh>&filename=<názov> — telo = súbor z počítača; pridá ho k navrhnutej odpovedi (18. 11. 2026).
Prihlásenie overuje volajúci (routes_msg.do_put); limit veľkosti = rovnaký ako pri prílohách Správ (msg.max_file_mb)."""
import json
from urllib.parse import urlparse, parse_qs, unquote

from src.store import db
from src.api import guards
from src.modules import messages, draft_prilohy
from src.i18n import Tx


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def handle_put(h, path):
    if path != "/api/draft/upload":
        return False
    if not guards.check_origin(h, path):
        return True
    q = {k: v[0] for k, v in parse_qs(urlparse(h.path).query).items()}
    length = int(h.headers.get("Content-Length", 0) or 0)
    conn = db.get_conn()
    try:
        limit = messages.max_file_bytes(conn)
    finally:
        conn.close()
    if length <= 0 or length > limit:
        return _json(h, {"ok": False, "error": Tx("súbor chýba alebo presahuje {limit // (1024 * 1024)} MB", **{"limit // (1024 * 1024)": limit // (1024 * 1024)})}, 413)
    data = h.rfile.read(length)
    return _json(h, draft_prilohy.nahraj(h._auth_user()["id"], q.get("id") or "", unquote(q.get("filename") or ""), data))
