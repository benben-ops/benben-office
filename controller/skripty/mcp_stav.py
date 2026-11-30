#!/usr/bin/env python3
"""mcp_stav.py v1 (26. 11. 2026) — centrála zapíše, ktoré MCP pripojenia má v relácii naozaj k dispozícii.
Použitie: mcp_stav.py nazov[:počet_nástrojov] [nazov[:počet] …]     napr.  mcp_stav.py imprint-server:16 gsc:20 github
Centrála ho spúšťa po štarte relácie a po zmene pripojení (názvy vidí vo svojom zozname nástrojov); nič nezisťuje sám a nečíta
nastavenie Claude. Výstup data/mcp-stav.json číta modul MCP v kancelárii (nastavenie mcp.stav). Bez kľúčov a hesiel."""
import datetime
import json
import os
import re
import sys

CIEL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "mcp-stav.json")


def main(argv):
    if not argv:
        print("použitie: mcp_stav.py nazov[:počet_nástrojov] …", file=sys.stderr)
        return 2
    polozky = []
    for a in argv:
        m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9:._-]{0,79})(?::(\d{1,4}))?", a)
        if not m or (m.group(2) is None and a.endswith(":")):
            print("neplatný zápis: " + a, file=sys.stderr)
            return 2
        nazov, pocet = (a.rsplit(":", 1) + [None])[:2] if re.search(r":\d+$", a) else (a, None)
        polozky.append({"nazov": nazov, "nastrojov": int(pocet) if pocet else None})
    rec = {"cas": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "kto": "centrála", "pripojene": polozky}
    os.makedirs(os.path.dirname(CIEL), exist_ok=True)
    tmp = CIEL + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CIEL)
    print("zapísané:", len(polozky), "→", CIEL)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
