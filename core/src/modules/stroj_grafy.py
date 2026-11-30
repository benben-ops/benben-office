"""Hardvér a systém – rady čísel pre malé grafy za 14 a 90 dní (20. 11. 2026, krok 13 plánu v2, časť D „Menšie“).

Len štandardná knižnica, bez databázy a bez siete. Číta LEN denné súbory skenu (skeny/sken-RRRR-MM-DD.json) a nič nezapisuje.
Obrazovke posiela len dátumy a rady čísel; kreslí ich spoločné kreslenie grafov ui/grafy.js (plná verzia aj mobil).

Tri rady, jeden údaj na deň (deň bez skenu alebo bez údaja = None – graf ho nekreslí):
  volne_gb    voľné miesto v GB – z meraných diskov ten, na ktorom je ho najmenej (ako karta „História“)
  pamat_pct   dostupná pamäť v %
  zataz       zaťaženie za 15 minút na jadro
Okno sa ukáže, keď je v ňom aspoň MIN_BODOV dní so skenom; dlhšie okno navyše až vtedy, keď denné súbory siahajú ďalej než
kratšie okno (inak by ukazovalo to isté). Inak má okno vetu „Zatiaľ málo údajov …“ – nikdy prázdny graf. Rad, ktorý má v okne
menej než MIN_BODOV údajov, je None (obrazovka napíše „zatiaľ málo údajov“).

  rady(priecinok, teraz)   → {popisy: [{kluc, nazov, jednotka}], okna: [{dni, datumy, merani, veta | None, rady: {kluc: [..] | None}}]}"""
import datetime
import os
import re
from src.i18n import Tx, Txn, Tx_

OKNA = (14, 90)          # HARDCODED (plán v2, časť D „Menšie“): grafy za 14 a 90 dní
MIN_BODOV = 3            # HARDCODED: menej dní so skenom (alebo údajov radu) v okne = „zatiaľ málo údajov“
SUBOR_MAX = 2 * 1024 * 1024   # HARDCODED: väčší denný súbor skenu sa nečíta
GB = 1024 ** 3
POPISY = [{"kluc": "volne_gb", "nazov": Tx_("Voľné miesto na disku"), "jednotka": "GB"}, {"kluc": "pamat_pct", "nazov": Tx_("Dostupná pamäť"), "jednotka": "%"},
          {"kluc": "zataz", "nazov": Tx_("Zaťaženie na jadro (15 min)"), "jednotka": ""}]
DEN_RE = re.compile(r"^sken-(\d{4}-\d{2}-\d{2})\.json$")


def _cislo(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None


def _den(d):
    """Tri údaje z jedného denného súboru skenu. → {volne_gb, pamat_pct, zataz}; čo sken nemá, je None."""
    u, p = d.get("ulozisko"), d.get("pamat")
    volne = [b["volne"] for b in (u.get("body") if isinstance(u, dict) else None) or [] if isinstance(b, dict) and _cislo(b.get("volne")) is not None]
    p = p if isinstance(p, dict) else {}
    return {"volne_gb": round(min(volne) / GB, 1) if volne else None, "pamat_pct": _cislo(p.get("dostupna_pct")), "zataz": _cislo(p.get("zataz15_na_jadro"))}


def _dni_slovo(n):
    return Txn(n, "deň" if n == 1 else "dni" if 2 <= n <= 4 else "dní")


def _rady(priecinok, teraz):
    from src.modules import stroj_stav
    dnes, skeny = datetime.date.fromtimestamp(teraz), os.path.join(priecinok or "", "skeny")
    mena = {m.group(1) for m in (DEN_RE.match(x) for x in (os.listdir(skeny) if priecinok and os.path.isdir(skeny) else [])) if m}
    datumy, merania = [(dnes - datetime.timedelta(days=i)).isoformat() for i in range(max(OKNA) - 1, -1, -1)], {}
    for den in datumy:
        cesta = os.path.join(skeny, "sken-%s.json" % den)
        d = stroj_stav._json(cesta) if den in mena and os.path.getsize(cesta) <= SUBOR_MAX else None
        if isinstance(d, dict):
            merania[den] = _den(d)
    okna, kratsie = [], 0
    for dni in OKNA:
        okno = datumy[-dni:]
        n, starsie = sum(1 for x in okno if x in merania), any(x in merania for x in okno[:len(okno) - kratsie]) if kratsie else True
        o = {"dni": dni, "datumy": okno, "merani": n, "veta": None, "rady": None}
        if n < MIN_BODOV:
            o["veta"] = Tx("Zatiaľ málo údajov – graf za %d dní potrebuje aspoň %d dni so skenom, zatiaľ %s.") % (dni, MIN_BODOV, Tx("nie je žiadny") if not n else Txn(n, "je %d" if n == 1 else "sú %d") % n)
        elif not starsie:
            o["veta"] = Tx("Zatiaľ málo údajov – denné skeny nesiahajú ďalej než %d %s dozadu; graf za %d dní by ukazoval to isté čo graf za %d dní.") % (kratsie, _dni_slovo(kratsie), dni, kratsie)
        else:
            o["rady"] = {}
            for p in POPISY:
                rad = [(merania.get(x) or {}).get(p["kluc"]) for x in okno]
                o["rady"][p["kluc"]] = rad if sum(1 for v in rad if v is not None) >= MIN_BODOV else None
        okna.append(o)
        kratsie = dni
    return {"popisy": [dict(p, nazov=Tx(p["nazov"])) for p in POPISY], "okna": okna}


def rady(priecinok, teraz):
    """Rady čísel pre grafy z denných súborov skenu. Nič nezapisuje; nikdy nevyhodí výnimku (None = obrazovka grafy neukáže)."""
    try:
        return _rady(priecinok, teraz)
    except Exception:   # noqa: BLE001 – grafy sú doplnok obrazovky
        return None
