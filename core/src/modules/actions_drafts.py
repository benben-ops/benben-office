"""Navrhnuté odpovede – čítanie a zahodenie návrhu (krok 12b, 16. 11. 2026: vyčlenené z actions.py bez zmeny logiky; volajúci ďalej používajú actions.* – spätný import v actions.py).
Uloženie, úprava a odoslanie návrhu ostávajú v actions.py."""
import json
import time

from src.store import db
from src.i18n import Tx


def _draft_row(conn, draft_id, user_id):
    return conn.execute("SELECT * FROM reply_drafts WHERE id=? AND user_id=?",
                        (draft_id, user_id)).fetchone()


# 17. 11. 2026 (mapa tokov pošty §4 body 3–5): jeden mail = najviac jeden otvorený návrh. Párovanie cez email_id = Message-ID mailu.
def open_draft_id(conn, user_id, email_id):
    """Id otvoreného návrhu (status='draft') k mailu, najnovší; None ak žiadny."""
    d = conn.execute("SELECT id FROM reply_drafts WHERE user_id=? AND email_id=? AND status='draft' "
                     "ORDER BY created_ts DESC, rowid DESC LIMIT 1", (user_id, email_id)).fetchone()
    return d["id"] if d else None


def open_drafts_map(conn, user_id):
    """{email_id: id najnovšieho otvoreného návrhu} — vstup pre serialize.mails (m.draft)."""
    return {d["email_id"]: d["id"] for d in conn.execute(
        "SELECT email_id, id FROM reply_drafts WHERE user_id=? AND status='draft' ORDER BY created_ts, rowid", (user_id,))}


def close_open_drafts(conn, user_id, email_id, message_id=None):
    """Po odoslanej odpovedi uzavrie všetky otvorené návrhy k mailu (stav 'sent'), aby sa nedali odoslať druhýkrát.
    Commit robí volajúci. Vracia počet uzavretých."""
    return conn.execute("UPDATE reply_drafts SET status='sent', sent_ts=?, sent_message_id=? "
                        "WHERE user_id=? AND email_id=? AND status='draft'",
                        (int(time.time()), message_id, user_id, email_id)).rowcount


def _draft_dict(conn, d, user_id, with_attach_meta=False):
    try:
        ids = json.loads(d["attach"]) if d["attach"] else []
    except (ValueError, TypeError):
        ids = []
    e = conn.execute("SELECT rowid, from_name, from_addr, subject FROM emails WHERE id=? AND user_id=?",
                     (d["email_id"], user_id)).fetchone()
    out = {"id": d["id"], "email_rowid": (e["rowid"] if e else None),
           "orig_from": (e["from_name"] or e["from_addr"]) if e else "?",
           "orig_subject": (e["subject"] if e else ""),
           "to_addr": d["to_addr"], "subject": d["subject"], "body": d["body"],
           "attach_count": len(ids), "source": d["source"], "reason": d["reason"] or "",
           "recipient_changed": bool(d["recipient_changed"]), "status": d["status"],
           "created_ts": d["created_ts"], "sent_ts": d["sent_ts"]}
    if with_attach_meta:
        meta = []
        for aid in ids:
            a = db.get_attachment(conn, aid)
            if a and a["user_id"] == user_id:
                meta.append({"att_id": a["id"], "filename": a["filename"], "mime_type": a["mime_type"]})
        out["attachments"] = meta
        from src.modules import draft_prilohy     # 18. 11. 2026: prílohy pôvodného mailu, ktoré sa dajú k návrhu pridať
        out["orig_attachments"] = draft_prilohy.ponuka(conn, user_id, d["email_id"])
    return out


def list_reply_drafts(user_id, status="draft"):
    conn = db.get_conn()
    try:
        rows = conn.execute("SELECT * FROM reply_drafts WHERE user_id=? AND status=? "
                            "ORDER BY created_ts DESC LIMIT 200", (user_id, status)).fetchall()
        return {"ok": True, "drafts": [_draft_dict(conn, d, user_id) for d in rows]}
    finally:
        conn.close()


def get_reply_draft(user_id, draft_id):
    conn = db.get_conn()
    try:
        d = _draft_row(conn, draft_id, user_id)
        if not d:
            return {"ok": False, "error": Tx("draft nenájdený")}
        return {"ok": True, "draft": _draft_dict(conn, d, user_id, with_attach_meta=True)}
    finally:
        conn.close()


def dismiss_reply_draft(user_id, draft_id):
    conn = db.get_conn()
    try:
        d = _draft_row(conn, draft_id, user_id)
        if not d:
            return {"ok": False, "error": Tx("draft nenájdený")}
        conn.execute("UPDATE reply_drafts SET status='dismissed' WHERE id=? AND user_id=? AND status='draft'",
                     (draft_id, user_id))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()
