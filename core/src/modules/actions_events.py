"""Udalosti kalendára – návrh AI z e-mailu, vytvorenie, úprava, zmazanie (krok 12b, 16. 11. 2026: vyčlenené z actions.py bez zmeny logiky; volajúci ďalej používajú actions.* – spätný import v actions.py)."""
import os
import uuid
from datetime import datetime, timedelta

from src.store import db
from src.ai import engine
from src.ai import promptlib
from src.ai import sanitize
from src.ai import jazyk_vystupov
from src.modules.actions_common import BASE_DIR, _now
from src.modules.actions_flags import _row
from src.i18n import Tx, Txi


EVENT_PROMPT = os.path.join(BASE_DIR, "src", "ai", "prompts", "event.md")


def gen_event(rowid, user_id):
    """AI navrhne kalendárovú udalosť z e-mailu (na potvrdenie userom)."""
    conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        if not r:
            return {"ok": False, "error": Tx("správa nenájdená")}
        settings = db.load_settings()
        tmpl = jazyk_vystupov.pokyn("event", promptlib.get_prompt("event"))   # krok 7: jazyk výstupov AI (slovensky bez zmeny)
        today = datetime.now().astimezone().strftime("%Y-%m-%d")
        prompt = (sanitize.HARDENING + "\n\n" + tmpl
                  .replace("{{TODAY}}", today)
                  .replace("{{FROM}}", sanitize.field(r["from_name"] or r["from_addr"] or ""))
                  .replace("{{SUBJECT}}", sanitize.field(r["subject"] or ""))
                  .replace("{{BODY}}", sanitize.wrap("EMAIL_BODY", r["body"] or r["snippet"] or "", 1500)))
        data = engine.extract_json(engine.run_claude(prompt, settings, ucel="udalost", user_id=user_id))
        if not isinstance(data, dict) or not data.get("has_event"):
            return {"ok": True, "has_event": False}
        return {"ok": True, "has_event": True,
                "summary": data.get("summary", r["subject"] or Tx("Udalosť")),
                "date": data.get("date", today), "time": data.get("time", ""),
                "duration_min": data.get("duration_min", 60),
                "location": data.get("location", "")}
    finally:
        conn.close()


def create_event(rowid, user_id, summary, date, time="", duration_min=60, location=""):
    conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        start_iso = f"{date}T{time or '09:00'}:00"
        try:
            sd = datetime.fromisoformat(start_iso)
            end_iso = (sd + timedelta(minutes=int(duration_min or 60))).isoformat()
        except Exception:
            end_iso = start_iso
        uid = f"evt-{int(datetime.now().timestamp())}-{rowid}"
        eid = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO events(id, user_id, summary, start, end, location, notes,
                   linked_email_id, ical_uid, source, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ai', ?)""",
            (eid, user_id, summary, start_iso, end_iso, location,
             Txi("Z e-mailu: ") + (r["subject"] if r else ""),
             r["id"] if r else None, uid, _now()),
        )
        conn.commit()
        return {"ok": True, "event_id": eid, "start": start_iso}
    finally:
        conn.close()


def create_event_manual(user_id, summary, start, end, location="", notes=""):
    """Ručná udalosť bez väzby na e-mail (24. 11. 2026, akcia create_event_manual v src/ai/actions_udalosti.py). start/end = hotové ISO
    'RRRR-MM-DDTHH:MM:00' (overuje volajúci); source='manual' ako ručné úlohy. Ostatné funkcie tohto súboru sa nemenia."""
    summary = (summary or "").strip()
    if not summary:
        return {"ok": False, "error": Tx("prázdny názov udalosti")}
    eid = str(uuid.uuid4())
    conn = db.get_conn()
    try:
        conn.execute(
            """INSERT INTO events(id, user_id, summary, start, end, location, notes,
                   linked_email_id, ical_uid, source, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, 'manual', ?)""",
            (eid, user_id, summary[:200], start, end, location or "", notes or "", f"evt-{int(datetime.now().timestamp())}-{eid[:8]}", _now()),
        )
        conn.commit()
        return {"ok": True, "event_id": eid, "start": start, "end": end}
    finally:
        conn.close()


def update_event(event_id, user_id, summary=None, start=None, end=None, location=None, notes=None):
    """Edit udalosti. Len odovzdané polia (None = bez zmeny). Owner-scoped."""
    sets, args = [], []
    for col, val in (("summary", summary), ("start", start), ("end", end),
                     ("location", location), ("notes", notes)):
        if val is not None:
            sets.append(f"{col}=?"); args.append(val)
    if not sets:
        return {"ok": False, "error": Tx("nič na úpravu")}
    args += [event_id, user_id]
    conn = db.get_conn()
    try:
        cur = conn.execute(f"UPDATE events SET {', '.join(sets)} WHERE id=? AND user_id=?", args)
        conn.commit()
        if cur.rowcount == 0:
            return {"ok": False, "error": Tx("udalosť nenájdená")}
        return {"ok": True, "id": event_id}
    finally:
        conn.close()


def delete_event(event_id, user_id):
    """Zmazanie udalosti (nevratné v DB; .ics feed sa obnoví). Owner-scoped."""
    conn = db.get_conn()
    try:
        cur = conn.execute("DELETE FROM events WHERE id=? AND user_id=?", (event_id, user_id))
        conn.commit()
        if cur.rowcount == 0:
            return {"ok": False, "error": Tx("udalosť nenájdená")}
        return {"ok": True}
    finally:
        conn.close()
