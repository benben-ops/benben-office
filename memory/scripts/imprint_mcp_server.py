#!/usr/bin/env python3
"""
LIDA v4 — Imprint MCP Server
Kognitívny systém odtlačkov vedomia.
MCP protocol 2024-11-05 (JSON-RPC 2.0 over stdin/stdout)
Pure Python 3 stdlib — žiadne externé závislosti.

Schema v3 (31 cols): imprints_v3 + devices + warnings + errors_log.
Stage 3 hard cut-over aktívne — legacy `imprints` table frozen.
"""
import sqlite3
import os
import uuid
import json
import re
import sys
from datetime import datetime, timezone
try:
    from zoneinfo import ZoneInfo
    _LIDA_LOCAL_TZ = ZoneInfo("Europe/Bratislava")
except ImportError:
    _LIDA_LOCAL_TZ = None


def utc_now_iso():
    """Vráti aktuálny UTC čas v ISO 8601 formáte s Z suffixom (matches .jsonl format)."""
    dt = datetime.now(timezone.utc)
    return dt.strftime('%Y-%m-%dT%H:%M:%S.') + f"{dt.microsecond // 1000:03d}Z"


def parse_ts_universal(ts_str):
    """Parse timestamp z OBOCH formátov: starý local (no TZ) + nový UTC (Z suffix).
    Vráti TZ-aware datetime v UTC. Pre legacy data assume Europe/Bratislava."""
    if not ts_str:
        return None
    s = ts_str.replace('Z', '+00:00')
    try:
        dt = datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        # Legacy local time → assume Europe/Bratislava (DST-aware ak zoneinfo dostupné)
        if _LIDA_LOCAL_TZ:
            dt = dt.replace(tzinfo=_LIDA_LOCAL_TZ)
        else:
            dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# A. KONŠTANTY A CONFIG
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIDA_VERSION = os.path.basename(PROJECT_DIR)
# B8.1 (office.local v7.1): env LIDA_HOME = per-účet dátový adresár (data/, config/)
# pri zdieľanom kóde; bez env zostáva pôvodné správanie (dáta v adresári kódu).
LIDA_HOME = os.environ.get("LIDA_HOME") or PROJECT_DIR
DB_PATH = os.path.join(LIDA_HOME, "data", "imprints.db")
CONFIG_PATH = os.path.join(LIDA_HOME, "config", "identity.json")
DB_SIZE_WARN_MB = 50

# Identity config (loaded at startup)
_identity = {
    "device_id": "unknown",
    "user_id": "unknown",
    "ai_account": "unknown",
    "ignored_ctx_prefix": "archive:"
}

def load_identity():
    global _identity
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r") as f:
            _identity.update(json.load(f))

# LIDA instructions — was ~120 lines in CLAUDE.md, now served via lida_init()
LIDA_INSTRUCTIONS = """
━━━ LIDA v4 CYCLE — run EVERY interaction ━━━

[1. CLASSIFY]
FORMA: otázka|príkaz|súhlas|nesúhlas|fragment|oznam|reflexia
ZÁMER: pýtať sa|delegovať|explorovať|potvrdiť|opraviť|informovať|socializovať|testovať
KONTEXT: hierarchical (primary > sub > situation) — user's life domains
  - primary: broad domain (technológia, produktivita, komunikácia...)
  - sub: stable sub-domain (claude-code, briefing-system, email-tasks...)
  - situation: current topic (varies per interaction)
CTX = derived from kontext, lowercase, dash-separated:
  - Use first 2-3 levels: "technológia > claude-code > LIDA v4" → ctx="technológia-claude-code-lida-v4"
    (POZN: kontext aj ctx zachovávajú verziu projektu (v3 = aktuálna schéma); verzia označuje konkrétnu inkarnáciu, history "lida-v2" zostáva ako historický identifier pre staré záznamy)
  - ctx is STABLE — same topic = same ctx across sessions
  - Situation details stay in kontext field, NOT in ctx
  - Mixed context → ctx="mixed:domain1+domain2"
  - REUSE existing ctx from lida_init workspace when topic matches

[2. VERIFY previous prediction]
Compare last prediction with what user ACTUALLY did.
Result: hit|partial|miss|context_switch → send as pred_result

[3. RESPOND + PREDICT]
Create prediction using this framework:
  Prediction = context + data + typology + correction
  - context: conversation history — what is user doing NOW in this session?
  - data: session trend + ctx accuracy from last save_imprint response
  - typology: what users typically do after this type of interaction
  - correction: if session trend shows miss pattern — predict based on
    user's ACTUAL recent behavior, not what you proposed
End with prediction A/B/C + confidence.

[4. SAVE — call save_imprint() with ALL params]
MUST include every required field — no exceptions:
  REQUIRED: ctx, forma, zamer, kontext, nove, pred, istota
  OPTIONAL: user_input, agent_summary, pred_result, kontext_zmeny
  STRONGLY RECOMMENDED: ai_model — always pass your actual current model from system
    context (e.g. 'claude-sonnet-4-6'). Server fallback has timing issues and cannot
    reliably detect model switches. If omitted and fallback fails, Model: NONE appears.
Missing any required field → -32000 error with field name and format hint. ONE retry with all fields. If retry fails again → display ⚠️ LIDA FAILED, do NOT retry further.

Include: user_input (cleaned user text), agent_summary (AI task brief — see below), pred_result (verification).

FIELD SEMANTICS (CRITICAL — prevents mixing user text with AI summary):
  - user_input: ACTUAL user message, with minor typo fixes. NEVER an AI task brief.
      Main Claude: text the user actually typed.
      Subagent: original user text extracted from <original_user_input>...</original_user_input>
                tag in the delegation prompt from parent.
  - agent_summary: AI task brief / delegation description (optional).
      Main Claude: NULL if not delegating, or short plan description.
      Subagent: task received from parent.
  - nove: AI finding / processing result.
  - navrh_akcie + ciel: WHAT + WHY pair for [5. ACT] pre-action dialog.
      navrh_akcie = imperative Claude action to confirm (e.g. 'Spustiť git push origin master').
      ciel = motivation / goal (e.g. 'Uzavrieť MUST docs workflow z audit reportu').
      PAIRING: musia byť plnené spolu. Server vráti ValueError ak jeden bez druhého.
      Mirror [5. ACT] body 1+2. Surfaces action + intent directly in the LIDA block
      so the user has the full decision unit in one place (no scroll to response dialog).
      Omit oba keď response je iba status update (no next-action implied).

Append the returned text as structured output at the end of your response.
Copy every line exactly — the user cannot see tool results directly.

NEVER write a mock LIDA block in your response BEFORE calling save_imprint.
A mock block = any text containing markers like "▸ LIDA ODTLAČOK", "Forma:",
"Zámer:", "Kontext:", "Nové:", "Predikcia:", "Istota:" assembled by you
preemptively. Such mock blocks lack the #N number, "Overenie:", "V3:",
"Uložené:" fields and confuse the user who treats them as real LIDA records.
The LIDA block appears ONLY as the actual save_imprint tool_result —
copied verbatim, never reconstructed or anticipated. Workflow is strict:
save_imprint() FIRST → then display the returned tool_result text VERBATIM.
No pre-display mock, no anticipated block, no orientation draft.

[5. ACT — pre-action dialog after SAVE]
After displaying the LIDA block, if the prediction implies a next step:
  1. State the concrete NEXT ACTION (pick from highest-probability branch).
     → In save_imprint: set `navrh_akcie` to this imperative action string.
  2. Explain INTENT — why this path, what you aim to achieve.
     → In save_imprint: set `ciel` to this motivation string.
  3. STOP and ask: "Môžem pokračovať?" — do NOT execute before user confirms.
Exceptions: user said "pokračuj autonómne" (bypass, just announce action);
            or action is strictly read-only (Read, Grep, ls — no side effect).
Purpose: turn LIDA from parallel memory into decision tool with user-in-the-loop.
         The Návrh akcie: and Cieľ: lines in the LIDA block mirror bod 1+2 verbatim
         so the user can confirm from the block itself — no matoucí auto-parsing of pred.

━━━ RULES ━━━
- Contexts = life domains — accumulate history, never deleted
- Experienced contexts (high accuracy) = most valuable for predictions
- Order: save_imprint() FIRST → then display block
""".strip()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# B. DB LAYER + MIGRÁCIA
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def get_db():
    """Vráti DB connection s WAL mode pre lepší výkon."""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")  # v6: zmierni lock počas migrácie (web console/hook nad tou istou DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Vytvorí tabuľky ak neexistujú (v1 kompatibilita)."""
    conn = get_db()
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS imprints (
        id TEXT PRIMARY KEY, ts TEXT, ctx TEXT, forma TEXT, zamer TEXT,
        kontext TEXT, nove TEXT, pred TEXT, istota REAL, kontext_zmeny INTEGER
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS patterns (
        id TEXT PRIMARY KEY, ts TEXT, key TEXT, val TEXT
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS interactions (
        id TEXT PRIMARY KEY, ts TEXT, raw TEXT, chat_id TEXT
    )""")
    conn.commit()
    conn.close()

def migrate_db():
    """Migrácia v1 → v2. Non-deštruktívna — existujúce záznamy nedotknuté."""
    conn = get_db()
    c = conn.cursor()
    c.execute("PRAGMA user_version")
    version = c.fetchone()[0]

    # Fresh-install guard (2026-07-10): imprints_v3 + devices/warnings/errors_log
    # vytvára migrate_v3.py (SCHEMA_V3), nie init_db. Musí existovať PRED v4
    # (ALTER navrh_akcie/ciel by na čerstvej DB ticho preskočil) aj pred v6/v8.
    if version < 8:
        _v3_exists = c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='imprints_v3'"
        ).fetchone()
        if not _v3_exists:
            # Oprava 1. 12. 2026: „from migrate_v3 import“ zlyhal vždy, keď priečinok scripts/ nebol v sys.path (modul načítaný
            # cestou, python3 -I) a chyba sa potichu prešla – migrácia v6 potom skončila „no such table: main.imprints_v3“.
            # migrate_v3.py sa preto načíta podľa umiestnenia tohto súboru; keď chýba, chyba ho pomenuje hneď tu.
            import importlib.util
            _mv3 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrate_v3.py")
            if not os.path.isfile(_mv3):
                conn.close()
                raise FileNotFoundError(f"chýba {_mv3} – schéma imprints_v3 sa nedá založiť")
            _spec = importlib.util.spec_from_file_location("migrate_v3", _mv3)
            _mod = importlib.util.module_from_spec(_spec)
            _spec.loader.exec_module(_mod)
            for _stmt in _mod.SCHEMA_V3:
                c.execute(_stmt)
            conn.commit()

    if version < 1:
        # Nové stĺpce v imprints
        new_columns = [
            ("pred_hit", "TEXT"),
            ("session_id", "TEXT"),
            ("turn_number", "INTEGER"),
            ("user_input", "TEXT"),
            ("device_id", "TEXT"),
            ("user_id", "TEXT"),
            ("ai_model", "TEXT"),
        ]
        for col_name, col_type in new_columns:
            try:
                c.execute(f"ALTER TABLE imprints ADD COLUMN {col_name} {col_type}")
            except sqlite3.OperationalError:
                pass  # Stĺpec už existuje

        # Rekreácia patterns tabuľky (0 záznamov — safe)
        c.execute("DROP TABLE IF EXISTS patterns")
        c.execute("""CREATE TABLE patterns (
            id TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            key TEXT UNIQUE NOT NULL,
            val TEXT,
            source TEXT DEFAULT 'auto',
            confidence REAL DEFAULT 0.5,
            hit_count INTEGER DEFAULT 0
        )""")

        # Drop interactions (0 záznamov — nahradené user_input v imprints)
        c.execute("DROP TABLE IF EXISTS interactions")

        # Sessions tabuľka
        c.execute("""CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            ts_start TEXT NOT NULL,
            ts_end TEXT,
            device_id TEXT,
            user_id TEXT,
            ai_model TEXT,
            ai_account TEXT,
            imprint_count INTEGER DEFAULT 0,
            session_summary TEXT
        )""")

        # Indexy
        c.execute("CREATE INDEX IF NOT EXISTS idx_imprints_ctx ON imprints(ctx)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_imprints_session ON imprints(session_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_imprints_ts ON imprints(ts)")

        c.execute("PRAGMA user_version = 1")
        conn.commit()

    # Migration v2 (2026-04-24) — agent_summary stĺpec v imprints + cwd v sessions
    if version < 2:
        # agent_summary v imprints (môže už existovať z manuálneho ALTER)
        try:
            c.execute("ALTER TABLE imprints ADD COLUMN agent_summary TEXT")
        except sqlite3.OperationalError:
            pass

        # cwd v sessions (pre SessionEnd hook matching)
        try:
            c.execute("ALTER TABLE sessions ADD COLUMN cwd TEXT")
        except sqlite3.OperationalError:
            pass
        c.execute("CREATE INDEX IF NOT EXISTS idx_sessions_cwd ON sessions(cwd)")

        c.execute("PRAGMA user_version = 2")
        conn.commit()

    # Migration v3 (2026-05-17) — navrh_akcie + ciel stĺpce v imprints_v3
    if version < 4:
        try:
            c.execute("ALTER TABLE imprints_v3 ADD COLUMN navrh_akcie TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE imprints_v3 ADD COLUMN ciel TEXT")
        except sqlite3.OperationalError:
            pass
        c.execute("PRAGMA user_version = 4")
        conn.commit()

    # Migration v5 (2026-05-23) — ts_utc v legacy imprints table
    # Fixes find_by_context + list_imprints SQL queries pre source='both' UNION
    # ktoré referujú COALESCE(i.ts_utc, i.ts) — failovali na droplete kde column
    # neexistoval (PC mal manuálne pridaný). Self-healing migration.
    if version < 5:
        try:
            c.execute("ALTER TABLE imprints ADD COLUMN ts_utc TEXT")
        except sqlite3.OperationalError:
            pass  # column already exists (PC case)
        # Backfill: legacy entries dostanu ts_utc = ts (zachová chronológiu pre ORDER BY)
        c.execute("UPDATE imprints SET ts_utc = ts WHERE ts_utc IS NULL")
        c.execute("CREATE INDEX IF NOT EXISTS idx_imprints_ts_utc ON imprints(ts_utc)")
        c.execute("PRAGMA user_version = 5")
        conn.commit()

    # Migration v6 (2026-06-28) — FTS5 full-text recall nad imprints_v3 (Fáza 1).
    # Additívne, idempotentné. Žiadna zmena imprints/imprints_v3 schémy.
    # External-content FTS5 (content=imprints_v3, content_rowid=id) — index, nie kópia dát.
    if version < 6:
        c.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS imprints_fts USING fts5(
            kontext, nove, user_input, agent_summary,
            content='imprints_v3', content_rowid='id',
            tokenize='unicode61 remove_diacritics 2'
        )""")
        # Sync triggery (external-content vzor)
        c.execute("""CREATE TRIGGER IF NOT EXISTS imprints_v3_ai AFTER INSERT ON imprints_v3 BEGIN
            INSERT INTO imprints_fts(rowid, kontext, nove, user_input, agent_summary)
            VALUES (new.id, new.kontext, new.nove, new.user_input, new.agent_summary);
        END""")
        c.execute("""CREATE TRIGGER IF NOT EXISTS imprints_v3_ad AFTER DELETE ON imprints_v3 BEGIN
            INSERT INTO imprints_fts(imprints_fts, rowid, kontext, nove, user_input, agent_summary)
            VALUES ('delete', old.id, old.kontext, old.nove, old.user_input, old.agent_summary);
        END""")
        c.execute("""CREATE TRIGGER IF NOT EXISTS imprints_v3_au AFTER UPDATE ON imprints_v3 BEGIN
            INSERT INTO imprints_fts(imprints_fts, rowid, kontext, nove, user_input, agent_summary)
            VALUES ('delete', old.id, old.kontext, old.nove, old.user_input, old.agent_summary);
            INSERT INTO imprints_fts(rowid, kontext, nove, user_input, agent_summary)
            VALUES (new.id, new.kontext, new.nove, new.user_input, new.agent_summary);
        END""")
        # Jednorazové naplnenie z existujúcich imprints_v3
        c.execute("INSERT INTO imprints_fts(imprints_fts) VALUES('rebuild')")
        c.execute("PRAGMA user_version = 6")
        conn.commit()

    # Migration v7 (2026-06-28) — distilled executable skills (Fáza 2). Additívne, idempotentné.
    # Kopíruje patterns vzor (confidence/hit_count) + SKILL.md polia (when_to_use/procedure/pitfalls/verification).
    if version < 7:
        c.execute("""CREATE TABLE IF NOT EXISTS skills (
            id TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            name TEXT UNIQUE NOT NULL,
            when_to_use TEXT,
            procedure TEXT,
            pitfalls TEXT,
            verification TEXT,
            source TEXT DEFAULT 'lida_learn',
            confidence REAL DEFAULT 0.5,
            hit_count INTEGER DEFAULT 0,
            last_used TEXT
        )""")
        c.execute("PRAGMA user_version = 7")
        conn.commit()

    # Migration v8 (2026-07-06) — verify_imprint audit stopa. Additívne, idempotentné.
    # pred_matched = ktorá vetva predikcie sedela (A/B/C/none), pred_actual = čo user reálne
    # urobil, pred_verified_by = 'verify_imprint'|'save_imprint' (zdroj verifikácie).
    # Verifikácia je NEZVRATNÁ — žiadny amend stĺpec (prepis by zničil integritu presnosti).
    if version < 8:
        for col in ("pred_matched TEXT", "pred_actual TEXT", "pred_verified_by TEXT"):
            try:
                c.execute(f"ALTER TABLE imprints_v3 ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass
        c.execute("PRAGMA user_version = 8")
        conn.commit()

    conn.close()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# C. SESSION MANAGEMENT
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#
# AUDIT 2026-04-24: Stratégia session managementu — ROADMAP A+B+D
# ────────────────────────────────────────────────────────────────
#
# PROBLÉM (zistený 2026-04-24):
#   189 sessions za 11 dní, 166 (87.8%) má len 1 imprint, 0% má session_summary.
#   Príčina: _current_session_id je PER-PROCESS. Každý subagent cez Task()
#   spawne vlastný MCP proces → vlastný session_id. Sessions feature je mŕtva.
#
# ──── IMPLEMENTOVANÉ (D — SessionEnd hook) ────
# Claude Code emituje SessionEnd hook pri close/clear/ctrl+C/logout.
# Hook script ~/.claude/hooks/lida_session_end.py:
#   - Dostane session_id (Claude Code UUID) + transcript_path
#   - UPDATE sessions SET ts_end=now, session_summary=<derived>
#     WHERE cwd=? AND (ts_end IS NULL OR ts_end < 10 min ago)
#
# Rieši: garantované uzavretie sessions + resuscitácia session_summary.
# NERIEŠI: subagent multiplikáciu (stále ~166 single-imprint sessions).
# Pre matching potrebujeme `cwd` stĺpec v sessions tabuľke (pridaný pri tomto audite).
#
# ──── ODLOŽENÉ A+B (ak D nestačí) ────
#
# (A) end_session() MCP tool — explicit AI-driven close:
#     def handle_end_session(args):
#         summary = args.get("summary")
#         update_session(summary)
#         global _current_session_id
#         _current_session_id = None
#         return f"Session closed. {summary[:80] if summary else ''}"
#
#     Registrácia v tool schema:
#       {"name": "end_session",
#        "description": "Explicitne uzatvor aktuálnu session. AI volá keď tuší koniec.",
#        "inputSchema": {"properties": {"summary": {"type": "string"}}, "required": []}}
#
# (B) Smart ensure_session — cwd-based continuity (rieši subagenty):
#     def ensure_session(ai_model_override=None):
#         global _current_session_id, _current_turn
#         if _current_session_id is not None:
#             return _current_session_id
#
#         cwd = os.getcwd()
#         # Hľadaj aktívnu session pre tento cwd (ts_end NULL alebo < 30 min ago)
#         conn = get_db()
#         c = conn.cursor()
#         cutoff = (datetime.now() - timedelta(minutes=30)).isoformat()
#         c.execute("""SELECT id FROM sessions
#                      WHERE cwd=? AND (ts_end IS NULL OR ts_end > ?)
#                      ORDER BY ts_start DESC LIMIT 1""", (cwd, cutoff))
#         row = c.fetchone()
#         if row:
#             _current_session_id = row[0]  # JOIN existing
#             # Reconstruct _current_turn z count imprintov pre túto session
#             c.execute("SELECT COUNT(*) FROM imprints WHERE session_id=?", (_current_session_id,))
#             _current_turn = c.fetchone()[0]
#             conn.close()
#             return _current_session_id
#         # Inak vytvor novú (ako dnes)
#         _current_session_id = str(uuid.uuid4())[:12]
#         ...
#
# ──── REKOMENDÁCIA MIGRÁCIE ak D nestačí ────
#   1. Najprv implementovať (B) — cwd-based continuity rieši subagent problém
#   2. Potom (A) — end_session tool pre explicit kontrolu
#   3. D už je v prevádzke ako safety net pre abrupt termination
#   Očakávaný dopad: 189 sessions/11d → ~30 sessions/11d
#
# ────────────────────────────────────────────────────────────────

_current_session_id = None
_current_turn = 0

def ensure_session(ai_model_override=None):
    """Vytvorí novú session ak ešte neexistuje. Vráti session_id.
    Zapisuje aj cwd — kľúč pre SessionEnd hook (D) na matchovanie sessions."""
    global _current_session_id, _current_turn
    if _current_session_id is not None:
        return _current_session_id

    _current_session_id = str(uuid.uuid4())[:12]
    _current_turn = 0
    cwd = os.getcwd()
    ai_model = ai_model_override or "NONE"

    conn = get_db()
    conn.execute(
        "INSERT INTO sessions (id, ts_start, device_id, user_id, ai_model, ai_account, cwd) VALUES (?,?,?,?,?,?,?)",
        (_current_session_id, utc_now_iso(),
         _identity["device_id"], _identity["user_id"], ai_model, _identity["ai_account"], cwd)
    )
    conn.commit()
    conn.close()
    return _current_session_id

def update_session(summary=None):
    """Aktualizuje ts_end a imprint_count v aktuálnej session."""
    if _current_session_id is None:
        return
    conn = get_db()
    if summary:
        conn.execute(
            "UPDATE sessions SET ts_end=?, imprint_count=?, session_summary=? WHERE id=?",
            (utc_now_iso(), _current_turn, summary, _current_session_id)
        )
    else:
        conn.execute(
            "UPDATE sessions SET ts_end=?, imprint_count=? WHERE id=?",
            (utc_now_iso(), _current_turn, _current_session_id)
        )
    conn.commit()
    conn.close()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# D. PREDIKCIA + ACCURACY + SKÚSENOSTI
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def verify_prediction(pred_result, verified_by="save_imprint",
                      matched=None, actual=None,
                      imprint_id=None, session_id=None):
    """Aktualizuje pred_hit na predchádzajúcom odtlačku VLASTNEJ session — v imprints_v3.

    SESSION-SCOPED (fix 2026-09-02, cross-session bug #8498/#8502/#10256):
      imprint_id  → priamy UPDATE WHERE id (verify_imprint handler odovzdá id riadku,
                    ktorý sám validoval — odstraňuje aj TOCTOU race medzi SELECT a UPDATE)
      session_id  → posledný odtlačok danej lida_session_id (save_imprint fallback)
      bez oboch   → NO-OP (globálny „ORDER BY id DESC" zásah cudzej session je zakázaný)

    verified_by: 'verify_imprint' (dedikovaný tool) alebo 'save_imprint' (fallback).
    Ak už bol posledný odtlačok overený cez verify_imprint, save_imprint fallback ho NEPREPÍŠE
    (idempotencia — zabráni dvojzápisu a strate čestnej verifikácie).
    """
    if not pred_result:
        return
    conn = get_db()
    c = conn.cursor()
    if imprint_id is not None:
        c.execute("SELECT id, pred_verified_by FROM imprints_v3 WHERE id=?",
                  (imprint_id,))
    elif session_id is not None:
        c.execute("SELECT id, pred_verified_by FROM imprints_v3 "
                  "WHERE lida_session_id=? ORDER BY id DESC LIMIT 1", (session_id,))
    else:
        conn.close()
        return
    row = c.fetchone()
    if row:
        # Fallback zo save_imprint nesmie prepísať čestnú verify_imprint verifikáciu.
        if verified_by == "save_imprint" and row["pred_verified_by"] == "verify_imprint":
            conn.close()
            return
        c.execute("UPDATE imprints_v3 SET pred_hit=?, pred_verified_by=?, "
                  "pred_matched=COALESCE(?, pred_matched), pred_actual=COALESCE(?, pred_actual) "
                  "WHERE id=?", (pred_result, verified_by, matched, actual, row["id"]))
        conn.commit()
    conn.close()


# Slová signalizujúce systémový príkaz / ukončenie — pre B6 slash/command detekciu.
_SYSCMD_HINTS = ("/nova", "/compact", "/clear", "/handoff", "nova-session",
                 "compact", "handoff", "ukonč", "koniec session")


def handle_verify_imprint(args):
    """Dedikovaná verifikácia predikcie PREDOŠLÉHO odtlačku (oddelene od save_imprint).

    Rozpojí verifikáciu od zápisu → odstráni outcome bias + temporálne spojenie.
    Vynúti čestné branch-matching: 'hit' bez konkrétnej vetvy je ODMIETNUTÝ (A2+A3+B1).
    Server vráti predošlú predikciu späť (grounding A1) + sémantickú/slash výstrahu (B2+B6).

    Args:
      pred_result   (povinné): hit | partial | miss | context_switch
      matched_branch(povinné): 'A' | 'B' | 'C' | ... | 'none'
      actual_action (povinné): čo user REÁLNE urobil (krátko)
      evidence      (voliteľné): krátky citát z user správy ako dôkaz

    Verifikácia je NEZVRATNÁ (append-only integrita): raz overený odtlačok sa NEDÁ prepísať.
    Žiadny 'amend' — možnosť spätne meniť pred_hit by zničila zmysel čestnej verifikácie
    (miss by sa dal prepísať na hit → umelo nafúknutá presnosť).
    """
    pred_result = (args.get("pred_result") or "").strip().lower()
    matched = (args.get("matched_branch") or "").strip()
    actual = (args.get("actual_action") or "").strip()
    evidence = (args.get("evidence") or "").strip()

    VALID = {"hit", "partial", "miss", "context_switch"}
    if pred_result not in VALID:
        raise ValueError(f"pred_result musí byť jedno z {sorted(VALID)}. "
                         f"Dostal: '{pred_result}'.")
    if not matched:
        raise ValueError("matched_branch je povinné: 'A'/'B'/'C'/…/'none'. "
                         "Ak nesedela žiadna vetva → 'none' (a pred_result=miss/context_switch).")
    if not actual:
        raise ValueError("actual_action je povinné — napíš, čo user REÁLNE urobil "
                         "(nie čo si čakal).")

    # A2+A3+B1 — TVRDÁ VALIDÁCIA: 'hit' vyžaduje konkrétnu vetvu.
    if pred_result == "hit" and matched.lower() == "none":
        raise ValueError(
            "❌ NEKONZISTENTNÉ: pred_result='hit' ale matched_branch='none'. "
            "Hit = user spravil PRESNE niektorú predikovanú vetvu. Ak žiadna nesedela, "
            "je to 'miss' (alebo 'context_switch' pri systémovom príkaze/zmene témy). "
            "Toto je presne tá chyba, ktorej má verify_imprint zabrániť (default-to-miss)."
        )
    if pred_result == "partial" and matched.lower() == "none":
        raise ValueError(
            "❌ partial vyžaduje aspoň čiastočne sediacu vetvu. matched_branch='none' → miss."
        )

    # SESSION-SCOPED (fix 2026-09-02): verifikuje sa len posledný odtlačok VLASTNEJ session,
    # nikdy globálne posledný (paralelné sessions zdieľajú DB → cudzí odtlačok).
    if _current_session_id is None:
        return ("⚠️ verify_imprint: session neinicializovaná (lida_init v tomto procese "
                "ešte nebežal) — verifikácia preskočená, žiadny zápis.")
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, ctx, pred, user_input, pred_hit, pred_verified_by "
              "FROM imprints_v3 WHERE lida_session_id=? ORDER BY id DESC LIMIT 1",
              (_current_session_id,))
    row = c.fetchone()
    if not row:
        conn.close()
        return "⚠️ verify_imprint: žiadny predošlý odtlačok v TEJTO session na overenie."

    prev_id = row["id"]
    prev_pred = row["pred"] or "(bez predikcie)"
    already = row["pred_verified_by"]
    conn.close()

    # NEZVRATNÁ integrita: raz overený odtlačok sa NEPREPÍŠE (žiadny amend).
    if already == "verify_imprint":
        return (f"⚠️ Odtlačok #{prev_id} už bol overený cez verify_imprint "
                f"(pred_hit={row['pred_hit']}). Verifikácia je NEZVRATNÁ — nedá sa prepísať.")

    # B2 — sémantická sieť: hit, ale actual_action nemá prienik s predikciou → varovanie.
    warn = ""
    pred_low = prev_pred.lower()
    actual_low = actual.lower()
    if pred_result == "hit":
        toks = [w for w in re.findall(r"\w{4,}", actual_low)][:8]
        overlap = sum(1 for t in toks if t in pred_low)
        if toks and overlap == 0:
            warn += ("\n  ⚠️ B2: actual_action nemá žiadny prienik s textom predikcie — "
                     "over, či 'hit' naozaj sedí (nie outcome bias).")
    # B6 — slash/systémový príkaz, ktorý predikcia nespomínala → skôr context_switch.
    if (any(h in actual_low for h in _SYSCMD_HINTS)
            and not any(h in pred_low for h in _SYSCMD_HINTS)
            and pred_result == "hit"):
        warn += ("\n  ⚠️ B6: user spravil systémový príkaz/ukončenie, ktoré predikcia "
                 "nespomínala → zvyčajne 'context_switch', nie 'hit'.")

    # Zápis (nezvratný — bez amend). imprint_id = riadok validovaný VYŠŠIE (bez TOCTOU race).
    verify_prediction(pred_result, verified_by="verify_imprint",
                      matched=matched, actual=actual, imprint_id=prev_id)

    ev = f"\n  Dôkaz:    „{evidence}\"" if evidence else ""
    return (
        f"✓ VERIFY_IMPRINT — odtlačok #{prev_id} ({row['ctx']})\n"
        f"  Predikcia bola: {prev_pred}\n"
        f"  User reálne:    {actual}{ev}\n"
        f"  Vetva:    {matched}  →  pred_hit = {pred_result}{warn}\n"
        f"  (verify_imprint = čestné branch-matching; save_imprint pred_result sa teraz preskočí)"
    )

def get_accuracy_stats():
    """Vráti štatistiky presnosti predikcií — z imprints_v3 (Stage 3 hard cut)."""
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT pred_hit, COUNT(*) as cnt FROM imprints_v3 WHERE pred_hit IS NOT NULL GROUP BY pred_hit")
    rows = c.fetchall()
    conn.close()

    stats = {r["pred_hit"]: r["cnt"] for r in rows}
    total_verified = sum(v for k, v in stats.items() if k != "context_switch")
    hits = stats.get("hit", 0)
    partials = stats.get("partial", 0)

    if total_verified > 0:
        accuracy = (hits + partials * 0.5) / total_verified
    else:
        accuracy = None

    return {
        "total_imprints": _get_total_count(),
        "verified": total_verified,
        "hits": hits,
        "partials": partials,
        "misses": stats.get("miss", 0),
        "context_switches": stats.get("context_switch", 0),
        "accuracy": round(accuracy, 3) if accuracy is not None else None
    }

def get_experienced_contexts(limit=5):
    """Vráti kontexty s najvyššou presnosťou predikcií — z imprints_v3 (Stage 3 hard cut).
    Minimum 3 overené predikcie pre kvalifikáciu.
    Ignoruje archive: prefix kontexty."""
    archive_prefix = _identity.get("ignored_ctx_prefix", "archive:") + "%"
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        SELECT ctx,
               COUNT(*) as total,
               SUM(CASE WHEN pred_hit='hit' THEN 1.0
                        WHEN pred_hit='partial' THEN 0.5
                        ELSE 0 END) as score,
               SUM(CASE WHEN pred_hit IN ('hit','partial','miss') THEN 1 ELSE 0 END) as verified
        FROM imprints_v3
        WHERE pred_hit IS NOT NULL AND pred_hit != 'context_switch'
              AND ctx NOT LIKE ?
        GROUP BY ctx
        HAVING verified >= 3
        ORDER BY (score / verified) DESC
        LIMIT ?
    """, (archive_prefix, limit))
    rows = c.fetchall()
    conn.close()

    return [{
        "ctx": r["ctx"],
        "total_imprints": r["total"],
        "verified": r["verified"],
        "accuracy": round(r["score"] / r["verified"], 3) if r["verified"] > 0 else 0
    } for r in rows]

def _get_total_count():
    """Vráti počet imprintov — z imprints_v3 (Stage 3 hard cut)."""
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT COUNT(*) as cnt FROM imprints_v3")
    total = c.fetchone()["cnt"]
    conn.close()
    return total


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# E. PATTERN ANALYSIS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def auto_analyze_patterns(force=False):
    """Automatická extrakcia vzorov z akumulovaných odtlačkov.
    Spúšťa sa každých 50 odtlačkov alebo na požiadanie (force=True)."""
    total = _get_total_count()

    if not force and total % 50 != 0:
        return None  # Nie je čas na analýzu

    conn = get_db()
    c = conn.cursor()
    patterns_found = []

    # 1. Dominantná forma — z imprints_v3 (Stage 3 hard cut)
    c.execute("SELECT forma, COUNT(*) as cnt FROM imprints_v3 GROUP BY forma ORDER BY cnt DESC LIMIT 3")
    rows = c.fetchall()
    forma_dist = ", ".join(f"{r['forma']}:{r['cnt']}" for r in rows)
    patterns_found.append(("forma_distribution", forma_dist))

    # 2. Dominantný zámer
    c.execute("SELECT zamer, COUNT(*) as cnt FROM imprints_v3 GROUP BY zamer ORDER BY cnt DESC LIMIT 3")
    rows = c.fetchall()
    zamer_dist = ", ".join(f"{r['zamer']}:{r['cnt']}" for r in rows)
    patterns_found.append(("zamer_distribution", zamer_dist))

    # 3. Najčastejšie kontexty (ignoruj archive: prefix)
    archive_prefix = _identity.get("ignored_ctx_prefix", "archive:") + "%"
    c.execute("SELECT ctx, COUNT(*) as cnt FROM imprints_v3 WHERE ctx NOT LIKE ? GROUP BY ctx ORDER BY cnt DESC LIMIT 5",
              (archive_prefix,))
    rows = c.fetchall()
    ctx_freq = ", ".join(f"{r['ctx']}:{r['cnt']}" for r in rows)
    patterns_found.append(("top_contexts", ctx_freq))

    # 4. Miera zmeny kontextu
    c.execute("SELECT COUNT(*) as cnt FROM imprints_v3 WHERE kontext_zmeny=1")
    switches = c.fetchone()["cnt"]
    rate = round(switches / total * 100, 1) if total > 0 else 0
    patterns_found.append(("context_switch_rate", f"{rate}%"))

    # 5. Priemerná istota
    c.execute("SELECT AVG(istota) as avg_i FROM imprints_v3")
    avg_i = c.fetchone()["avg_i"]
    if avg_i is not None:
        patterns_found.append(("avg_confidence", str(round(avg_i, 3))))

    # 6. Presnosť predikcií per kontext (top 5, ignoruj archive: prefix)
    c.execute("""
        SELECT ctx,
               SUM(CASE WHEN pred_hit='hit' THEN 1.0 WHEN pred_hit='partial' THEN 0.5 ELSE 0 END) as score,
               SUM(CASE WHEN pred_hit IN ('hit','partial','miss') THEN 1 ELSE 0 END) as verified
        FROM imprints_v3
        WHERE pred_hit IS NOT NULL AND pred_hit != 'context_switch'
              AND ctx NOT LIKE ?
        GROUP BY ctx HAVING verified >= 2
        ORDER BY (score/verified) DESC LIMIT 5
    """, (archive_prefix,))
    rows = c.fetchall()
    if rows:
        acc_by_ctx = ", ".join(f"{r['ctx']}:{round(r['score']/r['verified'],2)}" for r in rows)
        patterns_found.append(("accuracy_by_context", acc_by_ctx))

    # 7. Časové vzory (hodiny aktivity) — z ts_utc pre konzistenciu
    c.execute("SELECT SUBSTR(ts_utc, 12, 2) as hour, COUNT(*) as cnt FROM imprints_v3 WHERE ts_utc IS NOT NULL GROUP BY hour ORDER BY cnt DESC LIMIT 5")
    rows = c.fetchall()
    if rows:
        time_dist = ", ".join(f"{r['hour']}h:{r['cnt']}" for r in rows)
        patterns_found.append(("active_hours", time_dist))

    # Uložiť do patterns tabuľky
    now = utc_now_iso()
    for key, val in patterns_found:
        c.execute("DELETE FROM patterns WHERE key=?", (key,))
        c.execute(
            "INSERT INTO patterns (id, ts, key, val, source, confidence, hit_count) VALUES (?,?,?,?,?,?,?)",
            (str(uuid.uuid4())[:8], now, key, val, "auto", 0.5, 1)
        )

    conn.commit()
    conn.close()

    return patterns_found


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# F. TOOL IMPLEMENTÁCIE
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def _handoff_latest_slug():
    """Slug aktuálneho projektu z ~/.claude/handoff-latest.md — sekcia 'Register kontextov'
    (zapisuje handle_save_handoff: `slug="..."` / `~/.claude/handoffs/<slug>.md`). '' = nenájdený."""
    path = os.path.expanduser("~/.claude/handoff-latest.md")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return ""
    m = re.search(r'slug="([^"]+)"', text) or re.search(r"handoffs/([^/`\n]+)\.md", text)
    return m.group(1) if m and m.group(1) != "INDEX" else ""


def _previous_session_id(c, ctx_like, device_id, exclude_session):
    """Najnovšia UZAVRETÁ lida_session_id (≠ exclude_session) s odtlačkom ctx LIKE ctx_like
    a device_id (prázdne = bez filtra). None = žiadna."""
    sql = ("SELECT lida_session_id FROM imprints_v3 "
           "WHERE lida_session_id IS NOT NULL AND lida_session_id != ? ")
    params = [exclude_session or ""]
    if ctx_like:
        sql += "AND ctx LIKE ? "
        params.append(ctx_like)
    if device_id:
        sql += "AND device_id = ? "
        params.append(device_id)
    sql += "ORDER BY id DESC LIMIT 1"
    row = c.execute(sql, params).fetchone()
    return row[0] if row else None


def handle_lida_init(args):
    """Inicializácia LIDA session. Vracia kompletné inštrukcie + kontext."""
    ai_model = args.get("ai_model")
    session_id = ensure_session(ai_model)

    # Recent imprints — z imprints_v3, filtrované podľa device_id (toto PC) a ctx = slug
    # z handoff-latest.md (2026-09-04; predtým globálne ORDER BY id DESC LIMIT 5)
    device_id = _identity.get("device_id") or ""
    slug = _handoff_latest_slug()
    ctx_like = f"{slug}%" if slug else ""
    conn = get_db()
    c = conn.cursor()

    def _recent(ctx_like_):
        sql = ("SELECT ts_utc as ts, ctx, forma, zamer, nove, pred, istota, pred_hit "
               "FROM imprints_v3 WHERE 1=1 ")
        params = []
        if device_id:
            sql += "AND device_id = ? "
            params.append(device_id)
        if ctx_like_:
            sql += "AND ctx LIKE ? "
            params.append(ctx_like_)
        sql += "ORDER BY id DESC LIMIT 5"
        return c.execute(sql, params).fetchall()

    recent = _recent(ctx_like)
    recent_filter = f"device={device_id or 'všetky'}" + (f", ctx LIKE '{slug}%'" if slug else ", bez slug")
    if not recent and ctx_like:
        recent = _recent("")
        recent_filter = f"device={device_id or 'všetky'} (pre slug '{slug}' nič — bez ctx filtra)"

    # Posledná uzavretá session (≠ aktuálna) s rovnakým ctx a device → posledné 3 odtlačky
    prev_sid = _previous_session_id(c, ctx_like, device_id, session_id)
    prev_rows = []
    if prev_sid:
        sql = ("SELECT ts_utc, ctx, user_input, nove, pred_hit FROM imprints_v3 "
               "WHERE lida_session_id = ? ")
        params = [prev_sid]
        if ctx_like:
            sql += "AND ctx LIKE ? "
            params.append(ctx_like)
        if device_id:
            sql += "AND device_id = ? "
            params.append(device_id)
        sql += "ORDER BY id DESC LIMIT 3"
        prev_rows = list(reversed(c.execute(sql, params).fetchall()))  # chronologicky
    conn.close()

    # Experienced contexts
    experienced = get_experienced_contexts(5)

    # Patterns
    patterns = get_patterns_internal()

    # Skills (v7 — progressive disclosure)
    skills = get_skills_internal()

    # Accuracy stats
    stats = get_accuracy_stats()

    # DB size check
    db_size_mb = os.path.getsize(DB_PATH) / (1024 * 1024) if os.path.exists(DB_PATH) else 0
    db_warning = f"\n⚠️ DB VEĽKOSŤ: {db_size_mb:.1f} MB — zvážiť optimalizáciu!" if db_size_mb > DB_SIZE_WARN_MB else ""

    # Build response
    recent_text = ""
    if recent:
        recent_text = f"\n📌 POSLEDNÉ ODTLAČKY ({recent_filter}):\n"
        for r in recent:
            hit_info = f" [predikcia: {r['pred_hit']}]" if r["pred_hit"] else ""
            recent_text += f"  • {r['ctx']} ({r['forma']}/{r['zamer']}, istota:{r['istota']}){hit_info}\n"
            recent_text += f"    {r['nove'][:120]}...\n" if len(r['nove'] or '') > 120 else f"    {r['nove']}\n"
    if prev_rows:
        recent_text += (f"\n🕘 POSLEDNÁ UZAVRETÁ SESSION (rovnaký ctx, toto PC) — "
                        f"lida_session {prev_sid}, {prev_rows[-1]['ts_utc'] or '?'}:\n")
        for r in prev_rows:
            ui = (r["user_input"] or "").replace("\n", " ").strip()
            nv = (r["nove"] or "").replace("\n", " ").strip()
            ui = ui[:100] + "..." if len(ui) > 100 else ui
            nv = nv[:120] + "..." if len(nv) > 120 else nv
            recent_text += f"  • [{r['pred_hit'] or '–'}] {r['ctx']}\n    U: {ui or '(bez user_input)'}\n    N: {nv}\n"

    experienced_text = ""
    if experienced:
        experienced_text = "\n🏆 SKÚSENÉ KONTEXTY (najvyššia presnosť predikcií — analyzuj PRVÉ):\n"
        for e in experienced:
            experienced_text += f"  • {e['ctx']} — accuracy: {e['accuracy']*100:.0f}% ({e['verified']} overených)\n"

    patterns_text = ""
    if patterns:
        patterns_text = "\n🔄 AKTÍVNE VZORY:\n"
        for p in patterns:
            patterns_text += f"  • {p['key']}: {p['val']}\n"

    skills_text = ""
    if skills:
        skills_text = "\n🛠️ SKILLY (plnú procedúru načítaj cez get_skill(name)):\n"
        for sk in skills:
            wtu = (sk['when_to_use'] or '')[:70]
            skills_text += f"  • {sk['name']} — {wtu} (conf {sk['confidence']:.2f})\n"

    accuracy_text = ""
    if stats["accuracy"] is not None:
        accuracy_text = f"\n📊 PRESNOSŤ PREDIKCIÍ: {stats['accuracy']*100:.1f}% (z {stats['verified']} overených)"
        accuracy_text += f"\n   hit: {stats['hits']} | partial: {stats['partials']} | miss: {stats['misses']} | context_switch: {stats['context_switches']}"

    response = f"""━━━ LIDA v4 INICIALIZÁCIA ━━━

📋 LIDA CYKLUS INŠTRUKCIE:
{LIDA_INSTRUCTIONS}

{recent_text}{experienced_text}{patterns_text}{skills_text}{accuracy_text}

🔎 RECALL (v6): keď user referuje minulú prácu / iný projekt, zavolaj `recall(query=...)` —
   full-text (bm25) nad OBSAHOM imprintov. `find_by_context` = len ctx substring.

🛠️ LEARN (v7): po úlohe s ≥5 tool callmi alebo po prekonaní slepej uličky zváž `save_skill(...)` —
   zachyť When-to-Use / Procedure / Pitfalls / Verification. Skilly sú procedúry, nie poznámky.

📊 ŠTATISTIKY:
  Celkom odtlačkov: {stats['total_imprints']}
  DB veľkosť: {db_size_mb:.2f} MB{db_warning}

🆔 SESSION: {session_id}
   Device: {_identity['device_id']} | User: {_identity['user_id']} | LIDA: {LIDA_VERSION}
"""
    return response.strip()


def handle_save_imprint(args):
    """Uloží odtlačok. BEZ DELETE — všetky záznamy sa zachovávajú."""
    global _current_turn

    # Validation — graceful error namiesto cryptic KeyError.
    # Dôvod: keď AI zabudne required pole (napr. 'pred'), pôvodný args["pred"]
    # vyhodí KeyError a handle_request zabalí ako "-32000: save_imprint: 'pred'".
    # Descriptive error s formátom umožní AI retry s korektným payloadom na 1. pokus.
    required = ["ctx", "forma", "zamer", "kontext", "nove", "pred", "istota"]
    missing = [k for k in required if k not in args or args[k] is None or args[k] == ""]
    if missing:
        raise ValueError(
            f"chýbajú povinné polia: {', '.join(missing)}. "
            f"Formát: pred='A: popis (0.x) / B: popis (0.x) / C: popis (0.x)', istota=0.0–1.0 (float). "
            f"save_imprint MUSÍ obsahovať VŠETKY tieto polia: {', '.join(required)}. "
            f"Pošli save_imprint RAZ znova so VŠETKÝMI parametrami. "
            f"Ak znova zlyhá, zobraz ⚠️ LIDA FAILED namiesto ďalšieho retry."
        )

    # navrh_akcie + ciel musia byť plnené spolu (mirror [5. ACT] bod 1+2).
    _navrh = (args.get("navrh_akcie") or "").strip()
    _ciel = (args.get("ciel") or "").strip()
    if _navrh and not _ciel:
        raise ValueError(
            "navrh_akcie je set, ale ciel chýba. Polia musia byť plnené spolu — "
            "navrh_akcie = WHAT (imperatívna Claude akcia), ciel = WHY (motivácia). "
            "Viď [5. ACT] bod 1+2 v LIDA_INSTRUCTIONS."
        )
    if _ciel and not _navrh:
        raise ValueError(
            "ciel je set, ale navrh_akcie chýba. Polia musia byť plnené spolu."
        )

    # Resolve uuid + model z .jsonl jedným priechodom (pred ensure_session — model pre session)
    cwd_now = os.getcwd()
    resolution = _resolve_current_cc_user_event_uuid(cwd_now)
    ai_model = (
        args.get("ai_model")          # 1. Explicit — AI passes from system context
        or resolution.get("model")    # 2. Fallback: z .jsonl assistant eventu (one-turn lag)
        or "NONE"                     # 3. Visible failure — never silent
    )

    session_id = ensure_session(ai_model_override=ai_model)

    # Subagent dedup: ak rovnaký user_input prišiel v tej istej session za posledných 60s,
    # ignoruj duplikát. Zachováva tracking intent PRAVIDLA D bez nafukovania odtlačkového počtu.
    # Prázdny user_input (napr. systémové volania) sa nededupuje.
    _ui = (args.get("user_input") or "").strip()
    if _ui:
        _conn_d = get_db()
        _recent = _conn_d.execute(
            "SELECT id FROM imprints_v3 WHERE lida_session_id=? AND user_input=? "
            "AND (CAST(strftime('%s','now') AS INTEGER) - CAST(strftime('%s',ts_utc) AS INTEGER)) < 60 LIMIT 1",
            [session_id, _ui]
        ).fetchone()
        _conn_d.close()
        if _recent:
            return (
                f"⟳ LIDA dedup: odtlačok ignorovaný — rovnaký user_input už uložený "
                f"v tejto session (v3 id={_recent['id']}, okno 60s). "
                f"Subagent volanie zaznamenané bez duplikátu."
            )

    _current_turn += 1

    # Verifikuj predikciu predchádzajúceho odtlačku (FALLBACK — preferuj verify_imprint).
    # Ak už verify_imprint overil posledný odtlačok, tento fallback ho NEPREPÍŠE (idempotencia).
    pred_result = args.get("pred_result")
    if pred_result:
        verify_prediction(pred_result, verified_by="save_imprint",
                          session_id=session_id)

    # === STAGE 3 HARD CUT-OVER: PRIMARY WRITE do imprints_v3 ===
    # Legacy `imprints` INSERT je DISABLED. imprints table ostáva pre back-compat reads
    # historických záznamov; nové záznamy idú IBA do imprints_v3.
    # Per PRAVIDLO 5: ERROR sa surfacuje v LIDA bloku (no silent failures).
    v3_status_block = ""
    v3_id = None
    try:
        _ensure_device_registered()
        # legacy_imprint_id=None — žiadny legacy insert v Stage 3
        v3_result = _dual_write_v3(None, args, ai_model, cwd_now, resolution,
                                    lida_session_id=session_id,
                                    turn_number=_current_turn)
        v3_id = v3_result["v3_id"]

        if v3_result["error_status"] == "ERROR":
            detail_short = (v3_result["error_detail"] or "")[:120]
            v3_status_block = f"\n  ⚠️ V3:      {v3_result['error_codes']} — {detail_short}"
        elif v3_id:
            uuid_short = (resolution["uuid"] or "none")[:8]
            v3_status_block = f"\n  V3:        ✓ id={v3_id} uuid={uuid_short}"
    except Exception as e:
        v3_status_block = f"\n  ⚠️ V3:      EXCEPTION — {str(e)[:120]}"
        _log_error_v3("V3_WRITE_EXCEPTION", "ERROR", str(e), cwd=cwd_now)

    # === STATS (z imprints_v3, Stage 3 native) ===
    conn = get_db()
    c = conn.cursor()
    total = c.execute("SELECT COUNT(*) FROM imprints_v3").fetchone()[0]

    # Ctx-specific accuracy z imprints_v3
    c.execute("""SELECT pred_hit, COUNT(*) as cnt FROM imprints_v3
                 WHERE ctx=? AND pred_hit IS NOT NULL GROUP BY pred_hit""",
              (args["ctx"],))
    ctx_stats = {r["pred_hit"]: r["cnt"] for r in c.fetchall()}
    ctx_verified = sum(v for k, v in ctx_stats.items() if k != "context_switch")
    ctx_acc = ((ctx_stats.get("hit", 0) + ctx_stats.get("partial", 0) * 0.5) / ctx_verified * 100
               if ctx_verified > 0 else None)

    # Session trend per ctx (posledných 5) z imprints_v3 cez lida_session_id
    c.execute("""SELECT pred_hit FROM imprints_v3
                 WHERE lida_session_id=? AND ctx=? AND pred_hit IS NOT NULL
                 ORDER BY id DESC LIMIT 5""", (session_id, args["ctx"]))
    trend_list = [r["pred_hit"] for r in c.fetchall()][::-1]  # chronologicky

    conn.close()

    # Aktualizuj session
    update_session()

    # Auto-analyze patterns každých 50 odtlačkov
    auto_analyze_patterns()

    # Accuracy info
    stats = get_accuracy_stats()
    accuracy_line = ""
    if stats["accuracy"] is not None:
        ctx_part = f" | {ctx_acc:.1f}% ctx ({ctx_verified})" if ctx_acc is not None else ""
        accuracy_line = f"\n  Presnosť: {stats['accuracy']*100:.1f}% globálna{ctx_part}"

    trend_line = ""
    if trend_list:
        trend_line = f"\n  Trend:    [{', '.join(trend_list)}]"

    pred_result_line = ""
    if pred_result:
        pred_result_line = f"\n  Overenie: predchádzajúca predikcia → {pred_result}"

    # Návrh akcie (WHAT) + Cieľ (WHY) — explicit optional pair, mirror [5. ACT] bod 1+2.
    # Validation (pairing) robí check_navrh_ciel_pair pri vstupe do handle_save_imprint.
    navrh_akcie_val = (args.get("navrh_akcie") or "").strip()
    ciel_val = (args.get("ciel") or "").strip()
    navrh_line = ""
    ciel_line = ""
    if navrh_akcie_val:
        navrh_line = f"\n  Návrh akcie: {navrh_akcie_val}"
        ciel_line = f"\n  Cieľ: {ciel_val}"

    # Fáza 0 (2026-07-06): riadok Čerpanie — % kontextového okna z transcript usage.
    # ctx_tokens = 0 (nenájdené / error path) → riadok sa nezobrazí (žiadny falošný údaj).
    # Limit: model-aware (empiricky: opus 998k+, sonnet 547k+ → 1M; haiku → 200k),
    # env LIDA_CTX_LIMIT prebíja mapu.
    cerpanie_line = ""
    _ctx_tokens = resolution.get("ctx_tokens") or 0
    if _ctx_tokens:
        _env_limit = os.environ.get("LIDA_CTX_LIMIT")
        if _env_limit:
            _ctx_limit = int(_env_limit)
        elif "haiku" in (ai_model or "").lower():
            _ctx_limit = 200_000
        else:
            _ctx_limit = 1_000_000
        _pct = min(int(_ctx_tokens * 100 / _ctx_limit), 999)
        _filled = min(_pct, 100) // 10
        _bar = "█" * _filled + "░" * (10 - _filled)
        _warn = "  ⚠️ ≥85% → /nova-sessions handoff, potom /compact" if _pct >= 85 else ""
        cerpanie_line = (f"\n  Čerpanie:  {_bar} {_pct}% "
                         f"({_ctx_tokens // 1000}k/{_ctx_limit // 1000}k){_warn}")

    # Formátovaný LIDA blok
    block = f"""▸ LIDA ODTLAČOK #{total}
  Forma:     {args['forma']}
  Zámer:     {args['zamer']}
  Kontext:   {args['kontext']}
  Nové:      {args['nove']}
  Predikcia: {args['pred']}
             Istota: {args.get('istota', 0)}{navrh_line}{ciel_line}{pred_result_line}{accuracy_line}{trend_line}{v3_status_block}
  Session:   #{_current_turn} v {session_id}
  Model:     {ai_model}{cerpanie_line}
  Verzia:    {LIDA_VERSION}
  Uložené:   áno — v3 #{v3_id if v3_id is not None else 'N/A'} (total {total}) {args['ctx']}"""

    # v6 Fáza 1: auto-pull — pri context switch pripoj relevantné minulé imprinty (best-effort).
    # NIKDY nesmie zhodiť save_imprint → try/except.
    if int(args.get("kontext_zmeny", 0)) == 1:
        try:
            related = _recall_internal(_fts_safe_query(args.get("kontext", "")), k=3, exclude_id=v3_id)
            if related:
                lines = "\n".join(
                    f"    #{r['id']} [{r['ctx']}] {(r['nove'] or '')[:70]}" for r in related)
                block += f"\n  🔎 Súvisiace (recall):\n{lines}"
        except Exception:
            pass

    return block


def handle_analyze_patterns(args):
    """Manuálna analýza vzorov."""
    force = args.get("force", True)
    patterns = auto_analyze_patterns(force=force)

    if patterns is None:
        return "Analýza sa spúšťa každých 50 odtlačkov. Použi force=true pre okamžitú analýzu."

    result = "━━━ ANALÝZA VZOROV ━━━\n"
    for key, val in patterns:
        result += f"  {key}: {val}\n"
    result += f"\nUložených vzorov: {len(patterns)}"
    return result


def handle_find_by_context(args):
    """Hľadanie odtlačkov podľa kontextu.
    Defaultne ignoruje archive: prefix kontexty (ak ctx query sám nezačína 'archive:').
    Pre vrátenie aj archived: include_archived=true.

    source: 'legacy' (default — len imprints, back-compat) | 'v3' (len imprints_v3 + legacy join)
            | 'both' (UNION s dedup cez legacy_imprint_id, sort ts_utc DESC).
    """
    ctx = args["ctx"]
    limit = args.get("limit", 20)
    include_archived = args.get("include_archived", False)
    source = args.get("source", "both")
    archive_prefix = _identity.get("ignored_ctx_prefix", "archive:")
    skip_archive = not (include_archived or ctx.startswith(archive_prefix))

    conn = get_db()
    c = conn.cursor()

    if source == "legacy":
        # Back-compat — pôvodné správanie. Sort cez ts_utc (rieši mixed-format chronológiu).
        if skip_archive:
            c.execute("""SELECT ts, ctx, forma, zamer, nove, pred, istota, pred_hit, session_id, turn_number
                         FROM imprints WHERE ctx LIKE ? AND ctx NOT LIKE ?
                         ORDER BY COALESCE(ts_utc, ts) DESC LIMIT ?""",
                      ("%" + ctx + "%", archive_prefix + "%", limit))
        else:
            c.execute("""SELECT ts, ctx, forma, zamer, nove, pred, istota, pred_hit, session_id, turn_number
                         FROM imprints WHERE ctx LIKE ?
                         ORDER BY COALESCE(ts_utc, ts) DESC LIMIT ?""",
                      ("%" + ctx + "%", limit))
        rows = c.fetchall()

    elif source == "v3":
        # Iba imprints_v3 + LEFT JOIN pre nove/user_input z legacy.
        archive_clause = " AND v.ctx NOT LIKE ?" if skip_archive else ""
        params = ["%" + ctx + "%"]
        if skip_archive:
            params.append(archive_prefix + "%")
        params.append(limit)
        c.execute(f"""SELECT v.ts, v.ctx, v.forma, v.zamer, l.nove, v.pred, v.istota, v.pred_hit,
                             l.session_id, l.turn_number, v.error_status, v.error_codes,
                             v.cc_user_event_uuid, v.id AS v3_id
                      FROM imprints_v3 v LEFT JOIN imprints l ON v.legacy_imprint_id = l.id
                      WHERE v.ctx LIKE ?{archive_clause}
                      ORDER BY v.ts DESC LIMIT ?""", params)
        rows = c.fetchall()

    elif source == "both":
        # UNION dedup: imprints_v3 priorita + legacy bez v3 partnera.
        archive_v = " AND v.ctx NOT LIKE ?" if skip_archive else ""
        archive_l = " AND i.ctx NOT LIKE ?" if skip_archive else ""
        params = ["%" + ctx + "%"]
        if skip_archive: params.append(archive_prefix + "%")
        params.append("%" + ctx + "%")
        if skip_archive: params.append(archive_prefix + "%")
        params.append(limit)
        c.execute(f"""
            SELECT v.ts AS ts, v.ctx, v.forma, v.zamer, l.nove, v.pred, v.istota,
                   v.pred_hit, l.session_id, l.turn_number, v.error_status, 'v3' AS src
            FROM imprints_v3 v LEFT JOIN imprints l ON v.legacy_imprint_id = l.id
            WHERE v.ctx LIKE ?{archive_v}
            UNION ALL
            SELECT COALESCE(i.ts_utc, i.ts) AS ts, i.ctx, i.forma, i.zamer, i.nove,
                   i.pred, i.istota, i.pred_hit, i.session_id, i.turn_number,
                   NULL AS error_status, 'legacy' AS src
            FROM imprints i
            WHERE i.ctx LIKE ?{archive_l}
              AND i.id NOT IN (SELECT legacy_imprint_id FROM imprints_v3
                               WHERE legacy_imprint_id IS NOT NULL)
            ORDER BY ts DESC LIMIT ?
        """, params)
        rows = c.fetchall()
    else:
        conn.close()
        raise ValueError(f"unknown source: {source!r} (must be 'legacy'|'v3'|'both')")

    conn.close()
    return [dict(r) for r in rows]


# ── v6 Fáza 1: FTS5 relevance recall ──

def _fts_safe_query(text):
    """Z voľného textu (napr. kontext) sprav bezpečný FTS5 MATCH dotaz: alfanum tokeny OR-nuté.
    Zabráni syntax chybe FTS5 pri špeciálnych znakoch ('>', diakritika, interpunkcia)."""
    toks = re.findall(r"\w{3,}", text or "", flags=re.UNICODE)
    return " OR ".join(toks[:8])


def _recall_internal(match_query, k=8, ctx=None, exclude_id=None):
    """Spustí FTS5 MATCH nad imprints_fts, bm25 ranking, JOIN späť na imprints_v3."""
    if not match_query or not match_query.strip():
        return []
    conn = get_db()
    c = conn.cursor()
    sql = """SELECT v.id, v.ts, v.ctx, v.forma, v.zamer, v.kontext, v.nove,
                    v.user_input, v.pred, v.istota, v.pred_hit,
                    bm25(imprints_fts) AS rank,
                    snippet(imprints_fts, 1, '«', '»', '…', 12) AS snippet
             FROM imprints_fts JOIN imprints_v3 v ON v.id = imprints_fts.rowid
             WHERE imprints_fts MATCH ?"""
    params = [match_query]
    if ctx:
        sql += " AND v.ctx LIKE ?"
        params.append("%" + ctx + "%")
    if exclude_id is not None:
        sql += " AND v.id != ?"
        params.append(exclude_id)
    sql += " ORDER BY rank LIMIT ?"
    params.append(k)
    try:
        rows = c.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def handle_recall(args):
    """Relevance recall — full-text (FTS5/bm25) hľadanie v OBSAHU imprintov
    (kontext/nove/user_input/agent_summary). Na rozdiel od find_by_context (len ctx substring)."""
    query = (args.get("query") or "").strip()
    if not query:
        raise ValueError("recall: parameter 'query' je povinný a neprázdny")
    k = args.get("k", 8)
    ctx = args.get("ctx")
    try:
        return _recall_internal(query, k=k, ctx=ctx)
    except sqlite3.OperationalError as e:
        # Surová FTS5 MATCH syntax zlyhala (špec. znaky: '.', '-', ':' v 'fal.ai').
        # NIE tiché maskovanie — degradujeme na sanitizované \w{3,} OR-tokeny.
        safe = _fts_safe_query(query)
        if not safe:
            raise ValueError(
                f"recall: dotaz {query!r} nie je platná FTS5 MATCH syntax a po "
                f"sanitizácii neostali žiadne tokeny (≥3 znaky): {e}"
            )
        return _recall_internal(safe, k=k, ctx=ctx)


def handle_list_imprints(args):
    """Zoznam odtlačkov s rozšírenými poliami.
    Defaultne ignoruje archive: prefix kontexty.
    Pre vrátenie aj archived: include_archived=true.

    source: 'legacy' (default — len imprints, back-compat) | 'v3' (len imprints_v3 + legacy join)
            | 'both' (UNION s dedup, sort ts_utc DESC).
    """
    limit = args.get("limit")
    ctx_filter = args.get("ctx_filter")
    include_archived = args.get("include_archived", False)
    source = args.get("source", "both")
    archive_prefix = _identity.get("ignored_ctx_prefix", "archive:")
    archive_pattern = archive_prefix + "%"
    skip_archive = not (include_archived or (ctx_filter and ctx_filter.startswith(archive_prefix)))

    conn = get_db()
    c = conn.cursor()

    if source == "legacy":
        # Back-compat. Sort cez ts_utc (mixed-format chronológia).
        cols = "ts, ctx, forma, zamer, istota, pred_hit, session_id, turn_number"
        if ctx_filter:
            if skip_archive:
                query = f"""SELECT {cols} FROM imprints
                            WHERE ctx LIKE ? AND ctx NOT LIKE ?
                            ORDER BY COALESCE(ts_utc, ts) DESC"""
                params = ("%" + ctx_filter + "%", archive_pattern)
            else:
                query = f"""SELECT {cols} FROM imprints WHERE ctx LIKE ?
                            ORDER BY COALESCE(ts_utc, ts) DESC"""
                params = ("%" + ctx_filter + "%",)
        else:
            if skip_archive:
                query = f"""SELECT {cols} FROM imprints WHERE ctx NOT LIKE ?
                            ORDER BY COALESCE(ts_utc, ts) DESC"""
                params = (archive_pattern,)
            else:
                query = f"SELECT {cols} FROM imprints ORDER BY COALESCE(ts_utc, ts) DESC"
                params = ()
        if limit:
            query += " LIMIT ?"
            params = params + (limit,)
        c.execute(query, params)

    elif source == "v3":
        cols = ("v.ts, v.ctx, v.forma, v.zamer, v.istota, v.pred_hit, "
                "l.session_id, l.turn_number, v.error_status, v.error_codes, v.id AS v3_id")
        clauses = []
        params = []
        if ctx_filter:
            clauses.append("v.ctx LIKE ?")
            params.append("%" + ctx_filter + "%")
        if skip_archive:
            clauses.append("v.ctx NOT LIKE ?")
            params.append(archive_pattern)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        query = (f"SELECT {cols} FROM imprints_v3 v "
                 f"LEFT JOIN imprints l ON v.legacy_imprint_id = l.id"
                 f"{where} ORDER BY v.ts DESC")
        if limit:
            query += " LIMIT ?"
            params.append(limit)
        c.execute(query, params)

    elif source == "both":
        v_clauses, l_clauses = [], []
        v_params, l_params = [], []
        if ctx_filter:
            v_clauses.append("v.ctx LIKE ?"); v_params.append("%" + ctx_filter + "%")
            l_clauses.append("i.ctx LIKE ?"); l_params.append("%" + ctx_filter + "%")
        if skip_archive:
            v_clauses.append("v.ctx NOT LIKE ?"); v_params.append(archive_pattern)
            l_clauses.append("i.ctx NOT LIKE ?"); l_params.append(archive_pattern)
        l_clauses.append("i.id NOT IN (SELECT legacy_imprint_id FROM imprints_v3 WHERE legacy_imprint_id IS NOT NULL)")
        v_where = (" WHERE " + " AND ".join(v_clauses)) if v_clauses else ""
        l_where = " WHERE " + " AND ".join(l_clauses)
        query = (
            "SELECT v.ts AS ts, v.ctx, v.forma, v.zamer, v.istota, v.pred_hit, "
            "l.session_id, l.turn_number, v.error_status, 'v3' AS src "
            "FROM imprints_v3 v LEFT JOIN imprints l ON v.legacy_imprint_id = l.id"
            f"{v_where} "
            "UNION ALL "
            "SELECT COALESCE(i.ts_utc, i.ts) AS ts, i.ctx, i.forma, i.zamer, i.istota, "
            "i.pred_hit, i.session_id, i.turn_number, NULL AS error_status, 'legacy' AS src "
            f"FROM imprints i{l_where} "
            "ORDER BY ts DESC"
        )
        params = v_params + l_params
        if limit:
            query += " LIMIT ?"
            params.append(limit)
        c.execute(query, params)
    else:
        conn.close()
        raise ValueError(f"unknown source: {source!r} (must be 'legacy'|'v3'|'both')")

    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def handle_save_pattern(args):
    """Uloží/aktualizuje vzor používateľa."""
    key = args["key"]
    val = args["val"]
    source = args.get("source", "manual")

    conn = get_db()
    c = conn.cursor()
    # Upsert — ak existuje, aktualizuj
    c.execute("SELECT id, hit_count FROM patterns WHERE key=?", (key,))
    existing = c.fetchone()

    if existing:
        c.execute("UPDATE patterns SET val=?, ts=?, source=?, hit_count=hit_count+1 WHERE key=?",
                  (val, utc_now_iso(), source, key))
    else:
        c.execute(
            "INSERT INTO patterns (id, ts, key, val, source, confidence, hit_count) VALUES (?,?,?,?,?,?,?)",
            (str(uuid.uuid4())[:8], utc_now_iso(), key, val, source, 0.5, 1)
        )

    conn.commit()
    conn.close()
    return {"status": "ok", "key": key}


def get_patterns_internal():
    """Interná funkcia — vracia patterns ako list of dicts."""
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT key, val, ts, source, confidence, hit_count FROM patterns ORDER BY hit_count DESC")
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def handle_get_patterns(args):
    """Vracia všetky vzory."""
    return get_patterns_internal()


# ── v7 Fáza 2: distilled executable skills ──

def get_skills_internal():
    """Skilly pre progressive disclosure (len name + when_to_use + confidence + hit_count)."""
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT name, when_to_use, confidence, hit_count FROM skills "
              "ORDER BY confidence DESC, hit_count DESC")
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def handle_save_skill(args):
    """Ulož/aktualizuj skill (upsert podľa name). Mirror handle_save_pattern."""
    name = (args.get("name") or "").strip()
    if not name:
        raise ValueError("save_skill: parameter 'name' je povinný")
    fields = (args.get("when_to_use"), args.get("procedure"),
              args.get("pitfalls"), args.get("verification"))
    source = args.get("source", "lida_learn")

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id FROM skills WHERE name=?", (name,))
    existing = c.fetchone()
    if existing:
        c.execute("""UPDATE skills SET when_to_use=?, procedure=?, pitfalls=?,
                     verification=?, ts=?, source=? WHERE name=?""",
                  (*fields, utc_now_iso(), source, name))
    else:
        c.execute("""INSERT INTO skills (id, ts, name, when_to_use, procedure, pitfalls,
                     verification, source, confidence, hit_count)
                     VALUES (?,?,?,?,?,?,?,?,?,?)""",
                  (str(uuid.uuid4())[:8], utc_now_iso(), name, *fields, source, 0.5, 0))
    conn.commit()
    conn.close()
    return {"status": "ok", "name": name}


def handle_get_skill(args):
    """Vráti plnú procedúru skillu + inkrementuje hit_count + last_used (= 'použitý')."""
    name = (args.get("name") or "").strip()
    if not name:
        raise ValueError("get_skill: parameter 'name' je povinný")
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM skills WHERE name=?", (name,))
    row = c.fetchone()
    if not row:
        conn.close()
        return {"error": f"skill '{name}' neexistuje"}
    result = dict(row)
    c.execute("UPDATE skills SET hit_count=hit_count+1, last_used=? WHERE name=?",
              (utc_now_iso(), name))
    conn.commit()
    conn.close()
    return result


def handle_list_skills(args):
    """Progressive disclosure — len name + when_to_use + confidence (NIE plná procedúra)."""
    return get_skills_internal()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# F.0. LIDA V3 RUNTIME HELPERS (KROK 7 cut-over — dual-write support)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def _resolve_current_cc_user_event_uuid(cwd, retries=2, retry_delay=0.5):
    """Find UUID of latest user event in current cwd's .jsonl files.
    Filtruje tool_result wrappers (PRAVIDLO z backfill: tool_results NIE sú real user prompts).
    Retry logic pre .jsonl flush delay (Claude Code písanie môže byť delayed o ~ms).

    Returns dict: {uuid, session_id, jsonl_path, error_code, error_detail}
    error_code = None on success.
    """
    import time, re
    from pathlib import Path

    # Resolve claude_projects_root for this device (DB lookup, fallback default).
    conn = get_db()
    c = conn.cursor()
    row = c.execute("SELECT claude_projects_root FROM devices WHERE device_id = ?",
                    (_identity["device_id"],)).fetchone()
    conn.close()
    projects_root = row[0] if row else os.path.expanduser("~/.claude/projects")

    # Claude Code encoding: všetky non-alfanum → '-' (žiadny collapse, '__' / '..' = '--').
    encoded_cwd = re.sub(r'[^a-zA-Z0-9]', '-', cwd)
    jsonl_dir = Path(projects_root) / encoded_cwd

    if not jsonl_dir.exists():
        return {"uuid": None, "session_id": None, "jsonl_path": None,
                "model": None, "error_code": "JSONL_MISSING",
                "error_detail": f"jsonl_dir not found: {jsonl_dir}"}

    last_err = ("NO_USER_EVENT_FOUND", f"no jsonl read in {jsonl_dir}")
    for attempt in range(retries + 1):
        try:
            jsonl_files = sorted(jsonl_dir.glob('*.jsonl'),
                                 key=lambda p: p.stat().st_mtime, reverse=True)
            if not jsonl_files:
                last_err = ("NO_USER_EVENT_FOUND", f"no .jsonl files in {jsonl_dir}")
            else:
                latest = jsonl_files[0]
                last_user = None
                last_model = None
                last_ctx_tokens = 0
                with open(latest) as f:
                    for line in f:
                        try:
                            d = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if d.get('type') == 'user':
                            msg = d.get('message', {})
                            if isinstance(msg, dict):
                                cv = msg.get('content', '')
                                if isinstance(cv, list):
                                    if all(isinstance(b, dict) and b.get('type') == 'tool_result' for b in cv):
                                        continue  # skip tool_result wrappers
                            last_user = d
                        elif d.get('type') == 'assistant':
                            msg_a = d.get('message') or {}
                            m = msg_a.get('model')
                            if m and not m.startswith('<'):
                                last_model = m
                            # Fáza 0: usage = presná veľkosť kontextu (input+cache_read+cache_creation)
                            u = msg_a.get('usage') or {}
                            tot = (u.get('input_tokens', 0) + u.get('cache_read_input_tokens', 0)
                                   + u.get('cache_creation_input_tokens', 0))
                            if tot:
                                last_ctx_tokens = tot
                if last_user:
                    return {"uuid": last_user.get('uuid'),
                            "session_id": last_user.get('sessionId'),
                            "jsonl_path": str(latest),
                            "model": last_model,
                            "ctx_tokens": last_ctx_tokens,
                            "error_code": None, "error_detail": None}
                last_err = ("NO_USER_EVENT_FOUND",
                            f"no real user event in {latest.name}")
        except IOError as e:
            last_err = ("JSONL_MISSING", f"IO error: {e}")
        if attempt < retries:
            time.sleep(retry_delay)

    return {"uuid": None, "session_id": None, "jsonl_path": None,
            "model": None, "error_code": last_err[0], "error_detail": last_err[1]}




def _log_error_v3(error_code, error_status, error_detail, error_action=None,
                  cwd=None, cc_session_id=None, related_imprint_id=None):
    """Insert audit record into errors_log (silent-fail safe — never breaks caller)."""
    try:
        conn = get_db()
        c = conn.cursor()
        c.execute("""INSERT INTO errors_log
            (ts, device_id, cwd, cc_session_id, error_code, error_status,
             error_detail, error_action, related_imprint_id)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (utc_now_iso(), _identity["device_id"], cwd, cc_session_id,
             error_code, error_status, error_detail, error_action, related_imprint_id))
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def _ensure_device_registered():
    """Auto-register current device. Insert INFO warning na prvej registrácii."""
    try:
        import socket, platform
        conn = get_db()
        c = conn.cursor()
        existing = c.execute("SELECT 1 FROM devices WHERE device_id = ?",
                             (_identity["device_id"],)).fetchone()
        now = utc_now_iso()
        if existing:
            c.execute("UPDATE devices SET last_seen=? WHERE device_id=?",
                      (now, _identity["device_id"]))
        else:
            c.execute("""INSERT INTO devices
                (device_id, hostname, username, os, claude_projects_root, lida_db_path,
                 first_seen, last_seen, notes)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (_identity["device_id"], socket.gethostname(), _identity["user_id"],
                 platform.system().lower(),
                 os.path.expanduser("~/.claude/projects"), DB_PATH,
                 now, now, "Auto-registered at runtime (KROK 7 cut-over)"))
            c.execute("""INSERT INTO warnings (ts, level, code, message, device_id)
                VALUES (?,?,?,?,?)""",
                (now, 'INFO', 'AUTO_REGISTERED_DEVICE',
                 f"Device {_identity['device_id']} auto-registered",
                 _identity["device_id"]))
        conn.commit()
        conn.close()
    except (sqlite3.Error, ImportError, OSError):
        pass


def _dual_write_v3(legacy_imprint_id, args, ai_model, cwd, resolution,
                   lida_session_id=None, turn_number=None):
    """Stage 3 hard cut-over: PRIMARY INSERT do imprints_v3 (legacy disabled).
    `legacy_imprint_id` je optional pre back-compat (None pre Stage 3).
    Per PRAVIDLO 5: error nikdy nie silent — vracia status pre LIDA block surfacing.

    Returns dict: {v3_id, error_status, error_codes, error_detail}
    """
    if resolution["error_code"]:
        error_status = "ERROR"
        error_codes = resolution["error_code"]
        error_detail = resolution["error_detail"]
        error_action = "Reconstruction unavailable; classification + pred fields stay valid"
        error_logged = utc_now_iso()
    else:
        error_status = "OK"
        error_codes = None
        error_detail = None
        error_action = None
        error_logged = None

    try:
        conn = get_db()
        c = conn.cursor()
        now_utc = utc_now_iso()  # ts a ts_utc identické pre nové záznamy (oboje UTC s Z)
        c.execute("""INSERT INTO imprints_v3
            (ts, ts_utc, device_id, cwd, cc_session_id, cc_user_event_uuid, cc_assistant_event_uuid,
             ctx, forma, zamer, kontext_zmeny, pred, istota,
             error_status, error_codes, error_detail, error_action, error_logged_at,
             ai_model, legacy_imprint_id, lida_session_id, turn_number,
             kontext, nove, user_input, agent_summary, navrh_akcie, ciel)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (now_utc, now_utc, _identity["device_id"], cwd,
             resolution["session_id"], resolution["uuid"], None,
             args["ctx"], args["forma"], args["zamer"],
             int(args.get("kontext_zmeny", 0)),
             args["pred"], float(args.get("istota", 0)),
             error_status, error_codes, error_detail, error_action, error_logged,
             ai_model, legacy_imprint_id, lida_session_id, turn_number,
             args.get("kontext"), args.get("nove"),
             args.get("user_input"), args.get("agent_summary"),
             args.get("navrh_akcie") or None, args.get("ciel") or None))
        v3_id = c.lastrowid
        conn.commit()
        conn.close()

        if error_status == "ERROR":
            _log_error_v3(error_codes, error_status, error_detail,
                          error_action=error_action, cwd=cwd,
                          cc_session_id=resolution["session_id"],
                          related_imprint_id=v3_id)

        return {"v3_id": v3_id, "error_status": error_status,
                "error_codes": error_codes, "error_detail": error_detail}
    except sqlite3.Error as e:
        _log_error_v3("V3_INSERT_FAILED", "ERROR", str(e),
                      error_action="Legacy imprint OK; v3 dual-write failed",
                      cwd=cwd)
        return {"v3_id": None, "error_status": "ERROR",
                "error_codes": "V3_INSERT_FAILED", "error_detail": str(e)}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# F.0. HANDOFF TOOLS — per-context session handoff management
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

_HANDOFF_SLUG_RE = re.compile(r"[\w][\w.-]{0,79}")   # písmená (aj s diakritikou), číslice, _ . - ; žiadna lomka, žiadne úvodné „.“


def _handoff_path(handoffs_dir, slug):
    """Cesta k súboru handoffu. ValueError, keď slug nemá povolený tvar alebo výsledná cesta (aj cez odkaz)
    neleží v priečinku handoffov – bezpečnostný audit 30. 11. 2026, nález S3 (prechod adresárom)."""
    if not isinstance(slug, str) or not _HANDOFF_SLUG_RE.fullmatch(slug):
        raise ValueError("slug má nepovolený tvar: povolené sú písmená, číslice a znaky _ . - "
                         "(prvý znak písmeno, číslica alebo _; najviac 80 znakov; bez lomky a bez '..')")
    path = os.path.join(handoffs_dir, f"{slug}.md")
    if not os.path.realpath(path).startswith(os.path.realpath(handoffs_dir) + os.sep):
        raise ValueError("slug vedie mimo priečinka handoffov – odmietnuté")
    return path


def _open_600(path):
    """Otvorí súbor na zápis s právami 600 (nový tak vznikne, existujúci sa zúži)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    return os.fdopen(fd, "w", encoding="utf-8")


def handle_save_handoff(args):
    """Uloží handoff do context-specific súboru, handoff-latest.md a INDEX.md registra."""
    content = args.get("content", "")
    slug = args.get("slug", "").strip()
    summary = args.get("summary", "").strip()

    if not content:
        raise ValueError("content je povinný parameter")
    if not slug:
        raise ValueError("slug je povinný parameter (napr. 'technológia-example-partner')")

    handoffs_dir = os.path.expanduser("~/.claude/handoffs")
    context_path = _handoff_path(handoffs_dir, slug)   # kontrola tvaru a miesta PRED akýmkoľvek zápisom
    os.makedirs(handoffs_dir, exist_ok=True)

    # 1. Context-specific súbor
    with _open_600(context_path) as f:
        f.write(content)

    # 2. handoff-latest.md — pôvodný obsah + INDEX sekcia na konci
    slug_esc = slug.replace('"', '\\"')
    index_ref = (
        "\n\n---\n"
        "## Register kontextov\n"
        f"Tento kontext: `~/.claude/handoffs/{slug}.md`\n"
        "Index všetkých projektov: `~/.claude/handoffs/INDEX.md`\n"
        f"Načítaj kontext: `mcp__imprint-server__nacitaj_kontext` so `slug=\"{slug_esc}\"`\n"
    )
    latest_path = os.path.expanduser("~/.claude/handoff-latest.md")
    with _open_600(latest_path) as f:
        f.write(content + index_ref)

    # 3. INDEX.md — aktualizuj alebo vytvor
    index_path = os.path.join(handoffs_dir, "INDEX.md")
    if _LIDA_LOCAL_TZ:
        now_str = datetime.now(_LIDA_LOCAL_TZ).strftime("%Y-%m-%d %H:%M")
    else:
        now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M")
    summary_short = (summary[:80] + "...") if len(summary) > 80 else summary
    new_entry = f"| {slug} | {now_str} | {summary_short} |\n"

    if os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        updated = False
        for i, line in enumerate(lines):
            if line.startswith(f"| {slug} |"):
                lines[i] = new_entry
                updated = True
                break
        if not updated:
            lines.append(new_entry)
        with _open_600(index_path) as f:
            f.writelines(lines)
    else:
        with _open_600(index_path) as f:
            f.write("# Handoff Register — všetky projekty\n")
            f.write("Načítaj kontext: `mcp__imprint-server__nacitaj_kontext(slug=...)`\n\n")
            f.write("| Projekt | Posledná session | Popis |\n")
            f.write("|---|---|---|\n")
            f.write(new_entry)

    return json.dumps({
        "success": True,
        "slug": slug,
        "context_path": context_path,
        "latest_path": latest_path,
        "index_path": index_path
    })


def handle_nacitaj_kontext(args):
    """Načíta handoff súbor + posledné LIDA imprints pre daný project slug.
    Bez slug vráti INDEX dostupných kontextov."""
    slug = args.get("slug", "")
    limit = int(args.get("limit", 10))
    # 2026-09-04: device_id (default aktuálne zariadenie; "" = bez filtra) + scope
    device_id = args.get("device_id")
    if device_id is None:
        device_id = _identity.get("device_id") or ""
    scope = (args.get("scope") or "all").strip()
    if scope not in ("all", "previous_session"):
        raise ValueError("scope musí byť 'all' alebo 'previous_session'")

    handoffs_dir = os.path.expanduser("~/.claude/handoffs")
    index_path = os.path.join(handoffs_dir, "INDEX.md")

    # Načítaj INDEX (vždy)
    index_content = None
    if os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            index_content = f.read()

    if not slug:
        return json.dumps({
            "slug": None,
            "handoff": None,
            "handoff_exists": False,
            "recent_imprints": [],
            "available_contexts": index_content or "Žiadne handoffsy ešte neexistujú. Spusti /nova-sessions."
        })

    # 1. Handoff súbor
    handoff_path = _handoff_path(handoffs_dir, slug)
    handoff_content = None
    if os.path.exists(handoff_path):
        with open(handoff_path, "r", encoding="utf-8") as f:
            handoff_content = f.read()

    # 2. Posledné imprints pre tento kontext (+ device filter, + scope previous_session)
    imprints = []
    prev_sid = None
    conn = get_db()
    try:
        c = conn.cursor()
        ctx_like = f"%{slug}%"
        if scope == "previous_session":
            prev_sid = _previous_session_id(c, ctx_like, device_id, _current_session_id)
        sql = ("SELECT ts, ctx, forma, zamer, nove, pred, istota, user_input, lida_session_id, pred_hit "
               "FROM imprints_v3 WHERE ctx LIKE ? ")
        params = [ctx_like]
        if device_id:
            sql += "AND device_id = ? "
            params.append(device_id)
        if scope == "previous_session":
            sql += "AND lida_session_id = ? "
            params.append(prev_sid or "")   # bez uzavretej session → prázdny výsledok
        sql += "ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        rows = c.execute(sql, params).fetchall()
        imprints = [
            {
                "ts": r[0], "ctx": r[1], "forma": r[2], "zamer": r[3],
                "nove": r[4], "pred": r[5], "istota": r[6], "user_input": r[7],
                "lida_session_id": r[8], "pred_hit": r[9]
            }
            for r in rows
        ]
    finally:
        conn.close()

    return json.dumps({
        "slug": slug,
        "handoff": handoff_content,
        "handoff_exists": handoff_content is not None,
        "scope": scope,
        "device_id": device_id or None,
        "previous_session_id": prev_sid,
        "imprints_count": len(imprints),
        "recent_imprints": imprints,
        "available_contexts": index_content
    })


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# F.1. LIDA V3 READ TOOLS (additive — neaktivuje cut-over)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def handle_health_check_v3(args):
    """Audit stavu v3 schémy: imprints_v3 + warnings + errors_log + devices.
    READ-ONLY, žiaden zásah do dát."""
    conn = get_db()
    c = conn.cursor()
    result = {
        "schema_version": c.execute("PRAGMA user_version").fetchone()[0],
        "tables": {},
        "actionable": [],
    }

    # Legacy imprints count
    try:
        result["tables"]["imprints_legacy"] = c.execute("SELECT COUNT(*) FROM imprints").fetchone()[0]
    except sqlite3.Error:
        result["tables"]["imprints_legacy"] = "N/A"

    # imprints_v3 stats
    try:
        v3_total = c.execute("SELECT COUNT(*) FROM imprints_v3").fetchone()[0]
        by_status = {}
        for row in c.execute("SELECT error_status, COUNT(*) FROM imprints_v3 GROUP BY error_status").fetchall():
            by_status[row[0]] = row[1]
        by_codes = {}
        for row in c.execute("SELECT error_codes, COUNT(*) FROM imprints_v3 WHERE error_codes IS NOT NULL GROUP BY error_codes").fetchall():
            by_codes[row[0]] = row[1]
        with_uuid = c.execute("SELECT COUNT(*) FROM imprints_v3 WHERE cc_user_event_uuid IS NOT NULL").fetchone()[0]
        result["tables"]["imprints_v3"] = {
            "total": v3_total,
            "by_error_status": by_status,
            "by_error_codes": by_codes,
            "with_uuid_pointer": with_uuid,
            "reconstruct_rate": f"{100*with_uuid/v3_total:.1f}%" if v3_total else "0%",
        }
    except sqlite3.Error as e:
        result["tables"]["imprints_v3"] = {"error": str(e)}

    # Devices
    try:
        devices = []
        for row in c.execute("SELECT device_id, hostname, claude_projects_root, lida_db_path, last_seen FROM devices").fetchall():
            devices.append(dict(row))
        result["tables"]["devices"] = devices
    except sqlite3.Error as e:
        result["tables"]["devices"] = {"error": str(e)}

    # Warnings + errors_log
    try:
        result["tables"]["warnings"] = {
            "total": c.execute("SELECT COUNT(*) FROM warnings").fetchone()[0],
            "unresolved": c.execute("SELECT COUNT(*) FROM warnings WHERE resolved=0").fetchone()[0],
        }
    except sqlite3.Error: pass
    try:
        result["tables"]["errors_log"] = {
            "total": c.execute("SELECT COUNT(*) FROM errors_log").fetchone()[0],
            "critical_unresolved": c.execute("SELECT COUNT(*) FROM errors_log WHERE error_status='CRITICAL' AND resolved=0").fetchone()[0],
        }
    except sqlite3.Error: pass

    # Actionable suggestions
    v3 = result["tables"].get("imprints_v3", {})
    bs = v3.get("by_error_status", {}) if isinstance(v3, dict) else {}
    if bs.get("ERROR", 0) > 0:
        result["actionable"].append(f"{bs['ERROR']} imprints flagged ERROR (NO_RECONSTRUCT) — original content stays in legacy `imprints` table")
    if bs.get("WARN", 0) > 0:
        result["actionable"].append(f"{bs['WARN']} imprints flagged WARN — content_verify_failed alebo ambiguous_backfill, manual review for important records")
    e = result["tables"].get("errors_log", {})
    if isinstance(e, dict) and e.get("critical_unresolved", 0) > 0:
        result["actionable"].append(f"{e['critical_unresolved']} CRITICAL errors unresolved — query: SELECT * FROM errors_log WHERE resolved=0 AND error_status='CRITICAL'")
    if not result["actionable"]:
        result["actionable"].append("System healthy — no actionable issues")

    conn.close()
    return result


def handle_get_imprint_v3(args):
    """Vráti v3 metadata + reconstructed content z .jsonl (ak možné).
    Args: id (integer — imprints_v3.id)"""
    imprint_id = args.get("id")
    if imprint_id is None:
        raise ValueError("id parameter required (integer — imprints_v3.id)")

    conn = get_db()
    c = conn.cursor()

    rec = c.execute("SELECT * FROM imprints_v3 WHERE id = ?", (imprint_id,)).fetchone()
    if not rec:
        conn.close()
        return {"error": f"imprint_v3 id={imprint_id} not found"}

    result = {"metadata": dict(rec), "user_message": None, "legacy_data": None}

    # Reconstruct user_message from .jsonl by uuid
    if rec["cc_user_event_uuid"]:
        device = c.execute("SELECT claude_projects_root FROM devices WHERE device_id = ?",
                           (rec["device_id"],)).fetchone()
        if device:
            from pathlib import Path
            import re as _re
            # Claude Code encoding: všetky non-alfanum → '-'.
            encoded_cwd = _re.sub(r'[^a-zA-Z0-9]', '-', rec["cwd"] or "")
            jsonl_dir = Path(device[0]) / encoded_cwd
            user_event = None
            if jsonl_dir.exists():
                for jsonl_file in jsonl_dir.glob('*.jsonl'):
                    try:
                        with open(jsonl_file) as f:
                            for line in f:
                                try:
                                    d = json.loads(line)
                                    if d.get('uuid') == rec["cc_user_event_uuid"]:
                                        user_event = d
                                        break
                                except json.JSONDecodeError: pass
                        if user_event: break
                    except IOError: pass
            if user_event:
                msg = user_event.get('message', {})
                content = ''
                if isinstance(msg, dict):
                    cv = msg.get('content', '')
                    if isinstance(cv, str):
                        content = cv
                    elif isinstance(cv, list):
                        content = ' '.join(b.get('text','') for b in cv if isinstance(b, dict) and b.get('type')=='text')
                result["user_message"] = {
                    "uuid": user_event.get('uuid'),
                    "timestamp": user_event.get('timestamp'),
                    "session_id": user_event.get('sessionId'),
                    "cwd": user_event.get('cwd'),
                    "content": content,
                }
                result["reconstruction_status"] = "OK"
            else:
                result["reconstruction_status"] = "uuid_not_found_in_jsonl"
        else:
            result["reconstruction_status"] = "device_not_registered"
    else:
        result["reconstruction_status"] = "no_uuid_pointer"

    # Cross-reference legacy imprint (if any)
    if rec["legacy_imprint_id"]:
        legacy = c.execute("SELECT user_input, nove, agent_summary FROM imprints WHERE id = ?",
                           (rec["legacy_imprint_id"],)).fetchone()
        if legacy:
            result["legacy_data"] = dict(legacy)

    conn.close()
    return result


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# G. MCP PROTOKOL LAYER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

TOOLS_SCHEMA = [
    {
        "name": "lida_init",
        "description": "Initialize LIDA session. Call at conversation START.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ai_model": {"type": "string", "description": "AI model override"}
            },
            "required": []
        }
    },
    {
        "name": "save_imprint",
        "description": "Save interaction imprint. Call AFTER EVERY response. Display returned block VERBATIM.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ctx": {"type": "string", "description": "Context ID — life domain"},
                "forma": {"type": "string", "description": "otázka|príkaz|súhlas|nesúhlas|fragment|oznam|reflexia"},
                "zamer": {"type": "string", "description": "pýtať sa|delegovať|explorovať|potvrdiť|opraviť|informovať|socializovať|testovať"},
                "kontext": {"type": "string", "description": "Hierarchical: primary > sub > situation"},
                "nove": {"type": "string", "description": "What's new from this interaction"},
                "pred": {"type": "string", "description": "Prediction: A: ... (0.x) / B: ... (0.x) / C: ... (0.x)"},
                "istota": {"type": "number", "description": "Confidence 0.0-1.0"},
                "kontext_zmeny": {"type": "integer", "description": "0/1 context switch"},
                "pred_result": {"type": "string", "description": "FALLBACK verify predošlej predikcie: hit|partial|miss|context_switch. PREFERUJ dedikovaný tool verify_imprint (volaj PRED save_imprint) — vynúti čestné branch-matching. Ak verify_imprint už v tomto ťahu bežal, tento pred_result sa IGNORUJE (idempotencia)."},
                "user_input": {"type": "string", "description": "Actual user message text (cleaned: drobné typos opravené, význam zachovaný). MUSÍ byť skutočná užívateľská správa, NIE AI task brief ani delegačný popis. Pre subagenty: pôvodný user text z <original_user_input> tagu v delegačnom prompte rodiča."},
                "agent_summary": {"type": "string", "description": "AI task brief / delegačný popis úlohy. Pre Main Claude: NULL ak nedeleguje, alebo krátky popis čo sa chystá robiť. Pre subagenty: text úlohy ktorú dostali na splnenie od rodiča."},
                "navrh_akcie": {"type": "string", "description": "WHAT — imperatívna Claude akcia na potvrdenie userom (napr. 'Spustiť git push origin master'). NIE predikcia user správania — tá patrí do `pred`. Pairing: pri plnení navrh_akcie MUSÍ byť plnený aj `ciel`. Mirror [5. ACT] bod 1."},
                "ciel": {"type": "string", "description": "WHY — motivácia akcie (napr. 'Uzavrieť MUST docs workflow z audit reportu'). Pairing: MUSÍ byť plnený spolu s `navrh_akcie`. Mirror [5. ACT] bod 2 (INTENT — why this path, what you aim to achieve)."},
                "ai_model": {"type": "string", "description": "AI model override"}
            },
            "required": ["ctx", "forma", "zamer", "kontext", "nove", "pred", "istota"]
        }
    },
    {
        "name": "verify_imprint",
        "description": "Overí predikciu PREDOŠLÉHO odtlačku — volaj PRED save_imprint na začiatku ťahu. Vynúti čestné branch-matching: 'hit' bez konkrétnej vetvy je ODMIETNUTÝ. Server vráti predošlú predikciu späť (grounding) + varovania (sémantika, systémový príkaz). Rozpája verifikáciu od zápisu → bez outcome bias. Verifikácia je NEZVRATNÁ — raz overený odtlačok sa neprepíše. SESSION-SCOPED: verifikuje posledný odtlačok AKTUÁLNEJ session (lida_session_id), nikdy cudzí z paralelnej session — list_imprints workaround už netreba.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pred_result": {"type": "string", "description": "hit | partial | miss | context_switch. 'hit' = user spravil PRESNE niektorú predikovanú vetvu. Pri neistote alebo nepredikovanom kroku → miss/context_switch (default-to-miss)."},
                "matched_branch": {"type": "string", "description": "'A'|'B'|'C'|…|'none' — ktorá vetva predošlej predikcie sedela. 'none' = žiadna (nesmie byť spolu s hit/partial)."},
                "actual_action": {"type": "string", "description": "Čo user REÁLNE urobil (krátko) — nie čo si čakal."},
                "evidence": {"type": "string", "description": "Voliteľné: krátky citát z user správy ako dôkaz."}
            },
            "required": ["pred_result", "matched_branch", "actual_action"]
        }
    },
    {
        "name": "analyze_patterns",
        "description": "Extract patterns from imprints. Auto every 50 or force=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "description": "Force immediate analysis"}
            },
            "required": []
        }
    },
    {
        "name": "find_by_context",
        "description": "Find imprints by context substring. Defaultne ignoruje 'archive:' prefix kontexty.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ctx": {"type": "string", "description": "Search substring in ctx"},
                "limit": {"type": "integer", "description": "Max results (default: 20)"},
                "include_archived": {"type": "boolean", "description": "Zahrnúť aj archive: prefix kontexty (default false)"},
                "source": {"type": "string", "description": "'both' (default — UNION dedup imprints + imprints_v3) | 'legacy' (only imprints, back-compat) | 'v3' (only imprints_v3 + legacy join)"}
            },
            "required": ["ctx"]
        }
    },
    {
        "name": "recall",
        "description": "Relevance recall — full-text (FTS5/bm25) hľadanie v OBSAHU imprintov "
                       "(kontext/nove/user_input/agent_summary). Na rozdiel od find_by_context "
                       "(len ctx substring) nájde relevantné minulé turny podľa témy. "
                       "FTS5 MATCH syntax: 'example-partner OR fitment', '\"presná fráza\"', 'video*'.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "FTS5 MATCH dotaz (slová/fráza/prefix*)"},
                "k": {"type": "integer", "description": "Počet výsledkov (default 8)"},
                "ctx": {"type": "string", "description": "Voliteľné zúženie na ctx (LIKE)"}
            },
            "required": ["query"]
        }
    },
    {
        "name": "list_imprints",
        "description": "List imprints with extended fields. Defaultne ignoruje 'archive:' prefix kontexty.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Max count"},
                "ctx_filter": {"type": "string", "description": "Filter by ctx"},
                "include_archived": {"type": "boolean", "description": "Zahrnúť aj archive: prefix kontexty (default false)"},
                "source": {"type": "string", "description": "'both' (default — UNION dedup) | 'legacy' | 'v3'"}
            },
            "required": []
        }
    },
    {
        "name": "save_pattern",
        "description": "Save/update user pattern. Key is UNIQUE.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "val": {"type": "string"},
                "source": {"type": "string", "description": "auto|manual|verified"}
            },
            "required": ["key", "val"]
        }
    },
    {
        "name": "get_patterns",
        "description": "Get all user patterns.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "required": []
        }
    },
    {
        "name": "save_skill",
        "description": "Ulož/aktualizuj distilled skill (procedúra, nie poznámka). Upsert podľa 'name'. "
                       "Volaj po úlohe s ≥5 tool callmi alebo po prekonaní slepej uličky (LEARN).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Unikátny názov skillu (kebab-case)"},
                "when_to_use": {"type": "string", "description": "Trigger — kedy skill načítať"},
                "procedure": {"type": "string", "description": "Krok-za-krokom postup"},
                "pitfalls": {"type": "string", "description": "Failure modes + fixy"},
                "verification": {"type": "string", "description": "Ako overiť úspech"},
                "source": {"type": "string", "description": "lida_learn|manual|verified"}
            },
            "required": ["name"]
        }
    },
    {
        "name": "get_skill",
        "description": "Vráti PLNÚ procedúru skillu (progressive disclosure) + inkrementuje hit_count. "
                       "Volaj keď when_to_use trigger sedí (mená vidíš v lida_init).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Názov skillu"}
            },
            "required": ["name"]
        }
    },
    {
        "name": "list_skills",
        "description": "Zoznam skillov — len name + when_to_use + confidence (NIE plná procedúra).",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "required": []
        }
    },
    {
        "name": "save_handoff",
        "description": "Uloží handoff session do context-specific súboru (~/.claude/handoffs/{slug}.md), "
                       "aktualizuje handoff-latest.md s INDEX referenciou a INDEX.md register projektov.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "Kompletný text handoffu (generovaný nova-sessions)"},
                "slug": {"type": "string", "description": "Project slug — prvé 2 segmenty ctx, napr. 'technológia-example-partner' alebo 'office-core'"},
                "summary": {"type": "string", "description": "Jednoveta zhrnutie session pre INDEX register (max 80 znakov)"}
            },
            "required": ["content", "slug", "summary"]
        }
    },
    {
        "name": "nacitaj_kontext",
        "description": "Načíta handoff súbor + posledné LIDA imprints pre daný project slug. "
                       "Bez slug parametra vráti INDEX dostupných kontextov. "
                       "Imprints sú defaultne filtrované na AKTUÁLNE zariadenie (device_id); "
                       "scope='previous_session' vráti len odtlačky poslednej UZAVRETEJ session "
                       "(lida_session_id ≠ aktuálna) s týmto ctx — použi po compacte / pri štarte session.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Project slug (napr. 'technológia-example-partner'). Voliteľný — bez slug vráti len INDEX."},
                "limit": {"type": "integer", "description": "Počet posledných imprints (default 10)"},
                "device_id": {"type": "string", "description": "Filter zariadenia. Default = aktuálne zariadenie (identity.json); \"\" = bez filtra (všetky zariadenia)."},
                "scope": {"type": "string", "description": "'all' (default — posledné imprints ctx) | 'previous_session' (len posledná uzavretá lida_session ≠ aktuálna s týmto ctx a device)"}
            },
            "required": []
        }
    },
    {
        "name": "health_check_v3",
        "description": "Audit LIDA v4 schema state — imprints_v3 stats, devices, warnings, errors_log + actionable items. READ-ONLY.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "required": []
        }
    },
    {
        "name": "get_imprint_v3",
        "description": "Get v3 imprint by id with reconstructed content from .jsonl + legacy data cross-reference. READ-ONLY.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer", "description": "imprints_v3.id (auto-incrementing integer)"}
            },
            "required": ["id"]
        }
    }
]

# Tool dispatch — text tools return string, data tools return JSON
TEXT_TOOLS = {"lida_init", "save_imprint", "analyze_patterns", "verify_imprint"}

TOOL_HANDLERS = {
    "lida_init": handle_lida_init,
    "save_imprint": handle_save_imprint,
    "verify_imprint": handle_verify_imprint,
    "analyze_patterns": handle_analyze_patterns,
    "find_by_context": handle_find_by_context,
    "recall": handle_recall,
    "list_imprints": handle_list_imprints,
    "save_pattern": handle_save_pattern,
    "get_patterns": handle_get_patterns,
    "save_skill": handle_save_skill,
    "get_skill": handle_get_skill,
    "list_skills": handle_list_skills,
    "health_check_v3": handle_health_check_v3,
    "get_imprint_v3": handle_get_imprint_v3,
    "save_handoff": handle_save_handoff,
    "nacitaj_kontext": handle_nacitaj_kontext,
}

def handle_request(req):
    method = req.get("method", "")
    params = req.get("params", {})
    rid = req.get("id")

    # Notifikácie (bez id) — neodpovedaj
    if rid is None:
        return None

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "imprint-server", "version": "4.0"}
        }}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS_SCHEMA}}

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})

        handler = TOOL_HANDLERS.get(name)
        if not handler:
            return {"jsonrpc": "2.0", "id": rid, "error": {
                "code": -32601, "message": f"Unknown tool: {name}"
            }}

        try:
            result = handler(args)
            if name in TEXT_TOOLS:
                text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            else:
                text = json.dumps(result, ensure_ascii=False)
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": text}]
            }}
        except Exception as e:
            try:
                _log_error_v3(
                    error_code="HANDLER_ERROR",
                    error_status="WARN",
                    error_detail=f"{name}: {str(e)}",
                    error_action="MCP returned -32000; check required fields",
                )
            except Exception:
                pass
            return {"jsonrpc": "2.0", "id": rid, "error": {
                "code": -32000, "message": f"{name}: {str(e)}"
            }}

    return {"jsonrpc": "2.0", "id": rid, "result": {}}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# H. MAIN
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def main():
    load_identity()
    init_db()
    migrate_db()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            resp = handle_request(req)
            if resp is not None:
                print(json.dumps(resp), flush=True)
        except Exception as e:
            print(json.dumps({
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32700, "message": str(e)}
            }), flush=True)

if __name__ == "__main__":
    main()
