#!/usr/bin/env python3
"""Denný súhrn modulu „Výsledky“ z príkazového riadka (20. 11. 2026, krok 2 plánu modulu Výsledky).

Uzavrie všetky skončené dni, ktoré v súhrne ešte nie sú – od prvého dňa záznamu udalostí po včerajšok. Ten istý príkaz slúži
dennému časovaču (po polnoci uzavrie včerajšok) aj prvému spätnému doplneniu (uzavrie celú históriu). Uzavretý deň sa neprepisuje,
opakovaný beh nič nezdvojí. Beží mimo služby ako samostatný proces, každý deň vo vlastnej krátkej transakcii – službu nezastavuje.
Databáza = config/settings.json db_path alebo premenná V6_DB_PATH. Tabuľky súhrnu si založí, ak chýbajú (len pridáva).
Vypisuje len dni a počty. Vlastný súbor záznamu nevedie (výstup ide časovaču do denníka systému).

  python3 scripts/vysledky_den.py [--od RRRR-MM-DD] [--sucho] [--ticho]

  --od      začať až od tohto dňa (skôr než prvý deň záznamu udalostí sa nezačne nikdy)
  --sucho   nič nezapíše: databázu otvorí len na čítanie a vypíše, koľko dní by uzavrel a koľko čísel by zapísal
  --ticho   bez riadku za každý deň (časovač)
Návratový kód: 0 hotovo · 1 chyba · 2 zlý vstup. Beh sa zapíše do evidencie Automatizácia (kľúč KEY_RUTINA); zlyhanie tohto zápisu
súhrn nezhodí.
"""
import argparse
import os
import sqlite3
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from src.store import db                                                    # noqa: E402
from src.modules import vysledky_suhrn as S, vysledky_ukazovatele as U      # noqa: E402
from src.i18n import Tx, Txi, Tx_

KEY_RUTINA = "vysledky-denny-suhrn"
NAZOV_RUTINY = Tx_("Výsledky – denný súhrn")


def sucho(od):
    """Len čítanie: čo by beh spravil. → (počet dní, počet čísel)."""
    conn = sqlite3.connect(f"file:{db.db_path()}?mode=ro", uri=True)
    try:
        prvy, vcera = S.prvy_den(conn), S.posun(S.dnes(), -1)
        if prvy is None:
            return 0, 0
        mam = set()
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vysledky_dni'").fetchone():
            mam = S.uzavrete(conn)
        den, dni, cisla = (max(prvy, od) if od else prvy), 0, 0
        while den <= vcera:
            if den not in mam:
                dni += 1
                cisla += len(U.spocitaj(conn, den))
            den = S.posun(den, 1)
        return dni, cisla
    finally:
        conn.close()


def _evidencia(conn, status, vysledok, chyba=None):
    try:
        from src.modules import automatizacia as A
        A.ensure(conn)
        A._ensure_key(conn, KEY_RUTINA, Txi(NAZOV_RUTINY), "cas", vlastnik="jadro", kde="scripts/vysledky_den.py")
        A.beh_jednorazovo(conn, KEY_RUTINA, status, vysledok=vysledok, chyba=chyba, actor="timer")
        conn.commit()
    except Exception as e:   # noqa: BLE001 – evidencia je navyše, súhrn je už zapísaný
        print(Tx("⚠️ výsledky: beh sa nezapísal do evidencie Automatizácia ({type(e).__name__})", **{"type(e).__name__": type(e).__name__}), file=sys.stderr)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vysledky_den.py", description=Tx("denný súhrn modulu Výsledky (len počty)"))
    ap.add_argument("--od")
    ap.add_argument("--sucho", action="store_true")
    ap.add_argument("--ticho", action="store_true")
    a = ap.parse_args(argv)
    if a.od:
        try:
            U.hranice(a.od)
        except ValueError:
            print(Tx("--od: deň v tvare RRRR-MM-DD"), file=sys.stderr)
            return 2
    if a.sucho:
        dni, cisla = sucho(a.od)
        print(Tx("nasucho: uzavrel by {dni} dní a zapísal {cisla} čísel; nič sa nezapísalo", dni=dni, cisla=cisla))
        return 0
    zaciatok = time.time()
    conn = db.get_conn()
    try:
        try:
            r = S.dopln(conn, od=a.od, po_dni=None if a.ticho else (lambda den, zapisany: print(den, Tx("uzavretý") if zapisany else Tx("už bol uzavretý"))))
        except Exception as e:   # noqa: BLE001
            conn.rollback()
            print(Tx("chyba denného súhrnu: {type(e).__name__}: {str(e)[:200]}", **{"type(e).__name__": type(e).__name__, "str(e)[:200]": str(e)[:200]}), file=sys.stderr)
            _evidencia(conn, "error", None, chyba=type(e).__name__)
            return 1
        veta = (Tx("uzavreté dni: {1}, už uzavreté: {2}, od {3} do {4}, {time.time() - zaciatok} s", **{"1": r['uzavrete'], "2": r['preskocene'], "3": r['od'] or '–', "4": r['do'], "time.time() - zaciatok": format(time.time() - zaciatok, ".1f")}))
        if r["od"] is None:
            veta = Tx("záznam udalostí je prázdny – nie je čo uzavrieť")
        print(veta)
        _evidencia(conn, "ok", veta)
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
