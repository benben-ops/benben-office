#!/usr/bin/env python3
"""relacie_odtlacky.py — krok B (23. 11. 2026, docs/plans/plan-poistka-overeny-povod-aktera-v2-2026-11-23.md): kľúče relácií v tabuľke
`sessions` ako odtlačok SHA-256 (src/modules/auth.py). Otvára databázu služby priamo, bez HTTP; nič neposiela.

  relacie_odtlacky.py stav                          → jeden riadok JSON {zapnute, odtlacky, povodne}
  relacie_odtlacky.py zapni --citatelia-restartovani → prevedie existujúce relácie a zapne ukladanie odtlačkov (jedna transakcia;
                                                      nikto sa nemusí znova prihlásiť)
  relacie_odtlacky.py vypni                         → nové relácie sa znova ukladajú v pôvodnej podobe (prevedené platia ďalej)

PRED `zapni`: (1) kód s odtlačkami je nasadený a služba reštartovaná, (2) reštartovaný je KAŽDÝ proces, ktorý modul prihlásenia služby
importuje (brána a dlaždice) – proces so starým kódom v pamäti by prihláseného nepoznal, (3) záloha databázy (`scripts/db_backup.py`).
Prepínač `--citatelia-restartovani` je potvrdenie bodu 2; bez neho sa nič nezmení.
Návratový kód: 0 = hotovo · 2 = nič sa nezmenilo (chýba potvrdenie, databáza neexistuje, chyba).
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:      # krok 4e: jazyková vrstva (len štandardná knižnica, databázu neotvára) sa načíta pred spracovaním volieb
    sys.path.insert(0, ROOT)
from src.i18n import Tx       # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=Tx("Odtlačky kľúčov relácií v databáze služby (krok B)."))
    ap.add_argument("prikaz", choices=("stav", "zapni", "vypni"))
    ap.add_argument("--citatelia-restartovani", action="store_true",
                    help=Tx("potvrdenie, že brána a dlaždice boli po nasadení kódu reštartované (povinné pre zapni)"))
    a = ap.parse_args(argv)
    sys.path.insert(0, ROOT)
    os.chdir(ROOT)
    from src.store import db
    from src.modules import audit, auth
    if not os.path.isfile(db.db_path()):   # chýbajúca databáza sa tu nezakladá
        print(json.dumps({"ok": False, "error": Tx("databáza služby neexistuje")}, ensure_ascii=False))
        return 2
    conn = db.get_conn()
    try:
        if a.prikaz == "stav":
            print(json.dumps({"ok": True, **auth.stav_odtlackov(conn)}, ensure_ascii=False))
            return 0
        if a.prikaz == "zapni":
            if not a.citatelia_restartovani:
                print(json.dumps({"ok": False, "error": Tx("chýba potvrdenie --citatelia-restartovani: najprv reštartuj bránu a dlaždice, "
                                                        "ktoré čítajú prihlásenia služby, až potom zapni odtlačky")}, ensure_ascii=False))
                return 2
            n = auth.zapni_odtlacky(conn)
            audit.log(conn, 1, "script", "session_hash_set", auth.ODTLACKY_KEY, None, ok=True, detail=f"zapnute prevedene={n}", commit=True)
            print(json.dumps({"ok": True, "prevedene": n, **auth.stav_odtlackov(conn)}, ensure_ascii=False))
            return 0
        auth.vypni_odtlacky(conn)
        audit.log(conn, 1, "script", "session_hash_set", auth.ODTLACKY_KEY, None, ok=True, detail="vypnute", commit=True)
        print(json.dumps({"ok": True, **auth.stav_odtlackov(conn)}, ensure_ascii=False))
        return 0
    except Exception as e:   # noqa: BLE001 — prevod beží v transakcii; pri chybe ostáva pôvodný stav
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}, ensure_ascii=False))
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
