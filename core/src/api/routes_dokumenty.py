"""Modul Dokumenty (18. 11. 2026, src/modules/dokumenty.py + dokumenty_zapis.py) — archív dokladov. Všetko len pre prihláseného
s prideleným modulom `dokumenty` (inak 403); meniť existujúci doklad smie len správca alebo jeho autor.
  GET  /api/dokumenty?q&firma&rok&typ&vyziadal&stav     zoznam (stav: aktivny | archivovany | vsetky; predvolene aktivny)
  GET  /api/dokumenty/facety?stav                       hodnoty filtrov s počtami + firmy, typy, osoby
  GET  /api/dokumenty/<id>                              detail: údaje, súbory, poznámky, smie_zapisovat
  GET  /api/dok/<id>/<n>[?nahlad=1]                     súbor (obrázky a PDF v okne, ostatné na stiahnutie) / textový náhľad
  POST /api/dokumenty {action: pridaj | poznamka | uprav, …}
  PUT  /api/dokumenty/upload?id=<doklad>&filename=<názov>   telo = súbor (najviac 25 MB) → pridá ho k dokladu
Prihlásenie overuje volajúci (app.py, routes_msg.do_put). Každý zápis → audit (dok_pridaj, dok_poznamka, dok_uprav, dok_subor)."""
import json
import re
from urllib.parse import urlparse, parse_qs, quote

from src.store import db
from src.api import guards
from src.modules import auth, dokumenty, dokumenty_zapis
from src.i18n import Tx

KEY = "dokumenty"
PATH = "/api/dokumenty"
SUBOR_PREFIX = "/api/dok/"
UPLOAD_PATH = PATH + "/upload"
V_OKNE = ("image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf")   # ostatné typy sa ponúknu na stiahnutie


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def _q(h):
    return {k: v[0] for k, v in parse_qs(urlparse(h.path).query).items()}


def _gate(h, conn):
    """→ používateľ (id, email, name, role) s prideleným modulom, alebo None po odoslaní 403."""
    uid = h._auth_user()["id"]
    if not auth.has_module(conn, uid, KEY):
        _json(h, {"ok": False, "error": Tx("modul Dokumenty nie je pridelený")}, 403)
        return None
    return dokumenty_zapis.pouzivatel(conn, uid)


def _subor(h, k, path):
    parts = path[len(SUBOR_PREFIX):].split("/")
    info = dokumenty.file_path(k, parts[0], parts[1]) if len(parts) == 2 and dokumenty.ID_RE.fullmatch(parts[0]) and parts[1].isdigit() else None
    if not info:
        return _json(h, {"ok": False, "error": Tx("nenájdené")}, 404)
    if _q(h).get("nahlad"):
        return _json(h, dokumenty.nahlad_suboru(info))
    with open(info["path"], "rb") as f:
        data = f.read()
    ctype = info["mime"] or "application/octet-stream"
    ascii_nazov = re.sub(r'[^A-Za-z0-9._ ()-]', "_", info["filename"]) or "subor"
    disp = "inline" if ctype in V_OKNE else "attachment"
    h._send(data, ctype, extra_headers=[
        ("Content-Disposition", f"{disp}; filename=\"{ascii_nazov}\"; filename*=UTF-8''{quote(info['filename'])}"),
        ("X-Content-Type-Options", "nosniff")])
    return True


def handle_get(h, path):
    if not (path == PATH or path.startswith(PATH + "/") or path.startswith(SUBOR_PREFIX)):
        return False
    conn = db.get_conn()
    try:
        user = _gate(h, conn)
        if user is None:
            return True
        try:
            k = dokumenty.koren(conn)
            if path.startswith(SUBOR_PREFIX):
                return _subor(h, k, path)
            q = _q(h)
            if path == PATH:
                return _json(h, {"ok": True, "dokumenty": dokumenty.list_docs(k, q.get("q", ""), q.get("firma", ""), q.get("rok", ""), q.get("typ", ""),
                                                                              q.get("vyziadal", ""), q.get("stav") or "aktivny")})
            if path == PATH + "/facety":
                return _json(h, {"ok": True, "facety": dokumenty.facets(k, conn, q.get("stav") or "aktivny"),
                                 "ja": dokumenty_zapis.kto(user), "spravca": dokumenty_zapis.je_spravca(user)})
            did = path[len(PATH) + 1:]
            d = dokumenty.get(k, did) if dokumenty.ID_RE.fullmatch(did) else None
            if not d:
                return _json(h, {"ok": False, "error": Tx("dokument neexistuje")}, 404)
            return _json(h, {"ok": True, "dokument": d | {"smie_zapisovat": dokumenty_zapis.smie_zapisovat(user, d)}})
        except ValueError as e:
            return _json(h, {"ok": False, "error": str(e)}, 400)
    finally:
        conn.close()


def _zapis(h, conn, fn):
    """Spoločné ošetrenie zápisu: commit auditu po úspechu; chybný vstup 400, bez oprávnenia 403."""
    try:
        out = fn()
        conn.commit()
        return _json(h, out)
    except dokumenty_zapis.BezOpravnenia as e:
        conn.rollback()
        return _json(h, {"ok": False, "error": str(e)}, 403)
    except ValueError as e:
        conn.rollback()
        return _json(h, {"ok": False, "error": str(e)}, 400)


def handle_post(h, path, payload):
    if path != PATH:
        return False
    p = payload if isinstance(payload, dict) else {}
    conn = db.get_conn()
    try:
        user = _gate(h, conn)
        if user is None:
            return True
        return _zapis(h, conn, lambda: dokumenty_zapis.akcia(conn, user["id"], str(p.get("action") or ""), p))
    finally:
        conn.close()


def handle_put(h, path):
    if path != UPLOAD_PATH:
        return False
    if not guards.check_origin(h, path):
        return True
    q = _q(h)
    length = int(h.headers.get("Content-Length", 0) or 0)
    conn = db.get_conn()
    try:
        user = _gate(h, conn)
        if user is None:
            return True
        if length <= 0 or length > dokumenty_zapis.UPLOAD_MAX:
            return _json(h, {"ok": False, "error": Tx("súbor chýba alebo presahuje {dokumenty_zapis.UPLOAD_MAX // 1048576} MB", **{"dokumenty_zapis.UPLOAD_MAX // 1048576": dokumenty_zapis.UPLOAD_MAX // 1048576})}, 413)
        data = h.rfile.read(length)
        return _zapis(h, conn, lambda: dokumenty_zapis.nahraj(conn, user["id"], q.get("id") or "", q.get("filename") or "", data))
    finally:
        conn.close()
