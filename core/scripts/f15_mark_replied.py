#!/usr/bin/env python3
"""F1 (5. 11. 2026, plán ux-audit §6 F1, otázka §7 Q1): jednorazové označenie mailov, na ktoré už existuje odpoveď
v Odoslanej pošte (sent_emails), ako „odpovedané" — decisions(type='reply', payload.source='sent').

Dve úrovne zhody (src/pipeline/reply_match.py):
  1. HLAVIČKY In-Reply-To / References (sent_emails.thread_ref = emails.id) — spoľahlivé, zapisuje --apply.
  2. FALLBACK adresát = odosielateľ + predmet „Re: <predmet>" — LEN v tomto reporte, NIKDY sa nezapisuje
     (riziko falošného spárovania; rozhodnutie o ďalšom postupe = Bohuslav).

Predvolene DRY-RUN (DB read-only): počty + 10 ukážok bez osobných údajov. --apply = záloha DB (scripts/db_backup.py
make_backup) + reply_match.run per user (audit 'reply_match'). Po nasadení F1 to isté robí hook v sync_sent
po každom sťahovaní pošty — skript je len pre existujúci backlog.

  python3 scripts/f15_mark_replied.py            # dry-run
  python3 scripts/f15_mark_replied.py --apply    # ostrý beh (iba po ok Bohuslava)
"""
import argparse
import os
import sqlite3
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from src.pipeline import reply_match  # noqa: E402
from src.i18n import Tx


def _in_respond(r):
    return (r["ai_kind"] == "do" and (r["ai_category"] or "info") not in ("info", "noise")
            and (r["folder"] or "") not in ("archived", "trash"))


def _sample(rows, now, label):
    print(Tx("Ukážky {label} (10, bez osobných údajov): sent id · účet · mail rowid · odstup odpovede [d] · v Treba odpovedať", label=label))
    for r in rows[:10]:
        gap = int(((r["sent_ts"] or 0) - (r["email_ts"] or 0)) / 86400)
        print(Tx("  sent #{1} · {2} · mail #{3} · {gap} d · {4}", gap=gap, **{"1": r['sent_id'], "2": r['account_id'], "3": r['email_rowid'], "4": Tx('áno') if _in_respond(r) else Tx('nie')}))


def report(conn, now):
    users = [r[0] for r in conn.execute("SELECT DISTINCT user_id FROM sent_emails ORDER BY user_id")]
    tot_h = tot_f = 0
    for uid in users:
        hdr = reply_match.candidates(conn, uid)
        fb = reply_match.fallback_candidates(conn, uid)
        already = conn.execute(
            "SELECT COUNT(DISTINCT e.id) FROM sent_emails s JOIN emails e ON e.id=s.thread_ref AND e.user_id=s.user_id "
            "JOIN decisions d ON d.email_id=e.id AND d.user_id=e.user_id AND d.type='reply' WHERE s.user_id=?", (uid,)).fetchone()[0]
        print(Tx("user {uid}: odoslaných {1}, s hlavičkou In-Reply-To/References {2}", uid=uid, **{"1": conn.execute('SELECT COUNT(*) FROM sent_emails WHERE user_id=?', (uid,)).fetchone()[0], "2": conn.execute('SELECT COUNT(*) FROM sent_emails WHERE user_id=? AND thread_ref IS NOT NULL AND thread_ref!=\"\"', (uid,)).fetchone()[0]}))
        print(Tx("  1. zhoda hlavičiek bez decisions reply (zapíše --apply): {len(hdr)} (z toho v Treba odpovedať {sum((1 for r in hdr if _in_respond(r)))}); už odpovedané skôr: {already}", already=already, **{"len(hdr)": len(hdr), "sum((1 for r in hdr if _in_respond(r)))": sum(1 for r in hdr if _in_respond(r))}))
        by_acc = {}
        for r in hdr:
            by_acc[r["account_id"]] = by_acc.get(r["account_id"], 0) + 1
        for k, v in sorted(by_acc.items(), key=lambda kv: -kv[1]):
            print(Tx("     účet {k}: {v}", k=k, v=v))
        print(Tx("  2. fallback adresát + predmet Re: (LEN report, nezapisuje sa): {len(fb)} (z toho v Treba odpovedať {sum((1 for r in fb if _in_respond(r)))})", **{"len(fb)": len(fb), "sum((1 for r in fb if _in_respond(r)))": sum(1 for r in fb if _in_respond(r))}))
        _sample(hdr, now, Tx("hlavičky"))
        _sample(fb, now, "fallback")
        tot_h += len(hdr)
        tot_f += len(fb)
    print(Tx("Spolu: hlavičky {tot_h} · fallback {tot_f}", tot_h=tot_h, tot_f=tot_f))
    return tot_h, tot_f


def apply(db_path):
    from scripts import db_backup
    from src.store import db
    log = db_backup.get_logger()
    dest = db_backup.make_backup(db_path, db_backup.DEFAULT_DEST, log=log)
    print(Tx("Záloha DB: {dest}", dest=dest))
    os.environ["V6_DB_PATH"] = db_path
    conn = db.get_conn()
    try:
        total = 0
        for (uid,) in conn.execute("SELECT DISTINCT user_id FROM sent_emails ORDER BY user_id").fetchall():
            res = reply_match.run(conn, uid, actor="script")
            print(Tx("  user {uid}: spárované {1}, prípady reconcile {2}", uid=uid, **{"1": res['matched'], "2": res['cases']}))
            total += res["matched"]
        print(Tx("Zapísané decisions reply (source=sent) spolu: {total}", total=total))
        return total
    finally:
        conn.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help=Tx("cesta k DB (default: V6_DB_PATH alebo config/settings.json db_path)"))
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", default=True, help=Tx("len report (predvolené)"))
    g.add_argument("--apply", action="store_true", help=Tx("ostrý beh: záloha + decisions reply (len zhody hlavičiek)"))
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
        print(Tx("Nič sa nezmenilo (dry-run). Ostrý beh: --apply (zapíše LEN zhody hlavičiek)"))
        return 0
    apply(db_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
