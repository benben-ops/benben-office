"""Telegram upozornenia na SLEDOVANÉ prípady (cases.watched=1) — riadené vyžadovanými akciami (case_actions).

Volané z pipeline (run._auto_analyze_cases) po fetch/sync. Fail-open: chyba Telegramu
sa len zaloguje, beh pošty nikdy nezastaví. Token sa NIKDY neloguje.

Tri druhy správ (model: docs/plans/case-actions-v1.md):
  (a) nová akčná akcia (reply/task/event) z AI analýzy → „📬 <prípad> … vyžaduje: …" + súhrn/odporúčanie,
  (b) pripomienka: otvorené akčné akcie staršie než notify.remind_hours → 1 súhrn na prípad max 1× za remind_hours,
  (c) informačný prípad (len read/none, alebo bez AI) → upozornenie iba pri novej NEPREČÍTANEJ správe, bez pripomienok.

Nastavenia (DB tabuľka settings, per user — rovnaký mechanizmus ako cases.auto_analyze):
  notify.enabled                1 = zapnuté (default 0)
  notify.telegram_chat_id       cieľový chat; prázdne → allowFrom[0] z access.json (len admin)
  notify.telegram_token_file    súbor s riadkom TELEGRAM_BOT_TOKEN=… (default ~/.claude/channels/telegram/.env)
  notify.remind_hours           interval pripomienok (default 24; 0 = vypnuté)
  notify.include_summary        1 = do správy pridať AI súhrn/odporúčanie (default 0 — len odosielateľ, predmet, ID, úroveň, prípad)
V6 F2: notify_case rozhoduje podľa notifikačnej matice (notify_matrix.recipients: udalosť new_mail_case|new_mail_watch
× roly usera × min_level voči mail_relevance) → zoznam (user, kanál, chat_id); dedup/remind mechanizmus ostáva.
V6 F3: príjemcovia = owner + case_followers; každé doručenie (telegram aj web) zapíše riadok audit_log
(actor=case, action=event:<event>, target=case_id) → feed udalostí prípadu v UI (GET /api/case/events).
  notify.last_ts.<case_id>      dedup (c): ts najnovšej správy, o ktorej už bolo upozornenie
  notify.last_action_id.<case_id>  dedup (a): najvyššie id akcie, o ktorej už bolo upozornenie
  notify.last_remind.<case_id>  dedup (b): čas poslednej pripomienky (ISO)
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

from src.store import db
from src.i18n import Txi, Tx_

TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
ACCESS_JSON = os.path.expanduser("~/.claude/channels/telegram/access.json")
TIMEOUT_SEC = 10
SUMMARY_MAX = 300
RECOMMENDATION_MAX = 200
PREVIEW_MAX = 3      # informačné: max. odosielateľov/predmetov v správe
ACTIONS_MAX = 5      # max. akcií vypísaných v jednej správe

STATE_LABEL = {   # mirror ui/app.js CASE_STATE
    "action_pending": Tx_("Akcia"), "task_active": Tx_("Úloha aktívna"), "awaiting_reply": Tx_("Čaká odpoveď"),
    "resolved": Tx_("Vyriešené"), "info": "Info",
}
KIND_LABEL = {"reply": Tx_("odpovedať"), "task": Tx_("úloha"), "event": Tx_("udalosť"), "read": Tx_("prečítať"), "none": "info"}
INFO_KINDS = ("read", "none")
REPLY_HINT = Tx_("Reakcia: UI → Prípady (Hotovo / Zamietnuť / Zmeniť na…) alebo v chate: hotovo #id · zamietni #id · zmeň #id na read")


def _nazov(tab, kluc, inak):
    """Názov z tabuľky v jazyku inštalácie (správa odchádza na Telegram); kód mimo tabuľky a „Info“ / „info“ ostávajú, ako sú."""
    return Txi(tab[kluc]) if kluc in tab and tab[kluc] not in ("Info", "info") else tab.get(kluc, inak)


# ── konfigurácia ─────────────────────────────────────────────────────────────
def enabled(conn, user_id=1):
    return db.get_setting(conn, "notify.enabled", user_id) == "1"


def _token(conn, user_id=1):
    path = os.path.expanduser(db.get_setting(conn, "notify.telegram_token_file", user_id) or "")
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line.startswith("TELEGRAM_BOT_TOKEN="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        return None
    return None


def _chat_id(conn, user_id=1):
    cid = (db.get_setting(conn, "notify.telegram_chat_id", user_id) or "").strip()
    if cid:
        return cid
    # fallback na allowlist Telegram kanála — LEN pre admina (cudzí user nesmie dostať adminov chat)
    r = conn.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
    if not r or r["role"] != "admin":
        return None
    try:
        with open(ACCESS_JSON) as f:
            allow = json.load(f).get("allowFrom") or []
        return str(allow[0]) if allow else None
    except (OSError, ValueError, IndexError):
        return None


# ── odoslanie ────────────────────────────────────────────────────────────────
def include_summary(conn, user_id=1):
    """V6 F5.6/F2: AI súhrn v Telegram správe len ak notify.include_summary=1 (default 0)."""
    return (db.get_setting(conn, "notify.include_summary", user_id) or "0") == "1"


def claude_buttons(conn, user_id=1):
    """2026-09-23: tlačidlá „Preskúmať <prípad>" pod správou (reply keyboard) — stlačenie pošle text ako správu usera,
    ktorú dostane Claude Code (rovnaký bot; plugin drží getUpdates). notify.claude_buttons = "1" zapína (predvolene vypnuté)."""
    return db.get_setting(conn, "notify.claude_buttons", user_id) == "1"


def _short_case(case_id):
    """Krátky popis prípadu na tlačidlo (mobil oreže dlhé texty): e-mail → časť pred @, doména → doména; max 18 znakov."""
    c = (case_id or "").strip(); c = c.split("@", 1)[0] if "@" in c else c
    return c[:18]


def open_notified_cases(conn, user_id=1, hours=48, limit=6):
    """Prípady s otvoreným upozornením: sledované prípady usera s čakajúcou akciou (reply/task/event) navrhnutou za posledných
    `hours` hodín, najnovšie prvé. → [case_id]. 30. 9. 2026: podklad pre kumulatívnu klávesnicu (tlačidlá pre VŠETKY
    otvorené upozornenia, nie len posledné)."""
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    try:
        rows = conn.execute(
            "SELECT a.case_id, MAX(a.proposed_at) t FROM case_actions a JOIN cases c ON c.user_id=a.user_id AND c.id=a.case_id "
            "WHERE a.user_id=? AND a.status='pending' AND a.kind IN ('reply','task','event') AND c.watched=1 AND c.blocked=0 "
            "AND COALESCE(a.proposed_at,'') >= ? GROUP BY a.case_id ORDER BY t DESC LIMIT ?", (user_id, since, limit)).fetchall()
        return [r[0] for r in rows]
    except Exception:   # noqa: BLE001 — chýbajúca tabuľka/stĺpec (staré DB, testy) → len aktuálny prípad
        return []


QUESTION_KEY, QUESTION_TTL = "notify.claude_question", 6 * 3600


def claude_question_rows(conn, user_id=1):
    """Riadky tlačidiel otvorenej otázky Claude (centrala/skripty/tg_ask.py zapíše settings notify.claude_question =
    JSON {"buttons": [...], "ts": epoch}). Platí QUESTION_TTL; každá notifikácia v6 ich pridá navrch svojej klávesnice,
    aby upozornenie prípadu neprepísalo tlačidlá odpovede (30. 9. 2026: user nevidel tlačidlo „ok reštart")."""
    import json as _json, time as _time
    try:
        raw = db.get_setting(conn, QUESTION_KEY, user_id)
        if not raw:
            return []
        q = _json.loads(raw)
        if _time.time() - float(q.get("ts") or 0) > QUESTION_TTL:
            return []
        btn = [str(b)[:60] for b in (q.get("buttons") or []) if str(b).strip()][:8]
        per = 2 if len(btn) > 2 else max(1, len(btn))
        return [[{"text": b} for b in btn[i:i + per]] for i in range(0, len(btn), per)]
    except Exception:  # noqa: BLE001
        return []


def claude_keyboard(case_id, conn=None, user_id=1):
    """ReplyKeyboardMarkup pre Claude Code (rovnaký bot, plugin drží getUpdates; stlačenie pošle text ako správu usera).
    Do 30. 9. 2026: jednorazová klávesnica len pre aktuálny prípad → Telegram ukáže vždy len klávesnicu poslednej správy
    a po použití zmizne, k staršiemu upozorneniu sa user nevie vrátiť. Od 30. 9. 2026: KUMULATÍVNA a TRVALÁ klávesnica —
    riadok pre každý prípad s otvoreným upozornením (open_notified_cases, aktuálny prípad prvý), krátke popisky
    „🔎 <prípad>" (preskúmať) a „✍️ <prípad>" (preskúmať s inštrukciou) + „📋 Otvorené upozornenia" (Claude vypíše, čo čaká).
    Bez conn (staré volania/testy) = len aktuálny prípad. Docs: docs/CLAUDE-SIGNAL.md."""
    # 12. 10. 2026 (Bohuslav, TG): „✍️ s inštrukciou" sa nepoužívalo a zaberalo miesto → len „🔎 <prípad>" pre posledné otvorené
    # prípady (2 na riadok, max 4) + „📋 Všetky otvorené prípady" (Claude vypíše všetky s čakajúcimi akciami). Inštrukciu stačí napísať
    # za 🔎 ako ďalšiu správu (CLAUDE-SIGNAL.md).
    ids = [case_id] + [c for c in (open_notified_cases(conn, user_id, hours=14 * 24, limit=4) if conn is not None else []) if c != case_id]   # 14 dní, max 4
    rows = claude_question_rows(conn, user_id) if conn is not None else []   # 30. 9. 2026: otvorená otázka Claude (tg_ask.py) ostáva navrchu
    btn = [{"text": f"🔎 {_short_case(c)}"} for c in ids[:4]]
    rows += [btn[i:i + 2] for i in range(0, len(btn), 2)]
    rows.append([{"text": Txi("📋 Všetky otvorené prípady")}])
    return {"keyboard": rows, "one_time_keyboard": False, "resize_keyboard": True,
            "input_field_placeholder": Txi("preskúmaj {case_id}: čo s tým…", case_id=case_id)}


def send_telegram(text, user_id=1, conn=None, chat_id=None, reply_markup=None, parse_mode=None):
    """Pošle správu cez Bot API. True = doručené Telegramu. Fail-open: chyba → log + False.
    chat_id: explicitný cieľ (F2 matica); None → notify.telegram_chat_id usera / allowFrom (len admin).
    reply_markup: dict (napr. claude_keyboard(case_id)) → JSON do parametra reply_markup (2026-09-23).
    parse_mode: None = čistý text (všetky existujúce volania); "HTML" = ranný súhrn (F1, 6. 11. 2026, reports.py)."""
    own = conn is None
    if own:
        conn = db.get_conn()
    try:
        token = _token(conn, user_id)
        chat_id = chat_id or _chat_id(conn, user_id)
        if chat_id and str(chat_id) != str(_chat_id(conn, 1) or ""):   # F1 firewall (11. 11. 2026): iný než admin chat → skupiny INTERNE/AUTO
            from src.modules import comm_firewall
            fw = comm_firewall.check(conn, "system", "tg", chat_id, action="notify_admin")
            if not fw["allowed"]:
                print(f"⚠️ notify: firewall zamietol chat {chat_id}: {fw['reason']}")
                return False
    finally:
        if own:
            conn.close()
    if not token:
        print("⚠️ notify: chýba TELEGRAM_BOT_TOKEN (notify.telegram_token_file)")
        return False
    if not chat_id:
        print("⚠️ notify: chýba chat_id (notify.telegram_chat_id / access.json allowFrom)")
        return False
    params = {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": "true"}
    if parse_mode:
        params["parse_mode"] = parse_mode
    if reply_markup:
        params["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(TELEGRAM_API.format(token=token), data=data)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
            body = json.loads(resp.read().decode() or "{}")
        if body.get("ok"):
            return True
        print(f"⚠️ notify: Telegram odpoveď nie ok: {str(body.get('description', ''))[:120]}")
        return False
    except urllib.error.HTTPError as e:
        print(f"⚠️ notify: Telegram HTTP {e.code}")
        return False
    except Exception as e:  # URLError/timeout/socket — text môže obsahovať URL → token maskujeme
        print(f"⚠️ notify: {type(e).__name__}: {str(e).replace(token, '***')[:160]}")
        return False


# ── výber prípadov s neohlásenou poštou ──────────────────────────────────────
def _dedup_key(case_id):
    return f"notify.last_ts.{case_id}"


def _action_key(case_id):
    return f"notify.last_action_id.{case_id}"


def _remind_key(case_id):
    return f"notify.last_remind.{case_id}"


def pending_cases(conn, user_id=1):
    """Sledované prípady usera s poštou novšou ako max(last_analyzed_ts, notify.last_ts.<id>).
    NEZÁVISLÉ od cases.auto_analyze. {case_id: {kind, n_new, n_unread, newest_ts, preview[]}}"""
    from src.modules import cases as cases_mod
    out = {}
    for cid, cr in db.all_cases(conn, user_id).items():
        if not cr["watched"] or cr["blocked"]:
            continue
        kind = cr["kind"] or "domain"
        m = cases_mod._case_match(kind)
        wm = max(cr["last_analyzed_ts"] or 0, int(db.get_setting(conn, _dedup_key(cid), user_id) or 0))
        rows = conn.execute(
            f"SELECT id, from_name, from_addr, subject, ts, unread, ai_category FROM emails "
            f"WHERE {m} AND COALESCE(folder,'')!='archived' AND user_id=? AND ts>? ORDER BY ts DESC",
            (cid, user_id, wm)).fetchall()
        if not rows:
            continue
        unread = [r for r in rows if r["unread"]]
        out[cid] = {
            "kind": kind, "n_new": len(rows), "n_unread": len(unread),
            "newest_ts": max((r["ts"] or 0) for r in rows),
            "email_ids": [r["id"] for r in rows],                                   # F2: pre mail_relevance
            "ai_levels": [r["ai_category"] for r in rows],                          # F2: fallback úrovne

            "preview": [f"{(r['from_name'] or r['from_addr'] or '?')[:40]}: {(r['subject'] or Txi('(bez predmetu)'))[:60]}"
                        for r in (unread or rows)[:PREVIEW_MAX]],
        }
    return out


def _plural(n):
    if n == 1:
        return Txi("1 nová správa")
    if 2 <= n <= 4:
        return Txi("{n} nové správy", n=n)
    return Txi("{n} nových správ", n=n)


def _plural_actions(n):
    if n == 1:
        return Txi("1 akciu")
    if 2 <= n <= 4:
        return Txi("{n} akcie", n=n)
    return Txi("{n} akcií", n=n)


def _clip(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def _action_lines(conn, user_id, rows, limit=ACTIONS_MAX):
    """Riadky „• #id druh — predmet (odosielateľ)" pre zoznam akcií (max limit + „… a ďalších N")."""
    lines = []
    for a in rows[:limit]:
        label = _nazov(KIND_LABEL, a["kind"], a["kind"])
        if a["email_id"]:
            e = conn.execute("SELECT subject, from_name, from_addr FROM emails WHERE id=? AND user_id=?",
                             (a["email_id"], user_id)).fetchone()
            what = (f"{_clip(e['subject'] or Txi('(bez predmetu)'), 60)} ({_clip(e['from_name'] or e['from_addr'] or '?', 30)})"
                    if e else Txi("(správa nenájdená)"))
        else:
            what = _clip(a["note"] or Txi("odporúčanie prípadu"), 90)
        lines.append(f"• #{a['id']} {label} — {what}")
    if len(rows) > limit:
        lines.append(Txi("… a ďalších {len(rows) - limit}", **{"len(rows) - limit": len(rows) - limit}))
    return lines


def _open_actions(conn, user_id, case_id):
    return db.list_case_actions(conn, user_id, case_id, db.CASE_ACTION_OPEN)


def build_case_message(conn, user_id, case_id, info, analysis=None):
    """Zostaví text správy (a)/(c) alebo None ak sa nemá nič poslať. Vracia (text, new_action_ids).
    Čistá funkcia (bez odoslania, bez zápisu) — použiteľná na dry-run."""
    from src.modules import cases as cases_mod
    state = _nazov(STATE_LABEL, cases_mod.compute_case_state(conn, case_id, info["kind"], user_id), "Info")
    last_id = int(db.get_setting(conn, _action_key(case_id), user_id) or 0)
    new_actions = [a for a in _open_actions(conn, user_id, case_id) if a["id"] > last_id]
    new_ids = [a["id"] for a in new_actions]
    actionable = [a for a in new_actions if a["kind"] not in INFO_KINDS]
    res = (analysis or {}).get("result") or {}
    if not include_summary(conn, user_id):   # V6: bez AI súhrnu tela (len odosielateľ, predmet, ID, úroveň, prípad)
        res = {}
    lvl = Txi(" · úroveň {1}", **{"1": info['level']}) if info.get("level") else ""
    if actionable:   # (a) nová vyžadovaná akcia
        head = (Txi("📬 {case_id} ({1}): {2} · vyžaduje {_plural_actions(len(actionable))} · stav {state}{lvl}", case_id=case_id, state=state, lvl=lvl, **{"1": info['kind'], "2": _plural(info['n_new']), "_plural_actions(len(actionable))": _plural_actions(len(actionable))}))
        lines = [head] + _action_lines(conn, user_id, actionable)
        if res.get("summary"):
            lines.append(Txi("Súhrn: ") + _clip(res.get("summary"), SUMMARY_MAX))
        if res.get("recommendation"):
            lines.append(Txi("Odporúčanie: ") + _clip(res.get("recommendation"), RECOMMENDATION_MAX))
        lines.append(Txi(REPLY_HINT))
        return "\n".join(lines), new_ids
    # (c) informačný prípad — len pri novej NEPREČÍTANEJ správe, bez pripomienok
    if not info.get("n_unread"):
        return None, new_ids
    head = Txi("📬 {case_id} ({1}): {2} · informačné (stačí prečítať) · stav {state}{lvl}", case_id=case_id, state=state, lvl=lvl, **{"1": info['kind'], "2": _plural(info['n_new'])})
    lines = [head] + ["• " + p for p in info["preview"]]
    if info["n_unread"] > PREVIEW_MAX:
        lines.append(Txi("… a ďalších {1} neprečítaných", **{"1": info['n_unread'] - PREVIEW_MAX}))
    if res.get("summary"):
        lines.append(Txi("Súhrn: ") + _clip(res.get("summary"), SUMMARY_MAX))
    return "\n".join(lines), new_ids


def case_event_and_levels(conn, user_id, case_id, info):
    """F2: (event, level, {role_id: level}) pre prípad. event = new_mail_watch ak policy odosielateľa je `watch`,
    inak new_mail_case. Úrovne z mail_relevance nových správ; bez relevancie → ai_category (netriagované = act)."""
    from src.modules import policy, relevance
    kind = info.get("kind") or "domain"
    if kind == "email":
        verdict = policy.resolve(conn, user_id, case_id, None, policy.user_roles(conn, user_id))[0]
    else:
        verdict = policy.resolve(conn, user_id, None, case_id, policy.user_roles(conn, user_id))[0]
    event = "new_mail_watch" if verdict == "watch" else "new_mail_case"
    per_role = relevance.levels_for_emails(conn, user_id, info.get("email_ids") or [])
    if per_role:
        level = relevance.max_level(per_role.values(), "info")
    else:
        level = relevance.max_level([(l or "act") for l in (info.get("ai_levels") or [])], "act")
    if kind == "email":
        # 28. 9. 2026: sledovaný prípad = konkrétna osoba (Helka, Lidka…) → každá nová správa aspoň 'act',
        # aby ju AI triáž ('info') potichu nezahodila pod min_level rolí. Domény (shoptet.sk…) ostávajú filtrované.
        if not relevance.at_least(level, "act"):
            level = "act"
        per_role = {r: (l if relevance.at_least(l, "act") else "act") for r, l in per_role.items()}
        owner = conn.execute("SELECT owner_role_id FROM cases WHERE user_id=? AND id=?", (user_id, case_id)).fetchone()
        if per_role and owner and owner["owner_role_id"] and owner["owner_role_id"] not in per_role:
            per_role[owner["owner_role_id"]] = "act"
    return event, level, per_role


def notify_case(user_id, case_id, info, analysis=None):
    """Pošle JEDNU správu za prípad ((a) alebo (c)) a zapíše dedup kľúče. analysis = návrat analyze_case()
    alebo None (bez AI). Vracia True ak bolo odoslané."""
    conn = db.get_conn()
    try:
        if not enabled(conn, user_id):
            return False
        if analysis is not None and not (analysis.get("ok") and not analysis.get("cached")
                                         and analysis.get("analyzed", 0) > 0):
            return False   # AI nič nové nerozobrala (alebo zlyhala) → nechať na ďalší beh
        event, level, per_role = case_event_and_levels(conn, user_id, case_id, info)
        info = dict(info, level=level)
        text, new_ids = build_case_message(conn, user_id, case_id, info, analysis)
        if text is None:
            if new_ids:   # len informačné akcie bez neprečítanej pošty → ohlásené implicitne (neposielať neskôr)
                db.set_settings(conn, {_action_key(case_id): str(max(new_ids))}, user_id)
            return False
        from src.modules import spravca
        text += spravca.riadok_detail(case_id)   # plán detail prípadu v1 (12. 10. 2026): odkaz na detail; adresa z nastavení inštalácie
        from src.modules import notify_matrix, cases_v6, case_auto
        rcpts = notify_matrix.recipients(conn, event, level, per_role,
                                         user_ids=cases_v6.notify_user_ids(conn, case_id, user_id))   # F3: owner + followers
        auto = case_auto.is_auto(conn, case_id, user_id)   # F9 (5. 10. 2026): auto prípad → prefix „🤖 Auto:" pre centrálu + vypínač
        if auto:   # A11 (1. 12. 2026): nová pošta len od automatov → znamenie Auto nevzniká (správca dostane bežné upozornenie)
            from src.modules import automaty
            auto = not automaty.vsetky(conn, user_id, info.get("email_ids"))
        if auto:
            text = case_auto.signal_text(case_id, text, conn, user_id); case_auto.mark_pending(conn, case_id, user_id)   # K1: + riadok osoby
        sent = False
        for uid, channel, chat_id in rcpts:
            cases_v6.record_web_event(conn, uid, case_id, event, text)   # F3: kanál web = feed „Udalosti" v Prípadoch
            if channel == "telegram":
                kw = {"reply_markup": case_auto.keyboard(case_id) if auto else claude_keyboard(case_id, conn, uid)} if claude_buttons(conn, uid) else {}   # bez tlačidiel = pôvodné volanie (testy s fake send)
                sent = send_telegram(text, uid, conn, chat_id=chat_id, **kw) or sent
            else:
                sent = True   # web doručené (feed) → dedup ako pri odoslaní, inak by sa udalosť opakovala každý beh
        conn.commit()
        if not rcpts:   # matica: žiadna rola usera nedosiahla min_level → ohlásené implicitne (dedup ako pri odoslaní)
            print(f"  · notify {case_id} (user {user_id}): {event} úroveň {level} pod min_level rolí — neposlané")
            sent = True
        if sent:
            upd = {_dedup_key(case_id): str(info["newest_ts"])}
            if new_ids:
                upd[_action_key(case_id)] = str(max(new_ids))
            db.set_settings(conn, upd, user_id)
        return sent
    finally:
        conn.close()


# ── (b) pripomienky otvorených akčných akcií ─────────────────────────────────
def _parse_iso(s):
    try:
        d = datetime.fromisoformat(str(s))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def due_reminders(conn, user_id=1, now=None):
    """Prípady, ktorým treba poslať pripomienku: {case_id: {kind, actions[], oldest_h}}.
    Podmienky: otvorená reply/task/event staršia než remind_hours A posledná pripomienka staršia než remind_hours."""
    now = now or datetime.now(timezone.utc)
    hours = float(db.get_setting(conn, "notify.remind_hours", user_id) or 0)
    if hours <= 0:
        return {}
    out = {}
    for cid, cr in db.all_cases(conn, user_id).items():
        if not cr["watched"] or cr["blocked"] or cr["state"] == "resolved":
            continue
        rows = [a for a in _open_actions(conn, user_id, cid) if a["kind"] not in INFO_KINDS]
        if not rows:
            continue
        ages = [(now - (_parse_iso(a["proposed_at"]) or now)).total_seconds() / 3600 for a in rows]
        if max(ages) < hours:
            continue
        last = _parse_iso(db.get_setting(conn, _remind_key(cid), user_id))
        if last and (now - last).total_seconds() / 3600 < hours:
            continue
        out[cid] = {"kind": cr["kind"] or "domain", "actions": rows, "oldest_h": max(ages)}
    return out


def build_reminder(conn, user_id, case_id, item):
    from src.modules import cases as cases_mod
    state = _nazov(STATE_LABEL, cases_mod.compute_case_state(conn, case_id, item["kind"], user_id), "Info")
    h = item["oldest_h"]
    age = f"{int(h // 24)} d" if h >= 48 else f"{int(h)} h"
    head = (Txi("⏰ Pripomienka {case_id} ({1}): {2} otvorených akcií · najstaršia {age} · stav {state}", case_id=case_id, age=age, state=state, **{"1": item['kind'], "2": len(item['actions'])}))
    return "\n".join([head] + _action_lines(conn, user_id, item["actions"]) + [Txi(REPLY_HINT)])


def remind_cases(user_id=1):
    """Pošle pripomienky (b) — jedna súhrnná správa na prípad, max 1× za remind_hours. Vracia počet odoslaných."""
    conn = db.get_conn()
    try:
        if not enabled(conn, user_id):
            return 0
        sent = 0
        for cid, item in due_reminders(conn, user_id).items():
            kw = {"reply_markup": claude_keyboard(cid, conn, user_id)} if claude_buttons(conn, user_id) else {}
            if send_telegram(build_reminder(conn, user_id, cid, item), user_id, conn, **kw):
                db.set_settings(conn, {_remind_key(cid): datetime.now(timezone.utc).isoformat()}, user_id)
                sent += 1
        return sent
    finally:
        conn.close()
