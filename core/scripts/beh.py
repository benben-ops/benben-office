#!/usr/bin/env python3
"""A0 AUTOMATIZÁCIA (9. 11. 2026) – CLI pre časovače/cron/skripty iných projektov: zápis behu do evidencie v6 (automation_runs).

Použitie (python3 -I kompatibilné, bez externých knižníc; DB = config/settings.json db_path alebo env V6_DB_PATH):
  beh.py start <key> [--ref R] [--actor A] [--user N]         → vypíše run_id (status running)
  beh.py krok <run_id> <nazov> <stav> [--ms N] [--detail D]   stav ∈ ok|warn|error|skipped|running
  beh.py koniec <run_id> <status> [--vysledok V] [--odkaz U] [--chyba CH]   status ∈ ok|warn|error|skipped
  beh.py raz <key> <status> [--vysledok V] [--chyba CH] [--ref R] [--odkaz U] [--actor A] [--user N]   → run_id
  beh.py zoznam                                                 register (key · zdroj · názov)
Neznámy key / zlý stav → chyba na stderr, exit 2 (bez tichého fallbacku). Iná chyba → exit 1.
Vzor v shelli: RUN=$(python3 -I scripts/beh.py start zaloha-db-v6 --actor timer) ; … ; python3 -I scripts/beh.py koniec "$RUN" ok --vysledok "…"
Nikdy sem nedávaj obsah mailov ani adresy (modul ich aj tak odstráni).
"""
import argparse
import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:      # python3 -I nepridáva adresár skriptu do sys.path
    sys.path.insert(0, BASE_DIR)

from src.store import db                    # noqa: E402
from src.modules import automatizacia as A  # noqa: E402
from src.i18n import Tx

EXIT_VSTUP = 2


def main(argv=None):
    ap = argparse.ArgumentParser(prog="beh.py", description=Tx("zápis behu automatizácie do evidencie v6"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start"); s.add_argument("key"); s.add_argument("--ref"); s.add_argument("--actor", default="cli"); s.add_argument("--user", type=int, default=1)
    k = sub.add_parser("krok"); k.add_argument("run_id", type=int); k.add_argument("nazov"); k.add_argument("stav"); k.add_argument("--ms", type=int); k.add_argument("--detail")
    e = sub.add_parser("koniec"); e.add_argument("run_id", type=int); e.add_argument("status"); e.add_argument("--vysledok"); e.add_argument("--odkaz"); e.add_argument("--chyba")
    r = sub.add_parser("raz"); r.add_argument("key"); r.add_argument("status"); r.add_argument("--vysledok"); r.add_argument("--chyba"); r.add_argument("--ref"); r.add_argument("--odkaz"); r.add_argument("--actor", default="cli"); r.add_argument("--user", type=int, default=1)
    sub.add_parser("zoznam")
    a = ap.parse_args(argv)

    conn = db.get_conn()
    try:
        A.ensure(conn)
        if a.cmd == "zoznam":
            for it in A.list_automations(conn):
                print(f"{it['key']} · {it['zdroj']} · {it['nazov']}")
            return 0
        if a.cmd == "start":
            rid = A.beh_start(conn, a.key, trigger_ref=a.ref, actor=a.actor, user_id=a.user)
            conn.commit(); print(rid); return 0
        if a.cmd == "krok":
            A.beh_krok(conn, a.run_id, a.nazov, a.stav, ms=a.ms, detail=a.detail)
            conn.commit(); print("ok"); return 0
        if a.cmd == "koniec":
            b = A.beh_koniec(conn, a.run_id, a.status, vysledok=a.vysledok, odkaz=a.odkaz, chyba=a.chyba)
            conn.commit(); print(f"{b['id']} {b['status']} {b['ms'] if b['ms'] is not None else '-'} ms"); return 0
        if a.cmd == "raz":
            rid = A.beh_jednorazovo(conn, a.key, a.status, vysledok=a.vysledok, chyba=a.chyba, trigger_ref=a.ref, odkaz=a.odkaz,
                                    actor=a.actor, user_id=a.user)
            conn.commit(); print(rid); return 0
    except ValueError as err:
        conn.rollback()
        print(Tx("chyba: {err}", err=err), file=sys.stderr)
        return EXIT_VSTUP
    except Exception as err:   # noqa: BLE001
        conn.rollback()
        print(Tx("chyba: {type(err).__name__}: {err}", err=err, **{"type(err).__name__": type(err).__name__}), file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 1


if __name__ == "__main__":
    sys.exit(main())
