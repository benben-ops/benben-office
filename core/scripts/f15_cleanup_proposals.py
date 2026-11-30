#!/usr/bin/env python3
"""F1 (5. 11. 2026, plán ux-audit §6 F1, otázka §7 Q2): jednorazové vyčistenie „mŕtvych" návrhov AI —
pending návrh 'none' nad už PREČÍTANÝM mailom → status 'dismissed' (rovnaký zápis ako „Zahodiť staré návrhy",
routes_v6 proposals_dismiss_old; v schránke sa NIČ nemení, žiadny IMAP).

Predvolene DRY-RUN: DB otvorená READ-ONLY (mode=ro), vypíše počty per user/účet a 10 ukážok BEZ osobných údajov
(rowid, účet, vek mailu, vek návrhu, AI druh). Ostrý beh LEN s --apply (najprv záloha cez scripts/db_backup.py
vzor make_backup → data/backups/db/, potom UPDATE + audit_log 'proposals_dismiss_read' detail='script f15 …').

  python3 scripts/f15_cleanup_proposals.py                 # dry-run (predvolené)
  python3 scripts/f15_cleanup_proposals.py --apply         # ostrý beh (iba po ok Bohuslava)
  python3 scripts/f15_cleanup_proposals.py --db PATH       # iná DB (testy: tests/_tmp/...)
"""
import argparse
import os
import sqlite3
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
from src.i18n import Tx

SQL_WHERE = """p.status='pending' AND p.action='none'
      AND e.unread=0 AND COALESCE(e.folder,'') NOT IN ('archived','trash')"""
SQL_JOIN = "FROM mail_proposals p JOIN emails e ON e.id=p.email_id AND e.user_id=p.user_id"


def report(conn, now):
    rows = conn.execute(
        f"SELECT p.user_id, COUNT(*) n FROM mail_proposals p JOIN emails e ON e.id=p.email_id AND e.user_id=p.user_id "
        f"WHERE {SQL_WHERE} GROUP BY p.user_id").fetchall()
    total = sum(r["n"] for r in rows)
    print(Tx("Pending návrhy 'none' nad prečítanými mailmi v Doručených: {total}", total=total))
    for r in rows:
        print(f"  user {r['user_id']}: {r['n']}")
    for r in conn.execute(f"SELECT e.account_id, COUNT(*) n {SQL_JOIN} WHERE {SQL_WHERE} GROUP BY e.account_id ORDER BY n DESC"):
        print(Tx("  účet {1}: {2}", **{"1": r['account_id'], "2": r['n']}))
    pend_all = conn.execute("SELECT COUNT(*) FROM mail_proposals WHERE status='pending'").fetchone()[0]
    pend_none = conn.execute("SELECT COUNT(*) FROM mail_proposals WHERE status='pending' AND action='none'").fetchone()[0]
    print(Tx("Kontext: pending návrhov celkom {pend_all}, z toho 'none' {pend_none} (ostatné 'none' nad neprečítanými ostávajú)", pend_all=pend_all, pend_none=pend_none))
    print(Tx("Ukážky (10, bez osobných údajov): rowid · účet · vek mailu [d] · vek návrhu [d] · AI druh/kategória"))
    for r in conn.execute(
            f"SELECT e.rowid, e.account_id, e.ts, p.created_ts, e.ai_kind, e.ai_category {SQL_JOIN} WHERE {SQL_WHERE} "
            f"ORDER BY p.created_ts LIMIT 10"):
        age_m = int((now - (r["ts"] or now)) / 86400)
        age_p = int((now - (r["created_ts"] or now)) / 86400)
        print(f"  #{r['rowid']} · {r['account_id']} · {age_m} d · {age_p} d · {r['ai_kind'] or '-'}/{r['ai_category'] or '-'}")
    return total


def apply(db_path, now):
    from scripts import db_backup
    from src.modules import audit
    log = db_backup.get_logger()
    dest = db_backup.make_backup(db_path, db_backup.DEFAULT_DEST, log=log)
    print(Tx("Záloha DB: {dest}", dest=dest))
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        total = 0
        for (uid,) in conn.execute("SELECT DISTINCT p.user_id " + SQL_JOIN + f" WHERE {SQL_WHERE}").fetchall():
            cur = conn.execute(
                "UPDATE mail_proposals SET status='dismissed', decided_ts=? WHERE user_id=? AND status='pending' "
                "AND action='none' AND email_id IN (SELECT id FROM emails WHERE user_id=? AND unread=0 "
                "AND COALESCE(folder,'') NOT IN ('archived','trash'))", (now, uid, uid))
            audit.log(conn, uid, "script", "proposals_dismiss_read", "none", None, ok=True,
                      detail=f"script f15_cleanup_proposals dismissed={cur.rowcount} backup={os.path.basename(dest)}")
            total += cur.rowcount
            print(Tx("  user {uid}: zahodených {cur.rowcount}", uid=uid, **{"cur.rowcount": cur.rowcount}))
        conn.commit()
        print(Tx("Zahodené spolu: {total}", total=total))
        return total
    finally:
        conn.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help=Tx("cesta k DB (default: V6_DB_PATH alebo config/settings.json db_path)"))
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", default=True, help=Tx("len report (predvolené)"))
    g.add_argument("--apply", action="store_true", help=Tx("ostrý beh: záloha + UPDATE + audit"))
    args = ap.parse_args(argv)
    if args.db:
        db_path = os.path.abspath(args.db)
    else:
        from src.store import db
        db_path = db.db_path()
    now = int(time.time())
    print(Tx("DB: {db_path} · režim: {1}", db_path=db_path, **{"1": 'APPLY' if args.apply else 'DRY-RUN (read-only)'}))
    if not args.apply:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            report(conn, now)
        finally:
            conn.close()
        print(Tx("Nič sa nezmenilo (dry-run). Ostrý beh: --apply"))
        return 0
    apply(db_path, now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
