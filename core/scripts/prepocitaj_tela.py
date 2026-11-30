#!/usr/bin/env python3
"""prepocitaj_tela.py (18. 11. 2026) — jednorazové prepočítanie uložených tiel mailov po oprave prevodu textu
(src/connectors/imap_client.py: _tidy_text, _html_to_text, _extract_body; podnet Bohuslav TG).

Vyberie maily za posledných N dní, ktorých uložené telo vyzerá pokazene (odsadené riadky, vypísané štýly, veľa prázdnych riadkov),
znova ich prečíta z poštového servera (len čítanie, BODY.PEEK) a uloží nové telo a úryvok. Výsledky AI ani stavy mailov nemení.

  python3 scripts/prepocitaj_tela.py --dni 30             # len výpis, čo by sa zmenilo
  python3 scripts/prepocitaj_tela.py --dni 30 --zapis     # zapíše nové telá
"""
import argparse, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.store import db                      # noqa: E402
from src.connectors import imap_client        # noqa: E402
from src.modules import actions               # noqa: E402
from src.i18n import Tx

POKAZENE_RE = re.compile(r"(?m)^[ \t]{4,}\S|@media|(?:\n[ \t]*){4,}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dni", type=int, default=30)
    ap.add_argument("--zapis", action="store_true")
    ap.add_argument("--max", type=int, default=2000)
    a = ap.parse_args()
    conn = db.get_conn()
    settings = db.load_settings()
    od = int(time.time()) - a.dni * 86400
    rows = conn.execute("SELECT rowid AS rid, id, user_id, account_id, raw_uid, subject, body FROM emails "
                        "WHERE ts >= ? AND body_fetched = 1 AND body IS NOT NULL ORDER BY ts DESC", (od,)).fetchall()
    kand = [r for r in rows if POKAZENE_RE.search(r["body"] or "")][:a.max]
    print(Tx("mailov za {a.dni} dní: {len(rows)}, s pokazeným telom: {len(kand)}", **{"a.dni": a.dni, "len(rows)": len(rows), "len(kand)": len(kand)}))
    zmenene = nezmenene = chyba = 0
    for r in kand:
        res = None
        for acc, uid in actions._imap_locations(conn, r["user_id"], r):
            try:
                res = imap_client.fetch_full_one(acc, uid, settings)
            except Exception:
                res = None
            if res:
                break
        if not res or not (res.get("body") or "").strip():
            chyba += 1
            continue
        if res["body"] == r["body"]:
            nezmenene += 1
            continue
        zmenene += 1
        if a.zapis:
            conn.execute("UPDATE emails SET body = ?, snippet = ? WHERE rowid = ?", (res["body"], res["snippet"], r["rid"]))
            conn.commit()
    print(Tx("{1}: {zmenene}, bez zmeny: {nezmenene}, nedostupné na serveri: {chyba}", zmenene=zmenene, nezmenene=nezmenene, chyba=chyba, **{"1": Tx('zapísané', _kontext="skripty") if a.zapis else Tx('zmenilo by sa')}))


if __name__ == "__main__":
    main()
