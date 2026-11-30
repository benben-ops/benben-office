#!/usr/bin/env python3
"""nastavenia.py – nastavenia centrály na jednom mieste (17. 11. 2026, BenBen Office P0b krok 2).

Skripty centrály nemajú cesty k iným projektom ani predvolené identifikátory zapísané v kóde – čítajú ich odtiaľto.
Súbor nastavení: config/centrala.json vedľa priečinka skripty/ (iná cesta: premenná prostredia CENTRALA_CONFIG).
Vzor so zástupnými hodnotami: config/centrala.example.json.
Chýbajúci súbor alebo kľúč = jasná chyba a koniec; žiadna tichá predvolená hodnota.
Použitie:  import nastavenia;  V6 = nastavenia.daj("v6_dir")
"""
import json
import os
import sys

_KOREN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CESTA = os.environ.get("CENTRALA_CONFIG") or os.path.join(_KOREN, "config", "centrala.json")
_data = None


def _nacitaj():
    global _data
    if _data is None:
        try:
            with open(CESTA, encoding="utf-8") as f:
                _data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            sys.exit(f"nastavenia: súbor {CESTA} sa nedá načítať ({type(e).__name__}) – vytvor ho podľa config/centrala.example.json")
    return _data


def daj(kluc):
    """Hodnota nastavenia; „~“ na začiatku cesty sa rozvinie. Chýbajúci alebo prázdny kľúč ukončí skript s chybou."""
    v = _nacitaj().get(kluc)
    if v in (None, ""):
        sys.exit(f"nastavenia: v {CESTA} chýba kľúč „{kluc}“ (vzor: config/centrala.example.json)")
    return os.path.expanduser(v) if isinstance(v, str) and v.startswith("~") else v


if __name__ == "__main__":
    for k in sorted(_nacitaj()):
        if not k.startswith("_"):
            print(k)   # len názvy kľúčov, nie hodnoty
