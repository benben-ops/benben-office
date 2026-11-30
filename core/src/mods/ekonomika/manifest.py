"""Modul „Ekonomika firmy" — manifest + schéma + handler.

M0 = skeleton (registrácia, schéma, ping). M1 doplní analyze/chat logiku.
Všetky dáta sú user-scoped (multi-user izolácia ako zvyšok v5).
"""
from src.store import db   # P1b: údaje inštalácie v predvolenom nastavení modulu (config/local-defaults.json)
from src.i18n import Tx, Tx_

MANIFEST = {
    "key": "ekonomika",
    "name": Tx_("Ekonomika firmy"),
    "description": Tx_("Analýza ekonomiky firmy z e-mailov a ich príloh + AI chat (len ekonomické dotazy)."),
    "version": "0.1",
    # nav položka v ľavom paneli (zobrazí sa len ak má user grant)
    "nav": {"id": "ekonomika", "ic": "📊", "label": Tx_("Ekonomika")},
    # tlačidlá pridané do detailu e-mailu (zobrazia sa len pri grante)
    # 18. 11. 2026 (Bohuslav, TG): tlačidlo „📊 AI analyzuj ekonomiku" z detailu e-mailu odobraté – nahrádza ho „Spýtať sa AI".
    # Akcia `analyze` v handleri ostáva (rozhranie modulu a uložené záznamy sa nemenia), len sa už neponúka pri každom maile.
    "mail_actions": [],
    # admin-editovateľná konfigurácia (prompty); default tu, override v modules.config
    "default_config": {
        "system_prompt": "Si ekonomický analytik firmy" + (" " + db.APP_DEFAULTS["org.name"] if db.APP_DEFAULTS.get("org.name") else "") + ". Z e-mailu a jeho príloh "
                         "vyber a štruktúruj ekonomické výstupy (predaje, náklady, výsledky, obdobie).",
        "user_prompt": "Analyzuj priložený e-mail a prílohy. Vráť JSON s kľúčmi: period, summary, "
                       "metrics (objekt s číselnými ukazovateľmi), notes.",
        "chat_system_prompt": "Si AI asistent pre ekonomiku firmy. Odpovedaj VÝHRADNE na otázky "
                              "týkajúce sa ekonomiky firmy na základe poskytnutých spracovaných dát. "
                              "Na otázky mimo ekonomiky zdvorilo odmietni a usmerni späť k téme.",
    },
}


def init_schema(conn):
    """Idempotentné tabuľky modulu (user-scoped). Volané z db.init_db()."""
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS mod_ekonomika_records (
        id TEXT PRIMARY KEY,
        user_id INTEGER,
        email_id TEXT,
        source_subject TEXT,
        period TEXT,
        data TEXT,                       -- JSON (metrics, summary, notes)
        files TEXT,                      -- JSON zoznam analyzovaných príloh
        created_at TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_ekonomika_rec_user ON mod_ekonomika_records(user_id);
    CREATE TABLE IF NOT EXISTS mod_ekonomika_chat (
        id TEXT PRIMARY KEY,
        user_id INTEGER,
        role TEXT,                       -- 'user' | 'assistant'
        text TEXT,
        ts TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_ekonomika_chat_user ON mod_ekonomika_chat(user_id);
    """)
    conn.commit()


import json
import os
import uuid
from datetime import datetime, timezone

from src.ai import jazyk_vystupov, sanitize


def _now():
    return datetime.now(timezone.utc).isoformat()


def _config(conn):
    """Prompty: admin override z modules.config, fallback na MANIFEST default_config."""
    d = MANIFEST["default_config"]
    cfg = {}
    r = conn.execute("SELECT config FROM modules WHERE key='ekonomika'").fetchone()
    if r and r["config"]:
        try:
            cfg = json.loads(r["config"]) or {}
        except (ValueError, TypeError):
            cfg = {}
    return {k: (cfg.get(k) or d.get(k)) for k in ("system_prompt", "user_prompt", "chat_system_prompt")}


def _analyze(payload, ctx):
    """Spracuje 1 e-mail + JEHO prílohy ekonomickým promptom → uloží mod_ekonomika_records.
    Read je obmedzený LEN na adresár príloh tohto e-mailu (read_dir). Owner-scoped."""
    from src.store import db
    from src.ai import engine
    conn, user_id = ctx["conn"], ctx["user_id"]
    try:
        rowid = int(payload.get("id"))
    except (TypeError, ValueError):
        return {"ok": False, "error": Tx("zlé id e-mailu")}
    r = conn.execute(
        """SELECT rowid, id, raw_uid, account_id, from_name, from_addr, subject, snippet, body,
                  attachments_fetched, body_fetched
           FROM emails WHERE rowid=? AND user_id=?""", (rowid, user_id)).fetchone()
    if not r:
        return {"ok": False, "error": Tx("e-mail nenájdený")}
    settings = db.load_settings()
    # lazy-fetch tela + príloh (mirror app._lazy_full — cez kópie + Message-ID self-heal)
    if not r["body_fetched"] or not r["attachments_fetched"]:
        try:
            from src.modules import actions
            if r["raw_uid"]:
                res = actions.fetch_full_with_heal(conn, user_id, r, settings)
                if res:
                    if not r["body_fetched"]:
                        db.set_body(conn, r["id"], res["body"], res["snippet"], r["account_id"])
                    if not r["attachments_fetched"]:
                        db.save_attachments(conn, r["id"], user_id,
                                            res.get("attachments") or [], dir_key=str(rowid),
                                            account_id=r["account_id"])
            r = conn.execute(
                "SELECT rowid, id, from_name, from_addr, subject, snippet, body FROM emails WHERE rowid=? AND user_id=?",
                (rowid, user_id)).fetchone()
        except Exception:
            pass
    atts = db.get_attachments(conn, r["id"], user_id)
    att_dir = os.path.join(db.BASE_DIR, "data", "attachments", str(user_id), str(rowid))
    listing = "\n".join(f"- {sanitize.field(a['filename'], 200)}" for a in atts) if atts else "(žiadne prílohy)"
    cfg = _config(conn)
    prompt = (
        f"{cfg['system_prompt']}\n\n{cfg['user_prompt']}\n\n{sanitize.HARDENING}\n\n"
        f"## E-mail\nOd: {sanitize.field(r['from_name'] or r['from_addr'] or '')}\n"
        f"Predmet: {sanitize.field(r['subject'] or '')}\n{sanitize.wrap('EMAIL_BODY', r['body'] or r['snippet'] or '', 6000)}\n\n"
        f"## Prílohy (sú v pracovnom adresári — relevantné prečítaj nástrojom Read)\n{listing}\n\n"
        + jazyk_vystupov.pokyn("ekonomika_rozbor", "Vráť IBA JSON s kľúčmi: period (string), summary (string), "
                               "metrics (objekt názov→hodnota), notes (string).")   # krok 7
    )
    allow_read = bool(atts)
    out = engine.run_claude(prompt, settings, allow_read=allow_read,
                            read_dir=att_dir if allow_read else None, ucel="ekonomika", user_id=user_id)
    data = engine.extract_json(out)
    if not isinstance(data, dict):
        data = {"period": "", "summary": str(data)[:600], "metrics": {}, "notes": ""}
    rec_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO mod_ekonomika_records(id, user_id, email_id, source_subject, period, data, files, created_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (rec_id, user_id, r["id"], r["subject"] or "", str(data.get("period") or ""),
         json.dumps(data, ensure_ascii=False),
         json.dumps([a["filename"] for a in atts], ensure_ascii=False), _now()))
    conn.commit()
    return {"ok": True, "record_id": rec_id, "data": data}


def _chat(payload, ctx):
    """AI chat — kontext = LEN mod_ekonomika_records tohto usera; mäkký guardrail (len ekonomika)."""
    from src.store import db
    from src.ai import engine
    conn, user_id = ctx["conn"], ctx["user_id"]
    q = (payload.get("question") or "").strip()
    if not q:
        return {"ok": False, "error": Tx("prázdna otázka")}
    cfg = _config(conn)
    recs = conn.execute(
        "SELECT source_subject, period, data FROM mod_ekonomika_records WHERE user_id=? ORDER BY created_at DESC LIMIT 50",
        (user_id,)).fetchall()
    context = [{"subject": x["source_subject"], "period": x["period"],
                "data": (json.loads(x["data"]) if x["data"] else {})} for x in recs]
    hist = list(reversed(conn.execute(
        "SELECT role, text FROM mod_ekonomika_chat WHERE user_id=? ORDER BY ts DESC LIMIT 8",
        (user_id,)).fetchall()))
    hist_txt = "\n".join(f"{h['role']}: {h['text']}" for h in hist)
    prompt = (
        f"{cfg['chat_system_prompt']}\n\n{sanitize.HARDENING}\n\n"
        f"## Spracované ekonomické dáta (JSON)\n"
        f"{json.dumps(context, ensure_ascii=False, indent=2) if context else '(zatiaľ žiadne spracované dáta)'}\n\n"
        f"## Doterajšia konverzácia\n{sanitize.wrap('HISTORIA', hist_txt) if hist_txt else '(žiadna)'}\n\n"
        f"## Otázka\n{sanitize.field(q, 2000)}\n\n" + jazyk_vystupov.pokyn("ekonomika_rozhovor", "Odpovedz po slovensky, vecne a len na základe dát vyššie.")   # krok 7
    )
    answer = engine.run_claude(prompt, db.load_settings(), ucel="ekonomika", user_id=user_id).strip()
    now = _now()
    conn.execute("INSERT INTO mod_ekonomika_chat(id,user_id,role,text,ts) VALUES (?,?,?,?,?)",
                 (str(uuid.uuid4()), user_id, "user", q, now))
    conn.execute("INSERT INTO mod_ekonomika_chat(id,user_id,role,text,ts) VALUES (?,?,?,?,?)",
                 (str(uuid.uuid4()), user_id, "assistant", answer, now))
    conn.commit()
    return {"ok": True, "answer": answer}


def _records(ctx):
    """Zoznam uložených ekonomických záznamov usera (pre dashboard M2)."""
    conn, user_id = ctx["conn"], ctx["user_id"]
    rows = conn.execute(
        "SELECT id, source_subject, period, data, files, created_at FROM mod_ekonomika_records "
        "WHERE user_id=? ORDER BY created_at DESC", (user_id,)).fetchall()
    out = []
    for r in rows:
        try:
            data = json.loads(r["data"]) if r["data"] else {}
        except (ValueError, TypeError):
            data = {}
        out.append({"id": r["id"], "subject": r["source_subject"], "period": r["period"],
                    "data": data, "files": (json.loads(r["files"]) if r["files"] else []),
                    "created_at": r["created_at"]})
    return {"ok": True, "records": out}


def _history(ctx):
    """História chatu usera (pre M2)."""
    conn, user_id = ctx["conn"], ctx["user_id"]
    rows = conn.execute(
        "SELECT role, text, ts FROM mod_ekonomika_chat WHERE user_id=? ORDER BY ts ASC LIMIT 200",
        (user_id,)).fetchall()
    return {"ok": True, "history": [{"role": r["role"], "text": r["text"], "ts": r["ts"]} for r in rows]}


def handle(action, payload, ctx):
    """Vstupný bod modulu. ctx = {user_id, conn, settings}. Vracia JSON-serializovateľný dict."""
    if action == "ping":
        return {"ok": True, "pong": True, "user_id": ctx.get("user_id")}
    if action == "analyze":
        return _analyze(payload, ctx)
    if action == "chat":
        return _chat(payload, ctx)
    if action == "records":
        return _records(ctx)
    if action == "history":
        return _history(ctx)
    return {"ok": False, "error": Tx("neznáma akcia: {action}", action=action)}
