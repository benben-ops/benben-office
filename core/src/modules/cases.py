"""Sledované prípady (ekvivalent V3 kontextov) — provider-agnostic, derive z DB.

Prípad = doména (case_id). Členstvo je ODVODENÉ (emails.domain = case.id), žiadna denormalizácia.
Stav sa POČÍTA (compute_case_state), nie ukladá (mirror V3 derive_state).
Sledovanie/rušenie = lokálny flag v tabuľke `cases` (watched/blocked), žiadny Gmail label.
AI analýza beží nad VŠETKÝMI správami prípadu (analyze_case) — mirror briefing().
"""
import json
import os

from src.store import db
from src.connectors import imap_client
from src.ai import engine
from src.ai import sanitize
from src.modules import cases_state   # F4 (5. 11. 2026): Vyriešené vs. neskoršie akčné akcie, ✔ Hotovo mailu → akcia task
from src.i18n import Tx, Txi

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CASE_PROMPT = os.path.join(BASE_DIR, "src", "ai", "prompts", "case.md")

# Freemail domény → prípad sa robí podľa E-MAILU (konkrétny odosielateľ), nie podľa domény.
# Zabudovaný default; rozšíriteľný cez DB nastavenie cases.freemail_domains.
FREEMAIL = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.uk", "yahoo.de", "ymail.com",
    "outlook.com", "hotmail.com", "hotmail.co.uk", "live.com", "msn.com", "aol.com",
    "icloud.com", "me.com", "mac.com", "gmx.com", "gmx.de", "gmx.net",
    "proton.me", "protonmail.com", "pm.me", "mail.com",
    "seznam.cz", "centrum.sk", "centrum.cz", "zoznam.sk", "azet.sk", "post.sk", "atlas.sk",
}


def _freemail_set(conn):
    extra = (db.get_setting(conn, "cases.freemail_domains") or "").replace(",", " ").split()
    return FREEMAIL | {e.strip().lower() for e in extra if e.strip()}


def _case_match(kind, prefix=""):
    """WHERE fragment pre členstvo prípadu. kind='email' → from_addr, inak → domain.
    `prefix` napr. 'e.' pri JOINe na emails. Param (case_id) dopĺňa volajúci."""
    field = "from_addr" if kind == "email" else "domain"
    return f"{prefix}{field}=?"


def _load_accounts():
    """Účty z DB (zdroj pravdy) ako {id: nested_dict}."""
    conn = db.get_conn()
    try:
        return {a["id"]: a for a in db.list_accounts(conn)}
    finally:
        conn.close()


# ── Stav prípadu (derived) ───────────────────────────────────────────────────
def compute_case_state(conn, case_id, kind="domain", user_id=1):
    """Vypočíta stav prípadu z členov (nie uložené). Explicit 'resolved' má prednosť.
    Členstvo podľa kind (email→from_addr, domain→domain). Filtrované per user_id."""
    case = db.get_case(conn, case_id, user_id)
    if case and case["state"] == "resolved":
        return cases_state.resolved_state(conn, case, kind, user_id)   # F4: akčné akcie pridané po resolved_at → action_pending + udalosť (raz)
    # vyžadované akcie (case_actions): otvorená reply/task/event → Akcia (prednosť pred info/awaiting_reply);
    # read/none sú informačné a stav neovplyvňujú
    open_actions = conn.execute(
        f"SELECT COUNT(*) FROM case_actions WHERE user_id=? AND case_id=? "
        f"AND status IN ({','.join('?' * len(db.CASE_ACTION_OPEN))}) AND kind IN ('reply','task','event')",
        (user_id, case_id, *db.CASE_ACTION_OPEN)).fetchone()[0]
    if open_actions:
        return "action_pending"
    nz = "COALESCE(folder,'')!='archived' AND user_id=?"
    m = _case_match(kind)
    me = _case_match(kind, "e.")
    # neprečítaná crit/high správa = Akcia LEN ak ju AI analýza prípadu ešte neposúdila (nemá žiadnu case_actions);
    # ak má akciu (aj done/rejected), rozhoduje akcia — prečítanie ani priorita stav neprepisujú (model case-actions-v1)
    unread_hi = conn.execute(
        f"SELECT COUNT(*) FROM emails WHERE {m} AND unread=1 AND ai_category IN ('crit','high') AND {nz} "
        f"AND id NOT IN (SELECT email_id FROM case_actions WHERE user_id=? AND case_id=? AND email_id IS NOT NULL)",
        (case_id, user_id, user_id, case_id)).fetchone()[0]
    unread_any = conn.execute(
        f"SELECT COUNT(*) FROM emails WHERE {m} AND unread=1 AND {nz}", (case_id, user_id)).fetchone()[0]
    open_tasks = conn.execute(
        f"SELECT COUNT(*) FROM tasks t JOIN emails e ON t.linked_email_id=e.id "
        f"WHERE {me} AND t.status='open' AND e.user_id=?",
        (case_id, user_id)).fetchone()[0]
    sent_reply = conn.execute(
        f"SELECT COUNT(*) FROM decisions d JOIN emails e ON d.email_id=e.id "
        f"WHERE {me} AND d.type='reply' AND e.user_id=?",
        (case_id, user_id)).fetchone()[0]
    if unread_hi:
        return "action_pending"
    if open_tasks:
        return "task_active"
    if unread_any:
        return "info"
    if sent_reply:
        return "awaiting_reply"
    return "resolved"  # nič nečaká → derived resolved


# ── Akcie sledovania / rušenia ───────────────────────────────────────────────
def watch_case(case_id, user_id, kind=None):
    """Sledovať prípad. kind sa odvodí z '@' v id (email) ak nie je zadaný."""
    case_id = (case_id or "").strip().lower()
    if not case_id:
        return {"ok": False, "error": Tx("prázdny identifikátor prípadu")}
    if kind is None:
        kind = "email" if "@" in case_id else "domain"
    conn = db.get_conn()
    try:
        db.upsert_case(conn, case_id, {"watched": 1, "blocked": 0, "kind": kind}, user_id=user_id)   # 25. 11. 2026: názov sa neprepisuje (nový riadok ho má = id; vlastný z „＋ Založiť prípad“ ostáva)
        from src.modules import ochrana   # 25. 11. 2026: správy sledovaného prípadu nemajú šum – prepočet existujúcich
        ochrana.zdvihni_pripad(conn, user_id, case_id, kind)
        conn.commit()
        return {"ok": True, "watched": True, "id": case_id, "kind": kind}
    finally:
        conn.close()


def watch_from_mail(from_addr, domain, user_id):
    """Smart pridanie z e-mailu: freemail doména → prípad podľa odosielateľa (email),
    inak → prípad podľa domény. Vracia {id, kind}."""
    from_addr = (from_addr or "").strip().lower()
    domain = (domain or "").strip().lower()
    conn = db.get_conn()
    try:
        free = _freemail_set(conn)
    finally:
        conn.close()
    if domain and domain in free and from_addr:
        return watch_case(from_addr, user_id, "email")
    if domain:
        return watch_case(domain, user_id, "domain")
    if from_addr:
        return watch_case(from_addr, user_id, "email")
    return {"ok": False, "error": Tx("neznámy odosielateľ")}


def unwatch_case(domain, user_id):
    """Prestať sledovať — prípad zamrzne (ostáva historicky, žiadny delete)."""
    conn = db.get_conn()
    try:
        db.upsert_case(conn, domain, {"watched": 0}, user_id=user_id)
        return {"ok": True, "watched": False}
    finally:
        conn.close()


def resolve_case(domain, user_id):
    """Označí prípad za vyriešený. Member maily sa NEMENIA (HITL, menej deštruktívne než V3)."""
    conn = db.get_conn()
    try:
        db.upsert_case(conn, domain, {"state": "resolved", "resolved_at": db._now()}, user_id=user_id)
        # F11b (12. 10. 2026, Bohuslav): „✓ Vyriešené" uzavrie aj všetky čakajúce vyžadované akcie prípadu (status done, poznámka),
        # inak by ich musel klikať jednotlivo. Reopen akcie nevracia — sú hotové s prípadom.
        n = conn.execute("UPDATE case_actions SET status='done', note=COALESCE(note,'') || ' [uzavreté s prípadom]' "
                         "WHERE user_id=? AND case_id=? AND status IN ('pending','accepted','modified')", (user_id, domain)).rowcount   # F4: všetky otvorené
        conn.commit()
        from src.modules import audit
        audit.log(conn, user_id, "ui", "case_resolve", domain, None, ok=True, detail=Txi("akcie uzavreté: {n}", n=n), commit=True)
        return {"ok": True, "state": "resolved", "actions_closed": n}
    finally:
        conn.close()


def reopen_case(domain, user_id):
    conn = db.get_conn()
    try:
        db.upsert_case(conn, domain, {"state": None, "resolved_at": None}, user_id=user_id)
        case = db.get_case(conn, domain, user_id)
        kind = (case["kind"] if case else None) or ("email" if "@" in domain else "domain")
        return {"ok": True, "state": compute_case_state(conn, domain, kind, user_id)}
    finally:
        conn.close()


def block_domain(domain, user_id):
    """Vylúči doménu z navrhovania prípadov (ekvivalent V3 blocklist)."""
    conn = db.get_conn()
    try:
        db.upsert_case(conn, domain, {"blocked": 1, "watched": 0}, user_id=user_id)
        return {"ok": True, "blocked": True}
    finally:
        conn.close()


def unblock_domain(domain, user_id):
    conn = db.get_conn()
    try:
        db.upsert_case(conn, domain, {"blocked": 0}, user_id=user_id)
        return {"ok": True, "blocked": False}
    finally:
        conn.close()


# Typy príloh, ktoré má zmysel posielať AI na čítanie (vision/dokumenty).
_ANALYZABLE_ATT = ("image/", "application/pdf", "text/",
                   "application/msword", "application/vnd.openxmlformats", "application/vnd.ms-")


def _ensure_case_attachments(conn, rows, settings, user_id):
    """Lazy: stiahne prílohy členov, ktoré ešte nemajú attachments_fetched (pre AI analýzu príloh)."""
    need = []
    for r in rows:
        if r["raw_uid"] is None:
            continue
        af = conn.execute("SELECT attachments_fetched FROM emails WHERE id=? AND account_id=?",
                          (r["id"], r["account_id"])).fetchone()
        if af and not af["attachments_fetched"]:
            need.append(r)
    if not need:
        return 0
    from src.modules import actions
    n = 0
    for r in need:
        res = actions.fetch_full_with_heal(conn, user_id, r, settings)
        if not res:
            continue
        db.save_attachments(conn, r["id"], user_id, res.get("attachments") or [],
                            dir_key=r["rowid"], account_id=r["account_id"])
        n += 1
    return n


def _gather_case_attachments(conn, email_ids, cap, user_id):
    """Cesty k analyzovateľným (ne-inline) prílohám daných správ, do stropu cap. Vracia [(filename, abs_path)]."""
    if not email_ids:
        return []
    qm = ",".join("?" * len(email_ids))
    rows = conn.execute(
        f"SELECT filename, mime_type, file_path FROM attachments "
        f"WHERE email_id IN ({qm}) AND user_id=? AND is_inline=0 ORDER BY id",
        list(email_ids) + [user_id]).fetchall()
    out = []
    for a in rows:
        mt = a["mime_type"] or ""
        if not any(mt.startswith(p) for p in _ANALYZABLE_ATT):
            continue
        ap = a["file_path"] or ""
        if not os.path.isabs(ap):
            ap = os.path.join(BASE_DIR, ap)
        if os.path.isfile(ap):
            out.append((a["filename"] or os.path.basename(ap), ap))
        if len(out) >= cap:
            break
    return out


# ── AI analýza v celom kontexte ──────────────────────────────────────────────
def _ensure_case_bodies(conn, rows, settings):
    """Lazy: stiahne telá členov bez tela (per účet). AI potrebuje text."""
    need = [r for r in rows if not (r["body"] or "").strip() and r["raw_uid"] is not None]
    if not need:
        return 0
    accounts = _load_accounts()
    by_acc = {}
    for r in need:
        by_acc.setdefault(r["account_id"], []).append(r)
    n = 0
    for acc_id, items in by_acc.items():
        acc = accounts.get(acc_id)
        if not acc:
            continue
        uid2id = {r["raw_uid"]: r["id"] for r in items}
        c = imap_client.open_inbox(acc)
        try:
            bodies = imap_client.fetch_bodies(c, list(uid2id.keys()), acc, settings)
        finally:
            imap_client._safe_logout(c)
        for uid, (body, snippet) in bodies.items():
            db.set_body(conn, uid2id[uid], body, snippet, acc_id)
            n += 1
    return n


def analyze_case(case_id, user_id):
    """Úsporná AI analýza prípadu (podľa e-mailu alebo domény): watermark + cache + delta + reuse verdiktov.
    - ak nič nové od poslednej analýzy → CACHE HIT (0 tokenov),
    - inak AI dostane [predošlý súhrn] + [LEN nové správy] + [kompaktné verdikty starých],
    - každý email sa do AI dostane v podstate RAZ (keď je nový).
    Všetky dotazy sú scoped na user_id — AI NIKDY nedostane maily iného užívateľa."""
    conn = db.get_conn()
    try:
        settings = db.load_settings()
        nz = "COALESCE(folder,'')!='archived' AND user_id=?"
        case = db.get_case(conn, case_id, user_id)
        kind = (case["kind"] if case else None) or ("email" if "@" in case_id else "domain")
        m = _case_match(kind)
        watermark = (case["last_analyzed_ts"] if case else 0) or 0
        prev_result = None
        if case and case["last_ai_result"]:
            try:
                prev_result = json.loads(case["last_ai_result"])
            except (ValueError, TypeError):
                prev_result = None

        total = conn.execute(f"SELECT COUNT(*) FROM emails WHERE {m} AND {nz}", (case_id, user_id)).fetchone()[0]
        if total == 0:
            return {"ok": False, "error": Tx("prípad nemá žiadne správy")}

        member_cap = int(db.get_setting(conn, "cases.ai_member_cap"))
        new_cap = int(db.get_setting(conn, "cases.ai_new_cap"))
        is_bootstrap = prev_result is None or watermark == 0

        cols = "rowid, id, account_id, raw_uid, from_name, from_addr, subject, snippet, body, ts, unread, ai_category, ai_verdict"
        if is_bootstrap:  # prvá analýza = najnovších member_cap
            new_rows = conn.execute(
                f"SELECT {cols} FROM emails WHERE {m} AND {nz} ORDER BY ts DESC LIMIT ?",
                (case_id, user_id, member_cap)).fetchall()
        else:             # inkrement = len správy novšie ako watermark
            new_rows = conn.execute(
                f"SELECT {cols} FROM emails WHERE {m} AND {nz} AND ts>? ORDER BY ts DESC LIMIT ?",
                (case_id, user_id, watermark, new_cap)).fetchall()

        if not new_rows:  # CACHE HIT — nič nové, žiadny AI call
            return {"ok": True, "cached": True, "analyzed": 0, "total": total,
                    "result": prev_result or {"summary": Tx("(zatiaľ bez rozboru)"), "recommendation": "", "per_message": []}}

        db.upsert_case(conn, case_id, {"analyzing": 1, "kind": kind}, user_id=user_id)  # status na dlaždici
        try:
            _ensure_case_bodies(conn, new_rows, settings)
            ids = [r["id"] for r in new_rows]

            # voliteľne: prílohy (obrázky/dokumenty) — len keď je zapnuté nastavenie
            attach_block = ""
            if db.get_setting(conn, "cases.analyze_attachments") == "1":
                _ensure_case_attachments(conn, new_rows, settings, user_id)
                cap = int(db.get_setting(conn, "cases.ai_attach_cap") or 6)
                paths = _gather_case_attachments(conn, ids, cap, user_id)
                if paths:
                    listing = "\n".join(f"- {fn}: {p}" for fn, p in paths)
                    attach_block = (
                        "## Prílohy správ v tomto prípade\n"
                        "Nižšie sú súbory príloh správ vyššie. Prečítaj relevantné nástrojom **Read** "
                        "(obrázky aj dokumenty) a ich obsah zohľadni v `summary` a `recommendation`. "
                        "Po prečítaní vráť IBA výsledný JSON.\n"
                        f"{listing}\n"
                    )

            qm = ",".join("?" * len(ids))
            new_rows = conn.execute(
                f"SELECT rowid, id, from_name, from_addr, subject, snippet, body, ts, unread, ai_category "
                f"FROM emails WHERE id IN ({qm}) AND user_id=? ORDER BY ts DESC", ids + [user_id]).fetchall()
            new_items = [{
                "id": str(r["rowid"]),
                "from": sanitize.field(r["from_name"] or r["from_addr"] or "", 120),
                "subject": sanitize.field(r["subject"] or "", 200),
                "unread": bool(r["unread"]),
                "category": r["ai_category"] or "info",
                "text": sanitize.clean((r["body"] or r["snippet"] or "")[:800]).replace(sanitize.OPEN, "(").replace(sanitize.CLOSE, ")"),
            } for r in new_rows]

            # kontext starých správ = LEN kompaktné verdikty (reuse triage), žiadne plné telá
            ctx_verdicts = []
            if not is_bootstrap:
                ctx_rows = conn.execute(
                    f"SELECT from_name, from_addr, subject, ai_category, ai_verdict "
                    f"FROM emails WHERE {m} AND {nz} AND ts<=? ORDER BY ts DESC LIMIT 40",
                    (case_id, user_id, watermark)).fetchall()
                ctx_verdicts = [{
                    "from": sanitize.field(r["from_name"] or r["from_addr"] or "", 120),
                    "subject": sanitize.field(r["subject"] or "", 80),
                    "category": r["ai_category"] or "info",
                    "verdict": sanitize.field(r["ai_verdict"] or "", 200),
                } for r in ctx_rows]

            prev_summary = ""
            if prev_result:
                prev_summary = f"Súhrn: {prev_result.get('summary', '')}\nOdporúčanie: {prev_result.get('recommendation', '')}"

            # F11 (12. 10. 2026, Bohuslav): AI súhrn pracuje so VŠETKÝMI kanálmi prípadu — k e-mailom pridáme správy z hlavného
            # vlákna (chat 💬, Telegram 📱, odpovede asistenta; posledných 20) a fakty/inštrukcie prípadu (case_context), aby súhrn
            # nezavádzal (predtým čítal len e-maily). Text kontaktu = dáta (sanitize).
            extra_block = ""
            try:
                trows = conn.execute(
                    "SELECT x.kind, x.direction, x.created_at, COALESCE(u.name, x.sender_label, '?') who, x.body FROM msg_messages x "
                    "JOIN msg_threads t ON t.id=x.thread_id LEFT JOIN users u ON u.id=x.sender_user_id "
                    "WHERE t.case_owner_user_id=? AND t.case_id=? AND x.deleted_at IS NULL AND x.kind IN ('text','claude','telegram','system') "
                    "ORDER BY x.id DESC LIMIT 20", (user_id, case_id)).fetchall()
                if trows:
                    lines = [f"[{r['created_at'][:16].replace('T', ' ')}] {'📱' if r['kind'] == 'telegram' else '💬'} {sanitize.field(r['who'] or '', 60)}"
                             f"{' (odpoveď asistenta)' if r['kind'] == 'claude' else ''}: {sanitize.clean((r['body'] or '')[:600])}" for r in reversed(trows)]
                    extra_block += "\n\n## Správy z vlákna prípadu (chat aplikácie a Telegram, najstaršia prvá)\n" + "\n".join(lines)
                try:
                    from src.modules import case_context as _cc
                    ctx = _cc.get_context(conn, user_id, case_id)
                    secs = ctx.get("sections") or {}
                    for sec in ("instructions", "facts", "notes"):
                        txt = "\n".join(sanitize.clean((e.get("content") or "")[:1500]) for e in (secs.get(sec) or []) if e.get("layer") not in ("*",))
                        if txt.strip():
                            extra_block += f"\n\n## Kontext prípadu – {sec}\n{txt}"
                except Exception:   # noqa: BLE001 — kontext je doplnok, bez neho súhrn beží ako doteraz
                    pass
            except Exception:   # noqa: BLE001
                extra_block = ""
            from src.ai import promptlib
            from src.ai import jazyk_vystupov
            tmpl = jazyk_vystupov.pokyn("case", promptlib.get_prompt("case"))   # krok 7: jazyk výstupov AI (slovensky bez zmeny)
            prompt = (sanitize.HARDENING + "\n\n" + tmpl
                      .replace("{{DOMAIN}}", sanitize.field(case_id, 120))
                      .replace("{{TOTAL}}", str(total))
                      .replace("{{SHOWN}}", str(len(new_items)))
                      .replace("{{PREVIOUS_SUMMARY}}", prev_summary or "(zatiaľ žiadny predošlý rozbor)")
                      .replace("{{CONTEXT_VERDICTS}}",
                               json.dumps(ctx_verdicts, ensure_ascii=False, indent=2) if ctx_verdicts else "(prvá analýza — žiadny starší kontext)")
                      .replace("{{NEW_MESSAGES}}", json.dumps(new_items, ensure_ascii=False, indent=2) + extra_block)
                      .replace("{{ATTACHMENTS}}", attach_block))
            # Read povolíme LEN ak sa reálne analyzujú prílohy (untrusted → žiadny Bash/Write)
            result = engine.extract_json(engine.run_claude(prompt, settings, allow_read=bool(attach_block), ucel="pripad", user_id=user_id))
            if not isinstance(result, dict):
                result = {"summary": str(result)[:600], "recommendation": "", "per_message": []}

            # vyžadované akcie (case_actions) z ČERSTVÉHO výstupu — len správy tohto inkrementu (new_rows);
            # fail-open: chyba pri zápise akcií nesmie zhodiť analýzu
            try:
                result["_meta_actions"] = _create_case_actions(conn, user_id, case_id, result, new_rows)
            except Exception as e:
                print(f"  ⚠️ case_actions {case_id}: {type(e).__name__}: {str(e)[:120]}")

            # merge per_message: predošlé + nové (nové prepíšu podľa id)
            merged = {}
            for pm in (prev_result or {}).get("per_message", []):
                if isinstance(pm, dict) and pm.get("id"):
                    merged[str(pm["id"])] = pm
            for pm in result.get("per_message", []):
                if isinstance(pm, dict) and pm.get("id"):
                    merged[str(pm["id"])] = pm
            result["per_message"] = list(merged.values())

            new_wm = max((r["ts"] or 0) for r in new_rows)
            count = ((case["analyzed_count"] if case else 0) or 0) + len(new_rows)
            result["_meta"] = {"analyzed_now": len(new_items), "total": total, "incremental": not is_bootstrap}
            db.upsert_case(conn, case_id, {
                "last_ai_at": db._now(),
                "last_ai_result": json.dumps(result, ensure_ascii=False),
                "last_analyzed_ts": max(new_wm, watermark),
                "analyzed_count": count,
                "analyzing": 0,
            }, user_id=user_id)
            return {"ok": True, "cached": False, "analyzed": len(new_items),
                    "total": total, "incremental": not is_bootstrap, "result": result}
        except Exception as e:
            db.upsert_case(conn, case_id, {"analyzing": 0}, user_id=user_id)
            return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    finally:
        conn.close()


# ── Vyžadované akcie prípadu (case_actions) — model: docs/plans/case-actions-v1.md ──
# AI per_message.action → kind; archive/none = informačné (uzavrie sa prečítaním)
_ACTION_MAP = {"reply": "reply", "task": "task", "event": "event", "read": "read", "archive": "none", "none": "none"}
_ACTION_KINDS = ("reply", "task", "event")   # „akčné" druhy — držia stav action_pending a pripomienky
INFO_KINDS = ("read", "none")


def _create_case_actions(conn, user_id, case_id, result, new_rows):
    """Pending akcie z čerstvého AI výstupu. LEN pre správy z aktuálneho inkrementu (new_rows = to, čo dostala AI);
    id v per_message = rowid → mapuje sa na emails.id (Message-ID). Duplicity ignoruje UNIQUE index.
    `recommendation_action` (reply|task|event) bez per-message akčnej akcie → jedna akcia s email_id NULL
    (ak taká už bola `done`, znovu sa otvorí; rejected/modified ostáva — user rozhodol). Vracia počet nových."""
    by_rowid = {str(r["rowid"]): r["id"] for r in new_rows}
    n, kinds = 0, set()
    for pm in result.get("per_message", []) or []:
        if not isinstance(pm, dict):
            continue
        eid = by_rowid.get(str(pm.get("id", "")))
        kind = _ACTION_MAP.get(str(pm.get("action") or "none").strip().lower())
        if not eid or not kind:
            continue   # cudzí/starý id alebo neznáma akcia → ignoruj
        if db.add_case_action(conn, user_id, case_id, eid, kind, sanitize.field(pm.get("verdict") or "", 300)):
            n += 1
            from src.modules import ochrana   # 25. 11. 2026: správa s otvorenou akciou prípadu nemá šum
            ochrana.zdvihni_mail(conn, user_id, eid)
        kinds.add(kind)
    ra = str(result.get("recommendation_action") or "").strip().lower()
    if ra in _ACTION_KINDS and not (kinds & set(_ACTION_KINDS)):
        note = sanitize.field(result.get("recommendation") or "", 300)
        if db.add_case_action(conn, user_id, case_id, None, ra, note):
            n += 1
        else:
            cur = conn.execute("UPDATE case_actions SET status='pending', proposed_at=?, note=?, updated_at=? "
                               "WHERE user_id=? AND case_id=? AND email_id IS NULL AND kind=? AND status='done'",
                               (db._now(), note, db._now(), user_id, case_id, ra))
            n += cur.rowcount
    conn.commit()
    return n


def reconcile_case_actions(user_id, case_id, conn=None):
    """Auto-splnenie otvorených akcií (pending/accepted/modified) podľa faktov v DB:
      read/none → done keď je správa prečítaná (unread=0) alebo archivovaná/v koši,
      reply     → done keď existuje decisions(type='reply') pre email_id,
      task      → done keď existuje tasks.linked_email_id = email_id,
      event     → done keď existuje events.linked_email_id = email_id.
    Akcie bez email_id (z odporúčania) uzatvára LEN user. Prečítanie NIKDY neuzatvára reply/task/event.
    rejected/modified nastavuje len user. Vracia počet uzavretých."""
    own = conn is None
    if own:
        conn = db.get_conn()
    try:
        closed = []
        for a in db.list_case_actions(conn, user_id, case_id, db.CASE_ACTION_OPEN):
            eid, kind = a["email_id"], a["kind"]
            if not eid:
                continue
            if kind in INFO_KINDS:
                r = conn.execute("SELECT unread, folder FROM emails WHERE id=? AND user_id=?", (eid, user_id)).fetchone()
                if r is None or not r["unread"] or (r["folder"] or "") in ("archived", "trash"):
                    closed.append((a["id"], Txi("prečítané")))
            elif kind == "reply":
                if conn.execute("SELECT 1 FROM decisions WHERE user_id=? AND email_id=? AND type='reply' LIMIT 1",
                                (user_id, eid)).fetchone():
                    closed.append((a["id"], Txi("odpoveď odoslaná")))
            elif kind == "task":
                if conn.execute("SELECT 1 FROM tasks WHERE user_id=? AND linked_email_id=? LIMIT 1",
                                (user_id, eid)).fetchone():
                    closed.append((a["id"], Txi("úloha vytvorená")))
                elif cases_state.mail_handled(conn, user_id, eid): closed.append((a["id"], Txi("mail vybavený (✔ Hotovo)")))   # F4 (5. 11. 2026)
            elif kind == "event":
                if conn.execute("SELECT 1 FROM events WHERE user_id=? AND linked_email_id=? LIMIT 1",
                                (user_id, eid)).fetchone():
                    closed.append((a["id"], Txi("udalosť vytvorená")))
        now = db._now()
        for aid, why in closed:
            conn.execute("UPDATE case_actions SET status='done', note=COALESCE(note,'') || ' [auto: ' || ? || ']', "
                         "updated_at=? WHERE id=? AND user_id=?", (why, now, aid, user_id))
        if closed:
            conn.commit()
        return len(closed)
    finally:
        if own:
            conn.close()


def case_actions_view(conn, user_id, case_id):
    """Zoznam akcií prípadu pre UI/API (s predmetom/odosielateľom správy). open = stále vyžadované."""
    rows = conn.execute(
        "SELECT a.*, e.rowid AS email_rowid, e.subject, e.from_name, e.from_addr, e.unread, e.starred "
        "FROM case_actions a LEFT JOIN emails e ON e.id=a.email_id AND e.user_id=a.user_id "
        "WHERE a.user_id=? AND a.case_id=? ORDER BY a.id", (user_id, case_id)).fetchall()
    return [{
        "id": r["id"], "kind": r["kind"], "status": r["status"], "open": r["status"] in db.CASE_ACTION_OPEN,
        "email_id": r["email_id"], "email_rowid": r["email_rowid"],
        "subject": r["subject"], "from": r["from_name"] or r["from_addr"],
        "unread": bool(r["unread"]) if r["unread"] is not None else None,
        "starred": bool(r["starred"]) if r["email_rowid"] is not None else None,   # F3: hviezdička v detaile prípadu
        "proposed_at": r["proposed_at"], "updated_at": r["updated_at"], "note": r["note"],
    } for r in rows]


def set_case_action_status(user_id, action_id, status, note=None, kind=None):
    """User rozhodnutie o akcii: accepted | done | rejected | modified (+ nový kind). Owner-scoped.
    Po zmene prebehne reconcile (napr. zmena na read pri už prečítanej správe → hneď done)."""
    try:
        action_id = int(action_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": Tx("chýba action_id")}
    if status not in ("accepted", "done", "rejected", "modified"):
        return {"ok": False, "error": Tx("neplatný stav: {status}", status=status)}
    if status == "modified" and kind not in db.CASE_ACTION_KINDS:
        return {"ok": False, "error": Tx("pri zmene uveď nový druh (reply|task|event|read|none)")}
    if status != "modified":
        kind = None
    conn = db.get_conn()
    try:
        cur = conn.execute("SELECT * FROM case_actions WHERE id=? AND user_id=?", (action_id, user_id)).fetchone()
        if not cur:
            return {"ok": False, "error": Tx("akcia nenájdená")}
        if kind == cur["kind"]:
            return {"ok": False, "error": Tx("akcia už má tento druh")}
        try:
            row = db.set_case_action(conn, action_id, user_id, status, note=note, kind=kind)
        except Exception as e:   # UNIQUE (rovnaká správa už má akciu tohto druhu)
            conn.rollback()
            return {"ok": False, "error": Tx("zmena zlyhala (duplicitný druh pre túto správu?): {type(e).__name__}", **{"type(e).__name__": type(e).__name__})}
        reconcile_case_actions(user_id, cur["case_id"], conn)
        row = conn.execute("SELECT * FROM case_actions WHERE id=? AND user_id=?", (action_id, user_id)).fetchone()
        case = db.get_case(conn, cur["case_id"], user_id)
        ckind = (case["kind"] if case else None) or ("email" if "@" in cur["case_id"] else "domain")
        state = compute_case_state(conn, cur["case_id"], ckind, user_id)
        try:   # V6 F3: udalosť state_change → owner + followers (notifikačná matica); fail-open
            from src.modules import cases_v6
            cases_v6.on_state_change(conn, user_id, cur["case_id"], row, state)
            conn.commit()
        except Exception as e:
            print(f"  ⚠️ state_change {cur['case_id']}: {type(e).__name__}: {str(e)[:120]}")
        return {"ok": True, "action": dict(row), "case_id": cur["case_id"], "state": state}
    finally:
        conn.close()


def cases_needing_auto(conn, user_id):
    """Watched prípady daného usera s novou poštou od poslednej analýzy. [] ak toggle OFF."""
    if db.get_setting(conn, "cases.auto_analyze", user_id) != "1":
        return []
    out = []
    for cid, cr in db.all_cases(conn, user_id).items():
        if not cr["watched"] or cr["blocked"]:
            continue
        m = _case_match(cr["kind"] or "domain")
        wm = cr["last_analyzed_ts"] or 0
        n = conn.execute(
            f"SELECT COUNT(*) FROM emails WHERE {m} AND COALESCE(folder,'')!='archived' AND user_id=? AND ts>?",
            (cid, user_id, wm)).fetchone()[0]
        if n > 0:
            out.append(cid)
    return out
