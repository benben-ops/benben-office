"""Modul Projekty (19. 11. 2026, src/modules/projekty.py + projekty_zapis.py). Všetko len pre prihláseného s prideleným modulom
`projekty` (inak 403). Číta každý, komu je modul pridelený; zapisuje len správca (iný 403).
  GET  /api/projekty?stav=              zoznam projektov z registra zo súboru aj z vlastnej evidencie (stav: kľúč stavu | vsetky;
                                        predvolene všetky), filtre s počtami, stav zdrojov, veta o centrále, odkaz na podrobný panel
  GET  /api/projekty/<kľúč>?zdroj=      detail projektu (zdroj: register | vlastny; bez neho prvý nájdený)
  POST /api/projekty {action: pridaj | uprav | archivuj | obnov, kluc, …}   len vlastná evidencia; každý zápis → audit
Prihlásenie a pôvod požiadavky overuje volajúci (app.py)."""
import json
from urllib.parse import urlparse, parse_qs, unquote

from src.store import db
from src.modules import auth, projekty, projekty_zapis
from src.i18n import Tx

KEY = "projekty"
PATH = "/api/projekty"


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def _prideleny(h, conn):
    """→ id prihláseného s prideleným modulom, alebo None po odoslaní 403."""
    uid = h._auth_user()["id"]
    if not auth.has_module(conn, uid, KEY):
        _json(h, {"ok": False, "error": Tx("modul Projekty nie je pridelený")}, 403)
        return None
    return uid


def handle_get(h, path):
    if not (path == PATH or path.startswith(PATH + "/")):
        return False
    conn = db.get_conn()
    try:
        uid = _prideleny(h, conn)
        if uid is None:
            return True
        q = {k: v[0] for k, v in parse_qs(urlparse(h.path).query).items()}
        if path == PATH:
            try:
                return _json(h, projekty.prehlad(conn, uid, q.get("stav", "")))
            except ValueError as e:
                return _json(h, {"ok": False, "error": str(e)}, 400)
        d = projekty.detail(conn, uid, unquote(path[len(PATH) + 1:]), q.get("zdroj", ""))
        if not d:
            return _json(h, {"ok": False, "error": Tx("projekt neexistuje")}, 404)
        return _json(h, {"ok": True, "projekt": d})
    finally:
        conn.close()


def handle_post(h, path, payload):
    if path != PATH:
        return False
    p = payload if isinstance(payload, dict) else {}
    conn = db.get_conn()
    try:
        uid = _prideleny(h, conn)
        if uid is None:
            return True
        try:
            out = projekty_zapis.akcia(conn, uid, str(p.get("action") or ""), p)
            conn.commit()
            return _json(h, out)
        except projekty_zapis.BezOpravnenia as e:
            conn.rollback()
            return _json(h, {"ok": False, "error": str(e)}, 403)
        except ValueError as e:
            conn.rollback()
            return _json(h, {"ok": False, "error": str(e)}, 400)
    finally:
        conn.close()
