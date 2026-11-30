"""Prílohy navrhnutej odpovede (18. 11. 2026, Bohuslav TG: „po navrhnutí chýba možnosť doplniť prílohy").

Návrh (reply_drafts.attach) drží zoznam čísel príloh z tabuľky attachments. Tento modul ho vie zmeniť:
  ponuka(conn, user_id, email_id)                 prílohy pôvodného mailu, ktoré sa dajú priložiť (stiahnuté, nie obrázky v texte)
  over(conn, user_id, ids)                        z požadovaných čísel nechá len vlastné prílohy so súborom na disku
  nahraj(user_id, draft_id, filename, data)       súbor z počítača → uloží medzi prílohy a pridá k návrhu
Odoslanie sa nemení (actions.send_reply_draft → send_reply s {"att_id": …})."""
import json
import mimetypes
import os
import time

from src.store import db
from src.i18n import Tx


def ponuka(conn, user_id, email_id):
    return [{"att_id": a["id"], "filename": a["filename"], "mime_type": a["mime_type"], "size_bytes": a["size_bytes"]}
            for a in db.get_attachments(conn, email_id, user_id) if not a["is_inline"] and (a["file_path"] or "")]


def over(conn, user_id, ids):
    von = []
    for i in (ids or []):
        try:
            i = int(i)
        except (TypeError, ValueError):
            continue
        a = db.get_attachment(conn, i)
        if a and a["user_id"] == user_id and (a["file_path"] or "") and i not in von:
            von.append(i)
    return von


def nahraj(user_id, draft_id, filename, data):
    filename = os.path.basename((filename or "").replace("\\", "/")).strip() or "priloha"
    conn = db.get_conn()
    try:
        d = conn.execute("SELECT id, status, attach FROM reply_drafts WHERE id=? AND user_id=?", (draft_id, user_id)).fetchone()
        if not d:
            return {"ok": False, "error": Tx("návrh sa nenašiel")}
        if d["status"] != "draft":
            return {"ok": False, "error": Tx("návrh je v stave {1} – prílohy sa nedajú meniť", **{"1": d['status']})}
        kluc = "draft:" + str(draft_id)                    # prílohy návrhu nepatria žiadnemu prijatému mailu
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        pred = conn.execute("SELECT COALESCE(MAX(id), 0) FROM attachments").fetchone()[0]
        db.save_attachments(conn, kluc, user_id, [{"filename": filename, "mime_type": mime, "size_bytes": len(data),
                                                   "content_id": None, "is_inline": 0, "payload": data}],
                            dir_key="draft-%s-%d" % (draft_id, int(time.time() * 1000)))
        a = conn.execute("SELECT id, filename, mime_type, size_bytes FROM attachments WHERE id > ? AND email_id=? AND user_id=? "
                         "ORDER BY id DESC LIMIT 1", (pred, kluc, user_id)).fetchone()
        if not a:
            return {"ok": False, "error": Tx("súbor sa nepodarilo uložiť")}
        try:
            ids = json.loads(d["attach"]) if d["attach"] else []
        except (ValueError, TypeError):
            ids = []
        ids = over(conn, user_id, ids + [a["id"]])
        conn.execute("UPDATE reply_drafts SET attach=? WHERE id=? AND user_id=?", (json.dumps(ids), draft_id, user_id))
        conn.commit()
        return {"ok": True, "att_id": a["id"], "filename": a["filename"], "mime_type": a["mime_type"], "size_bytes": a["size_bytes"],
                "attach_count": len(ids)}
    finally:
        conn.close()
