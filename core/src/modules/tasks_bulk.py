"""F2 (5. 11. 2026, plán ux-audit §4 „Úlohy" + §6): zoznam úloh vrátane hotových + hromadné akcie.

GET  /api/tasks                       → {open:[…], done:[…], counts:{open, done, ai_auto}} — každá úloha má linked_email_id
                                        a email_rowid (odkaz na mail → modal), ai_auto (názov s predponou 🤖 AI-auto).
POST /api/task_action {type:'bulk', op: done|reopen|postpone|delete, ids:[…]}
     done/reopen = tasks.status (ako actions.set_task_status), postpone = termín +7 dní (bez termínu → dnes + 7),
     delete = DELETE (nezvratné; UI potvrdzuje v stránke). Cudzie id → code 403 (celý beh odmietnutý). Audit task_<op>.
"""
from datetime import date, datetime, timedelta, timezone

from src.store import db
from src.modules import audit
from src.i18n import Tx

OPS = ("done", "reopen", "postpone", "delete")
POSTPONE_DAYS = 7
AI_AUTO_PREFIX = "🤖 AI-auto"


def _now():
    return datetime.now(timezone.utc).isoformat()


def _item(r, rowids):
    return {"id": str(r["id"]), "title": r["title"], "due": r["due"] or "", "notes": r["notes"] or "",
            "status": r["status"], "source": r["source"], "shared": r["shared_with"],
            "linked_email_id": r["linked_email_id"] or "", "email_rowid": rowids.get(r["linked_email_id"]),
            "ai_auto": (r["title"] or "").startswith(AI_AUTO_PREFIX),
            "updated_at": r["updated_at"] or "", "created_at": r["created_at"] or ""}


def list_all(conn, user_id):
    rows = conn.execute(
        "SELECT id, title, due, notes, status, source, linked_email_id, shared_with, created_at, updated_at FROM tasks "
        "WHERE user_id=? ORDER BY CASE WHEN status='done' THEN updated_at ELSE created_at END DESC", (user_id,)).fetchall()
    linked = [r["linked_email_id"] for r in rows if r["linked_email_id"]]
    rowids = {}
    for i in range(0, len(linked), 400):
        chunk = linked[i:i + 400]
        for e in conn.execute(f"SELECT rowid, id FROM emails WHERE user_id=? AND id IN ({','.join('?' * len(chunk))})",
                              (user_id, *chunk)):
            rowids[e["id"]] = e["rowid"]
    items = [_item(r, rowids) for r in rows]
    open_, done = [t for t in items if t["status"] != "done"], [t for t in items if t["status"] == "done"]
    return {"ok": True, "open": open_, "done": done,
            "counts": {"open": len(open_), "done": len(done), "ai_auto": sum(1 for t in open_ if t["ai_auto"])}}


def _postponed(due):
    base = None
    try:
        base = date.fromisoformat((due or "")[:10])
    except ValueError:
        base = None
    today = datetime.now().astimezone().date()
    return (max(base, today) if base else today) + timedelta(days=POSTPONE_DAYS)


def bulk(user_id, op, ids, actor="ui"):
    if op not in OPS:
        return {"ok": False, "error": Tx("neznáma akcia: {op}", op=op), "code": 400}
    ids = [str(x) for x in (ids or []) if str(x).strip()]
    if not ids:
        return {"ok": False, "error": Tx("prázdny výber"), "code": 400}
    conn = db.get_conn()
    try:
        qm = ",".join("?" * len(ids))
        rows = {r["id"]: r for r in conn.execute(f"SELECT id, user_id, due, status FROM tasks WHERE id IN ({qm})", ids)}
        foreign = [i for i in ids if i not in rows or int(rows[i]["user_id"] or 0) != int(user_id)]
        if foreign:
            return {"ok": False, "error": Tx("cudzia alebo neexistujúca úloha: {foreign[:3]}", **{"foreign[:3]": foreign[:3]}), "code": 403}
        now = _now()
        applied = []
        for i in ids:
            if op == "delete":
                conn.execute("DELETE FROM tasks WHERE id=? AND user_id=?", (i, user_id))
            elif op == "postpone":
                conn.execute("UPDATE tasks SET due=?, updated_at=? WHERE id=? AND user_id=?",
                             (_postponed(rows[i]["due"]).isoformat(), now, i, user_id))
            else:
                conn.execute("UPDATE tasks SET status=?, updated_at=? WHERE id=? AND user_id=?",
                             ("done" if op == "done" else "open", now, i, user_id))
            applied.append(i)
        audit.log(conn, user_id, actor, f"task_{op}", "bulk", None, ok=True, detail=f"bulk n={len(applied)}")
        conn.commit()
        return {"ok": True, "affected": len(applied), "applied": applied, "failed": []}
    finally:
        conn.close()
