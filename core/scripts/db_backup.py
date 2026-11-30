#!/usr/bin/env python3
"""V6 F5 — záloha SQLite DB (docs/V6-SPEC.md §3/F5 bod 5, test T6.6).

  - sqlite3 online backup API (`Connection.backup`) → konzistentná kópia aj počas behu servera (WAL),
  - cieľ: data/backups/db/emailtasks-YYYYMMDD-HHMM.db (súbor 0600, adresár 0700 — DB obsahuje poštu),
  - retencia: zálohy `emailtasks-*.db` staršie ako --retention-days (default 14) podľa mtime sa zmažú,
  - log: logs/db_backup.log, RotatingFileHandler 512 kB × 2 (nerastie neobmedzene),
  - --dry-run: nič nezapíše ani nezmaže, len vypíše čo by urobil.
Spúšťa `office-core-backup.timer` (denne 03:15, Persistent=true) → `.service` (oneshot).

  python3 scripts/db_backup.py [--db PATH] [--dest DIR] [--retention-days N] [--dry-run] [--log PATH]
"""
import argparse
import glob
import logging
import os
import sqlite3
import sys
import time
from logging.handlers import RotatingFileHandler

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
from src.i18n import Tx

DEFAULT_DEST = os.path.join(BASE_DIR, "data", "backups", "db")
DEFAULT_LOG = os.path.join(BASE_DIR, "logs", "db_backup.log")
DEFAULT_RETENTION_DAYS = 14
PREFIX = "emailtasks-"
SUFFIX = ".db"


def get_logger(log_path=DEFAULT_LOG):
    lg = logging.getLogger("db_backup")
    lg.setLevel(logging.INFO)
    lg.propagate = False
    for h in list(lg.handlers):          # reinit (testy volajú main() viackrát s iným --log)
        lg.removeHandler(h)
        h.close()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    fh = RotatingFileHandler(log_path, maxBytes=512_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    lg.addHandler(fh)
    lg.addHandler(sh)
    return lg


def default_db_path():
    from src.store import db     # rešpektuje env V6_DB_PATH aj config/settings.json db_path
    return db.db_path()


def backup_name(now=None):
    return f"{PREFIX}{time.strftime('%Y%m%d-%H%M', time.localtime(now))}{SUFFIX}"


def make_backup(src_path, dest_dir, *, dry_run=False, now=None, log=None):
    """Vytvorí zálohu cez sqlite3 backup API. Vracia cieľovú cestu (pri dry-run len plánovanú).
    Zápis ide do `<cieľ>.part` a až po úspešnom quick_check sa premenuje (žiadna polovičná záloha)."""
    log = log or logging.getLogger("db_backup")
    if not os.path.isfile(src_path):
        raise FileNotFoundError(Tx("zdrojová DB neexistuje: {src_path}", src_path=src_path))
    dest = os.path.join(dest_dir, backup_name(now))
    if os.path.exists(dest):                   # 2 behy v tej istej minúte → neprepisuj, prilep sekundy
        dest = dest[:-len(SUFFIX)] + time.strftime("%S", time.localtime(now)) + SUFFIX
    if dry_run:
        log.info("DRY-RUN záloha %s → %s (%d B)", src_path, dest, os.path.getsize(src_path))
        return dest
    os.makedirs(dest_dir, mode=0o700, exist_ok=True)
    os.chmod(dest_dir, 0o700)
    part = dest + ".part"
    if os.path.exists(part):
        os.remove(part)
    src = sqlite3.connect(src_path)
    dst = sqlite3.connect(part)
    try:
        src.backup(dst, pages=1024)            # po stránkach → nedrží zámok na celý čas
        check = dst.execute("PRAGMA quick_check").fetchone()[0]
    finally:
        dst.close()
        src.close()
    if check != "ok":
        os.remove(part)
        raise RuntimeError(Tx("quick_check zálohy zlyhal: {check}", check=check))
    os.chmod(part, 0o600)
    os.replace(part, dest)
    log.info("záloha OK %s → %s (%d B)", src_path, dest, os.path.getsize(dest))
    return dest


def prune(dest_dir, retention_days=DEFAULT_RETENTION_DAYS, *, dry_run=False, now=None, log=None):
    """Zmaže zálohy `emailtasks-*.db` s mtime starším ako retention_days. Vracia zoznam zmazaných."""
    log = log or logging.getLogger("db_backup")
    now = time.time() if now is None else now
    cutoff = now - retention_days * 86400
    removed = []
    for f in sorted(glob.glob(os.path.join(dest_dir, f"{PREFIX}*{SUFFIX}"))):
        try:
            mtime = os.path.getmtime(f)
        except OSError:
            continue
        if mtime >= cutoff:
            continue
        age_d = (now - mtime) / 86400
        if dry_run:
            log.info("DRY-RUN zmazal by som %s (vek %.1f d > %d d)", f, age_d, retention_days)
        else:
            os.remove(f)
            log.info("zmazané %s (vek %.1f d > %d d)", f, age_d, retention_days)
        removed.append(f)
    return removed


def main(argv=None):
    ap = argparse.ArgumentParser(description=Tx("Záloha SQLite DB {nazov} + retencia.", nazov="office-core"))
    ap.add_argument("--db", default=None, help=Tx("zdrojová DB (default: config/settings.json db_path / env V6_DB_PATH)"))
    ap.add_argument("--dest", default=DEFAULT_DEST, help=Tx("cieľový adresár (default {DEFAULT_DEST})", DEFAULT_DEST=DEFAULT_DEST))
    ap.add_argument("--retention-days", type=int, default=DEFAULT_RETENTION_DAYS)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--log", default=DEFAULT_LOG, help=Tx("log súbor (default {DEFAULT_LOG})", DEFAULT_LOG=DEFAULT_LOG))
    args = ap.parse_args(argv)
    log = get_logger(args.log)
    src_path = args.db or default_db_path()
    try:
        dest = make_backup(src_path, args.dest, dry_run=args.dry_run, log=log)
        removed = prune(args.dest, args.retention_days, dry_run=args.dry_run, log=log)
        kept = len(glob.glob(os.path.join(args.dest, f"{PREFIX}*{SUFFIX}")))
        log.info("hotovo%s: záloha=%s, zmazané=%d, ponechané=%d, retencia=%d d",
                 " (dry-run)" if args.dry_run else "", os.path.basename(dest), len(removed), kept, args.retention_days)
        return 0
    except Exception as e:                      # timer musí vidieť nenulový exit + dôvod v logu
        log.error("záloha ZLYHALA: %s", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
