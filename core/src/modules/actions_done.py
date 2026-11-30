"""F1 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §6): stav mailu „vybavené".

Nový typ akcie `done` (+ inverzia `undone`) — JEDINÁ DB-only mutácia stavu mailu okrem create_task: nič sa neposiela na IMAP,
emails.unread/starred/folder sa NEMENÍ (invariant IMAP-first ostáva neporušený). Zapisuje sa iba append-only
decisions(type='done'|'undone') cez mail_state.record_decision; `handled` = posledné z dvojice done/undone je done.
Sekcie Treba odpovedať / Čaká na mňa filtrujú !handled (ui/counts.js), Triage sa NEMENÍ (ZERO CHANGE).

Routy (hook v app.py, 1 riadok): POST /api/action {type: done|undone, id} a POST /api/batch {action: done|undone, ids[]}.
Hromadná verzia beží synchrónne (bez IMAP → milisekundy), nie na pozadí ako batch_action.
"""
import json

from src.store import db
from src.modules import audit, autoproc, mail_state
from src.i18n import Tx, Txi

TYPES = ("done", "undone")


def _row(conn, rowid, user_id):
    return conn.execute("SELECT rowid, id, account_id FROM emails WHERE rowid=? AND user_id=?",
                        (rowid, user_id)).fetchone()


def set_done(rowid, user_id, atype="done", actor="ui", conn=None):
    """Zapíše decisions(done|undone) pre vlastný mail. Bez IMAP. `done` uzavrie pending návrh AI (on_decision →
    'changed', lebo návrh nebol 'done'); `undone` návrh nechá tak. Vracia {ok, id, handled}."""
    if atype not in TYPES:
        return {"ok": False, "error": Tx("neznáma akcia: {atype}", atype=atype)}
    own = conn is None
    if own:
        conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        if not r:
            return {"ok": False, "error": Tx("správa nenájdená")}
        mail_state.record_decision(conn, r["id"], atype, user_id)   # 'done' nie je v _LEARN_ACTIONS → on_decision nižšie
        if atype == "done":
            autoproc.on_decision(conn, user_id, r["id"], "done")
        audit.log(conn, user_id, actor, atype, r["id"], r["account_id"], ok=True, detail=Txi("db-only (bez IMAP)"))
        if own:
            conn.commit()
        return {"ok": True, "id": int(r["rowid"]), "handled": atype == "done"}
    finally:
        if own:
            conn.close()


def batch(user_id, atype, ids, actor="ui"):
    """Hromadné done|undone nad explicitným zoznamom rowids (owner-scoped; cudzie id → failed)."""
    if atype not in TYPES:
        return {"ok": False, "error": Tx("neznáma akcia: {atype}", atype=atype)}
    try:
        ids = [int(x) for x in (ids or [])]
    except (TypeError, ValueError):
        return {"ok": False, "error": Tx("neplatné id v zozname")}
    out = {"ok": True, "affected": 0, "applied": [], "failed": []}
    if not ids:
        return out
    conn = db.get_conn()
    try:
        for rid in ids:
            res = set_done(rid, user_id, atype, actor, conn=conn)
            if res.get("ok"):
                out["applied"].append(rid)
            else:
                out["failed"].append({"id": rid, "error": res.get("error", "?")})
        conn.commit()
    finally:
        conn.close()
    out["affected"] = len(out["applied"])
    return out


def handled_map(conn, user_id):
    """{email_id: True} pre maily, kde posledné rozhodnutie z dvojice done/undone je 'done'."""
    out = {}
    for r in conn.execute(
            "SELECT email_id, type FROM decisions WHERE user_id=? AND type IN ('done','undone') "
            "ORDER BY recorded_at, rowid", (user_id,)):
        out[r["email_id"]] = (r["type"] == "done")
    return {k for k, v in out.items() if v}


def handle_post(h, path, payload):
    """Hook v app.py do_POST (pred /api/action): obslúži done|undone pre /api/action aj /api/batch. True = obslúžené."""
    if path == "/api/action" and payload.get("type") in TYPES:
        try:
            rid = int(payload.get("id"))
        except (TypeError, ValueError):
            h._send(json.dumps({"ok": False, "error": Tx("zlé id")}), "application/json; charset=utf-8", code=400)
            return True
        res = set_done(rid, h._auth_user()["id"], payload["type"])
        h._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8",
                code=(200 if res.get("ok") else 404))
        return True
    if path == "/api/batch" and payload.get("action") in TYPES:
        ids = payload.get("ids") or []
        if not isinstance(ids, list) or not ids:
            h._send(json.dumps({"ok": False, "error": Tx("prázdny zoznam správ", _kontext="sluzba_pripady_ukony")}), "application/json; charset=utf-8", code=400)
            return True
        res = batch(h._auth_user()["id"], payload["action"], ids)
        h._send(json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")
        return True
    return False
