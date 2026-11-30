#!/usr/bin/env python3
"""Automatické čistenie schránky (V6 F4) — volá src/modules/maintenance.cleanup pre všetky účty
s `mailbox_maintenance.enabled=1` (config v DB; UI/API `/api/maintenance/config`).

Pravidlá bezpečnosti (ako V5, teraz z policy):
  - maže sa len FROM zodpovedajúce `sender_policy` verdict noise|block usera účtu A staršie ako `max_age_days`
  - správy s \\Flagged sa nikdy nemažú (IMAP kritérium UNFLAGGED); 25. 11. 2026 ani ostatné chránené správy (src/modules/ochrana.py:
    prípad, sledovaný odosielateľ, otvorená akcia prípadu alebo úloha) – maintenance.cleanup ich vynechá, výsledok nesie „chranene“
  - pred mazaním mbox záloha data/backups/mbox/<účet>-<YYYYMMDD-HHMM>.mbox (neúplná záloha = nič sa nemaže)
  - --dry-run len vypíše počty (SELECT readonly)
  - V5 config/mailbox_autoclean.json sa pri každom behu idempotentne importuje (mailbox_maintenance + policy noise) — 1× reálne pridá, potom no-op
  - log: logs/mailbox_autoclean.log, RotatingFileHandler 512 kB × 3 — nerastie neobmedzene
  - výsledok → mailbox_maintenance.last_run/last_result + audit_log (actor=timer)
Spúšťa systemd --user timer `mailbox-autoclean.timer` (denne; pri aktivácii V6 prepnutý na túto cestu). Ručne:
  python3 scripts/mailbox_autoclean.py [--dry-run] [--account <id>] [--config config/mailbox_autoclean.json] [--no-import]
"""
import argparse
import json
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
os.chdir(BASE_DIR)

from src.store import db  # noqa: E402
from src.modules import maintenance  # noqa: E402
from src.i18n import Tx

LOG_PATH = os.path.join(BASE_DIR, "logs", "mailbox_autoclean.log")
ACTOR = "timer"


def _log():
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    lg = logging.getLogger("mailbox_autoclean")
    lg.setLevel(logging.INFO)
    if lg.handlers:
        return lg
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    fh = RotatingFileHandler(LOG_PATH, maxBytes=512_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    lg.addHandler(fh)
    lg.addHandler(sh)
    return lg


def run(dry_run=False, account=None, config_path="config/mailbox_autoclean.json", do_import=True, log=None):
    """→ (rc, výsledky per účet). rc 0 = všetko OK (aj keď nebolo čo mazať), 1 = aspoň jeden účet zlyhal, 2 = žiadny účet."""
    log = log or _log()
    conn = db.get_conn()
    try:
        if do_import:
            imp = maintenance.import_v5_config(conn, os.path.join(BASE_DIR, config_path) if not os.path.isabs(config_path) else config_path)
            conn.commit()
            if imp["imported"] and (imp["config_added"] or imp["policies_added"]):
                log.info("import V5 config: účet %s, mailbox_maintenance +%d, sender_policy noise +%d",
                         imp["account_id"], imp["config_added"], imp["policies_added"])
            elif not imp["imported"]:
                log.info("import V5 config preskočený: %s", imp["reason"])
        q, args = "SELECT account_id, user_id, max_age_days, quota_warn_mb FROM mailbox_maintenance WHERE enabled=1", []
        if account:
            q += " AND account_id=?"
            args.append(account)
        rows = [dict(r) for r in conn.execute(q + " ORDER BY account_id", args).fetchall()]
        if not rows:
            log.warning("žiadny účet s mailbox_maintenance.enabled=1%s", f" (filter {account})" if account else "")
            return 2, []
        results, failed = [], 0
        for r in rows:
            res = maintenance.cleanup(conn, r["user_id"], r["account_id"], dry_run=dry_run, actor=ACTOR)
            results.append(res)
            if not res.get("ok"):
                failed += 1
                log.error("%s: %s", r["account_id"], res.get("error"))
                continue
            per = ", ".join(f"{p['key']}={p['count']}" for p in res.get("per_sender") or []) or Tx("nič")
            if res.get("chranene"):   # 25. 11. 2026: pred súhrnom – posledný riadok logu je výsledok behu v registri Automatizácie
                log.info("%s: chránené správy vynechané (prípad, sledovaný odosielateľ, otvorená akcia alebo úloha): %d",
                         res.get("email"), res["chranene"])
            if dry_run:
                maintenance._record_run(conn, r["account_id"], res)
                conn.commit()
                log.info("[DRY-RUN] %s INBOX %s správ: kandidáti staršie ako %s: %d (%.1f MB) (%s)",
                         res.get("email"), res.get("inbox_before", "?"), res.get("before"), res["candidates"], res["mb"], per)
            else:
                log.info("%s: zmazané %d správ (%.1f MB) staršie ako %s → INBOX %s správ · záloha %s (%s)",
                         res.get("email"), res["deleted"], res["mb"], res.get("before"), res.get("inbox_after", "?"),
                         res.get("backup") or "-", per)
        return (1 if failed else 0), results
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--account", default=None, help=Tx("len tento account_id (inak všetky enabled)"))
    ap.add_argument("--config", default="config/mailbox_autoclean.json", help=Tx("V5 config na jednorazový import"))
    ap.add_argument("--no-import", action="store_true")
    a = ap.parse_args()
    rc, results = run(dry_run=a.dry_run, account=a.account, config_path=a.config, do_import=not a.no_import)
    print(json.dumps([{k: r.get(k) for k in ("ok", "account_id", "dry_run", "candidates", "deleted", "mb", "backup", "chranene", "error")}
                      for r in results], ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
