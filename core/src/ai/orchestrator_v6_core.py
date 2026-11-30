"""Orchestrátor V6 – kontroly vlastníctva, validácie, čítacie a zápisové obsluhy základných akcií (krok 12b, 16. 11. 2026: vyčlenené z orchestrator_v6.py bez zmeny logiky; register ACTIONS a spätný import mien ostávajú v orchestrator_v6.py)."""
from src.store import db
from src.modules import audit, cases_v6, maintenance, notify_matrix, policy, roles as roles_mod
from src.i18n import Tx, Txi

SIMULATE_MAX = 200
CASE_MAILS = 10


# ── ownership ────────────────────────────────────────────────────────────────
def _is_admin(conn, uid):
    r = conn.execute("SELECT role FROM users WHERE id=?", (int(uid),)).fetchone()
    return bool(r and r["role"] == "admin")


def _owns_account(conn, uid, account_id):
    return bool(account_id) and db.get_account(conn, account_id, uid) is not None


def _owns_mail(conn, uid, rowid):
    return conn.execute("SELECT 1 FROM emails WHERE rowid=? AND user_id=?", (int(rowid), int(uid))).fetchone() is not None


def _owns_case_action(conn, uid, action_id):
    return conn.execute("SELECT 1 FROM case_actions WHERE id=? AND user_id=?", (int(action_id), int(uid))).fetchone() is not None


def _v_key(conn, uid, a):
    try:
        a["key"] = policy.norm_key(a.get("key"))
    except ValueError as e:
        return False, str(e)
    return True, None


def _v_rowid(conn, uid, a):
    return (True, None) if _owns_mail(conn, uid, a["rowid"]) else (False, Tx("neplatný alebo cudzí rowid"))


def _v_action(conn, uid, a):
    return (True, None) if _owns_case_action(conn, uid, a["action_id"]) else (False, Tx("akcia prípadu nenájdená alebo cudzia"))


def _v_account(conn, uid, a):
    return (True, None) if _owns_account(conn, uid, a["account_id"]) else (False, Tx("účet nenájdený alebo cudzí"))


def _v_mute(conn, uid, a):
    if a["role_id"] not in roles_mod.role_ids_for_user(conn, uid):
        return False, Tx("nemáš rolu {1}", **{"1": a['role_id']})
    return True, None


def _v_set_role(conn, uid, a):
    if not _is_admin(conn, uid):
        return False, Tx("set_role môže len admin")
    if not roles_mod.get_role(conn, a["role_id"]):
        return False, Tx("neznáma rola: {1}", **{"1": a['role_id']})
    target = a.get("user_id", uid)
    if not conn.execute("SELECT 1 FROM users WHERE id=?", (int(target),)).fetchone():
        return False, Tx("user neexistuje")
    a["user_id"] = int(target)
    return True, None


# ── READ ─────────────────────────────────────────────────────────────────────
def _read_mailbox_report(conn, user_id, account_id=None, **_):
    if not _owns_account(conn, user_id, account_id):
        return {"error": Tx("účet nenájdený alebo cudzí")}
    rep = maintenance.report(conn, user_id, account_id)
    if not rep.get("ok"):
        return {"ok": False, "error": rep.get("error")}
    return {"ok": True, "account_id": account_id, "email": rep["email"], "folders": rep["folders"], "total_mb": rep["total_mb"],
            "inbox": rep["inbox"], "top_senders": rep["top_senders"], "quota_warn_mb": rep["quota_warn_mb"],
            "over_quota": rep["over_quota"]}


def _read_list_policies(conn, user_id, **_):
    rows = policy.list_policies(conn, user_id, policy.user_roles(conn, user_id))
    return {"count": len(rows), "modes": policy.get_modes(conn, user_id), "policies": [
        {"key": r["key"], "verdict": r["verdict"], "source": r["source"], "scope": r["scope"], "force": bool(r["force"]),
         "hits": r["hits"]} for r in rows[:200]]}


def _read_policy_simulate(conn, user_id, limit=50, **_):
    items = policy.simulate(conn, user_id, min(max(1, int(limit or 50)), SIMULATE_MAX))
    return {"count": len(items), "items": [{"rowid": i["email_id"], "from": i["from"], "subject": (i["subject"] or "")[:80],
                                             "verdict": i["verdict"], "source": i["source"], "would_do": i["would_do"]} for i in items]}


def _read_case_detail(conn, user_id, case_id=None, **_):
    from src.modules import cases as cases_mod
    cid = str(case_id or "").strip().lower()
    c = db.get_case(conn, cid, user_id)
    if not c:
        if cases_v6.is_follower(conn, cid, user_id):   # follower: len meta + udalosti (maily patria ownerovi)
            return {"id": cid, "follower": True, **cases_v6.case_meta(conn, user_id, cid),
                    "events": cases_v6.events(conn, user_id, cid, 10)}
        return {"error": Tx("prípad nenájdený")}
    kind = c["kind"] or ("email" if "@" in cid else "domain")
    m = cases_mod._case_match(kind)
    mails = conn.execute(
        f"SELECT rowid, from_addr, subject, date, unread, starred FROM emails WHERE {m} AND user_id=? "
        f"AND COALESCE(folder,'') NOT IN ('archived','trash') ORDER BY ts DESC LIMIT ?", (cid, user_id, CASE_MAILS)).fetchall()
    acts = cases_mod.case_actions_view(conn, user_id, cid)
    return {"id": cid, "kind": kind, "state": cases_mod.compute_case_state(conn, cid, kind, user_id),
            "watched": bool(c["watched"]), "blocked": bool(c["blocked"]), "notes": c["notes"],
            **cases_v6.case_meta(conn, user_id, cid),
            "actions": [{k: a[k] for k in ("id", "kind", "status", "open", "subject", "from", "email_rowid")} for a in acts],
            "mails": [{"rowid": r["rowid"], "from": r["from_addr"], "subject": (r["subject"] or "")[:80], "date": r["date"],
                       "unread": bool(r["unread"]), "starred": bool(r["starred"])} for r in mails]}


# ── WRITE exec (uid, args, actor) — vlastné spojenie, commit, audit ──────────
def _exec_policy(uid, a, actor, verdict=None, action="policy_set"):
    conn = db.get_conn()
    try:
        try:
            row = policy.set_policy(conn, uid, a["key"], verdict or a["verdict"], source="user", scope="me",
                                    force=bool(a.get("force")), reason=a.get("reason"))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        audit.log(conn, uid, actor, action, row["key"], None, ok=True,
                  detail=f"verdict={row['verdict']} scope=me force={row['force']}")
        conn.commit()
        return {"ok": True, "policy": row}
    finally:
        conn.close()


def _exec_watch(uid, a, actor):
    """25. 11. 2026: nepovinný `title` (najviac cases_create.NAZOV_MAX znakov) = názov prípadu, rovnako ako „＋ Založiť prípad“
    (cases_create.zaloz): medzery zlúčené, aj existujúcemu prípadu; bez `title` sa názov nemení."""
    import re
    from src.modules import cases as cases_mod
    from src.modules.cases_create import NAZOV_MAX
    nazov = re.sub(r"\s+", " ", str(a.get("title") or "")).strip()
    if len(nazov) > NAZOV_MAX:
        return {"ok": False, "error": Tx("Názov je pridlhý (najviac {n} znakov)", n=NAZOV_MAX)}
    res = _exec_policy(uid, dict(a, reason=a.get("reason") or Txi("sleduj (chat/telegram/mcp)")), actor, verdict="watch", action="watch_sender")
    if not res.get("ok"):
        return res
    typ, _, val = a["key"].partition(":")
    case = cases_mod.watch_case(val, uid, kind=typ)
    if nazov and case.get("ok"):
        conn = db.get_conn()
        try:
            db.upsert_case(conn, case["id"], {"title": nazov}, user_id=uid)
            conn.commit()
        finally:
            conn.close()
        case["title"] = nazov
    return {"ok": True, "policy": res["policy"], "case": case}


def _exec_unwatch(uid, a, actor):
    from src.modules import cases as cases_mod
    conn = db.get_conn()
    try:
        cur = policy.get_policy(conn, uid, a["key"])
        removed = 0
        if cur and cur["verdict"] in ("watch", "case"):
            removed = policy.delete_policy(conn, uid, a["key"])
        typ, _, val = a["key"].partition(":")
        had_case = db.get_case(conn, val, uid) is not None
        audit.log(conn, uid, actor, "unwatch_sender", a["key"], None, ok=True, detail=f"policy_removed={removed} case={int(had_case)}")
        conn.commit()
    finally:
        conn.close()
    if had_case:
        cases_mod.unwatch_case(val, uid)
    return {"ok": True, "policy_removed": removed, "case_unwatched": had_case}


def _exec_case_status(status):
    def _run(uid, a, actor):
        from src.modules import cases as cases_mod
        res = cases_mod.set_case_action_status(uid, a["action_id"], status)
        conn = db.get_conn()
        try:
            audit.log(conn, uid, actor, f"case_action_{status}", a["action_id"], None, ok=bool(res.get("ok")),
                      detail=res.get("error") or f"case={res.get('case_id')} state={res.get('state')}", commit=True)
        finally:
            conn.close()
        return res
    return _run


def _exec_mute(uid, a, actor):
    conn = db.get_conn()
    try:
        cur = conn.execute("SELECT min_level FROM notify_rules WHERE user_id=? AND role_id=? AND event=?",
                           (uid, a["role_id"], a["event"])).fetchone()
        try:
            rule = notify_matrix.set_rule(conn, uid, a["role_id"], a["event"], channel="none",
                                          min_level=cur["min_level"] if cur else None)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        audit.log(conn, uid, actor, "notify_rules_set", f"{a['role_id']}:{a['event']}", None, ok=True, detail="channel=none")
        conn.commit()
        return {"ok": True, "rule": rule}
    finally:
        conn.close()


def _exec_set_role(uid, a, actor):
    conn = db.get_conn()
    try:
        target = int(a.get("user_id", uid))
        have = set(roles_mod.role_ids_for_user(conn, target))
        want = (have | {a["role_id"]}) if a["on"] else (have - {a["role_id"]})
        try:
            added, removed = roles_mod.assign(conn, target, sorted(want))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        for rid in added:
            notify_matrix.ensure_defaults(conn, target, rid)
        audit.log(conn, uid, actor, "role_assign", str(target), None, ok=True, detail=f"added={added} removed={removed}")
        conn.commit()
        return {"ok": True, "user_id": target, "roles": sorted(want), "added": added, "removed": removed}
    finally:
        conn.close()


def _exec_cleanup(uid, a, actor):
    conn = db.get_conn()
    try:
        return maintenance.cleanup(conn, uid, a["account_id"], dry_run=False, max_age_days=a.get("max_age_days"), actor=actor)
    finally:
        conn.close()


def _label_cleanup(conn, uid, a):
    """Návrh MUSÍ obsahovať dry-run výsledok (spec F4.1) — počty per odosielateľ + MB v labeli."""
    dry = maintenance.cleanup(conn, uid, a["account_id"], dry_run=True, max_age_days=a.get("max_age_days"), actor="chat")
    email_ = dry.get("email") or a["account_id"]
    if not dry.get("ok"):
        a["_dry_run"] = {"error": dry.get("error")}
        return Tx("NATRVALO vyčistiť INBOX {email_} — dry-run zlyhal: {1}", email_=email_, **{"1": dry.get('error')})
    a["_dry_run"] = {k: dry.get(k) for k in ("candidates", "mb", "max_age_days", "per_sender")}
    top = ", ".join(f"{p['key']} {p['count']}× ({p['mb']} MB)" for p in dry["per_sender"][:8]) or Tx("nič")
    return (Tx("NATRVALO zmazať {1} správ ({2} MB) z INBOX {email_} starších ako {3} d od odosielateľov s policy šum/blok (UNFLAGGED; mbox záloha pred mazaním) — dry-run: {top}", email_=email_, top=top, **{"1": dry['candidates'], "2": dry['mb'], "3": dry['max_age_days']}))
