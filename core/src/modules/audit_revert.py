"""F2 (5. 11. 2026, plán ux-audit §4 „Nastavenia › Audit" + §6): stránka Audit — posledných 50 mutácií s „vrátiť".

recent(conn, user_id, limit): riadky audit_log usera (bez per-mail riadkov hromadných behov „bulk uid=…"/„bulk z …"
a bez udalostí prípadov event:*), s príznakmi revertable / reverted_by / undo_of a čitateľným cieľom.
revert(user_id, audit_id): inverzia podľa actions_bulk.INVERSE — jednotlivá akcia (target = emails.id) aj hromadný beh
(bulk_<akcia> → bulk_log.applied). Owner-scoped: cudzí záznam → 403 (code v odpovedi), už vrátený → 400.
Vykonanie ide vždy cez actions_bulk.start(undo_of=audit_id): done/undone synchrónne, IMAP akcie na pozadí.
"""
import re

from src.store import db
from src.modules import actions_bulk
from src.i18n import Tx, Tx_

ACTION_LABEL = {**actions_bulk.LABEL, "create_task": Tx_("úloha z mailu"), "reply": Tx_("odpoveď", _kontext="sluzba_posta"), "forward": Tx_("preposlané"),
                "reply_match": Tx_("odpoveď zo Sent"), "empty_trash": Tx_("Kôš vyprázdnený"), "proposals_dismiss_old": Tx_("staré návrhy zahodené"),
                "case_preskumat": Tx_("prípad → asistent"), "login_failed": Tx_("neúspešné prihlásenie"), "login_locked": Tx_("účet zamknutý"),
                "pw_reset_request": Tx_("žiadosť o nové heslo"), "pw_reset_done": Tx_("heslo zmenené")}
_UNDO_RE = re.compile(r"undo_of=(\d+)")


def _nazov(tabulka, kluc):
    """Názov akcie v jazyku požiadavky; neznámy kľúč ostáva kódom (v slovníku nie je)."""
    return Tx(tabulka[kluc], _kontext="sluzba_posta") if kluc in tabulka else kluc


def _label(action):
    if action.startswith("bulk_"):
        return Tx("hromadne: ") + _nazov(actions_bulk.LABEL, action[5:])
    if action.startswith("case_action_"):
        return Tx("akcia prípadu → ") + action[len("case_action_"):]
    if action.startswith("task_"):
        return Tx("úloha: ") + action[5:]
    if action.startswith("draft_"):
        return Tx("navrhnutá odpoveď: ") + action[6:]
    return _nazov(ACTION_LABEL, action)


def recent(conn, user_id, limit=50):
    actions_bulk.ensure(conn)
    rows = conn.execute(
        "SELECT id, ts, actor, action, target, account_id, ok, detail FROM audit_log WHERE user_id=? "
        "AND action NOT LIKE 'event:%' AND COALESCE(detail,'') NOT LIKE 'bulk uid=%' AND COALESCE(detail,'') NOT LIKE 'bulk z %' "
        "ORDER BY id DESC LIMIT ?", (user_id, int(limit))).fetchall()
    reverted = {}   # audit id pôvodného behu → id riadku, ktorý ho vrátil
    for r in conn.execute("SELECT id, detail FROM audit_log WHERE user_id=? AND detail LIKE '%undo_of=%' ORDER BY id",
                          (user_id,)):
        m = _UNDO_RE.search(r["detail"] or "")
        if m:
            reverted.setdefault(int(m.group(1)), r["id"])
    out = []
    for r in rows:
        d = dict(r)
        d["label"] = _label(d["action"] or "")
        d["n"] = 1
        d["subject"] = None
        m = _UNDO_RE.search(d["detail"] or "")
        d["undo_of"] = int(m.group(1)) if m else None
        d["reverted_by"] = reverted.get(d["id"])
        inv, bulk = None, None
        if (d["action"] or "").startswith("bulk_"):
            inv = actions_bulk.INVERSE.get(d["action"][5:])
            try:
                bulk = actions_bulk.get(conn, user_id, int(str(d["target"] or "").split("#")[-1]))
            except (ValueError, TypeError):
                bulk = None
            if bulk:
                d["n"] = bulk["n"]; d["affected"] = bulk["affected"]; d["bulk_status"] = bulk["status"]
                if bulk["status"] != "done" or not bulk["applied"]:
                    inv = None
        elif d["action"] in actions_bulk.INVERSE and d["target"]:
            inv = actions_bulk.INVERSE[d["action"]]
            e = conn.execute("SELECT rowid, subject FROM emails WHERE id=? AND user_id=?", (d["target"], user_id)).fetchone()
            d["subject"] = (e["subject"] if e else None)
            if not e:
                inv = None   # správa už nie je v DB (natrvalo vymazaná)
        d["inverse"] = inv
        d["revertable"] = bool(inv and d["ok"] and not d["reverted_by"])
        out.append(d)
    return out


def revert(user_id, audit_id, actor="ui"):
    """→ dict s 'code' pri chybe (403 cudzí, 404 neexistuje, 400 bez inverzie/už vrátené)."""
    try:
        audit_id = int(audit_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": Tx("zlé id"), "code": 400}
    conn = db.get_conn()
    try:
        actions_bulk.ensure(conn)
        r = conn.execute("SELECT * FROM audit_log WHERE id=?", (audit_id,)).fetchone()
        if not r:
            return {"ok": False, "error": Tx("záznam nenájdený"), "code": 404}
        if int(r["user_id"] or 0) != int(user_id):
            return {"ok": False, "error": Tx("cudzí záznam"), "code": 403}
        if not r["ok"]:
            return {"ok": False, "error": Tx("neúspešná akcia sa nevracia"), "code": 400}
        done = conn.execute("SELECT id FROM audit_log WHERE user_id=? AND detail LIKE ? LIMIT 1",
                            (user_id, f"%undo_of={audit_id}%")).fetchone()
        if done:
            return {"ok": False, "error": Tx("už vrátené (záznam #{1})", **{"1": done['id']}), "code": 400}
        action = r["action"] or ""
        if action.startswith("bulk_"):
            inv = actions_bulk.INVERSE.get(action[5:])
            try:
                bulk = actions_bulk.get(conn, user_id, int(str(r["target"] or "").split("#")[-1]))
            except (ValueError, TypeError):
                bulk = None
            if not inv or not bulk or bulk["status"] != "done" or not bulk["applied"]:
                return {"ok": False, "error": Tx("pre tento beh neexistuje inverzia"), "code": 400}
            ids = bulk["applied"]
        else:
            inv = actions_bulk.INVERSE.get(action)
            e = conn.execute("SELECT rowid FROM emails WHERE id=? AND user_id=?", (r["target"], user_id)).fetchone()
            if not inv or not e:
                return {"ok": False, "error": Tx("pre túto akciu neexistuje inverzia"), "code": 400}
            ids = [e["rowid"]]
    finally:
        conn.close()
    res = actions_bulk.start(user_id, inv, ids, actor=actor, undo_of=audit_id)
    return {**res, "reverted": audit_id}
