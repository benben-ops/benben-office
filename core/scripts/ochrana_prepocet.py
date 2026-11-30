#!/usr/bin/env python3
"""Jednorazový prepočet kategórie „šum“ existujúcich správ podľa pravidla ochrany (25. 11. 2026, src/modules/ochrana.py).

Správa s ai_category='noise', ktorá má hviezdičku, odosielateľa alebo doménu v sledovanom prípade, sledovaného odosielateľa
(policy watch/case), otvorenú akciu prípadu alebo úlohu, alebo ai_kind do|wait, dostane kategóriu 'info'. Nič iné sa nemení
(ai_verdict, relevancia rolí, priečinok ostávajú). Predvolene LEN VÝPIS – zapisuje až prepínač --zapis (s auditom actor=skript).

Použitie:
  python3 scripts/ochrana_prepocet.py                 # nasucho: čo by sa zmenilo (všetci používatelia)
  python3 scripts/ochrana_prepocet.py --user 1        # len jeden používateľ
  python3 scripts/ochrana_prepocet.py --zapis         # zapíše zmeny + audit (ochrana_prepocet)
Databáza: tá istá ako služba (premenná V6_DB_PATH, inak data/emailtasks.db) – pred zápisom urob zálohu (scripts/db_backup.py).
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from src.store import db                    # noqa: E402
from src.modules import audit, ochrana       # noqa: E402
from src.i18n import Tx, Txi                 # noqa: E402 – výpis v jazyku inštalácie, audit (ukladá sa) cez Txi

VYPIS_MAX = 200   # koľko riadkov na používateľa sa vypíše (počty sú vždy úplné)


def prepocet(conn, user_ids, zapis=False, vypis=print):
    """→ {user_id: [(rowid, [dôvody])]}. Pri zapis=True zapíše a commitne (audit na používateľa)."""
    out = {}
    for uid in user_ids:
        zmeny = ochrana.zdvihni_sum(conn, uid, zapis=zapis)
        out[uid] = zmeny
        if not zmeny:
            continue
        vypis(Tx("Používateľ {uid}: zo šumu na info, počet správ: {n}", uid=uid, n=len(zmeny)))
        ids = [rid for rid, _ in zmeny[:VYPIS_MAX]]
        q = ",".join("?" * len(ids))
        info = {r["rowid"]: r for r in conn.execute(
            f"SELECT rowid, date, from_addr, subject, folder FROM emails WHERE user_id=? AND rowid IN ({q})", (uid, *ids))}
        for rid, dov in zmeny[:VYPIS_MAX]:
            r = info.get(rid)
            vypis(f"  {rid}\t{(r['date'] or '')[:16] if r else ''}\t{(r['folder'] or 'inbox') if r else ''}\t"
                  f"{(r['from_addr'] or '') if r else ''}\t{((r['subject'] or '') if r else '')[:60]}\t{ochrana.popis(dov)}")
        if len(zmeny) > VYPIS_MAX:
            vypis(Tx("  … a ďalších {n}", n=len(zmeny) - VYPIS_MAX))
        if zapis:
            audit.log(conn, uid, "skript", "ochrana_prepocet", "emails", None, ok=True,
                      detail=Txi("šum → info, počet správ: {n}", n=len(zmeny)))
    if zapis:
        conn.commit()
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=Tx("Prepočet kategórie šum podľa pravidla ochrany (predvolene len výpis)"))
    ap.add_argument("--zapis", action="store_true", help=Tx("zapísať zmeny (bez neho len výpis)"))
    ap.add_argument("--user", type=int, help=Tx("len tento používateľ (id)"))
    a = ap.parse_args(argv)
    conn = db.get_conn()
    try:
        users = [a.user] if a.user else [r[0] for r in conn.execute("SELECT id FROM users ORDER BY id")]
        out = prepocet(conn, users, zapis=a.zapis)
        n = sum(len(v) for v in out.values())
        print(Tx("Spolu správ: {n} – zapísané.", n=n) if a.zapis else Tx("Spolu správ: {n} – nič sa nezapísalo (nasucho; zápis: --zapis).", n=n))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
