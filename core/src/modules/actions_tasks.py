"""Úlohy – vytvorenie z e-mailu, ručné vytvorenie, stav, úprava (krok 12b, 16. 11. 2026: vyčlenené z actions.py bez zmeny logiky; volajúci ďalej používajú actions.* – spätný import v actions.py)."""
import uuid

from src.store import db
from src.modules.actions_common import _record, _now
from src.modules.actions_flags import _row
from src.i18n import Tx, Txi


def create_task(rowid, user_id, title=None, due=None):
    conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        if not r:
            return {"ok": False, "error": Tx("správa nenájdená")}
        t = title or (Txi("Vybaviť: ") + (r["subject"] or ""))[:120]
        tid = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO tasks(id, user_id, title, notes, due, status, priority,
                   linked_email_id, source, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'open', ?, ?, 'ai', ?, ?)""",
            (tid, user_id, t, Txi("Z e-mailu od: ") + (r["from_name"] or r["from_addr"] or ""),
             due, r["ai_category"], r["id"], _now(), _now()),
        )
        _record(conn, r["id"], "create_task", user_id)
        from src.modules import ochrana   # 25. 11. 2026: správa s otvorenou úlohou nemá šum
        ochrana.zdvihni_mail(conn, user_id, r["id"])
        conn.commit()
        return {"ok": True, "task_id": tid, "title": t}
    finally:
        conn.close()


# ── Úlohy: manuálne CRUD (owner-scoped, mirror create_task) ──

def create_task_manual(user_id, title, due=None, notes=None):
    """Manuálna úloha (source='manual'). due = 'YYYY-MM-DD' alebo prázdne."""
    title = (title or "").strip()
    if not title:
        return {"ok": False, "error": Tx("prázdny názov úlohy")}
    tid = str(uuid.uuid4())
    conn = db.get_conn()
    try:
        conn.execute(
            """INSERT INTO tasks(id, user_id, title, notes, due, status, priority,
                   linked_email_id, source, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'open', NULL, NULL, 'manual', ?, ?)""",
            (tid, user_id, title[:200], (notes or None), (due or None), _now(), _now()),
        )
        conn.commit()
        return {"ok": True, "task_id": tid, "title": title[:200]}
    finally:
        conn.close()


def set_task_status(task_id, user_id, status):
    """Dokončenie / znovuotvorenie úlohy. status ∈ {open, done}. Owner-scoped."""
    if status not in ("open", "done"):
        return {"ok": False, "error": Tx("neznámy status")}
    conn = db.get_conn()
    try:
        cur = conn.execute("UPDATE tasks SET status=?, updated_at=? WHERE id=? AND user_id=?",
                           (status, _now(), task_id, user_id))
        conn.commit()
        if cur.rowcount == 0:
            return {"ok": False, "error": Tx("úloha nenájdená")}
        return {"ok": True, "id": task_id, "status": status}
    finally:
        conn.close()


def update_task(task_id, user_id, title=None, due=None, notes=None):
    """Edit / reschedule úlohy. Aktualizujú sa len odovzdané polia (None = bez zmeny). Owner-scoped."""
    sets, args = [], []
    if title is not None:
        t = title.strip()
        if not t:
            return {"ok": False, "error": Tx("prázdny názov úlohy")}
        sets.append("title=?"); args.append(t[:200])
    if due is not None:
        sets.append("due=?"); args.append(due or None)
    if notes is not None:
        sets.append("notes=?"); args.append(notes or None)
    if not sets:
        return {"ok": False, "error": Tx("nič na úpravu")}
    sets.append("updated_at=?"); args.append(_now())
    args += [task_id, user_id]
    conn = db.get_conn()
    try:
        cur = conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id=? AND user_id=?", args)
        conn.commit()
        if cur.rowcount == 0:
            return {"ok": False, "error": Tx("úloha nenájdená")}
        return {"ok": True, "id": task_id}
    finally:
        conn.close()
