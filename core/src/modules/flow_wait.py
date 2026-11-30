"""F4 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §4 „Čaká na mňa – lehota, význam" + §6 F4):
sekcia „Čaká sa na odpoveď" — lehota a automatické uzavretie.

Čakajúci mail = ai_kind='wait' v Doručených bez ✔ Hotovo (decisions done bez neskoršieho undone — actions_done.handled_map).
  lehota      nastavenie `wait.days` (per user, Nastavenia › Čaká sa na odpoveď; predvolene DEFAULT_DAYS) — mail je „po lehote",
              keď od prijatia (emails.ts; triage nemá vlastný čas) uplynulo viac než wait.days dní → m.overdue_wait (serialize),
              COUNTS.overdue_wait (riadok Dnes v Triage, chip ⌛ na karte — ui/flow.js). Nič sa neposiela na Telegram
              (notify.due_reminders je mechanizmus akcií prípadu, nie mailov; žiadna nová cesta von).
  auto_close  nový prijatý mail od toho istého odosielateľa (rovnaký from_addr) ALEBO z toho istého vlákna (thread_ref = id
              čakajúceho mailu / rovnaký koreň vlákna) s ts > ts čakajúceho → decisions(type='done', payload.source='auto_wait')
              + autoproc.on_decision + audit (actor auto_wait). DB-only (bez IMAP), idempotentné (uzavretý mail už nie je čakajúci).
  run_all     hook v run.run_fetch za detekciou skupín (2 riadky); user_id=None = všetci useri.
Dry-run / ostrý beh nad DB: scripts/f18_wait_dryrun.py (--apply).
"""
import json
import time
import uuid

from src.store import db
from src.modules import audit, autoproc
from src.i18n import Txi

SETTING_DAYS = "wait.days"
DEFAULT_DAYS = 7            # plán §4: lehota „čaká sa" = 7 dní (zmena v Nastaveniach, kľúč wait.days)
SOURCE = "auto_wait"
ACTOR = "auto_wait"
_INBOX = "COALESCE(folder,'') NOT IN ('archived','trash')"


def wait_days(conn, user_id):
    """Lehota v dňoch (wait.days usera, inak DEFAULT_DAYS); neplatná hodnota → DEFAULT_DAYS."""
    try:
        d = int(float(db.get_setting(conn, SETTING_DAYS, user_id) or DEFAULT_DAYS))
    except (TypeError, ValueError):
        d = DEFAULT_DAYS
    return d if d > 0 else DEFAULT_DAYS


def _handled(conn, user_id):
    from src.modules import actions_done
    return actions_done.handled_map(conn, user_id)


def waiting_rows(conn, user_id):
    """Otvorené čakajúce maily usera (ai_kind='wait', Doručené, bez ✔ Hotovo) — riadky emails."""
    handled = _handled(conn, user_id)
    rows = conn.execute(
        f"SELECT rowid, id, account_id, from_addr, from_name, subject, ts, thread_ref FROM emails "
        f"WHERE user_id=? AND ai_kind='wait' AND {_INBOX} ORDER BY ts", (user_id,)).fetchall()
    return [r for r in rows if r["id"] not in handled]


def overdue_set(conn, user_id, now=None):
    """{email_id} čakajúcich mailov po lehote (vek od prijatia > wait.days)."""
    now = int(now or time.time())
    cutoff = now - wait_days(conn, user_id) * 86400
    return {r["id"] for r in waiting_rows(conn, user_id) if (r["ts"] or 0) < cutoff}


def newer_from_sender(conn, user_id, w):
    """Najstarší novší mail od toho istého odosielateľa alebo z toho istého vlákna (po dátume čakajúceho mailu), alebo None."""
    return conn.execute(
        "SELECT id, from_addr, ts, thread_ref FROM emails WHERE user_id=? AND id!=? AND COALESCE(ts,0)>? "
        "AND (from_addr=? OR thread_ref=? OR (?!='' AND thread_ref=?)) ORDER BY ts LIMIT 1",
        (user_id, w["id"], w["ts"] or 0, (w["from_addr"] or ""), w["id"], (w["thread_ref"] or ""), (w["thread_ref"] or ""))
    ).fetchone()


def candidates(conn, user_id):
    """[(čakajúci mail, novší mail)] — čo by auto_close uzavrelo (nič nezapisuje)."""
    out = []
    for w in waiting_rows(conn, user_id):
        n = newer_from_sender(conn, user_id, w)
        if n is not None:
            out.append((w, n))
    return out


def auto_close(conn, user_id, dry_run=False, actor=ACTOR):
    """Uzavrie čakajúce maily, ku ktorým prišiel novší mail od odosielateľa/z vlákna. Vracia {closed, items}.
    dry_run=True → len zoznam, DB nedotknutá. Commit robí volajúci."""
    items = []
    for w, n in candidates(conn, user_id):
        why = Txi("vlákno") if (n["from_addr"] or "") != (w["from_addr"] or "") else Txi("odosielateľ")
        items.append({"email_id": w["id"], "rowid": w["rowid"], "from_addr": w["from_addr"], "subject": w["subject"],
                      "ts": w["ts"], "by_email_id": n["id"], "by_ts": n["ts"], "match": why})
        if dry_run:
            continue
        now = db._now()
        conn.execute(
            """INSERT INTO decisions(id, user_id, email_id, type, state, payload, recorded_at, executed_at)
               VALUES (?, ?, ?, 'done', 'executed', ?, ?, ?)""",
            (str(uuid.uuid4()), user_id, w["id"],
             json.dumps({"source": SOURCE, "by_email_id": n["id"], "by_ts": n["ts"], "match": why}), now, now))
        autoproc.on_decision(conn, user_id, w["id"], "done")
        audit.log(conn, user_id, actor, "done", w["id"], w["account_id"], ok=True,
                  detail=Txi("{SOURCE}: novší mail ({why}) {1}", SOURCE=SOURCE, why=why, **{"1": n['id']})[:500])
    return {"closed": 0 if dry_run else len(items), "candidates": len(items), "items": items}


def run_all(user_id=None):
    """Hook po fetch (run.run_fetch): auto-uzavretie pre jedného alebo všetkých userov. Vracia {user_id: closed}."""
    conn = db.get_conn()
    try:
        uids = [user_id] if user_id is not None else [r[0] for r in conn.execute("SELECT id FROM users")]
        out = {}
        for uid in uids:
            res = auto_close(conn, uid)
            out[uid] = res["closed"]
            if res["closed"]:
                conn.commit()
                print(f"  ⏳ čaká sa (user {uid}): auto-uzavreté {res['closed']} (nový mail od odosielateľa)")
        return out
    finally:
        conn.close()
