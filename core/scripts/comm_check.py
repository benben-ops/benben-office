#!/usr/bin/env python3
"""comm_check.py — Komunikácia v2 krok 10a (16. 11. 2026, plans/plan-komunikacia-v2-krok10a-2026-11-16.md): posúdenie systémovej
správy poistkou pre OSTATNÉ projekty (ranný súhrn Ekonomiky, report zálohy, monitor dropletov). Otvára DB v6 priamo, bez HTTP.

  comm_check.py --zdroj <modul> --kanal tg|email --adresat <chat_id|adresa> --akcia <názov>
  → jeden riadok JSON {allowed, reason, rezim, would_deny[, chyba]}

Návratový kód: 0 = odoslať · 3 = NEodoslať (len režim `vynucuj`) · 2 = chyba kontroly → volajúci ODOŠLE a zapíše si varovanie
(výpadok poistky nesmie zastaviť systémové správy). Text správy sa neodovzdáva; do auditu `comm_system` ide adresát len skrátene.
Skript nič neposiela, schému DB nemení a nespúšťa migrácie — zapíše jeden riadok auditu.
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:      # krok 4e: jazyková vrstva (len štandardná knižnica, databázu neotvára) sa načíta pred spracovaním volieb
    sys.path.insert(0, ROOT)
from src.i18n import Tx       # noqa: E402
KOD_ODOSLAT, KOD_CHYBA, KOD_NEODOSLAT = 0, 2, 3


def vystup(res, kod):
    print(json.dumps(res, ensure_ascii=False))
    return kod


def main(argv=None):
    ap = argparse.ArgumentParser(description=Tx("Posúdenie systémovej správy poistkou office.local (krok 10a)."))
    ap.add_argument("--zdroj", required=True, help=Tx("modul, ktorý správu posiela (napr. {priklady})", priklady="ekonomika, report-backup, projekt_4d1bf"))
    ap.add_argument("--kanal", required=True, choices=("tg", "email"))
    ap.add_argument("--adresat", required=True, help=Tx("Telegram chat_id alebo e-mailová adresa"))
    ap.add_argument("--akcia", required=True, help=Tx("názov akcie (napr. ranny_suhrn, report_zalohy, droplet_monitor)"))
    try:
        a = ap.parse_args(argv)
    except SystemExit:   # zlé parametre = chyba kontroly (kód 2), nie zamietnutie
        return vystup({"allowed": True, "would_deny": False, "rezim": None, "reason": Tx("chybné parametre kontroly"), "chyba": True}, KOD_CHYBA)
    conn = None
    try:
        sys.path.insert(0, ROOT)
        os.chdir(ROOT)
        from src.store import db
        from src.modules import comm_firewall
        if not os.path.isfile(db.db_path()):   # chýbajúca DB sa tu nezakladá
            raise FileNotFoundError(Tx("databáza služby neexistuje"))
        conn = db.get_conn()
        res = comm_firewall.posud_system(conn, a.zdroj, a.kanal, a.adresat, a.akcia)
    except Exception as e:   # noqa: BLE001 — chyba kontroly: volajúci odošle ako doteraz
        return vystup({"allowed": True, "would_deny": False, "rezim": None,
                       "reason": Tx("kontrola zlyhala ({type(e).__name__})", **{"type(e).__name__": type(e).__name__}), "chyba": True}, KOD_CHYBA)
    finally:
        if conn is not None:
            conn.close()
    if res.get("chyba"):
        return vystup(res, KOD_CHYBA)
    return vystup(res, KOD_ODOSLAT if res.get("allowed") else KOD_NEODOSLAT)


if __name__ == "__main__":
    sys.exit(main())
