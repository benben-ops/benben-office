"""Naučené vzory podľa domény a ranný súhrn (krok 12b, 16. 11. 2026: vyčlenené z actions.py bez zmeny logiky; volajúci ďalej používajú actions.* – spätný import v actions.py)."""
import json

from src.store import db
from src.ai import engine
from src.ai import sanitize
from src.ai import jazyk_vystupov
from src.modules.actions_common import _now


def update_learning(user_id):
    """Agreguje rozhodnutia per doména → learning patterns (RAG-lite personalizácia). Per user."""
    conn = db.get_conn()
    try:
        rows = conn.execute(
            """SELECT e.domain dom, d.type t, COUNT(*) n
               FROM decisions d JOIN emails e ON d.email_id = e.id AND d.user_id = e.user_id
               WHERE e.domain != '' AND e.user_id = ? GROUP BY e.domain, d.type""",
            (user_id,)
        ).fetchall()
        agg = {}
        for r in rows:
            agg.setdefault(r["dom"], {})[r["t"]] = r["n"]
        for dom, counts in agg.items():
            conn.execute(
                """INSERT INTO learning(user_id, pattern_key, pattern_val, confidence, source, updated_at)
                   VALUES (?, ?, ?, ?, 'auto', ?)
                   ON CONFLICT(user_id, pattern_key) DO UPDATE SET
                     pattern_val=excluded.pattern_val, confidence=excluded.confidence, updated_at=excluded.updated_at""",
                (user_id, f"domain:{dom}", json.dumps(counts), min(1.0, sum(counts.values()) / 5.0), _now()),
            )
        conn.commit()
        return {"ok": True, "domains": len(agg)}
    finally:
        conn.close()


def get_learning_context(user_id):
    """Vráti naučené vzory ako text pre injekciu do triage promptu. Per user."""
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT pattern_key, pattern_val FROM learning WHERE source='auto' AND user_id=? "
            "ORDER BY updated_at DESC LIMIT 25", (user_id,)
        ).fetchall()
        verb = {"archive": "archivuje", "mark_read": "prečíta bez akcie",
                "reply": "odpovedá", "create_task": "vytvára úlohu", "create_event": "vytvára udalosť"}
        hints = []
        for r in rows:
            dom = r["pattern_key"].replace("domain:", "")
            counts = json.loads(r["pattern_val"])
            if counts:
                top = max(counts, key=counts.get)
                hints.append(f"- {dom}: zvyčajne {verb.get(top, top)}")
        from src.modules import groups as _groups   # F3 (5. 11. 2026): skupiny s triage_hint → veta do {{LEARNING}} (text v groups.py)
        hints += _groups.learning_hints(conn, user_id)
        return "\n".join(hints)
    finally:
        conn.close()


def briefing(user_id):
    """AI ranný súhrn dňa z aktuálneho stavu schránky (on-demand). Per user."""
    conn = db.get_conn()
    try:
        settings = db.load_settings()
        crit = conn.execute(
            """SELECT from_name, subject FROM emails WHERE ai_category IN ('crit','high') AND unread=1
               AND user_id=? ORDER BY ts DESC LIMIT 6""", (user_id,)).fetchall()
        unread = conn.execute("SELECT COUNT(*) FROM emails WHERE unread=1 AND user_id=?", (user_id,)).fetchone()[0]
        tasks_open = conn.execute(
            "SELECT title FROM tasks WHERE status='open' AND user_id=? ORDER BY created_at DESC LIMIT 6",
            (user_id,)).fetchall()
        events = conn.execute("SELECT summary, start FROM events WHERE user_id=? ORDER BY start ASC LIMIT 5",
                              (user_id,)).fetchall()
        ctx = {
            "neprecitanych": unread,
            "dolezite_maily": [f"{sanitize.field(r['from_name'] or '', 80)}: {sanitize.field(r['subject'] or '', 120)}" for r in crit],
            "otvorene_ulohy": [sanitize.field(t["title"] or "", 120) for t in tasks_open],
            "blizke_udalosti": [f"{sanitize.field(e['summary'] or '', 120)} ({(e['start'] or '')[:16]})" for e in events],
        }
        prompt = (jazyk_vystupov.pokyn("prehlad", "Si osobný AI asistent. Napíš stručný ranný briefing (slovensky, 4–6 viet, "
                  "priateľský ale vecný) z týchto dát o schránke používateľa. Zvýrazni čo je urgentné "
                  "a čo treba dnes spraviť. Nevymýšľaj nič, čo nie je v dátach.\n\n")
                  + sanitize.HARDENING + "\n\n"
                  + json.dumps(ctx, ensure_ascii=False, indent=2)
                  + "\n\nVráť iba text briefingu, žiadny nadpis.")
        return {"ok": True, "briefing": engine.run_claude(prompt, settings, ucel="prehlad", user_id=user_id).strip()}
    finally:
        conn.close()
