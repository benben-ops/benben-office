"""F5b (5. 11. 2026, plán plans/plan-skupiny-automatika-v1-2026-11-05.md §3 a, §6 F5b; §7 Q4 = heuristika v1 bez AI volania):
odporúčanie pre skupinu z histórie rozhodnutí používateľa.

Odporúčanie je NÁVRH (AI/heuristika len navrhuje) — pravidlom sa stane až klikom používateľa (karta Automatika skupiny, režim Náhľad).
Nikdy nič nevykoná, nemení maily ani automatiku; zapisuje len vlastnú cache (tabuľka group_suggestions, add-only, lazy CREATE).

  stats(conn, uid, group)        čísla za WINDOW_DAYS nad mailmi skupiny (všetky priečinky): podiel prečítané / archív / kôš / hotovo /
                                 odpoveď + akcie (reply, forward, úloha, udalosť), priemerný čas do „prečítané", otvorené (Treba odpovedať ∪
                                 Čaká sa), otvorené akcie prípadu, policy odosielateľov, prílohy, verdikty AI do/wait, vek posledného mailu.
                                 Vlastné rozhodnutia automatík (group_auto, auto_wait) sa NEpočítajú ako rozhodnutia používateľa.
  suggest(conn, uid, group)      → {sentence, action, action2, after_days, scope, exceptions, confidence 0–1, reasons[], sample_n, …}
                                 pravidlá vysvetliteľné (každý dôvod = veta s číslom), konzervatívne: policy case / watch, odpovede alebo
                                 otvorené akcie prípadu > 10 %, otvorené maily > 10 %, málo histórie → „žiadna automatika".
  get(conn, uid, gid, force)     cache 24 h + stav dismissed (30 d, kým sa odporúčanie nezmení) / accepted.
  set_state(conn, uid, gid, op)  dismiss | accept | refresh (audit group_suggest_<op>).
  AI veta (v2): prepínač settings groups.suggest_ai (predvolene "0") — zatiaľ BEZ implementácie, len miesto v kóde (ai_sentence).
"""
import calendar
import json
import time

from src.store import db
from src.modules import groups
from src.modules.groups_auto import DEFAULT_EXCEPTIONS, LABEL, nazvy
from src.i18n import Tx, Txi, jazyk_instalacie, percent, v_jazyku

WINDOW_DAYS = 180
MIN_SAMPLES = 5            # menej rozhodnutí používateľa = „málo histórie" (žiadna automatika)
FULL_SAMPLES = 20          # istota = dominancia × min(1, vzorky / 20)   (vzor policy_metrics.MIN_SAMPLES)
DOMINANT = 0.60            # podiel jednej akcie, od ktorého ju odporúčame
STRONG = 0.90              # podiel, od ktorého odporúčame aj existujúce maily (scope all) / druhú akciu
MAX_REPLY_SHARE = 0.10     # odpovede + akcie prípadu nad 10 % mailov → žiadna automatika
MAX_OPEN_SHARE = 0.10      # otvorené (Treba odpovedať ∪ Čaká sa) nad 10 % → žiadna automatika
ARCHIVE_AFTER_DAYS = 3
DELETE_AFTER_DAYS = 7      # §7 Q5: kôš po 7 dňoch
CACHE_SEC = 24 * 3600
DISMISS_DAYS = 30
REPLY_TYPES = ("reply", "send_reply", "forward", "create_task", "create_event")
SETTING_AI = "groups.suggest_ai"      # "1" = v2: jedna veta z AI engine per skupina (zatiaľ neimplementované, viď ai_sentence)
STATES = ("dismiss", "accept", "refresh")
ACTOR = "ui"

SCHEMA = """CREATE TABLE IF NOT EXISTS group_suggestions (   -- F5b: cache odporúčania per skupina (nikdy nič nevykonáva)
    group_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, computed_at INTEGER, result TEXT,
    state TEXT, state_at INTEGER, state_sig TEXT)"""


def ensure(conn):
    """Lazy založenie tabuľky (jeden CREATE cez execute — executescript by commitol otvorenú transakciu volajúceho)."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='group_suggestions'").fetchone() is None:
        conn.execute(SCHEMA)


def _pct(a, b):
    return (a / b) if b else 0.0


def _fmt_pct(x):
    with v_jazyku(jazyk_instalacie()):      # krok 4d (23. 11. 2026): percentá idú do uloženého textu návrhu → formát jazyka inštalácie („85 %“ / „85%“)
        return percent(round(x * 100))


# ── štatistika ───────────────────────────────────────────────────────────────
def stats(conn, user_id, g, now=None, window_days=WINDOW_DAYS):
    """Čísla za okno nad mailmi skupiny (všetky priečinky — archív/kôš sú výsledkom rozhodnutí). Nič nezapisuje."""
    from src.modules import actions_done, policy
    now = int(now or time.time())
    since = now - int(window_days) * 86400
    rx = groups._compile(g["rules"])
    rows = [m for m in conn.execute(
        """SELECT rowid, id, from_addr, domain, subject, account_id, ai_kind, ai_category, has_attachment, unread, ts, starred, folder
           FROM emails WHERE user_id=? AND COALESCE(ts,0)>=?""", (user_id, since)) if groups.match(g["rules"], m, rx)]
    ids = {m["id"] for m in rows}
    n = len(rows)
    s = {"n": n, "window_days": int(window_days), "now": now, "decided": 0, "read": 0, "archive": 0, "delete": 0, "done": 0, "reply": 0,
         "unread_manual": 0, "flag": 0, "open": 0, "open_case": 0, "do_wait": 0, "attachment": 0, "starred": 0, "inbox": 0, "unread": 0,
         "last_ts": 0, "age_days": None, "hours_to_read": None, "senders": 0, "policy": {}, "mails_case": 0, "mails_watch": 0}
    if not n:
        return s
    since_iso = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(since))
    per = {}       # email_id → set(type)
    deltas = []
    by_ts = {m["id"]: (m["ts"] or 0) for m in rows}
    for r in conn.execute("SELECT email_id, type, payload, recorded_at FROM decisions WHERE user_id=? AND recorded_at>=? ORDER BY recorded_at, rowid",
                          (user_id, since_iso)):
        eid = r["email_id"]
        if eid not in ids or r["type"] == "group_auto":
            continue
        src = ""
        if r["payload"]:
            try:
                src = str((json.loads(r["payload"]) or {}).get("source") or "")
            except (ValueError, TypeError):
                src = ""
        if src.startswith(("group_auto", "auto_wait")):
            continue                                   # rozhodnutia automatík nie sú rozhodnutia používateľa
        t = r["type"]
        per.setdefault(eid, {"types": set(), "last_rw": None})
        per[eid]["types"].add(t)
        if t in ("mark_read", "mark_unread"):
            per[eid]["last_rw"] = t
        if t == "mark_read" and r["recorded_at"]:
            try:
                rec = calendar.timegm(time.strptime(r["recorded_at"][:19], "%Y-%m-%dT%H:%M:%S"))   # recorded_at = UTC ISO
                if by_ts.get(eid):
                    deltas.append(max(0.0, (rec - by_ts[eid]) / 3600.0))
            except (ValueError, OverflowError):
                pass
    s["decided"] = len(per)
    for eid, p in per.items():
        ty = p["types"]
        s["read"] += 1 if "mark_read" in ty else 0
        s["archive"] += 1 if "archive" in ty else 0
        s["delete"] += 1 if "delete" in ty else 0
        s["done"] += 1 if "done" in ty and "undone" not in ty else 0
        s["reply"] += 1 if ty & set(REPLY_TYPES) else 0
        s["flag"] += 1 if "flag" in ty else 0
        s["unread_manual"] += 1 if p["last_rw"] == "mark_unread" else 0
    if deltas:
        s["hours_to_read"] = round(sum(deltas) / len(deltas), 1)
    handled = actions_done.handled_map(conn, user_id)
    replied = {r[0] for r in conn.execute("SELECT DISTINCT email_id FROM decisions WHERE user_id=? AND type='reply'", (user_id,))}
    open_case = {r[0] for r in conn.execute(
        "SELECT DISTINCT email_id FROM case_actions WHERE user_id=? AND status IN ('pending','accepted','modified') AND email_id IS NOT NULL", (user_id,))}
    senders = {}
    for m in rows:
        inbox = (m["folder"] or "") not in ("archived", "trash")
        s["inbox"] += 1 if inbox else 0
        s["unread"] += 1 if (inbox and m["unread"]) else 0
        s["attachment"] += 1 if m["has_attachment"] else 0
        s["starred"] += 1 if m["starred"] else 0
        s["do_wait"] += 1 if m["ai_kind"] in ("do", "wait") else 0
        s["open_case"] += 1 if m["id"] in open_case else 0
        is_open = inbox and ((m["ai_kind"] == "do" and (m["ai_category"] or "info") not in ("info", "noise") and m["id"] not in handled
                              and m["id"] not in replied) or (m["ai_kind"] == "wait" and m["id"] not in handled))
        s["open"] += 1 if is_open else 0
        s["last_ts"] = max(s["last_ts"], m["ts"] or 0)
        k = (m["from_addr"] or "").lower()
        if k:
            senders.setdefault(k, [m["domain"] or "", 0])[1] += 1
    s["senders"] = len(senders)
    for fa, (dom, cnt) in sorted(senders.items(), key=lambda x: -x[1][1])[:20]:
        try:
            v = policy.resolve(conn, user_id, fa, dom)[0]
        except Exception:
            v = None
        s["policy"][v or "none"] = s["policy"].get(v or "none", 0) + 1
        if v == "case":
            s["mails_case"] += cnt
        elif v == "watch":
            s["mails_watch"] += cnt
    s["age_days"] = round((now - s["last_ts"]) / 86400) if s["last_ts"] else None
    return s


# ── heuristika ───────────────────────────────────────────────────────────────
def _none(sentence, reasons, s, confidence=1.0):
    return {"action": None, "action2": None, "after_days": 0, "scope": "new", "exceptions": dict(DEFAULT_EXCEPTIONS, keywords=[]),
            "confidence": round(confidence, 2), "reasons": reasons, "sample_n": s["decided"], "n": s["n"], "sentence": sentence}


def decide(s):
    """Pravidlá nad stats → odporúčanie (bez DB). Každý dôvod = veta s číslom; konzervatívne."""
    n = s["n"]
    if not n:
        return _none(Txi("Žiadna automatika — skupina nemá za {1} dní žiadne maily.", **{"1": s['window_days']}), [Txi("Mailov za {1} dní: 0.", **{"1": s['window_days']})], s)
    p_read, p_arch, p_del, p_done = _pct(s["read"], n), _pct(s["archive"], n), _pct(s["delete"], n), _pct(s["done"], n)
    p_reply, p_open = _pct(s["reply"] + s["open_case"], n), _pct(s["open"], n)
    base = [Txi("Za {1} dní {n} mailov, rozhodnutia používateľa nad {2} z nich ({3}).", n=n, **{"1": s['window_days'], "2": s['decided'], "3": _fmt_pct(_pct(s['decided'], n))})]
    if s["mails_case"]:
        return _none(Txi("Žiadna automatika — {1} mailov je od odosielateľov s policy Prípad (brzda vždy).", **{"1": s['mails_case']}),
                     base + [Txi("Odosielateľov s policy Prípad: {1} ({2} mailov) — automatika skupiny ich nikdy nespracuje.", **{"1": s['policy'].get('case', 0), "2": s['mails_case']})], s)
    if s["mails_watch"]:
        return _none(Txi("Žiadna automatika — {1} mailov je od odosielateľov s policy Sledovať.", **{"1": s['mails_watch']}),
                     base + [Txi("Odosielateľov s policy Sledovať: {1} ({2} mailov) — výnimka „policy Sledovať“ je predvolene zapnutá; automatiku nastav ručne až po jej zvážení.", **{"1": s['policy'].get('watch', 0), "2": s['mails_watch']})], s)
    if p_reply > MAX_REPLY_SHARE:
        return _none(Txi("Žiadna automatika — na {1} mailov ({_fmt_pct(p_reply)}) si odpovedal alebo majú akciu prípadu; odporúčam vybavovať ručne a používať ✔ Hotovo.", **{"1": s['reply'] + s['open_case'], "_fmt_pct(p_reply)": _fmt_pct(p_reply)}),
                     base + [Txi("Odpovede / úlohy / akcie prípadu: {1} mailov ({_fmt_pct(p_reply)}) > {_fmt_pct(MAX_REPLY_SHARE)}.", **{"1": s['reply'] + s['open_case'], "_fmt_pct(p_reply)": _fmt_pct(p_reply), "_fmt_pct(MAX_REPLY_SHARE)": _fmt_pct(MAX_REPLY_SHARE)})], s)
    if p_open > MAX_OPEN_SHARE:
        return _none(Txi("Žiadna automatika — {1} mailov vyžaduje odpoveď alebo čaká na reakciu; odporúčam vybavovať ručne a používať ✔ Hotovo.", **{"1": s['open']}),
                     base + [Txi("Otvorené (Treba odpovedať ∪ Čaká sa): {1} mailov ({_fmt_pct(p_open)}) > {_fmt_pct(MAX_OPEN_SHARE)}.", **{"1": s['open'], "_fmt_pct(p_open)": _fmt_pct(p_open), "_fmt_pct(MAX_OPEN_SHARE)": _fmt_pct(MAX_OPEN_SHARE)})], s)
    if s["decided"] < MIN_SAMPLES:
        return _none(Txi("Žiadna automatika — málo histórie ({1} rozhodnutí, treba aspoň {MIN_SAMPLES}).", MIN_SAMPLES=MIN_SAMPLES, **{"1": s['decided']}),
                     base + [Txi("Rozhodnutí používateľa: {1} < {MIN_SAMPLES}.", MIN_SAMPLES=MIN_SAMPLES, **{"1": s['decided']})], s, confidence=0.0)
    reasons = list(base)
    reasons.append(Txi("Prečítané {1} ({_fmt_pct(p_read)}), archív {2} ({_fmt_pct(p_arch)}), kôš {3} ({_fmt_pct(p_del)}), ✔ Hotovo {4} ({_fmt_pct(p_done)}), odpovede / akcie {5} ({_fmt_pct(p_reply)}).", **{"1": s['read'], "_fmt_pct(p_read)": _fmt_pct(p_read), "2": s['archive'], "_fmt_pct(p_arch)": _fmt_pct(p_arch), "3": s['delete'], "_fmt_pct(p_del)": _fmt_pct(p_del), "4": s['done'], "_fmt_pct(p_done)": _fmt_pct(p_done), "5": s['reply'] + s['open_case'], "_fmt_pct(p_reply)": _fmt_pct(p_reply)}))
    if s["hours_to_read"] is not None:
        h = s["hours_to_read"]
        reasons.append(Txi("Priemerný čas do „prečítané“: {h} h.", h=h) if h < 48 else Txi("Priemerný čas do „prečítané“: {round(h / 24)} d.", **{"round(h / 24)": round(h / 24)}))
    p_att = _pct(s["attachment"], n)
    if p_att > 0.5:
        return _none(Txi("Žiadna automatika — {1} mailov ({_fmt_pct(p_att)}) má prílohu; výnimka „príloha“ by ich preskočila (doklady spracuj ručne).", **{"1": s['attachment'], "_fmt_pct(p_att)": _fmt_pct(p_att)}),
                     reasons + [Txi("S prílohou: {1} mailov ({_fmt_pct(p_att)}) > 50 %.", **{"1": s['attachment'], "_fmt_pct(p_att)": _fmt_pct(p_att)})], s)
    reasons.append(Txi("Otvorených {1}, s prílohou {2}, s hviezdičkou {3}, verdikt AI treba odpovedať / čaká sa {4}; posledný mail pred {5} d; odosielateľov {6} (policy: ", **{"1": s['open'], "2": s['attachment'], "3": s['starred'], "4": s['do_wait'], "5": s['age_days'], "6": s['senders']})
                   + ", ".join(f"{k} {v}" for k, v in s["policy"].items()) + ").")
    if s["unread_manual"]:
        reasons.append(Txi("Ručne označené ako neprečítané: {1} (výnimka ostáva zapnutá).", **{"1": s['unread_manual']}))
    out = {"action": None, "action2": None, "after_days": 0, "scope": "new", "exceptions": dict(DEFAULT_EXCEPTIONS, keywords=[]),
           "reasons": reasons, "sample_n": s["decided"], "n": n}
    dom = 0.0
    if p_del >= DOMINANT:
        out.update(action="mark_read", action2="delete", after_days=DELETE_AFTER_DAYS)
        dom = p_del
        reasons.append(Txi("Kôš pre {_fmt_pct(p_del)} mailov → prečítané hneď a po {DELETE_AFTER_DAYS} dňoch bez reakcie Kôš (len presun, vratné).", DELETE_AFTER_DAYS=DELETE_AFTER_DAYS, **{"_fmt_pct(p_del)": _fmt_pct(p_del)}))
    elif p_read >= DOMINANT:
        out.update(action="mark_read")
        dom = p_read
        if p_read >= STRONG and s["open"] == 0 and s["reply"] == 0 and (p_arch >= 0.3 or s["policy"].get("noise", 0) >= max(1, s["senders"] // 2)):
            out.update(action2="archive", after_days=ARCHIVE_AFTER_DAYS)
            reasons.append(Txi("Prečítané {_fmt_pct(p_read)}, 0 otvorených, 0 odpovedí", **{"_fmt_pct(p_read)": _fmt_pct(p_read)}) + (Txi(", archív {_fmt_pct(p_arch)}", **{"_fmt_pct(p_arch)": _fmt_pct(p_arch)}) if p_arch >= 0.3 else Txi(", policy šum"))
                           + Txi(" → aj archív po {ARCHIVE_AFTER_DAYS} dňoch bez reakcie.", ARCHIVE_AFTER_DAYS=ARCHIVE_AFTER_DAYS))
        else:
            reasons.append(Txi("Prečítané {_fmt_pct(p_read)} ≥ {_fmt_pct(DOMINANT)} → označiť ako prečítané.", **{"_fmt_pct(p_read)": _fmt_pct(p_read), "_fmt_pct(DOMINANT)": _fmt_pct(DOMINANT)}))
    elif p_done >= DOMINANT:
        out.update(action="done")
        dom = p_done
        reasons.append(Txi("✔ Hotovo {_fmt_pct(p_done)} ≥ {_fmt_pct(DOMINANT)} → označiť ako Hotovo.", **{"_fmt_pct(p_done)": _fmt_pct(p_done), "_fmt_pct(DOMINANT)": _fmt_pct(DOMINANT)}))
    else:
        reasons.append(Txi("Žiadna akcia nemá podiel ≥ {_fmt_pct(DOMINANT)} — história je nejednoznačná.", **{"_fmt_pct(DOMINANT)": _fmt_pct(DOMINANT)}))
        return _none(Txi("Žiadna automatika — história rozhodnutí je nejednoznačná (žiadna akcia nad 60 %)."), reasons, s, confidence=max(p_read, p_del, p_done))
    out["scope"] = "all" if (dom >= STRONG and s["inbox"]) else "new"
    out["confidence"] = round(dom * min(1.0, s["decided"] / FULL_SAMPLES), 2)
    if s["decided"] < FULL_SAMPLES:
        reasons.append(Txi("Vzoriek {1} < {FULL_SAMPLES} → istota znížená na {2}.", FULL_SAMPLES=FULL_SAMPLES, **{"1": s['decided'], "2": _fmt_pct(out['confidence'])}))
    if s["do_wait"] and _pct(s["do_wait"], n) > 0.3 and s["reply"] == 0:
        reasons.append(Txi("AI označila {1} mailov ({2}) ako treba odpovedať / čaká sa, ale bez jedinej odpovede — výnimka do/wait ostáva zapnutá, môžeš ju v karte vypnúť.", **{"1": s['do_wait'], "2": _fmt_pct(_pct(s['do_wait'], n))}))
    with v_jazyku(jazyk_instalacie()):      # krok 4d: veta sa ukladá (group_suggestions.result) → aj popis akcie v jazyku inštalácie
        veta = sentence_of(out)
    out["sentence"] = Txi("Odporúčam: ") + veta + Txi(" (istota {1}).", **{"1": _fmt_pct(out['confidence'])})
    return out


def sentence_of(r):
    if not r.get("action"):
        return Tx("žiadna automatika")
    txt = Tx(LABEL[r["action"]]) if r["action"] in LABEL else r["action"]
    if r.get("action2"):
        txt += Tx(" a po {1} dňoch bez reakcie {2}", **{"1": r['after_days'], "2": Tx(LABEL[r['action2']]) if r['action2'] in LABEL else r['action2']})
    txt += Tx(", aj existujúce maily") if r.get("scope") == "all" else Tx(", len nové maily")
    return txt


def ai_sentence(conn, user_id, g, result):
    """v2 (§7 Q4 druhá fáza): jedna veta z AI engine per skupina, cache 7 dní, len ak settings groups.suggest_ai = "1".
    ZATIAĽ NEIMPLEMENTOVANÉ — miesto v kóde; vracia None (žiadne AI volanie). AI aj tu len navrhuje."""
    return None


def suggest(conn, user_id, g, now=None):
    s = stats(conn, user_id, g, now=now)
    r = decide(s)
    r.update(group_id=g["id"], computed_at=int(now or time.time()), cached=False,
             stats={k: v for k, v in s.items() if k not in ("now",)}, ai=None)
    if str(db.get_setting(conn, SETTING_AI, user_id) or "0") == "1":
        r["ai"] = ai_sentence(conn, user_id, g, r)
    return r


# ── cache + stav ─────────────────────────────────────────────────────────────
def _sig(r):
    return f"{r.get('action')}|{r.get('action2')}|{r.get('after_days')}|{r.get('scope')}"


def _row(conn, user_id, gid):
    return conn.execute("SELECT * FROM group_suggestions WHERE group_id=? AND user_id=?", (str(gid), user_id)).fetchone()


def get(conn, user_id, gid, force=False, now=None):
    """Odporúčanie s cache 24 h. None = cudzia / neexistujúca skupina. Vracia dict (dismissed:True, until) ak je zamietnuté < 30 d
    a odporúčanie sa odvtedy nezmenilo. Zápis = len cache (commit robí volajúci)."""
    g = groups.get_group(conn, user_id, gid)
    if not g:
        return None
    ensure(conn)
    now = int(now or time.time())
    row = _row(conn, user_id, gid)
    r = None
    if row and not force and row["result"] and (now - int(row["computed_at"] or 0)) < CACHE_SEC:
        try:
            r = json.loads(row["result"])
            r["cached"] = True
        except (ValueError, TypeError):
            r = None
    if r is None:
        r = suggest(conn, user_id, g, now=now)
        conn.execute("""INSERT INTO group_suggestions(group_id, user_id, computed_at, result, state, state_at, state_sig) VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(group_id) DO UPDATE SET computed_at=excluded.computed_at, result=excluded.result""",
                     (str(gid), user_id, now, json.dumps(r, ensure_ascii=False), row["state"] if row else None,
                      row["state_at"] if row else None, row["state_sig"] if row else None))
        row = _row(conn, user_id, gid)
    r["state"] = row["state"]
    r["state_at"] = row["state_at"]
    if row["state"] == "dismiss" and (now - int(row["state_at"] or 0)) < DISMISS_DAYS * 86400 and row["state_sig"] == _sig(r):
        r["dismissed"] = True
        r["until"] = int(row["state_at"]) + DISMISS_DAYS * 86400
    else:
        r["dismissed"] = False
    return r


def set_state(conn, user_id, gid, op, now=None):
    """dismiss (skryť 30 d, kým sa odporúčanie nezmení) | accept (záznam) | refresh (prepočítať). Audit group_suggest_<op>."""
    if op not in STATES:
        raise ValueError(Tx("neznáma operácia: {op}", op=op))
    g = groups.get_group(conn, user_id, gid)
    if not g:
        return None
    now = int(now or time.time())
    r = get(conn, user_id, gid, force=(op == "refresh"), now=now)
    if op != "refresh":
        conn.execute("UPDATE group_suggestions SET state=?, state_at=?, state_sig=? WHERE group_id=? AND user_id=?",
                     (op, now, _sig(r), str(gid), user_id))
        r = get(conn, user_id, gid, now=now)
    from src.modules import audit
    audit.log(conn, user_id, ACTOR, f"group_suggest_{op}", str(gid), None, ok=True, detail=f"{_sig(r)} conf={r.get('confidence')}")
    return r
