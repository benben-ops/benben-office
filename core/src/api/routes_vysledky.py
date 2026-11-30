"""Modul Výsledky (20. 11. 2026, src/modules/vysledky.py). Len pre prihláseného s prideleným modulom `vysledky` (inak 403).
  GET /api/vysledky?pohlad=moje|system&obdobie=7|30|90
      moje (predvolené)  výsledky prihláseného používateľa
      system             výsledky celej inštalácie – len správca (iný účet 403)
Číslo používateľa sa berie VÝHRADNE z prihlásenej relácie; žiadny parametr požiadavky ho nevie zmeniť. Odpoveď = kľúče ukazovateľov,
dni a čísla. Prihlásenie a pôvod požiadavky overuje volajúci (app.py)."""
import json
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import auth, vysledky, vysledky_dennik
from src.i18n import Tx

KEY = "vysledky"
PATH = "/api/vysledky"
PATH_DENNIK = "/api/vysledky/dennik"   # 27. 11. 2026: Denník automatizácií – ?pohlad=moje|system [&den=RRRR-MM-DD | &pred=RRRR-MM-DD&pocet=N]


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def handle_get(h, path):
    if path not in (PATH, PATH_DENNIK):
        return False
    conn = db.get_conn()
    try:
        uid = h._auth_user()["id"]
        if not auth.has_module(conn, uid, KEY):
            return _json(h, {"ok": False, "error": Tx("modul Výsledky nie je pridelený")}, 403)
        q = {k: v[0] for k, v in parse_qs(urlparse(h.path).query).items()}
        try:
            if path == PATH_DENNIK:   # bez `den` = zbalené riadky dní; s `den` = obsah jedného dňa
                pohlad = q.get("pohlad") or vysledky.MOJE
                if q.get("den"):
                    return _json(h, vysledky_dennik.den(conn, int(uid), pohlad, q["den"]))
                return _json(h, vysledky_dennik.dni(conn, int(uid), pohlad, q.get("pocet") or vysledky_dennik.POCET_DNI, q.get("pred")))
            return _json(h, vysledky.prehlad(conn, int(uid), q.get("pohlad") or vysledky.MOJE, q.get("obdobie") or vysledky.OBDOBIA[0]))
        except vysledky.BezOpravnenia as e:
            return _json(h, {"ok": False, "error": str(e)}, 403)
        except ValueError as e:
            return _json(h, {"ok": False, "error": str(e)}, 400)
    finally:
        conn.close()
