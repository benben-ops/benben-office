"""F5a (5. 11. 2026, plán plans/plan-skupiny-automatika-v1-2026-11-05.md §3 b, §6 F5a): celá skupina klikom.

process_group(uid, gid, action, scope)   akcia nad VŠETKÝMI mailmi skupiny v stave scope (all|unread|read|open) — server vyberie id sám
                                          (groups.group_mails, strop actions_bulk.MAX_IDS = 5 000, nie len zobrazené / vybrané):
  - mailové akcie (mark_read | mark_unread | archive | delete | done | flag | unflag) → actions_bulk.start (bulk_log + súhrnný audit
    bulk_<akcia> → „Späť" 10 s v UI a Nastavenia › Audit „vrátiť"; done synchrónne, IMAP akcie na pozadí pod run._lock),
  - case / policy → per odosielateľ synchrónne (groups_auto._exec_senders; bez inverzie),
  - ai_proposals → run.run_batch_proposals na pozadí (každý mail svoju navrhnutú akciu),
  + vždy audit `group_process` target=<group_id> detail "group n=… action=… scope=…".
Kôš = vždy len presun do Koša; purge tu neexistuje (brzda v kóde). Owner-scoped: cudzia skupina 403, neexistujúca 404.
Vyčlenené z groups_auto.py (limit 800 riadkov); routa POST /api/groups/<id>/process v routes_group_auto.py.
"""
import threading

from src.store import db
from src.modules import groups, groups_auto, povod
from src.i18n import Tx, Txi

PROCESS_ACTIONS = ("mark_read", "mark_unread", "archive", "delete", "done", "flag", "unflag", "case", "policy", "ai_proposals")
PROCESS_SCOPES = ("all", "unread", "read", "open")


def process_group(user_id, group_id, action, scope="all", actor="ui", policy_verdict=None):
    """→ dict (code pri chybe: 400/403/404; busy=True pri prebiehajúcom behu). Mailové akcie vracajú výsledok actions_bulk.start."""
    from src.modules import actions_bulk, audit
    if action not in PROCESS_ACTIONS:
        return {"ok": False, "error": Tx("nepovolená akcia: {action}", action=action), "code": 400}
    if scope not in PROCESS_SCOPES:
        return {"ok": False, "error": Tx("scope musí byť all|unread|read|open"), "code": 400}
    conn = db.get_conn()
    try:
        g = groups.get_group(conn, user_id, group_id)
        if not g:
            exists = conn.execute("SELECT 1 FROM mail_groups WHERE id=?", (str(group_id),)).fetchone()
            return {"ok": False, "error": Tx("skupina je cudzia") if exists else Tx("skupina nenájdená"), "code": 403 if exists else 404}
        ids = groups.group_mails(conn, user_id, group_id, state=scope, limit=actions_bulk.MAX_IDS) or []
        if not ids:
            return {"ok": False, "error": Tx("v tomto stave skupina nemá žiadne maily"), "code": 400}
        rows = []
        if action in ("case", "policy"):
            qm = ",".join("?" * len(ids))
            rows = conn.execute(f"SELECT rowid, id, from_addr, domain FROM emails WHERE user_id=? AND rowid IN ({qm})", (user_id, *ids)).fetchall()
    finally:
        conn.close()
    base = {"group_id": str(group_id), "scope": scope, "n": len(ids), "action": action, "label": Tx(groups_auto.LABEL[action]) if action in groups_auto.LABEL else action}

    def _audit(detail, ok=True):
        c = db.get_conn()
        try:
            audit.log(c, user_id, actor, "group_process", str(group_id), None, ok=ok, detail=detail, commit=True)
        finally:
            c.close()

    if action == "ai_proposals":
        from src.pipeline import run
        if run.status()["running"]:
            return {**base, "ok": False, "error": Tx("beh už prebieha: ") + str(run.status()["running"]), "busy": True}
        threading.Thread(target=povod.vlakno(run.run_batch_proposals), args=(user_id, ids), daemon=True).start()   # 23. 11. 2026: značka pôvodu volajúceho (ak ju má)
        _audit(Txi("group n={len(ids)} action=ai_proposals scope={scope} (podľa návrhov AI, na pozadí)", scope=scope, **{"len(ids)": len(ids)}))
        return {**base, "ok": True, "started": True}
    if action in ("case", "policy"):
        if action == "policy":
            from src.modules import policy
            if policy_verdict not in policy.VERDICTS:
                return {"ok": False, "error": Tx("chýba verdikt (case|watch|normal|noise|block)"), "code": 400}
        a = {"params": {"policy_verdict": policy_verdict}, "group_id": str(group_id)}
        r = groups_auto._exec_senders(user_id, action, a, rows, None, str(group_id), actor)
        _audit(f"group n={len(r['applied'])}/{len(ids)} action={action} scope={scope}" + (f" verdict={policy_verdict}" if policy_verdict else ""))
        return {**base, "ok": True, "done": True, "affected": len(r["applied"]), "applied": r["applied"], "failed": r["failed"], "audit_id": r["audit_id"]}
    res = actions_bulk.start(user_id, action, ids, actor=actor)
    if not res.get("ok"):
        return {**base, **res}
    _audit(f"group n={len(ids)} action={action} scope={scope} bulk#{res.get('bulk_id')}")
    return {**base, **res}
