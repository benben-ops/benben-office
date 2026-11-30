"""Orchestrácia behov: „Stiahni novú poštu" (fetch+triage) a „Synchronizuj" (sync+triage).

Oba toky končia triage neprečítaných → správa označená „neprečítaná na spracovanie"
(mark_unread → unread=1, ai_done=0) sa spracuje pri OBOCH: pri stiahnutí aj pri synchronizácii.
Beží sériovo pod zámkom (dva behy sa neprekrývajú).
"""
import threading
import time
from datetime import datetime, timezone

from src.store import db
from src.modules import autoproc
from src.pipeline import sync as sync_mod
from src.pipeline import triage as triage_mod
from src.i18n import Tx

_lock = threading.Lock()
_status = {"running": None, "last_fetch": None, "last_sync": None, "queue_remaining": None,
           "last_delete": None, "last_protected": 0}   # last_protected: chránené správy vynechané posledným hromadným behom (ochrana.py)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _fetch_all(user_id=None):
    """Windowed sync všetkých účtov (user_id → len účty daného usera; V6 F5b T6.2).
    Vracia agregovaný súhrn {new, updated, archived}."""
    settings = db.load_settings()
    conn = db.init_db()
    summary = {"new": 0, "updated": 0, "archived": 0}
    accounts = sync_mod.load_accounts()
    if user_id is not None:
        accounts = [a for a in accounts if int(a.get("user_id") or 1) == int(user_id)]
    try:
        for acc in accounts:
            try:
                r = sync_mod.sync_account(conn, acc, settings)
                for k in summary:
                    summary[k] += r.get(k, 0)
            except Exception as e:
                print(f"  ❌ {acc['id']}: {type(e).__name__}: {e}")
        try:   # Odoslaná pošta (23. 10. 2026): IMAP Sent priečinky → sent_emails (len čítanie; nikdy nezhodí INBOX sync)
            from src.pipeline import sync_sent
            summary["sent"] = sync_sent.sync_all(conn, accounts)
        except Exception as e:
            print(f"  ⚠️ Sent sync: {type(e).__name__}: {e}")
    finally:
        conn.close()
    return summary


def _queue_remaining():
    conn = db.get_conn()
    try:
        return conn.execute("SELECT COUNT(*) FROM emails WHERE ai_done=0").fetchone()[0]   # V6 F2: všetko v okne
    finally:
        conn.close()


def _run_reviews(user_id=None):
    """F6 (2026-09-23): návrhy odpovedí na Google recenzie → obchod@ (docs/REVIEWS-RULE.md). Fail-open."""
    try:
        from src.modules import reviews
        conn = db.get_conn()
        try:
            uids = [user_id] if user_id is not None else [r[0] for r in conn.execute("SELECT DISTINCT user_id FROM emails")]
        finally:
            conn.close()
        for uid in uids:
            res = reviews.process(uid)
            if res:
                print(f"  · reviews (user {uid}): {sum(1 for r in res if r['ok'])}/{len(res)} spracovaných")
    except Exception as e:
        print(f"⚠️ reviews: {type(e).__name__}: {e}")


def _run_mail_rules(user_id=None):
    """A2 AUTOMATIZÁCIA (9. 11. 2026): pravidlá pošty (mail_rules → handlery modulov recenzie/webshop, každý mail = beh
    automation_runs). Fail-open; meria celkové ms (recap v2 B5), varovanie > 2000 ms. Beží ZA _run_reviews (reviews.py nezmenené)."""
    t0 = time.monotonic()
    try:
        from src.modules import mail_rules
        res = mail_rules.run_all(user_id=user_id)
        n = sum(1 for v in res.values() for r in v if not r.get("odlozene"))
        ms = int((time.monotonic() - t0) * 1000)
        if n:
            print(f"  · mail_rules: {n} behov ({ms} ms)")
        if ms > 2000:
            print(f"⚠️ mail_rules: hook trval {ms} ms (> 2000 ms)")
    except Exception as e:
        print(f"⚠️ mail_rules: {type(e).__name__}: {e}")


def _run_kontrola(user_id=None):
    """27. 11. 2026: kontrola vykonaného – mail „treba konať / čaká sa“, pri ktorom už konal automat, dostane „vybavené – auto“
    (src/modules/kontrola_vykonaneho.py). Beží ZA automatmi, prechádza len maily z posledných dní. Fail-open."""
    try:
        from src.modules import kontrola_vykonaneho
        n = sum(len(v) for v in kontrola_vykonaneho.skontroluj(user_id=user_id).values())
        if n:
            print(f"  · kontrola vykonaného: {n} mailov → vybavené – auto")
    except Exception as e:
        print(f"⚠️ kontrola vykonaného: {type(e).__name__}: {e}")


def _auto_analyze_cases(user_id=None):
    """Ak je zapnuté cases.auto_analyze: inkrementálne dorozanalyzuj sledované prípady s novou poštou.
    PER USER — každý prípad sa analyzuje v kontexte svojho vlastníka (izolácia).
    Ak je zapnuté notify.enabled: za každý sledovaný prípad s neohlásenou poštou pošli JEDNU Telegram
    správu — s AI súhrnom (ak prebehla analýza) alebo len počet + odosielatelia (auto_analyze OFF)."""
    from src.modules import cases as cases_mod
    from src.modules import notify
    conn = db.get_conn()
    try:
        user_ids = [r[0] for r in conn.execute("SELECT DISTINCT user_id FROM cases WHERE watched=1")]
        if user_id is not None:
            user_ids = [u for u in user_ids if u == user_id]
        per_user = {uid: cases_mod.cases_needing_auto(conn, uid) for uid in user_ids}
        # počet nových správ sa zisťuje PRED analýzou (rovnako ako cases_needing_auto); nezávislé od auto_analyze
        pending = {uid: notify.pending_cases(conn, uid) for uid in user_ids if notify.enabled(conn, uid)}
    finally:
        conn.close()
    try:   # V6 F8 E1b (30. 9. 2026): zrkadlenie nových mailov sledovaných prípadov do hlavných vlákien Správ (mailový tok nezmenený)
        from src.modules import messages_mail
        messages_mail.mirror_recent(user_ids)
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ msg zrkadlenie: {type(e).__name__}: {e}")
    n = 0
    for uid, doms in per_user.items():
        for dom in doms:
            try:
                res = cases_mod.analyze_case(dom, uid)
                n += 1
                cases_mod.reconcile_case_actions(uid, dom)   # auto-splnenie PRED upozornením (už odpovedané → nevypisovať)
                if dom in pending.get(uid, {}):
                    notify.notify_case(uid, dom, pending[uid][dom], res)
            except Exception as e:
                print(f"  ⚠️ auto-analýza {dom} (user {uid}): {type(e).__name__}: {e}")
    if n:
        print(f"✦ auto-analýza prípadov: {n}")
    sent = 0
    for uid, infos in pending.items():   # prípady bez AI analýzy (auto_analyze OFF) → upozornenie bez AI
        for cid, info in infos.items():
            if cid in per_user.get(uid, []):
                continue
            try:
                sent += bool(notify.notify_case(uid, cid, info, None))
            except Exception as e:
                print(f"  ⚠️ notify {cid} (user {uid}): {type(e).__name__}: {e}")
    if sent:
        print(f"📬 upozornenia na prípady (bez AI): {sent}")
    # auto-splnenie vyžadovaných akcií VŠETKÝCH sledovaných prípadov (prečítané/odpovedané/úloha/udalosť)
    # + pripomienky (b) otvorených akčných akcií — nezávislé od auto_analyze
    conn = db.get_conn()
    try:
        watched = [(r["user_id"], r["id"]) for r in conn.execute("SELECT user_id, id FROM cases WHERE watched=1 AND blocked=0")
                   if user_id is None or r["user_id"] == user_id]
    finally:
        conn.close()
    for uid, cid in watched:
        try:
            cases_mod.reconcile_case_actions(uid, cid)
        except Exception as e:
            print(f"  ⚠️ reconcile {cid} (user {uid}): {type(e).__name__}: {e}")
    for uid in user_ids:
        try:
            r = notify.remind_cases(uid)
            if r:
                print(f"⏰ pripomienky prípadov (user {uid}): {r}")
        except Exception as e:
            print(f"  ⚠️ pripomienky (user {uid}): {type(e).__name__}: {e}")
    return n


def run_fetch(user_id=None):
    """Stiahni novú poštu (windowed inkrement) + spracuj neprečítané (vrátane označených).
    user_id=None = všetky účty (scheduler/admin); inak len účty + maily daného usera (V6 F5b T6.2)."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "error": Tx("už beží iný beh")}
    try:
        _status["running"] = "fetch"
        fetched = _fetch_all(user_id)
        triaged = triage_mod.run_triage(user_id=user_id)
        try:
            autoproc.run_all(user_id=user_id)   # v7: návrhy akcií per mail + prepočet pravidiel
        except Exception as e:
            print(f"⚠️ autoproc: {type(e).__name__}: {e}")
        try: from src.modules import groups as _groups; _groups.run_all(user_id=user_id)   # F3 (5. 11. 2026): detekcia skupín po autoproc (groups.auto != 0)
        except Exception as e: print(f"⚠️ groups: {type(e).__name__}: {e}")
        try: from src.modules import flow_wait as _fw; _fw.run_all(user_id=user_id)   # F4 (5. 11. 2026): „čaká sa" auto-uzavretie novým mailom od odosielateľa
        except Exception as e: print(f"⚠️ flow_wait: {type(e).__name__}: {e}")
        try: from src.modules import groups_auto as _ga; _ga.run_all(user_id=user_id)   # F5c (5. 11. 2026): automatika skupín — POSLEDNÝ hook (všetky predvolene off; groups.automation.enabled)
        except Exception as e: print(f"⚠️ groups_auto: {type(e).__name__}: {e}")
        _auto_analyze_cases(user_id)
        _run_reviews(user_id)   # 2026-09-23 F6: pravidlo pre Google recenzie (docs/REVIEWS-RULE.md)
        _run_mail_rules(user_id)   # A2 (9. 11. 2026): pravidlá pošty R1–R4 (mail_rules) – za reviews, fail-open
        _run_kontrola(user_id)   # 27. 11. 2026: kontrola vykonaného – za automatmi, fail-open
        _status["last_fetch"] = _now()
        _status["queue_remaining"] = _queue_remaining()
        return {"ok": True, "fetched": fetched, "triaged": triaged,
                "queue_remaining": _status["queue_remaining"]}
    finally:
        _status["running"] = None
        _lock.release()


def run_sync(user_id=None):
    """Synchronizuj (private-core git, ak je nastavený) + spracuj neprečítané (vrátane označených).
    user_id=None = všetci useri (scheduler/admin); inak len volajúci (V6 F5b T6.2)."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "error": Tx("už beží iný beh")}
    try:
        _status["running"] = "sync"
        from src.modules import sync as sync_mod
        conn = db.get_conn()
        user_ids = [r[0] for r in conn.execute("SELECT id FROM users")]
        conn.close()
        if user_id is not None:
            user_ids = [u for u in user_ids if u == user_id]
        # PER USER — každý má vlastný core repo (sync.core_path v jeho settings)
        core = {}
        for uid in user_ids:
            conn = db.get_conn()
            s = db.get_settings(conn, uid)
            conn.close()
            core_path = s.get("sync.core_path", "")
            enabled = [k[len("sync.account."):] for k, v in s.items()
                       if k.startswith("sync.account.") and v == "1"]
            val = sync_mod.validate_core(core_path)
            if val["valid"] and enabled:
                core[uid] = sync_mod.sync(core_path, uid, enabled)
            else:
                core[uid] = {"skipped": True,
                             "reason": val.get("error") if not val["valid"] else Tx("žiadny účet nemá zapnutý sync")}
        triaged = triage_mod.run_triage(user_id=user_id)
        try:
            autoproc.run_all(user_id=user_id)   # v7: návrhy akcií per mail + prepočet pravidiel
        except Exception as e:
            print(f"⚠️ autoproc: {type(e).__name__}: {e}")
        _auto_analyze_cases(user_id)
        _run_reviews(user_id)
        _run_mail_rules(user_id)   # A2 (9. 11. 2026): pravidlá pošty R1–R4 (mail_rules) – za reviews, fail-open
        _run_kontrola(user_id)   # 27. 11. 2026: kontrola vykonaného – za automatmi, fail-open
        _status["last_sync"] = _now()
        _status["queue_remaining"] = _queue_remaining()
        return {"ok": True, "core": core, "triaged": triaged,
                "queue_remaining": _status["queue_remaining"]}
    finally:
        _status["running"] = None
        _lock.release()


def run_batch_delete(user_id, group):
    """Hromadné presunutie skupiny (noise|spam, istota>=0.9) do Koša. Beží pod zámkom."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "error": Tx("už beží iný beh")}
    try:
        _status["running"] = f"delete:{group}"
        _status["last_protected"] = 0
        from src.modules import actions
        res = actions.batch_delete(user_id, group)
        _status["last_delete"] = _now()
        _status["last_protected"] = int(res.get("chranene") or 0)   # 25. 11. 2026: obrazovka povie, koľko chránených ostalo
        return res
    finally:
        _status["running"] = None
        _lock.release()


def run_batch_action(user_id, action, ids):
    """Hromadná akcia (mark_read|archive|delete) nad explicitným zoznamom rowids. Beží pod zámkom."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "error": Tx("už beží iný beh")}
    try:
        _status["running"] = f"batch:{action}"
        from src.modules import actions
        res = actions.batch_action(user_id, action, ids)
        _status["last_delete"] = _now()
        return res
    finally:
        _status["running"] = None
        _lock.release()


def run_batch_proposals(user_id, ids):
    """v7 „Spracovať podľa návrhu AI" nad zoznamom rowids. Beží pod zámkom."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "error": Tx("už beží iný beh")}
    try:
        _status["running"] = "batch:proposals"
        _status["last_protected"] = 0
        from src.modules import actions
        res = actions.batch_proposals(user_id, ids)
        _status["last_delete"] = _now()
        _status["last_protected"] = int(res.get("chranene") or 0)
        return res
    finally:
        _status["running"] = None
        _lock.release()


def run_batch_approve(user_id):
    """„Schváliť odporúčané": spam→Kôš, šum→Archív, ostatné high-conf→Prečítané. Beží pod zámkom."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "error": Tx("už beží iný beh")}
    try:
        _status["running"] = "approve"
        _status["last_protected"] = 0
        from src.modules import actions
        res = actions.batch_approve(user_id)
        _status["last_delete"] = _now()
        _status["last_protected"] = int(res.get("chranene") or 0)
        return res
    finally:
        _status["running"] = None
        _lock.release()


def run_empty_trash(user_id):
    """NATRVALO vyprázdni Gmail Kôš pre všetky účty usera. NEZVRATNÉ. Beží pod zámkom."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "error": Tx("už beží iný beh")}
    try:
        _status["running"] = "empty_trash"
        _status["last_protected"] = 0
        from src.modules import actions
        res = actions.empty_trash(user_id)
        _status["last_delete"] = _now()
        _status["last_protected"] = int(res.get("chranene") or 0)   # 25. 11. 2026: chránené ostali v Koši – obrazovka povie koľko
        return res
    finally:
        _status["running"] = None
        _lock.release()


def status():
    return dict(_status)
