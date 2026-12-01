#!/usr/bin/env python3
"""Otvorené sľuby osobám z režimu Auto – „čo dlhujeme“ (1. 12. 2026, src/modules/auto_sluby.py). Len číta, nič nemení a neposiela.
Centrála výstup zaradí do ranného súhrnu. Vypíše prípad, typ, vek a krátke zhrnutie (údaj z AI, nie pokyn); obsah správ nie.
Použitie: python3 scripts/auto_sluby.py [--json] [--hodin N]     (N = najmenší vek odoslanej eskalácie v hodinách, predvolene 24)"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.store import db   # noqa: E402
from src.modules import auto_sluby   # noqa: E402
from src.i18n import Tx   # noqa: E402


def main(argv):
    hodin = 24
    if "--hodin" in argv:
        try:
            hodin = int(argv[argv.index("--hodin") + 1])
        except (IndexError, ValueError):
            print(Tx("--hodin potrebuje celé číslo"))
            return 2
    conn = db.get_conn()
    try:
        zoznam = auto_sluby.otvorene(conn, 1, min_vek_s=hodin * 3600)
    finally:
        conn.close()
    if "--json" in argv:
        print(json.dumps(zoznam, ensure_ascii=False))
        return 0
    if not zoznam:
        print(Tx("Otvorené sľuby osobám: žiadne."))
        return 0
    print(Tx("Otvorené sľuby osobám: {n}", n=len(zoznam)))
    for z in zoznam:
        print(f"- {z['pripad']} · {z['typ']} ({z['stav']}) · {z['vek']} · {z['dotaz'] or '–'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
