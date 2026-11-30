"""Jazyk obrazovky (krok 0 jazykovej vrstvy, 22. 11. 2026; jadro: src/i18n/__init__.py, obrazovka: ui/assets/i18n.js).

  nastav(h)       na začiatku každej požiadavky: jazyk vlákna = cookie „lang“ zariadenia → jazyk účtu → jazyk inštalácie → sk
                  (vyhodnotí sa až pri prvom preklade; požiadavka s API kľúčom jazyk účtu nepreberá – nástroje dostávajú jazyk inštalácie)
  html(h, data)   stránka .html so značkou <script src="/assets/i18n.js" data-oblasti="…">: služba do značky doplní jazyk požiadavky
                  a zoznam jazykov (podľa toho obrazovka vie, že služba jazyky pozná, a ukáže prepínač); pre iný jazyk než slovenčinu
                  za ňu vloží značku slovníka a zmení <html lang>. Staršia služba stránku neupraví → obrazovka ostane slovenská.
  GET  /i18n/<jazyk>.<odtlačok>.js?o=<oblasti>    slovník obrazovky (verejný – treba ho už na prihlasovacej obrazovke). Adresa nesie
                  jazyk aj odtlačok verzie slovníka, preto si ju prehliadač smie pamätať natrvalo; zmena slovníka = nová adresa.
  POST /api/i18n/jazyk {"lang": "en"}             jazyk prihláseného účtu (nastavenie ui.language používateľa)
"""
import json
import re

from src import i18n
from src.store import db

ZNACKA = re.compile(rb'<script src="/assets/i18n\.js"([^>]*)></script>')
OBLASTI = re.compile(r"^[a-z0-9_]+\*?(,[a-z0-9_]+\*?)*$")
ADRESA = re.compile(r"^/i18n/([a-z]{2})\.([0-9a-f]{6,40})\.js$")
PATH_JAZYK = "/api/i18n/jazyk"


def _jazyk_uctu(h):
    if (h.headers.get("Authorization", "") or "").startswith("Bearer "):
        return None
    u = h._auth_user() if h._cookie("sid") else None
    if not u:
        return None
    conn = db.get_conn()
    try:
        return (db.get_setting(conn, i18n.KLUC_NASTAVENIA, u["id"]) or "").strip().lower()
    finally:
        conn.close()


def nastav(h):
    i18n.nastav_jazyk(i18n.z_poziadavky(h._cookie("lang"), lambda: _jazyk_uctu(h)))


def html(h, data):
    m = ZNACKA.search(data)
    if not m:
        return data
    kod = i18n.jazyk()
    nova = b'<script src="/assets/i18n.js"%s data-lang="%s" data-jazyky="%s"></script>' % (m.group(1), kod.encode(), ",".join(i18n.JAZYKY).encode())
    if kod != i18n.ZDROJOVY:
        ob = re.search(rb'data-oblasti="([^"]*)"', m.group(1))
        oblasti = ob.group(1).decode("ascii", "replace") if ob else ""
        if OBLASTI.match(oblasti):
            nova += b'<script src="/i18n/%s.%s.js?o=%s"></script>' % (kod.encode(), i18n.odtlacok(kod).encode(), oblasti.encode())
        data = data.replace(b'<html lang="%s">' % i18n.ZDROJOVY.encode(), b'<html lang="%s">' % kod.encode(), 1)
        m = ZNACKA.search(data)
    return data[:m.start()] + nova + data[m.end():]


def handle_get(h, path):
    """Slovník obrazovky. True = odpoveď odoslaná."""
    m = ADRESA.match(path)
    if not m:
        return False
    kod = m.group(1)
    oblasti = (h.path.split("?o=", 1) + [""])[1].split("&")[0]
    if kod not in i18n.JAZYKY or kod == i18n.ZDROJOVY or not OBLASTI.match(oblasti):
        h._send("404", code=404)
        return True
    vzory = [v for v in oblasti.split(",") if v.startswith(i18n.OBLAST_OBRAZOVKY)]
    telo = "I18N.slovnik(%s,%s);\n" % (json.dumps(kod), json.dumps(i18n.pre_obrazovku(kod, vzory), ensure_ascii=False, separators=(",", ":")))
    data = telo.encode("utf-8")
    h.send_response(200)
    h.send_header("Content-Type", "application/javascript; charset=utf-8")
    h.send_header("Content-Length", str(len(data)))
    # adresa so starým odtlačkom (stránka načítaná pred zmenou slovníka) dostane platný slovník, ale prehliadač si ho nezapamätá
    h.send_header("Cache-Control", "public, max-age=31536000, immutable" if m.group(2) == i18n.odtlacok(kod) else "no-store")
    for k, v in h._sec_headers():
        h.send_header(k, v)
    h.end_headers()
    h.wfile.write(data)
    return True


def handle_post(h, path, payload):
    if path != PATH_JAZYK:
        return False
    kod = str((payload if isinstance(payload, dict) else {}).get("lang") or "").strip().lower()
    if kod not in i18n.JAZYKY:
        h._send(json.dumps({"ok": False, "error": "lang"}), "application/json; charset=utf-8", code=400)
        return True
    conn = db.get_conn()
    try:
        db.set_settings(conn, {i18n.KLUC_NASTAVENIA: kod}, h._auth_user()["id"])
        conn.commit()
    finally:
        conn.close()
    h._send(json.dumps({"ok": True, "lang": kod}), "application/json; charset=utf-8")
    return True
