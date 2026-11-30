"""Menu Komunikácia v1 — M4 (16. 11. 2026, plans/plan-menu-komunikacia-v1-2026-11-16.md): príloha odpovede z archívu Ekonomiky.

Spec prílohy `{"dok": "<id dokladu>", "n": <poradie súboru, predvolene 1>}` (actions._collect_attach_files, akcia send_reply).
Archív = projekt office-economy (app/archiv.py): register `<koreň>/data/archiv.db` (tabuľky dokumenty, dokumenty_subory),
súbory `<koreň>/archiv/<cesta>`. Číta sa LEN na čítanie (SQLite mode=ro), bez importu kódu ekonomiky — v6 beží aj bez nej.
Koreň: nastavenie `archiv.root` (settings usera 1); prázdne = susedný projekt `<work_dir>/office-economy` (rovnaký vzor ako
automatizacia.EKONOMIKA_DB). Ak koreň alebo register neexistuje → ValueError s dôvodom (žiadny tichý fallback).
Bezpečnosť: len účet typu správca; len doklady so stavom 'aktivny'; cesta súboru overená realpath voči `<koreň>/archiv`.
"""
import mimetypes
import os
import sqlite3

from src.store import db
from src.modules import dokumenty
from src.i18n import Tx

ROOT_KEY = dokumenty.ROOT_KEY
PROJEKT = db.APP_DEFAULTS.get(dokumenty.PROJEKT_KEY) or ""   # názov susedného projektu (predvolený koreň, ak archiv.root nie je nastavené)


def root(conn):
    """Koreň archívu alebo ValueError (chýba register alebo zložka súborov). Určenie koreňa je na jednom mieste
    (dokumenty.koren_info, 18. 11. 2026): nastavenie archiv.root → susedný projekt → vlastný archív jadra; tu sa nič nezakladá."""
    r, zdroj = dokumenty.koren_info(conn)
    if not os.path.isfile(os.path.join(r, "data", "archiv.db")) or not os.path.isdir(os.path.join(r, "archiv")):
        raise ValueError(Tx("archív dokladov nie je dostupný ({1} — chýba data/archiv.db alebo zložka archiv)", **{"1": Tx('nastavenie ') + ROOT_KEY if zdroj == 'nastavenie' else Tx('projekt ') + PROJEKT}))
    return os.path.realpath(r)


def subor(conn, user_id, dok_id, n=1):
    """→ {"path", "filename", "mime_type"} súboru č. n dokladu dok_id; ValueError s dôvodom, ak sa priložiť nedá.
    Len pre účet typu správca (archív obsahuje podklady všetkých firiem — bežný používateľ ho cez poštu prikladať nesmie)."""
    u = conn.execute("SELECT role FROM users WHERE id=?", (int(user_id),)).fetchone()
    if not (u and (u["role"] or "") == "admin"):
        raise ValueError(Tx("prílohy z archívu smie prikladať len správca"))
    did = str(dok_id or "").strip()
    try:
        n = int(n or 1)
    except (TypeError, ValueError):
        raise ValueError(Tx("n (poradie súboru dokladu) musí byť číslo"))
    if not did or len(did) > 40 or not did.replace("-", "").replace("_", "").isalnum():
        raise ValueError(Tx("neplatné id dokladu archívu"))
    r = root(conn)
    adb = sqlite3.connect("file:" + os.path.join(r, "data", "archiv.db") + "?mode=ro", uri=True, timeout=5)
    adb.row_factory = sqlite3.Row
    try:
        d = adb.execute("SELECT stav, nazov FROM dokumenty WHERE id=?", (did,)).fetchone()
        if not d:
            raise ValueError(Tx("doklad {did} v archíve neexistuje", did=did))
        if (d["stav"] or "") != "aktivny":
            raise ValueError(Tx("doklad {did} nie je aktívny (stav {1})", did=did, **{"1": d['stav'] or '-'}))
        f = adb.execute("SELECT cesta, nazov, mime FROM dokumenty_subory WHERE dok_id=? AND poradie=?", (did, n)).fetchone()
    except sqlite3.Error as e:
        raise ValueError(Tx("register archívu sa nedá čítať ({type(e).__name__})", **{"type(e).__name__": type(e).__name__}))
    finally:
        adb.close()
    if not f:
        raise ValueError(Tx("doklad {did} nemá súbor č. {n}", did=did, n=n))
    base = os.path.join(r, "archiv")
    real = os.path.realpath(os.path.join(base, f["cesta"] or ""))
    if not real.startswith(base + os.sep) or not os.path.isfile(real):
        raise ValueError(Tx("súbor dokladu {did} č. {n} nie je na disku", did=did, n=n))
    name = f["nazov"] or os.path.basename(real)
    return {"path": real, "filename": name, "mime_type": f["mime"] or mimetypes.guess_type(name)[0] or "application/octet-stream"}
