"""F1 (5. 11. 2026, plán ux-audit §6): odpoveď zo Sent → mail je „odpovedaný".

Po sync Odoslanej pošty (sync_sent.sync_all, hook 1 riadok) sa spárujú sent_emails s prijatými mailmi
PRIMÁRNE cez hlavičky In-Reply-To / References (sync_sent ich už sťahuje → sent_emails.thread_ref = emails.id).
Zhoda → decisions(type='reply', payload.source='sent') + autoproc.on_decision + reconcile case_actions prípadu
(akcia `reply` sa uzavrie ako „odpoveď odoslaná" — rovnaký vzor ako odpoveď z aplikácie).
Idempotentné: mail s existujúcim decisions reply (z aplikácie alebo zo Sent) sa nezapisuje znova.

Fallback (adresát = odosielateľ + predmet „Re: <predmet>") sa NIKDY nezapisuje automaticky — iba sa vykáže
v dry-run reporte scripts/f15_mark_replied.py (riziko falošného spárovania, plán §6 F1 riziká).
"""
import json
import re
import uuid
from datetime import datetime, timezone

from src.store import db
from src.modules import audit, autoproc

_RE_PREFIX = re.compile(r"^\s*((re|odp|aw|fwd?|fw)\s*:\s*)+", re.I)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _norm_subject(s):
    return _RE_PREFIX.sub("", (s or "")).strip().lower()


def candidates(conn, user_id):
    """Zhody podľa hlavičiek bez existujúceho decisions reply — 1 riadok na mail (najstaršia odpoveď)."""
    rows = conn.execute(
        """SELECT s.id AS sent_id, s.account_id, s.ts AS sent_ts, s.origin,
                  e.id AS email_id, e.rowid AS email_rowid, e.from_addr, e.domain, e.ts AS email_ts,
                  e.ai_kind, e.ai_category, e.folder
           FROM sent_emails s JOIN emails e ON e.id = s.thread_ref AND e.user_id = s.user_id
           WHERE s.user_id=? AND s.thread_ref IS NOT NULL AND s.thread_ref != ''
             AND NOT EXISTS (SELECT 1 FROM decisions d
                             WHERE d.user_id = e.user_id AND d.email_id = e.id AND d.type = 'reply')
           ORDER BY s.ts, s.id""", (user_id,)).fetchall()
    seen, out = set(), []
    for r in rows:
        if r["email_id"] in seen:
            continue
        seen.add(r["email_id"])
        out.append(r)
    return out


def fallback_candidates(conn, user_id):
    """LEN pre dry-run report: odoslané bez zhody hlavičiek, kde adresát = odosielateľ prijatého mailu a predmet je
    „Re: <predmet>" (po odstránení Re/Odp/Fwd prefixov rovnaký), odpoveď neskôr než prijatý mail, bez decisions reply."""
    sent = conn.execute(
        """SELECT s.id AS sent_id, s.account_id, s.ts AS sent_ts, s.to_addr, s.subject
           FROM sent_emails s
           WHERE s.user_id=? AND NOT EXISTS (SELECT 1 FROM emails e WHERE e.id = s.thread_ref AND e.user_id = s.user_id)
             AND s.to_addr IS NOT NULL AND s.to_addr != ''""", (user_id,)).fetchall()
    out, seen = [], set()
    for s in sent:
        subj = _norm_subject(s["subject"])
        if not subj:
            continue
        for addr in [a.strip().lower() for a in (s["to_addr"] or "").split(",") if a.strip()]:
            for e in conn.execute(
                    """SELECT e.id AS email_id, e.rowid AS email_rowid, e.subject, e.ts AS email_ts, e.ai_kind, e.ai_category,
                              e.folder
                       FROM emails e WHERE e.user_id=? AND LOWER(e.from_addr)=? AND e.ts < ?
                         AND NOT EXISTS (SELECT 1 FROM decisions d WHERE d.user_id=e.user_id AND d.email_id=e.id AND d.type='reply')
                       ORDER BY e.ts DESC LIMIT 20""", (user_id, addr, s["sent_ts"] or 0)):
                if _norm_subject(e["subject"]) == subj and e["email_id"] not in seen:
                    seen.add(e["email_id"])
                    out.append({"sent_id": s["sent_id"], "account_id": s["account_id"], "sent_ts": s["sent_ts"],
                                "email_id": e["email_id"], "email_rowid": e["email_rowid"], "email_ts": e["email_ts"],
                                "ai_kind": e["ai_kind"], "ai_category": e["ai_category"], "folder": e["folder"]})
                    break
    return out


def _case_of(cases, from_addr, domain):
    fa, dm = (from_addr or "").lower(), (domain or "").lower()
    for cid, r in cases.items():
        if not r["watched"] or r["blocked"]:
            continue
        if (r["kind"] or "domain") == "email" and cid.lower() == fa:
            return cid
        if (r["kind"] or "domain") == "domain" and cid.lower() == dm:
            return cid
    return None


def run(conn, user_id, actor="sync"):
    """Zapíše decisions reply (source=sent) pre zhody podľa hlavičiek + reconcile prípadov. Commit robí táto funkcia.
    Vracia {matched, cases}."""
    from src.modules import cases as cases_mod
    matched, touched = 0, set()
    cases = db.all_cases(conn, user_id)
    for c in candidates(conn, user_id):
        conn.execute(
            """INSERT INTO decisions(id, user_id, email_id, type, state, payload, recorded_at, executed_at)
               VALUES (?, ?, ?, 'reply', 'executed', ?, ?, ?)""",
            (str(uuid.uuid4()), user_id, c["email_id"],
             json.dumps({"source": "sent", "sent_id": c["sent_id"], "account_id": c["account_id"],
                         "origin": c["origin"]}), _now(), _now()))
        autoproc.on_decision(conn, user_id, c["email_id"], "reply")
        matched += 1
        cid = _case_of(cases, c["from_addr"], c["domain"])
        if cid:
            touched.add(cid)
    if matched:
        audit.log(conn, user_id, actor, "reply_match", f"user:{user_id}", None, ok=True,
                  detail=f"matched={matched} cases={len(touched)} (In-Reply-To/References)")
        conn.commit()
    for cid in touched:
        try:
            cases_mod.reconcile_case_actions(user_id, cid, conn)
        except Exception as e:  # noqa: BLE001 — reconcile nikdy nezhodí párovanie
            print(f"  ⚠️ reply_match reconcile {cid}: {type(e).__name__}: {e}")
    return {"matched": matched, "cases": len(touched)}


def run_safe(conn, user_id):
    """Pre hook v sync_sent.sync_all: nikdy nevyhodí výnimku (sync Sent musí dobehnúť)."""
    try:
        res = run(conn, user_id)
        if res["matched"]:
            print(f"  ✓ Odpovede zo Sent (user {user_id}): spárované {res['matched']}, prípady {res['cases']}")
        return res
    except Exception as e:  # noqa: BLE001
        conn.rollback()
        print(f"  ⚠️ reply_match (user {user_id}): {type(e).__name__}: {e}")
        return {"matched": 0, "cases": 0, "error": f"{type(e).__name__}: {str(e)[:160]}"}
