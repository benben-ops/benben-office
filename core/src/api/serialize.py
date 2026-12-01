"""DB → tvar schváleného UI. Generuje obsah data.js (rovnaké globály ako fake verzia).

Schválené UI (app.js/index.html) sa NEMENÍ — len mu dodáme reálne dáta pod
rovnakými názvami premenných (MAILS, ACCOUNTS, PRIORITY, USERS, TASKS, CASES, BATCH_COUNT).
"""
import json
import time
from datetime import datetime, date, timedelta

from src.store import db
from src.api import prilohy_hlavicky
from src.i18n import Tx, Tx_, den

# Prezentačné konštanty (zhodné s pôvodným prototypom)
PRIORITY = {
    "crit":  {"label": Tx_("Kritické"), "dot": "🔴", "color": "var(--p-crit)"},
    "high":  {"label": Tx_("Dôležité"), "dot": "🟠", "color": "var(--p-high)"},
    "act":   {"label": Tx_("Akcia"),    "dot": "🟡", "color": "var(--p-act)"},
    "info":  {"label": "Info",     "dot": "🟢", "color": "var(--p-info)"},
    "noise": {"label": Tx_("Šum"),      "dot": "⚪", "color": "var(--p-noise)"},
}


def _priority():
    """PRIORITY s názvami v jazyku požiadavky („Info“ je v oboch jazykoch rovnaké a v slovníku nie je)."""
    return {k: (v if k == "info" else dict(v, label=Tx(v["label"]))) for k, v in PRIORITY.items()}


USERS = {"me": {"id": "me", "name": db.APP_DEFAULTS.get("ui.me_name") or "Admin", "init": db.APP_DEFAULTS.get("ui.me_init") or "AD", "color": "#FF4D6D"}}

ACCT_PALETTE = ["#EA4335", "#2EC4B6", "#7C5CFC", "#F76808", "#2563EB"]
PRIO_ORDER = {"crit": 0, "high": 1, "act": 2, "info": 3, "noise": 4}


def _short_time(ts):
    if not ts:
        return ""
    try:
        dt = datetime.fromtimestamp(ts).astimezone()
    except (ValueError, OSError):
        return ""
    now = datetime.now().astimezone()
    if dt.date() == now.date():
        return dt.strftime("%H:%M")
    days = (now.date() - dt.date()).days
    if days == 1:
        return Tx("Včera")
    if days < 7:
        return [Tx("Po"), Tx("Ut"), Tx("St"), Tx("Št"), Tx("Pi"), Tx("So"), Tx("Ne")][dt.weekday()]
    return den(dt, dt.strftime("%d.%m."))


def accounts(conn, user_id=1):
    out = []
    for i, r in enumerate(conn.execute(
            "SELECT id, email FROM accounts WHERE user_id=? ORDER BY id", (user_id,))):
        unread = conn.execute(
            "SELECT COUNT(*) FROM emails WHERE account_id=? AND user_id=? AND unread=1 "
            "AND COALESCE(folder,'') NOT IN ('archived','trash')", (r["id"], user_id)
        ).fetchone()[0]
        out.append({
            "id": r["id"], "email": r["email"],
            "label": r["email"].split("@")[0],
            "color": ACCT_PALETTE[i % len(ACCT_PALETTE)],
            "unread": unread,
        })
    return out


def _acct_color(accts, account_id):
    for a in accts:
        if a["id"] == account_id:
            return a["color"]
    return "#9A93A8"


def _mail_proposal(p):
    """mail_proposals riadok → UI tvar (None ak žiadny pending návrh)."""
    if not p:
        return None
    try:
        options = json.loads(p["options"]) if p["options"] else None
    except (ValueError, TypeError):
        options = None
    return {"action": p["action"], "confidence": round(p["confidence"] or 0.0, 2),
            "reason": p["reason"] or "", "options": options}


def mails(conn, accts, user_id=1, folder=None, limit=500):
    # Zobrazia sa VŠETKY e-maily používateľa (prečítané s flagom). Neprečítané hore, potom podľa priority.
    # folder=None → Doručené (INBOX, vylúči archived/trash); folder='archived'|'trash' → daný pohľad (lazy, limit).
    _cw = db.all_cases(conn, user_id)
    watched_emails = {c for c, r in _cw.items() if r["watched"] and not r["blocked"] and (r["kind"] or "domain") == "email"}
    watched_domains = {c for c, r in _cw.items() if r["watched"] and not r["blocked"] and (r["kind"] or "domain") == "domain"}
    _cols = """rowid, id, account_id, ai_category, from_name, from_addr, domain,
                  subject, snippet, ts, ai_verdict, ai_kind, ai_confidence, ai_analysis,
                  unread, ai_done, has_attachment, starred, policy_verdict"""
    # v7: pending návrhy akcií (autoproc) — mapa email_id → návrh
    from src.modules import relevance as _rel
    _relmap = _rel.for_user(conn, user_id)   # V6 F2: relevancia per rola {email_id: {role: {level, reason}}}
    _props = {p["email_id"]: p for p in conn.execute(
        """SELECT email_id, action, confidence, reason, options FROM mail_proposals
           WHERE user_id=? AND status='pending' AND COALESCE(kind,'action')='action'""", (user_id,)).fetchall()}
    from src.api import counts as _counts
    _handled, _replied = _counts.handled_replied(conn, user_id)   # F1 (5. 11. 2026): decisions done/undone, reply (app aj Sent)
    _rdni = _counts.respond_days(conn, user_id); _rod = (int(time.time()) - _rdni * 86400) if _rdni else 0   # 27. 11. 2026: okno sekcie Treba odpovedať → m.respond_old (jedno pravidlo pre veľkú obrazovku aj mobil)
    from src.modules import kontrola_vykonaneho as _kv; _auto = _kv.auto_map(conn, user_id)   # 27. 11. 2026: „vybavené“ zapísal automat → m.handled_auto {kto, dovod, ts}
    from src.modules import groups as _groups; _gmap = _groups.mail_groups_map(conn, user_id)   # F3 (5. 11. 2026): m.groups (ui/groups.js)
    from src.modules import flow_wait as _flow; _overdue = _flow.overdue_set(conn, user_id)   # F4 (5. 11. 2026): „čaká sa" po lehote wait.days
    from src.modules import actions_drafts as _dr; _drafts = _dr.open_drafts_map(conn, user_id)   # 17. 11. 2026: m.draft = id otvoreného návrhu odpovede (štítok „návrh pripravený“)
    if folder in ("archived", "trash"):
        rows = conn.execute(
            f"""SELECT {_cols} FROM emails
                WHERE folder=? AND user_id=?
                ORDER BY ts DESC LIMIT ?""",
            (folder, user_id, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            f"""SELECT {_cols} FROM emails
                WHERE COALESCE(folder,'') NOT IN ('archived','trash') AND user_id=?
                ORDER BY unread DESC,
                         CASE ai_category WHEN 'crit' THEN 0 WHEN 'high' THEN 1
                         WHEN 'act' THEN 2 WHEN 'info' THEN 3 ELSE 4 END, ts DESC""",
            (user_id,)
        ).fetchall()
    out = []
    for r in rows:
        out.append({
            "id": str(r["rowid"]),
            "acct": r["account_id"],
            "priority": r["ai_category"] or "info",
            "from": r["from_name"] or r["from_addr"] or "?",
            "from_addr": r["from_addr"] or "",
            "dom": "@" + (r["domain"] or ""),
            "domain": r["domain"] or "",
            "subj": r["subject"] or Tx("(bez predmetu)"),
            "snip": r["snippet"] or "",
            "time": _short_time(r["ts"]),
            "ts": r["ts"] or 0,
            "acct_color": _acct_color(accts, r["account_id"]),
            "ai_verdict": r["ai_verdict"] or "—",
            "ai_kind": r["ai_kind"] or "info",
            "confidence": round(r["ai_confidence"] or 0.0, 2),
            "ai_analysis": r["ai_analysis"] or "",
            "unread": bool(r["unread"]),
            "ai_done": bool(r["ai_done"]),
            "has_attachment": bool(r["has_attachment"]),
            "starred": bool(r["starred"]),                 # V6 F1: hviezdička (\\Flagged)
            "policy_verdict": r["policy_verdict"],          # V6 F1: cache verdiktu policy (label/auto režim)
            "relevance": _relmap.get(r["id"], {}),          # V6 F2: {role_id: {level, reason}}
            "case": ((r["from_addr"] or "") if (r["from_addr"] or "") in watched_emails
                     else ((r["domain"] or "") if (r["domain"] or "") in watched_domains else None)),
            "proposal": _mail_proposal(_props.get(r["id"])),   # v7: návrh akcie (None ak žiadny pending)
            "handled": r["id"] in _handled,                 # F1: ✔ Hotovo (decisions done bez neskoršieho undone)
            "handled_auto": (_auto.get(r["id"]) if r["id"] in _handled else None),   # 27. 11. 2026: vybavil automat (štítok „✔ vybavené – auto“ + dôvod)
            "replied": r["id"] in _replied,                 # F1: odpoveď z aplikácie alebo zo Sent (decisions reply)
            "respond_old": (r["ts"] or 0) < _rod,           # 27. 11. 2026: starší než okno sekcie Treba odpovedať (respond.max_age_days) → v sekcii sa neukazuje
            "overdue_wait": r["id"] in _overdue,            # F4: čaká sa dlhšie než wait.days (flow_wait.overdue_set)
            "groups": _gmap.get(r["id"], []),               # F3: id skupín (viditeľné, nezlúčené) — výpočet v groups.mail_groups_map
            "solutions": [],     # AI návrhy riešenia (rozšírenie)
            "draft": _drafts.get(r["id"]),   # 17. 11. 2026: id otvoreného návrhu odpovede (reply_drafts, status draft) alebo None; predtým natvrdo None
            "draft_style": None,
        })
    return out


def _due_date(due):
    """TEXT due → date alebo None. Akceptuje 'YYYY-MM-DD' aj 'YYYY-MM-DDTHH:MM[:SS]'."""
    if not due:
        return None
    try:
        return date.fromisoformat(str(due)[:10])
    except (ValueError, TypeError):
        return None


def tasks(conn, user_id=1):
    """Bucketing podľa termínu (Gmail Tasks model):
    today = due ≤ dnes (vrátane overdue), week = due ≤ +7 dní, later = ďalej + bez termínu (dole).
    Triedenie v rámci stĺpca: termínované podľa due ASC, potom priorita; bez termínu úplne dole.
    """
    buckets = {"today": [], "week": [], "later": []}
    today_d = datetime.now().astimezone().date()
    week_d = today_d + timedelta(days=7)
    rows = conn.execute(
        """SELECT id, title, due, notes, status, priority, source, linked_email_id, shared_with
           FROM tasks WHERE status != 'done' AND user_id=? ORDER BY created_at DESC""",
        (user_id,)
    ).fetchall()
    tmp = {"today": [], "week": [], "later": []}
    for r in rows:
        tg = []
        if r["source"] == "ai":
            tg.append({"t": Tx("AI z mailu"), "c": "ai"})
        if r["shared_with"]:
            tg.append({"t": Tx("Zdieľané"), "c": "share"})
        d = _due_date(r["due"])
        overdue = bool(d and d < today_d)
        item = {
            "id": str(r["id"]), "title": r["title"], "due": r["due"] or "",
            "notes": r["notes"] or "", "overdue": overdue,
            "tags": tg, "owner": "me", "shared": r["shared_with"],
        }
        if d is None:
            b = "later"
        elif d <= today_d:
            b = "today"
        elif d <= week_d:
            b = "week"
        else:
            b = "later"
        # sortkey: termínované pred bez-termínu; potom dátum ASC; potom priorita
        sortkey = (0 if d else 1, d.isoformat() if d else "9999-99-99", PRIO_ORDER.get(r["priority"] or "", 5))
        tmp[b].append((sortkey, item))
    for b in buckets:
        buckets[b] = [it for _, it in sorted(tmp[b], key=lambda x: x[0])]
    return buckets


def _when(start):
    try:
        d = datetime.fromisoformat(start)
    except (ValueError, TypeError):
        return start or ""
    days = [Tx("pondelok"), Tx("utorok"), Tx("streda"), Tx("štvrtok"), Tx("piatok"), Tx("sobota"), Tx("nedeľa")]
    return Tx("{den} {datum} o {cas}", den=days[d.weekday()], datum=den(d, f"{d.day}.{d.month}."), cas=d.strftime('%H:%M'))


def events(conn, user_id=1):
    rows = conn.execute(
        """SELECT id, summary, start, end, location, notes, ical_uid, linked_email_id, source
           FROM events WHERE user_id=? ORDER BY start ASC""", (user_id,)
    ).fetchall()
    return [{
        "id": str(r["id"]), "summary": r["summary"],
        "start": r["start"], "end": r["end"], "location": r["location"] or "",
        "notes": r["notes"] or "", "ical_uid": r["ical_uid"],
        "when": _when(r["start"]), "source": r["source"],
    } for r in rows]


CASE_ICONS = ["🗂️", "📦", "🔋", "🧾", "⚖️", "🏦"]
CASE_COLORS = ["#E5484D", "#F76808", "#2EC4B6", "#7C5CFC", "#2563EB", "#30A46C"]


def cases(conn, user_id=1):
    """Prípady = LEN sledované (watched) — doménové ALEBO e-mailové (kurátorský zoznam).
    Pridávajú sa z e-mailu (🗂️), rušia sa tu. Členstvo podľa kind (predikát). AI z last_ai_result."""
    from src.modules import cases as cases_mod, cases_v6, case_auto
    case_rows = db.all_cases(conn, user_id)
    nz = "COALESCE(folder,'')!='archived' AND user_id=?"
    auto_set = set(case_auto.effective_auto_cases(conn, user_id))   # v3.1 (16. 11. 2026): čo naozaj platí (osoba / cases.auto); F3 firewall (11. 11. 2026): príznak auto do zoznamu — 1 dotaz, nie N (detail ho mal, zoznam nie)

    watched = [(cid, r) for cid, r in case_rows.items() if r["watched"] and not r["blocked"]]
    enriched = []
    for cid, cr in watched:
        kind = cr["kind"] or "domain"
        mm = cases_mod._case_match(kind)
        n = conn.execute(f"SELECT COUNT(*) FROM emails WHERE {mm} AND {nz}", (cid, user_id)).fetchone()[0]
        enriched.append((cid, cr, kind, mm, n))
    enriched.sort(key=lambda x: -x[4])

    out = []
    for i, (cid, cr, kind, mm, n) in enumerate(enriched):
        subs = conn.execute(
            f"SELECT rowid, subject, folder FROM emails WHERE {mm} AND {nz} ORDER BY ts DESC LIMIT 4", (cid, user_id)).fetchall()
        tasks_n = conn.execute(
            f"SELECT COUNT(*) FROM tasks t JOIN emails e ON t.linked_email_id=e.id "
            f"WHERE {cases_mod._case_match(kind, 'e.')} AND e.user_id=?",
            (cid, user_id)).fetchone()[0]
        mm_ts = conn.execute(f"SELECT MIN(ts) mn, MAX(ts) mx FROM emails WHERE {mm} AND {nz}", (cid, user_id)).fetchone()
        days = max(1, int((mm_ts["mx"] - mm_ts["mn"]) / 86400)) if mm_ts["mx"] and mm_ts["mn"] else 1
        ai = None
        if cr["last_ai_result"]:
            try:
                ai = json.loads(cr["last_ai_result"])
            except (ValueError, TypeError):
                ai = None
        wm = cr["last_analyzed_ts"] or 0
        new_since = None
        if cr["last_ai_at"]:
            new_since = conn.execute(
                f"SELECT COUNT(*) FROM emails WHERE {mm} AND {nz} AND ts>?", (cid, user_id, wm)).fetchone()[0]
        tag = Tx("📧 odosielateľ") if kind == "email" else Tx("🌐 doména")
        try:   # vyžadované akcie: auto-splnenie aj pri zobrazení (prečítané/odpovedané/úloha/udalosť)
            cases_mod.reconcile_case_actions(user_id, cid, conn)
        except Exception as e:
            print(f"⚠️ reconcile {cid}: {type(e).__name__}: {e}")
        acts = cases_mod.case_actions_view(conn, user_id, cid)
        out.append({
            "actions": {
                "pending": sum(1 for x in acts if x["open"] and x["kind"] not in cases_mod.INFO_KINDS),
                "open": sum(1 for x in acts if x["open"]),
                "items": acts,
            },
            # 25. 11. 2026: vlastný názov z „＋ Založiť prípad“ (cases.title); vtedy podnadpis nesie aj adresu / doménu prípadu
            "id": cid, "title": (cr["title"] or "").strip() or cid, "kind": kind,
            "sub": Tx("{n} mailov · {tag}", n=n, tag=tag) + ("" if (cr["title"] or "").strip() in ("", cid) else " · " + cid),
            **cases_v6.case_meta(conn, user_id, cid),   # F3: level, owner_role_id, followers, is_follower
            "auto": (cid or "").strip().lower() in auto_set,   # ako case_auto.is_auto; ui/cases.js „🤖 Auto: zapnuté/vypnuté"
            "ico": CASE_ICONS[i % len(CASE_ICONS)], "color": CASE_COLORS[i % len(CASE_COLORS)],
            "watched": True,
            "analyzing": bool(cr["analyzing"]),
            "new_since": new_since,
            "state": cases_mod.compute_case_state(conn, cid, kind, user_id),
            "flow": __import__("src.modules.cases_state", fromlist=["x"]).case_flow(conn, user_id, cid, cr),   # F4: Vyriešené vs. neskoršie akcie (ui/flow.js)
            "ai_summary": (ai or {}).get("summary"),
            "ai_recommendation": (ai or {}).get("recommendation"),
            "ai_at": cr["last_ai_at"],
            "ai": (ai or {}).get("summary") or (Tx("✦ {n} mailov · {cid}", n=n, cid=cid) + (Tx(", {tasks_n} úloh", tasks_n=tasks_n) if tasks_n else "") + Tx(". Klikni ✦ pre AI analýzu celého prípadu.")),
            "mails": n, "tasks": tasks_n, "days": days,
            "timeline": [(s["subject"] or "")[:46] for s in subs],
            # 25. 11. 2026: tie isté správy s rowid → „Otvoriť“ pri riadku karty (detail mailu, aj v Koši); folder pre mobil
            "timeline_mails": [{"id": str(s["rowid"]), "subj": (s["subject"] or "")[:46],
                                "folder": s["folder"] if s["folder"] in ("archived", "trash") else "inbox"} for s in subs],
            "search_q": ("@" + cid) if kind == "domain" else cid,   # „Otvoriť všetky“: hľadanie vo všetkých priečinkoch (src/modules/hladanie.py)
        })
    return out


def settings_obj(conn, accts, user_id=1):
    s = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings WHERE user_id=?", (user_id,))}
    return {
        "core_path": s.get("sync.core_path", ""),
        "ics_token": s.get("cal.ics_token", ""),
        "fetch_interval_min": int(s.get("auto.fetch_interval_min", "0") or 0),
        "sync_interval_min": int(s.get("auto.sync_interval_min", "0") or 0),
        "window_days": int(s.get("sync.window_days") or db.APP_DEFAULTS["sync.window_days"]),
        "triage_cap": int(s.get("triage.cap_per_run") or db.APP_DEFAULTS["triage.cap_per_run"]),
        "case_auto_analyze": (s.get("cases.auto_analyze") or db.APP_DEFAULTS["cases.auto_analyze"]) == "1",
        "case_ai_member_cap": int(s.get("cases.ai_member_cap") or db.APP_DEFAULTS["cases.ai_member_cap"]),
        "case_ai_new_cap": int(s.get("cases.ai_new_cap") or db.APP_DEFAULTS["cases.ai_new_cap"]),
        "case_analyze_attachments": (s.get("cases.analyze_attachments") or db.APP_DEFAULTS["cases.analyze_attachments"]) == "1",
        "case_freemail": s.get("cases.freemail_domains", ""),
        "notify_enabled": (s.get("notify.enabled") or db.APP_DEFAULTS["notify.enabled"]) == "1",
        "notify_chat_id": s.get("notify.telegram_chat_id", ""),
        "notify_remind_hours": int(float(s.get("notify.remind_hours") or db.APP_DEFAULTS["notify.remind_hours"])),
        "notify_claude_buttons": (s.get("notify.claude_buttons") or db.APP_DEFAULTS["notify.claude_buttons"]) == "1",
        "reviews": {k: (s.get("reviews." + k) or db.APP_DEFAULTS["reviews." + k]) for k in ("enabled", "mode", "to_addr", "cc_self", "max_age_days", "ai")},   # 2026-09-23 F6
        "account_sync": {a["id"]: (s.get("sync.account." + a["id"], "0") == "1") for a in accts},
        "mailchat_tools": {t: bool(v) for t, v in _nastroje_volba(conn, user_id).items()},   # voľba používateľa; bez výslovnej voľby = strop od správcu
        "mailchat_strop": {t: bool(v) for t, v in _strop_nastrojov(conn, user_id).items()},   # Komunikácia v2 krok 3: strop od správcu (karta osoby)
    }


def _nastroje_volba(conn, user_id):
    from src.modules import komunikacia
    return komunikacia.nastroje_chatu(conn, user_id)["volba"]


def _strop_nastrojov(conn, user_id):
    from src.modules import komunikacia
    return komunikacia.strop_nastrojov(conn, user_id)


def drafts(conn, user_id=1):
    """v7 D1: Navrhnuté odpovede (status=draft) pre UI zoznam — mailCard-kompatibilný tvar."""
    rows = conn.execute("SELECT * FROM reply_drafts WHERE user_id=? AND status='draft' "
                        "ORDER BY created_ts DESC LIMIT 200", (user_id,)).fetchall()
    out = []
    for d in rows:
        try:
            n_att = len(json.loads(d["attach"])) if d["attach"] else 0
        except (ValueError, TypeError):
            n_att = 0
        e = conn.execute("SELECT rowid, from_name, from_addr FROM emails WHERE id=? AND user_id=?",
                         (d["email_id"], user_id)).fetchone()
        out.append({"id": d["id"], "email_rowid": (e["rowid"] if e else None),
                    "to_addr": d["to_addr"], "subject": d["subject"],
                    "snip": (d["body"] or "")[:200],
                    "orig_from": (e["from_name"] or e["from_addr"]) if e else "?",
                    "attach_count": n_att, "source": d["source"], "reason": d["reason"] or "",
                    "recipient_changed": bool(d["recipient_changed"]),
                    "time": _short_time(d["created_ts"]), "ts": d["created_ts"] or 0})
    return out


def build_data_js(conn, user_id=1):
    accts = accounts(conn, user_id)
    ml = mails(conn, accts, user_id)
    tk = tasks(conn, user_id)
    ev = events(conn, user_id)
    cs = cases(conn, user_id)
    st = settings_obj(conn, accts, user_id)
    dr = drafts(conn, user_id)
    batch_count = sum(1 for m in ml if m["confidence"] >= 0.9)
    from src.api import counts as _counts   # F1 (5. 11. 2026): jednotné počítadlá menu + USERS z tabuľky users
    parts = [
        Tx("/* AUTO-GENEROVANÉ z DB (V5 Fáza C) — nemeniť ručne. Schválené UI ostáva nezmenené. */"),
        f"const PRIORITY = {json.dumps(_priority(), ensure_ascii=False)};",
        f"const ACCOUNTS = {json.dumps(accts, ensure_ascii=False)};",
        f"const USERS = {json.dumps(_counts.users_map(conn, user_id), ensure_ascii=False)};",
        f"const MAILS = {json.dumps(ml, ensure_ascii=False)};",
        f"const COUNTS = {json.dumps(_counts.build(conn, ml, tk, cs, user_id), ensure_ascii=False)};",
        f"const BATCH_COUNT = {batch_count};",
        f"const TASKS = {json.dumps(tk, ensure_ascii=False)};",
        f"const EVENTS = {json.dumps(ev, ensure_ascii=False)};",
        f"const CASES = {json.dumps(cs, ensure_ascii=False)};",
        f"const DRAFTS = {json.dumps(dr, ensure_ascii=False)};",
        f"const SETTINGS = {json.dumps(st, ensure_ascii=False)};",
    ]
    return "\n".join(parts)


def mails_json(conn, user_id=1, folder=None):
    return mails(conn, accounts(conn, user_id), user_id, folder=folder)


def mail_detail(conn, rowid, user_id=1):
    """Plný detail jednej správy (vrátane tela) pre čítací modal. Vlastníctvo: rowid + user_id."""
    r = conn.execute(
        """SELECT rowid, id, raw_uid, body_fetched, attachments_fetched, attachment_count,
                  account_id, ai_category,
                  from_name, from_addr, domain, to_addr,
                  subject, snippet, body, date, ts, unread,
                  ai_verdict, ai_kind, ai_confidence, ai_analysis, folder, starred
           FROM emails WHERE rowid=? AND user_id=?""", (rowid, user_id)
    ).fetchone()
    if not r:
        return None
    atts = [{
        "id": a["id"],
        "filename": a["filename"] or Tx("príloha"),
        "mime_type": a["mime_type"] or "application/octet-stream",
        "size_bytes": a["size_bytes"] or 0,
        "is_inline": bool(a["is_inline"]),
        "is_image": prilohy_hlavicky.v_okne(a["mime_type"]),   # A12 (1. 12. 2026): náhľad len pre typy, ktoré služba podá v okne
        "url": f"/api/attachment/{a['id']}",
    } for a in db.get_attachments(conn, r["id"], user_id)]
    # Členstvo v sledovanom prípade (rovnaká logika ako v mails()) — pre tlačidlo Prípad v detaile.
    _cw = db.all_cases(conn, user_id)
    watched_emails = {c for c, rr in _cw.items() if rr["watched"] and not rr["blocked"] and (rr["kind"] or "domain") == "email"}
    watched_domains = {c for c, rr in _cw.items() if rr["watched"] and not rr["blocked"] and (rr["kind"] or "domain") == "domain"}
    _fa, _dm = r["from_addr"] or "", r["domain"] or ""
    _case = _fa if _fa in watched_emails else (_dm if _dm in watched_domains else None)
    from src.modules import relevance as _rel
    from src.modules import actions_drafts as _dr
    from src.modules import overenie_odosielatela as _oo
    return {
        "id": str(r["rowid"]),
        "msg_id": r["id"],
        "overenie": _oo.pre_obrazovku(conn, user_id, r["id"]),   # B1 (1. 12. 2026): pass | fail | chyba | None – značka pri odosielateľovi
        "relevance": _rel.for_email(conn, user_id, r["id"]),   # V6 F2
        "raw_uid": r["raw_uid"],
        "body_fetched": bool(r["body_fetched"]),
        "attachments_fetched": bool(r["attachments_fetched"]),
        "attachment_count": r["attachment_count"] or 0,
        "attachments": atts,
        "acct": r["account_id"],
        "priority": r["ai_category"] or "info",
        "from": r["from_name"] or r["from_addr"] or "?",
        "from_addr": r["from_addr"] or "",
        "domain": r["domain"] or "",
        "case": _case,
        "to": r["to_addr"] or "",
        "dom": "@" + (r["domain"] or ""),
        "subj": r["subject"] or Tx("(bez predmetu)"),
        "date": r["date"] or "",
        "time": _short_time(r["ts"]),
        "body": r["body"] or r["snippet"] or Tx("(prázdne telo)"),
        "unread": bool(r["unread"]),
        "ai_verdict": r["ai_verdict"] or "—",
        "ai_kind": r["ai_kind"] or "info",
        "confidence": round(r["ai_confidence"] or 0.0, 2),
        "ai_analysis": r["ai_analysis"] or "",
        "draft": _dr.open_draft_id(conn, user_id, r["id"]),   # 17. 11. 2026: id otvoreného návrhu odpovede alebo None (ako m.draft v zozname)
        "folder": r["folder"] if r["folder"] in ("archived", "trash") else "inbox",   # 25. 11. 2026: detail v Koši/Archíve → „Obnoviť do Doručených“
        "starred": bool(r["starred"]),
    }
