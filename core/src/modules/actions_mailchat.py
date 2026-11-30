"""AI chat nad správou – nástroje, hľadané výrazy, hľadanie v schránke, história (krok 12b, 16. 11. 2026: vyčlenené z actions.py bez zmeny logiky; volajúci ďalej používajú actions.* – spätný import v actions.py).
Samotný mail_chat ostáva v actions.py (ukladá návrh odpovede cez save_reply_draft)."""
import re
import unicodedata

from src.store import db
from src.ai import engine
from src.ai import sanitize
from src.modules.actions_flags import _row
from src.i18n import Tx


# ── Per-message AI chat (core) ───────────────────────────────────────────────
# (settings kľúč → claude tool názov). Bash/Write/Edit/Task/... sa NIKDY neponúkajú (untrusted e-mail).
_MAILCHAT_TOOLS = [
    ("mailchat.tool.read", "Read"),
    ("mailchat.tool.grep", "Grep"),
    ("mailchat.tool.glob", "Glob"),
    ("mailchat.tool.websearch", "WebSearch"),
    ("mailchat.tool.webfetch", "WebFetch"),
]


def _mailchat_tools(conn, user_id):
    """Povolené nástroje pre mail-chat zo settings (default: len Read).
    Komunikácia v2 krok 3 (16. 11. 2026): výsledok = voľba používateľa ∩ strop od správcu (karta osoby; správca neobmedzený) — jediné miesto vynútenia."""
    from src.modules import komunikacia
    plati = komunikacia.nastroje_chatu(conn, user_id)["plati"]   # voľba (predvolene = strop) ∩ strop
    return [tool for key, tool in _MAILCHAT_TOOLS if plati[key.rsplit(".", 1)[1]]]


# Slovenské/anglické funkčné slová + hľadacie slovesá — vyradiť z RAG dotazu (nie sú obsahové).
_MAILCHAT_STOP = {
    "a", "v", "vo", "na", "sa", "si", "je", "su", "sú", "to", "the", "and", "pre", "pri", "som",
    "ako", "ale", "aby", "mi", "ma", "by", "co", "čo", "ze", "že", "do", "od", "za", "po", "zo",
    "mail", "maily", "mailoch", "email", "emaily", "emailoch", "sprava", "správa", "spravy", "správy",
    "skus", "skús", "najst", "nájsť", "najdi", "nájdi", "hladaj", "hľadaj", "spominane", "spomínané",
    "tejto", "tento", "tato", "táto", "this", "that",
}


def _noacc(s):
    """Zhodí diakritiku + lower — pre diakritika-insensitívne hľadanie ('faktury' == 'faktúry')."""
    if not s:
        return ""
    return "".join(c for c in unicodedata.normalize("NFKD", str(s).lower()) if not unicodedata.combining(c))


def _ai_search_terms(settings, r, question):
    """AI volanie #1: nech AI vyberie hľadané VÝRAZY (entity, domény, synonymá, jazyky) z mailu+otázky.
    Bez nástrojov (rýchle). Fallback = obsahové tokeny z otázky. Vracia zoznam stringov (max 8)."""
    p = (
        "Si vyhľadávací asistent. Z e-mailu a otázky urči 3–8 kľúčových VÝRAZOV na nájdenie súvisiacich "
        "e-mailov v schránke: mená firiem/osôb, e-mailové domény, čísla, kľúčové slová; doplň aj synonymá "
        "a anglické varianty (napr. faktúra↔invoice↔receipt). Vráť IBA JSON pole reťazcov, nič iné.\n\n"
        + sanitize.HARDENING + "\n\n"
        f"## E-mail\nOd: {sanitize.field(r['from_name'] or r['from_addr'] or '')}\n"
        f"Predmet: {sanitize.field(r['subject'] or '')}\n{sanitize.wrap('EMAIL_BODY', r['body'] or r['snippet'] or '', 3000)}\n\n"
        f"## Otázka\n{sanitize.field(question, 1000)}"
    )
    terms = []
    try:
        data = engine.extract_json(engine.run_claude(p, settings, ucel="hladanie"))   # tools=None → 0 nástrojov, rýchle
        if isinstance(data, list):
            terms = [str(t).strip() for t in data if str(t).strip()]
    except Exception:
        terms = []
    if not terms:   # fallback: obsahové tokeny z otázky
        terms = [t for t in re.findall(r"[a-z0-9áäčďéíĺľňóôŕšťúýž]{3,}", (question or "").lower())
                 if t not in _MAILCHAT_STOP]
    return list(dict.fromkeys(terms))[:8]


def _search_by_terms(conn, user_id, terms, exclude_id, limit=8):
    """Diakritiku-insensitívne hľadanie e-mailov podľa zoznamu výrazov (owner-scoped). Skóre = počet zhôd."""
    terms = [t for t in (terms or []) if t][:8]
    if not terms:
        return []
    conn.create_function("noacc", 1, _noacc)
    hay = ("noacc(COALESCE(subject,'')||' '||COALESCE(from_name,'')||' '||"
           "COALESCE(from_addr,'')||' '||COALESCE(snippet,'')||' '||COALESCE(body,''))")
    score = " + ".join(f"(CASE WHEN {hay} LIKE ? THEN 1 ELSE 0 END)" for _ in terms)
    where_or = " OR ".join(f"{hay} LIKE ?" for _ in terms)
    likes = [f"%{_noacc(t)}%" for t in terms]
    return conn.execute(
        f"""SELECT rowid, id, from_name, from_addr, subject, snippet, ts, ({score}) AS score
            FROM emails
            WHERE user_id=? AND id<>? AND COALESCE(folder,'') <> 'trash' AND ({where_or})
            ORDER BY score DESC, ts DESC LIMIT ?""",
        (*likes, user_id, exclude_id, *likes, limit)).fetchall()


def mail_chat_history(rowid, user_id):
    """História chatu pre daný mail (chronologicky)."""
    conn = db.get_conn()
    try:
        r = _row(conn, rowid, user_id)
        if not r:
            return {"ok": False, "error": Tx("správa nenájdená")}
        rows = conn.execute(
            "SELECT role, text, ts FROM mail_chats WHERE user_id=? AND email_id=? ORDER BY ts ASC, rowid ASC LIMIT 200",
            (user_id, r["id"])).fetchall()
        return {"ok": True, "history": [{"role": x["role"], "text": x["text"], "ts": x["ts"]} for x in rows]}
    finally:
        conn.close()
