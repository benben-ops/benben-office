#!/usr/bin/env python3
"""skupina_pravidla.py — Komunikácia v2 krok 10b (16. 11. 2026, plans/plan-komunikacia-v2-krok10b-2026-11-16.md): pravidlá skupiny pre bota
EXAMPLE-ORG (projekt telegram, lib/komunikacia.py). DB v6 otvára LEN NA ČÍTANIE (mode=ro), nič nezapisuje (ani audit) a nespúšťa migrácie.

  skupina_pravidla.py --bot bat_bot --chat <chat_id> [--user <tg_user_id>]
  → jeden riadok JSON {typ: skupina | osoba | spravca, povolene, odpovede, limit_den, limit_hod,
                       prilohy: {von: {typ: {povolene, max_mb}}, dnu: {typ: {povolene, max_mb}}}, media_odoslanie, media_prijem}

Pri type `osoba` a `spravca` sú ostatné kľúče null (pravidlá skupiny sa neuplatňujú). Žiadne mená, profily ani texty.
Návratový kód: 0 = pravidlá · 2 = chyba kontroly ({chyba: text}) → bot sa správa ako doteraz.
"""
import argparse
import json
import os
import sqlite3
import sys
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:      # krok 4d (23. 11. 2026): jazyková vrstva (len štandardná knižnica) sa načíta už pred spracovaním parametrov
    sys.path.insert(0, ROOT)
from src.i18n import Tx  # noqa: E402
KOD_OK, KOD_CHYBA = 0, 2
KLUCE = ("povolene", "odpovede", "limit_den", "limit_hod", "prilohy", "media_odoslanie", "media_prijem")


def vystup(res, kod):
    print(json.dumps(res, ensure_ascii=False))
    return kod


def zuz(k):
    """Výsledok skupiny.kontext → len to, čo bot potrebuje."""
    out = {"typ": k["typ"], **{x: None for x in KLUCE}}
    p = k.get("skupina")
    if k["typ"] == "skupina" and p:
        op = p["opravnenia"]
        out.update(povolene=int(p["povolene"]), odpovede=int(op["odoslanie"]), limit_den=p["limit_den"], limit_hod=p["limit_hod"],
                   prilohy=p["prilohy"], media_odoslanie=int(op["media_odoslanie"]), media_prijem=int(op["media_prijem"]))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=Tx("Pravidlá skupiny pre bota {bot} (krok 10b) — len čítanie.", bot="EXAMPLE-ORG"))
    ap.add_argument("--bot", required=True, help=Tx("kľúč bota (skupiny obsluhuje {bot})", bot="bat_bot"))
    ap.add_argument("--chat", required=True, help=Tx("číslo chatu, z ktorého správa prišla / kam sa posiela"))
    ap.add_argument("--user", default=None, help=Tx("Telegram číslo používateľa (súkromný chat: rovnaké ako --chat)"))
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        return vystup({"chyba": Tx("chybné parametre")}, KOD_CHYBA)
    conn = None
    try:
        sys.path.insert(0, ROOT)
        os.chdir(ROOT)
        from src.store import db
        from src.modules import skupiny
        path = db.db_path()
        if not os.path.isfile(path):   # chýbajúca DB sa tu nezakladá
            raise FileNotFoundError(Tx("databáza služby neexistuje"))
        conn = sqlite3.connect("file:" + urllib.parse.quote(path) + "?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        k = skupiny.kontext(conn, a.bot, a.chat, a.user)
        if k.get("skupiny_dovod"):     # nastavenia bota sa nedajú načítať → kontext skupiny sa nedá určiť
            raise RuntimeError(Tx("skupiny bota sa nedajú načítať"))
        res = zuz(k)
    except Exception as e:   # noqa: BLE001 — chyba kontroly: bot sa správa ako doteraz
        return vystup({"chyba": Tx("kontrola zlyhala ({type(e).__name__})", **{"type(e).__name__": type(e).__name__})}, KOD_CHYBA)
    finally:
        if conn is not None:
            conn.close()
    return vystup(res, KOD_OK)


if __name__ == "__main__":
    sys.exit(main())
