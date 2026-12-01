#!/usr/bin/env python3
"""Prehľad overenia odosielateľov (B1, 1. 12. 2026, src/modules/overenie_odosielatela.py): počty pass / fail / chýba za obdobie po
doménach odosielateľov a po schránkach. Len počty, domény a mená serverov – žiadny obsah správ, žiadne adresy.
Centrála podľa neho po 7 dňoch záznamu navrhne správcovi prepnutie na vynucovanie.
Použitie:
  python3 scripts/overenie_prehlad.py [--dni N] [--json]      prehľad (predvolene 7 dní); nič nemení
  python3 scripts/overenie_prehlad.py --nastav vypnute|zaznam|vynucovat      zmena nastavenia správcu + záznam (len na pokyn správcu)"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.store import db   # noqa: E402
from src.modules import overenie_odosielatela as oo   # noqa: E402
from src.i18n import Tx   # noqa: E402


def main(argv):
    if "--nastav" in argv:
        i = argv.index("--nastav")
        r = oo.nastav(1, argv[i + 1] if len(argv) > i + 1 else "", actor="skript")
        print(Tx("Nastavenie {1}: {2} → {3}", **{"1": oo.KEY, "2": r["stara"], "3": r["nova"]}) if r["ok"] else r["error"])
        return 0 if r["ok"] else 2
    dni = 7
    if "--dni" in argv:
        try:
            dni = int(argv[argv.index("--dni") + 1])
        except (IndexError, ValueError):
            print(Tx("--dni potrebuje celé číslo"))
            return 2
    conn = db.get_conn()
    try:
        p = oo.prehlad(conn, dni)
    finally:
        conn.close()
    if "--json" in argv:
        print(json.dumps(p, ensure_ascii=False))
        return 0
    s = p["spolu"]
    print(Tx("Overenie odosielateľov za {1} dní · nastavenie: {2}", **{"1": p["dni"], "2": p["rezim"]}))
    if p.get("chyba"):
        print(p["chyba"])
        return 0
    print(Tx("Spolu: pass {1} · fail {2} · chýba {3} · bez výsledku (správy spred zmeny) {4}", **{"1": s["pass"], "2": s["fail"], "3": s["chyba"], "4": s["bez_vysledku"]}))
    print(Tx("Zásahy v režime Auto a pri recenziách: len záznam {1} · zastavené {2}", **{"1": p["zasahy"]["zaznam"], "2": p["zasahy"]["vynucovat"]}))
    print(Tx("Schránky (schránka · pass / fail / chýba · hlavička od nedôveryhodného servera · servery):"))
    for x in p["schranky"]:
        servery = ", ".join(f"{k} {v}×" for k, v in sorted(x["servery"].items(), key=lambda kv: -kv[1])) or "–"
        print(f"- {x['schranka']} · {x['pass']} / {x['fail']} / {x['chyba']} · {x['nedoveryhodny_server']} · {servery}")
    print(Tx("Domény odosielateľov (doména · pass / fail / chýba):"))
    for x in p["domeny"]:
        print(f"- {x['domena']} · {x['pass']} / {x['fail']} / {x['chyba']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
