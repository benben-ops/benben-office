"""F13 (14. 10. 2026, plán plan-verdikt-vzor-auto-uzavretie-v1): potvrdené verdikty ako vzorové prípady + pravidlo
„vydávanie sa za vlastníka".

- triage_examples: user tlačidlom „✔ Verdikt správny" / „✘ Nesprávny" uloží mail ako vzor; posledných N vzorov ide do
  triage promptu (sekcia POTVRDENÉ VZORY) — model vidí, čo je u tohto usera podvod / čo bolo vyhodnotené zle.
- impersonation: meno odosielateľa = vlastné meno usera (settings `identity.names`, default z mena vlastníka)
  a adresa NIE JE naša (účty + settings `identity.addresses`) → podvod (CEO fraud). Bez AI: ai_category=noise,
  ai_verdict „Podvod – vydávanie sa za <meno>", istota 0,99; ak je zapnuté `triage.rule.impersonation` (zapne prvé
  potvrdenie podvodného vzoru), mail ide rovno do Koša (IMAP-first cez actions.delete_mail).
Dôvod: CEO podvody chodia zakaždým z inej adresy (12+ od 8/2025) — pravidlá podľa odosielateľa nepomôžu.
"""
import json
import time
import unicodedata

from src.store import db
from src.modules import spravca
from src.i18n import Txi

RULE_KEY = "triage.rule.impersonation"        # "1" = podvod rovno do Koša
NAMES_KEY = "identity.names"                  # JSON zoznam vlastných mien (meno odosielateľa, ktoré smú používať len naše adresy)
ADDR_KEY = "identity.addresses"               # JSON zoznam ďalších vlastných adries (okrem účtov v accounts)
DOMAINS_KEY = "identity.domains"              # JSON zoznam ďalších vlastných domén (domény účtov sú vlastné automaticky)
TRUSTED_KEY = "identity.trusted_senders"      # JSON zoznam notifikačných adries, ktoré smú posielať s naším menom
DEFAULT_NAMES = [spravca.FULL] if spravca.FULL else []           # 14. 10. 2026: vlastník; ďalšie mená cez settings identity.names
DEFAULT_TRUSTED = ("drive-shares-dm-noreply@google.com", "drive-shares-noreply@google.com",   # „Bohuslav Šablón (cez Disk Google)"
                   "calendar-notification@google.com", "comments-noreply@docs.google.com")
FREEMAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "seznam.cz", "centrum.sk",
            "azet.sk", "zoznam.sk", "post.sk", "mail.ru", "protonmail.com", "proton.me", "icloud.com", "me.com"}
MAX_EXAMPLES = 20
SNIPPET_LEN = 300
FRAUD_WORDS = ("podvod", "phish", "scam", "fraud", "vydáva")


def ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS triage_examples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        email_id TEXT,
        from_name TEXT, from_addr TEXT, subject TEXT, snippet TEXT,
        ai_category TEXT, ai_verdict TEXT, ai_analysis TEXT,
        correct INTEGER NOT NULL DEFAULT 1,      -- 1 = verdikt správny (vzor), 0 = nesprávny (čo nerobiť)
        note TEXT,
        pattern TEXT,                             -- 'impersonation' | NULL
        created_at INTEGER
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_triage_examples_user ON triage_examples(user_id, created_at)")


def _fold(s):
    """bez diakritiky, malé písmená, jedna medzera"""
    s = unicodedata.normalize("NFKD", s or "")
    return " ".join("".join(ch for ch in s if not unicodedata.combining(ch)).lower().split())


def own_names(conn, user_id=1):
    raw = db.get_setting(conn, NAMES_KEY, user_id) or ""
    try:
        names = json.loads(raw) if raw.strip().startswith("[") else [x.strip() for x in raw.split(",") if x.strip()]
    except ValueError:
        names = []
    return [_fold(n) for n in (names or DEFAULT_NAMES) if n]


def own_addresses(conn, user_id=1):
    addrs = {(_fold(a["email"])) for a in db.list_accounts(conn, user_id) if a["email"]}
    raw = db.get_setting(conn, ADDR_KEY, user_id) or ""
    try:
        extra = json.loads(raw) if raw.strip().startswith("[") else [x.strip() for x in raw.split(",") if x.strip()]
    except ValueError:
        extra = []
    addrs.update(_fold(a) for a in extra if a)
    return addrs


def own_domains(conn, user_id=1):
    """Domény vlastných účtov + settings identity.domains (napr. obchod@example-shop.example = notifikácia e-shopu s menom vlastníka)."""
    doms = {a.split("@", 1)[1] for a in own_addresses(conn, user_id) if "@" in a} - FREEMAIL   # gmail účet ≠ vlastná doména
    raw = db.get_setting(conn, DOMAINS_KEY, user_id) or ""
    try:
        extra = json.loads(raw) if raw.strip().startswith("[") else [x.strip() for x in raw.split(",") if x.strip()]
    except ValueError:
        extra = []
    doms.update(_fold(d).lstrip("@") for d in extra if d)
    return doms


def trusted_senders(conn, user_id=1):
    raw = db.get_setting(conn, TRUSTED_KEY, user_id) or ""
    try:
        extra = json.loads(raw) if raw.strip().startswith("[") else [x.strip() for x in raw.split(",") if x.strip()]
    except ValueError:
        extra = []
    return {_fold(a) for a in (list(DEFAULT_TRUSTED) + list(extra)) if a}


def is_impersonation(conn, user_id, from_name, from_addr):
    """Meno odosielateľa obsahuje vlastné meno, adresa nie je naša (účet, vlastná doména) ani dôveryhodná notifikácia → True."""
    name, addr = _fold(from_name), _fold(from_addr)
    if not name or not addr or "@" not in addr:
        return False
    if addr in own_addresses(conn, user_id) or addr in trusted_senders(conn, user_id):
        return False
    if addr.split("@", 1)[1] in own_domains(conn, user_id):
        return False
    return any(n and n in name for n in own_names(conn, user_id))


def rule_enabled(conn, user_id=1):
    return (db.get_setting(conn, RULE_KEY, user_id) or "").strip() == "1"


def verdict_text(conn, user_id=1):
    names = own_names(conn, user_id)
    shown = (DEFAULT_NAMES[0] if names and names[0] == _fold(DEFAULT_NAMES[0]) else (names[0] if names else Txi("vlastníka")))
    return Txi("Podvod – vydávanie sa za {shown}", shown=shown)[:80]


def apply_impersonation(conn, row, user_id=None):
    """Zapíše verdikt bez AI; ak je pravidlo zapnuté, presunie do Koša. Vracia dict {trashed, verdict}."""
    uid = user_id or row["user_id"]
    verdict = verdict_text(conn, uid)
    analysis = (Txi("Meno odosielateľa „{1}“ je naše, adresa {2} nie je – typický CEO podvod (žiadosť o platbu / údaje). Nič neposielať, neodpovedať.", **{"1": row['from_name'], "2": row['from_addr']}))[:300]
    from src.modules import ochrana   # 25. 11. 2026: chránená správa (hviezdička, prípad, otvorená akcia/úloha) nedostane šum – najmenej info
    kategoria = ochrana.kategoria_mailu(conn, uid, row["rowid"], "noise", "info")
    conn.execute(
        """UPDATE emails SET ai_category=?, ai_verdict=?, ai_kind='info', ai_confidence=0.99,
               ai_analysis=?, ai_done=1 WHERE id=? AND user_id=?""",
        (kategoria, verdict, analysis, row["id"], uid))
    conn.commit()
    trashed = False
    if rule_enabled(conn, uid):
        try:
            from src.modules import actions_flags
            res = actions_flags.delete_mail(row["rowid"], uid, actor="rule:impersonation")
            trashed = bool(res and res.get("ok"))
        except Exception as e:   # IMAP výpadok → mail ostane v Triage s verdiktom, nič sa nestratí
            print(f"  ⚠️ impersonation → Kôš {row['id']}: {type(e).__name__}: {str(e)[:100]}")
    return {"trashed": trashed, "verdict": verdict}


def add(conn, user_id, row, correct=True, note=None):
    """Uloží vzor z riadku emails (rowid/id/from_name/from_addr/subject/snippet/body/ai_*). Pri správnom podvodnom
    verdikte zapne pravidlo impersonation (ak mail spĺňa jeho podmienku). Vracia dict pre UI."""
    verdict = (row["ai_verdict"] or "")
    pattern = None
    if correct and is_impersonation(conn, user_id, row["from_name"], row["from_addr"]) and any(w in verdict.lower() or w in (row["ai_analysis"] or "").lower() for w in FRAUD_WORDS):
        pattern = "impersonation"
    snippet = ((row["body"] if "body" in row.keys() else None) or row["snippet"] or "")[:SNIPPET_LEN]
    conn.execute(
        """INSERT INTO triage_examples(user_id, email_id, from_name, from_addr, subject, snippet, ai_category, ai_verdict,
               ai_analysis, correct, note, pattern, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (user_id, row["id"], row["from_name"], row["from_addr"], row["subject"], snippet, row["ai_category"], verdict,
         row["ai_analysis"], 1 if correct else 0, note, pattern, int(time.time())))
    enabled = rule_enabled(conn, user_id)
    if pattern == "impersonation" and not enabled:
        db.set_settings(conn, {RULE_KEY: "1"}, user_id)
        enabled = True
    conn.commit()
    n = conn.execute("SELECT COUNT(*) FROM triage_examples WHERE user_id=?", (user_id,)).fetchone()[0]
    return {"ok": True, "correct": bool(correct), "pattern": pattern, "rule_enabled": enabled, "examples": n}


def prompt_section(conn, user_id, limit=MAX_EXAMPLES):
    """Text do triage promptu (sekcia Naučené zvyky): posledné vzory, správne aj nesprávne."""
    rows = conn.execute(
        "SELECT from_name, from_addr, subject, snippet, ai_category, ai_verdict, correct FROM triage_examples "
        "WHERE user_id=? ORDER BY created_at DESC LIMIT ?", (user_id, limit)).fetchall()
    if not rows:
        return ""
    lines = ["POTVRDENÉ VZORY (používateľ potvrdil / vyvrátil verdikt — riaď sa nimi pri podobných mailoch):"]
    for r in rows:
        mark = "SPRÁVNE" if r["correct"] else "NESPRÁVNE (takto nie)"
        snip = " ".join((r["snippet"] or "")[:160].split())
        lines.append(f"- [{mark}] od „{r['from_name'] or ''}“ <{r['from_addr'] or ''}> · predmet „{r['subject'] or ''}“ "
                     f"→ {r['ai_category'] or ''}: {r['ai_verdict'] or ''} · úryvok: {snip}")
    if rule_enabled(conn, user_id):
        lines.append(f"- PRAVIDLO: mail s menom odosielateľa {', '.join(own_names(conn, user_id))} z cudzej adresy = podvod (noise, istota 0,99).")
    return "\n".join(lines)
