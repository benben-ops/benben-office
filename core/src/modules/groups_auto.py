"""F5a + F5c (5. 11. 2026, plán plans/plan-skupiny-automatika-v1-2026-11-05.md §3 b–e, §4, §6; odpovede §7 = prvá možnosť):
celá skupina klikom a automatika skupiny.

Automatika skupiny = PRAVIDLO POUŽÍVATEĽA (nie AI): režim off | preview | on per skupina, zapína ho používateľ výslovne
(predvolene všetko off → bez zapnutia sa nikdy nič nevykoná). Skupina (groups.py) ostáva pohľadom; vykonávanie je tu.

  F5a (celá skupina klikom) = src/modules/groups_process.py (process_group; používa _exec_senders a LABEL odtiaľto).
  candidates(conn, uid, a, ctx)             kandidáti automatiky: maily skupiny v Doručených podľa rozsahu (new = ts > enabled_at),
                                            výnimky §3c (unread_manual, open_case_action, starred, attachment, verdict_do_wait,
                                            policy_watch, keywords), brzdy §3e (policy case VŽDY, nikdy purge/odoslanie),
                                            stav „už má" (idempotencia), druhá akcia po N dňoch bez reakcie používateľa.
  plan_user(conn, uid, autos)               kolízie (mail v 2 skupinách → najmiernejšia akcia, zvyšok „conflict"), strop 500/beh,
                                            denný limit per skupina (z group_automation_runs dnes).
  preview(conn, uid, gid, fields)           nič nezapíše: počty + 10 ukážok bez tela.
  run_one / run_all                         beh: záznam group_automation_runs; mode=on vykoná cez actions_bulk.run_action
                                            (actions_flags.batch_action / actions_done.batch — IMAP-first bez zmeny) s actor
                                            group-auto + bulk_log + audit; marker decisions(type='group_auto',
                                            payload.source='group_auto:<id>') = spracované raz per automatika.
                                            run_all = hook v run.run_fetch ako POSLEDNÝ za flow_wait; globálny vypínač
                                            settings groups.automation.enabled (predvolene "1"). Chyba nikdy nezhodí fetch.
  covered_ids(conn, uid)                    maily pod mode=on → autoproc.propose_new pre ne nevytvára návrh (hook 2 riadky).
  today / recent_runs                       hlásenie v riadku Dnes + Nastavenia; voliteľný denný Telegram súhrn (groups.auto_notify,
                                            predvolene "0", len cez notify.send_telegram, rešpektuje OFFICE_AI_NOTIFY=0).
"""
import json
import os
import time
import uuid
from datetime import datetime, timezone

from src.store import db
from src.modules import groups
from src.i18n import Tx, Txi, Tx_

MODES = ("off", "preview", "on")
SCOPES = ("new", "all")
ACTIONS = ("mark_read", "archive", "delete", "done", "case", "policy", "ai_proposals")
ACTIONS2 = ("archive", "delete", "done")
MAIL_ACTIONS = ("mark_read", "archive", "delete", "done")          # cez actions_bulk.run_action (bulk_log + Späť)
RANK = {"mark_read": 0, "done": 1, "case": 2, "policy": 2, "ai_proposals": 3, "archive": 4, "delete": 5}   # najmiernejšia = 0
PROPOSAL_ACTIONS = ("mark_read", "archive", "delete")
EXCEPTION_FLAGS = ("unread_manual", "open_case_action", "starred", "attachment", "verdict_do_wait", "policy_watch")
DEFAULT_EXCEPTIONS = {"unread_manual": 1, "open_case_action": 1, "starred": 1, "attachment": 1, "verdict_do_wait": 1,
                      "policy_watch": 1, "keywords": []}
MAX_PER_RUN = 500
DEFAULT_DAILY_LIMIT = 200
MAX_DAILY_LIMIT = 5000
MAX_KEYWORDS = 30
PREVIEW_SAMPLES = 10
SETTING_ENABLED = "groups.automation.enabled"     # "1" predvolene; "0" = všetky automatiky stoja (nastavenia ostávajú)
SETTING_NOTIFY = "groups.auto_notify"             # "1" = denný Telegram súhrn cez notify (predvolene "0")
SETTING_NOTIFY_DAY = "groups.auto_notify.last_day"
ACTOR = "group-auto"
SOURCE_PREFIX = "group_auto:"
DECISION_TYPE = "group_auto"
LABEL = {"mark_read": Tx_("prečítané"), "archive": Tx_("archív"), "delete": Tx_("kôš"), "done": Tx_("hotovo"), "case": Tx_("prípad (sledovať odosielateľov)"),
         "policy": Tx_("policy odosielateľov"), "ai_proposals": Tx_("podľa návrhu AI"), "mark_unread": Tx_("neprečítané"), "flag": Tx_("hviezdička"),
         "unflag": Tx_("bez hviezdičky")}
SKIP_LABEL = {"older_than_enabled": Tx_("staršie než zapnutie"), "policy_case": Tx_("policy prípad"), "policy_watch": Tx_("policy sledovať"),
              "starred": Tx_("hviezdička"), "attachment": Tx_("príloha"), "verdict_do_wait": Tx_("verdikt treba odpovedať / čaká sa"),
              "open_case_action": Tx_("otvorená akcia prípadu"), "unread_manual": Tx_("ručne neprečítané"), "keyword": Tx_("kľúčové slovo"),
              "already": Tx_("už má"), "done_before": Tx_("už spracované"), "no_proposal": Tx_("bez návrhu AI"), "conflict": Tx_("iná skupina (miernejšia akcia)"),
              "cap_run": Tx_("strop 500 / beh"), "cap_daily": Tx_("denný limit"), "action2_wait": Tx_("čaká na odklad"), "user_reacted": Tx_("reakcia používateľa"),
              "group_hidden": Tx_("skupina skrytá")}


def nazvy(tabulka):
    """Tabuľka názvov (LABEL, SKIP_LABEL) pre obrazovku v jazyku požiadavky; tabuľky samy ostávajú slovenské (kľúč prekladu) – krok 4d (23. 11. 2026)."""
    return {k: Tx(v) for k, v in tabulka.items()}


def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _utc_iso(ts):
    return datetime.fromtimestamp(int(ts), timezone.utc).isoformat()


def ensure(conn):
    """Lazy založenie tabuliek (len ak chýbajú — executescript by inak commitol otvorenú transakciu volajúceho)."""
    from src.store import db_schema_group_auto
    if not db_schema_group_auto.has_tables(conn):
        db_schema_group_auto.ensure(conn)


def enabled(conn, user_id):
    v = db.get_setting(conn, SETTING_ENABLED, user_id)
    return v is None or str(v).strip() != "0"


# ── pravidlo ─────────────────────────────────────────────────────────────────
def norm_exceptions(ex):
    if isinstance(ex, str):
        try:
            ex = json.loads(ex or "{}")
        except (ValueError, TypeError):
            ex = {}
    ex = ex or {}
    out = {}
    for k in EXCEPTION_FLAGS:
        v = ex.get(k, DEFAULT_EXCEPTIONS[k])
        out[k] = 1 if (str(v).lower() in ("1", "true", "yes", "ano", "áno", "on") if isinstance(v, str) else bool(v)) else 0
    kws = ex.get("keywords") or []
    if isinstance(kws, str):
        kws = [k for k in kws.replace("\n", ",").split(",")]
    out["keywords"] = list(dict.fromkeys(str(k).strip().lower()[:60] for k in kws if str(k).strip()))[:MAX_KEYWORDS]
    return out


def _row(r):
    d = dict(r)
    d["exceptions"] = norm_exceptions(d.get("exceptions"))
    try:
        d["params"] = json.loads(d.get("params") or "{}") or {}
    except (ValueError, TypeError):
        d["params"] = {}
    d["action2_after_days"] = int(d.get("action2_after_days") or 0)
    d["daily_limit"] = int(d.get("daily_limit") or DEFAULT_DAILY_LIMIT)
    d["enabled_at"] = int(d.get("enabled_at") or 0)
    return d


def defaults(group_id, user_id):
    return {"id": None, "user_id": user_id, "group_id": group_id, "mode": "off", "scope": "new", "action": "mark_read", "action2": None,
            "action2_after_days": 0, "params": {}, "exceptions": dict(DEFAULT_EXCEPTIONS, keywords=[]), "daily_limit": DEFAULT_DAILY_LIMIT,
            "created_at": None, "updated_at": None, "enabled_at": 0}


def get(conn, user_id, group_id):
    ensure(conn)
    r = conn.execute("SELECT * FROM group_automations WHERE user_id=? AND group_id=?", (user_id, str(group_id))).fetchone()
    return _row(r) if r else None


def get_by_id(conn, user_id, aid):
    ensure(conn)
    r = conn.execute("SELECT * FROM group_automations WHERE user_id=? AND id=?", (user_id, str(aid))).fetchone()
    return _row(r) if r else None


def list_all(conn, user_id, modes=None):
    ensure(conn)
    rows = conn.execute("SELECT * FROM group_automations WHERE user_id=? ORDER BY created_at", (user_id,)).fetchall()
    return [_row(r) for r in rows if not modes or r["mode"] in modes]


def validate(fields, base=None):
    """fields (UI/API) → úplný normalizovaný dict. ValueError pri zlom vstupe. Brzda: žiadna iná akcia než ACTIONS (purge/odoslanie nikdy)."""
    f = dict(base or defaults(None, None))
    p = dict(fields or {})
    for k in ("mode", "scope", "action", "action2", "action2_after_days", "daily_limit", "exceptions", "params"):
        if k in p:
            f[k] = p[k]
    if "policy_verdict" in p:
        f["params"] = dict(f.get("params") or {}, policy_verdict=p["policy_verdict"])
    if f["mode"] not in MODES:
        raise ValueError(Tx("neplatný režim: {1}", **{"1": f['mode']}))
    if f["scope"] not in SCOPES:
        raise ValueError(Tx("neplatný rozsah: {1}", **{"1": f['scope']}))
    if f["action"] not in ACTIONS:
        raise ValueError(Tx("nepovolená akcia: {1}", **{"1": f['action']}))
    a2 = f.get("action2") or None
    if a2 and a2 not in ACTIONS2:
        raise ValueError(Tx("nepovolená druhá akcia: {a2}", a2=a2))
    if a2 == f["action"]:
        raise ValueError(Tx("druhá akcia musí byť iná než prvá"))
    f["action2"] = a2
    try:
        f["action2_after_days"] = max(0, min(365, int(f.get("action2_after_days") or 0)))
        f["daily_limit"] = max(1, min(MAX_DAILY_LIMIT, int(f.get("daily_limit") or DEFAULT_DAILY_LIMIT)))
    except (TypeError, ValueError) as e:
        raise ValueError(Tx("odklad a denný limit musia byť čísla")) from e
    f["exceptions"] = norm_exceptions(f.get("exceptions"))
    params = f.get("params") or {}
    if isinstance(params, str):
        try:
            params = json.loads(params or "{}")
        except (ValueError, TypeError):
            params = {}
    if f["action"] == "policy":
        from src.modules import policy
        if (params or {}).get("policy_verdict") not in policy.VERDICTS or params.get("policy_verdict") == "case":
            raise ValueError(Tx("akcia policy vyžaduje verdikt watch|normal|noise|block"))
    f["params"] = {k: v for k, v in (params or {}).items() if k == "policy_verdict"}
    return f


def set_automation(conn, user_id, group_id, fields, actor="ui", now=None):
    """Upsert pravidla (owner-scoped: cudzia/neexistujúca skupina → None). ValueError pri zlom vstupe. Audit group_automation_set.
    enabled_at sa nastaví pri prechode off → preview|on (rozsah „nové" = maily prijaté po tomto čase) alebo pri reset_since."""
    g = groups.get_group(conn, user_id, group_id)
    if not g:
        return None
    ensure(conn)
    cur = get(conn, user_id, group_id)
    f = validate(fields, base=cur or defaults(group_id, user_id))
    now = int(now or time.time())
    ts = _now_iso()
    enabled_at = (cur or {}).get("enabled_at") or 0
    if f["mode"] != "off" and ((cur is None) or cur["mode"] == "off" or not enabled_at or (fields or {}).get("reset_since")):
        enabled_at = now
    if cur is None:
        aid = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO group_automations(id, user_id, group_id, mode, scope, action, action2, action2_after_days, params, exceptions,
                                             daily_limit, created_at, updated_at, enabled_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (aid, user_id, str(group_id), f["mode"], f["scope"], f["action"], f["action2"], f["action2_after_days"],
             json.dumps(f["params"], ensure_ascii=False), json.dumps(f["exceptions"], ensure_ascii=False), f["daily_limit"], ts, ts, enabled_at))
    else:
        aid = cur["id"]
        conn.execute(
            """UPDATE group_automations SET mode=?, scope=?, action=?, action2=?, action2_after_days=?, params=?, exceptions=?, daily_limit=?,
                                           updated_at=?, enabled_at=? WHERE id=? AND user_id=?""",
            (f["mode"], f["scope"], f["action"], f["action2"], f["action2_after_days"], json.dumps(f["params"], ensure_ascii=False),
             json.dumps(f["exceptions"], ensure_ascii=False), f["daily_limit"], ts, enabled_at, aid, user_id))
    from src.modules import audit
    audit.log(conn, user_id, actor, "group_automation_set", str(group_id), None, ok=True,
              detail=f"mode={f['mode']} scope={f['scope']} action={f['action']}" + (f"+{f['action2']}/{f['action2_after_days']}d" if f["action2"] else "")
                     + f" limit={f['daily_limit']} ex=" + ",".join(k for k in EXCEPTION_FLAGS if f["exceptions"][k])
                     + (f" kw={len(f['exceptions']['keywords'])}" if f["exceptions"]["keywords"] else ""))
    return get(conn, user_id, group_id)


# ── kontext behu (jedno načítanie per user) ──────────────────────────────────
def _inbox_rows(conn, user_id):
    return conn.execute(
        f"""SELECT rowid, id, from_addr, domain, subject, account_id, ai_kind, ai_category, has_attachment, unread, ts, starred, raw_uid
            FROM emails WHERE user_id=? AND {groups.INBOX}""", (user_id,)).fetchall()


def build_ctx(conn, user_id, now=None):
    from src.modules import actions_done, policy
    now = int(now or time.time())
    ctx = {"now": now, "handled": actions_done.handled_map(conn, user_id), "pol_cache": {}, "conn": conn, "user_id": user_id}
    cw = {r["id"]: r for r in conn.execute("SELECT id, kind, watched, blocked FROM cases WHERE user_id=?", (user_id,))}
    ctx["watched_emails"] = {c for c, r in cw.items() if r["watched"] and not r["blocked"] and (r["kind"] or "domain") == "email"}
    ctx["watched_domains"] = {c for c, r in cw.items() if r["watched"] and not r["blocked"] and (r["kind"] or "domain") == "domain"}
    ctx["open_case"] = {r[0] for r in conn.execute(
        "SELECT DISTINCT email_id FROM case_actions WHERE user_id=? AND status IN ('pending','accepted','modified') AND email_id IS NOT NULL",
        (user_id,))}
    ctx["proposals"] = {r["email_id"]: r["action"] for r in conn.execute(
        "SELECT email_id, action FROM mail_proposals WHERE user_id=? AND status='pending' AND action IN ('mark_read','archive','delete')", (user_id,))}
    last, markers, own, reacted = {}, {}, set(), {}
    for r in conn.execute("SELECT id, email_id, type, payload, recorded_at FROM decisions WHERE user_id=? ORDER BY recorded_at, rowid", (user_id,)):
        if r["type"] in ("mark_read", "mark_unread"):
            last[r["email_id"]] = r["type"]
        p = {}
        if r["payload"]:
            try:
                p = json.loads(r["payload"]) or {}
            except (ValueError, TypeError):
                p = {}
        src = str(p.get("source") or "")
        if r["type"] == DECISION_TYPE and src.startswith(SOURCE_PREFIX):
            markers[(src[len(SOURCE_PREFIX):], r["email_id"], p.get("action"))] = r["recorded_at"]
            own.update(p.get("own") or [])
        elif not src.startswith(("group_auto", "auto_wait")):
            reacted.setdefault(r["email_id"], []).append((r["recorded_at"], r["id"]))
    ctx["manual_unread"] = {k for k, v in last.items() if v == "mark_unread"}
    ctx["markers"] = markers
    ctx["reacted"] = {k: [ts for ts, did in v if did not in own] for k, v in reacted.items()}
    ctx["rows"] = _inbox_rows(conn, user_id)
    day0 = now - (now + time.localtime(now).tm_gmtoff) % 86400
    ctx["today_applied"] = {r["automation_id"]: int(r["n"] or 0) for r in conn.execute(
        "SELECT automation_id, SUM(applied) n FROM group_automation_runs WHERE user_id=? AND mode='on' AND ts>=? GROUP BY automation_id",
        (user_id, day0))} if _has_runs(conn) else {}

    def pol(fa, dom):
        k = (fa or "").lower()
        if k not in ctx["pol_cache"]:
            try:
                ctx["pol_cache"][k] = policy.resolve(conn, user_id, fa, dom)[0]
            except Exception:
                ctx["pol_cache"][k] = None
        return ctx["pol_cache"][k]
    ctx["pol"] = pol
    return ctx


def _has_runs(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='group_automation_runs'").fetchone() is not None


def _exception(m, a, ctx):
    """Dôvod výnimky/brzdy alebo None. policy case = brzda vždy (nedá sa vypnúť)."""
    ex = a["exceptions"]
    verdict = ctx["pol"](m["from_addr"], m["domain"])
    if verdict == "case":
        return "policy_case"
    if verdict == "watch" and ex["policy_watch"]:
        return "policy_watch"
    if ex["starred"] and (m["starred"] or 0):
        return "starred"
    if ex["attachment"] and (m["has_attachment"] or 0):
        return "attachment"
    if ex["verdict_do_wait"] and m["ai_kind"] in ("do", "wait") and m["id"] not in ctx["handled"]:
        return "verdict_do_wait"
    if ex["open_case_action"] and m["id"] in ctx["open_case"]:
        return "open_case_action"
    if ex["unread_manual"] and m["unread"] and m["id"] in ctx["manual_unread"]:
        return "unread_manual"
    if ex["keywords"]:
        subj = (m["subject"] or "").lower()
        if any(k in subj for k in ex["keywords"]):
            return "keyword"
    return None


def _state(m, action, a, ctx):
    """„already" = mail akciu už má (idempotencia), „done_before" = táto automatika ho už spracovala, „no_proposal"; None = kandidát."""
    if (a.get("id"), m["id"], action) in ctx["markers"]:
        return "done_before"
    if action == "mark_read":
        return None if m["unread"] else "already"
    if action == "done":
        return "already" if m["id"] in ctx["handled"] else None
    if action == "case":
        fa, dom = (m["from_addr"] or "").lower(), (m["domain"] or "").lower()
        return "already" if (fa in ctx["watched_emails"] or dom in ctx["watched_domains"]) else None
    if action == "policy":
        return "already" if ctx["pol"](m["from_addr"], m["domain"]) == (a.get("params") or {}).get("policy_verdict") else None
    if action == "ai_proposals":
        return None if m["id"] in ctx["proposals"] else "no_proposal"
    return None   # archive / delete — riadok je v Doručených


def candidates(conn, user_id, a, ctx=None, now=None):
    """Kandidáti jednej automatiky (bez kolízií a stropov). Vracia {group, items, items2, covered, skipped, matched}; nič nezapisuje."""
    ctx = ctx or build_ctx(conn, user_id, now)
    now = ctx["now"]
    out = {"group": None, "items": [], "items2": [], "covered": set(), "skipped": {}, "matched": 0}
    g = groups.get_group(conn, user_id, a["group_id"])
    if not g:
        return out
    out["group"] = g
    if g.get("hidden"):
        out["skipped"]["group_hidden"] = 1
        return out
    rx = groups._compile(g["rules"])
    since = a["enabled_at"] if a["scope"] == "new" else 0
    delay = a["action2_after_days"] * 86400
    since_iso = _utc_iso(a["enabled_at"]) if a["enabled_at"] else ""
    sk = out["skipped"]

    def skip(reason):
        sk[reason] = sk.get(reason, 0) + 1

    for m in sorted(ctx["rows"], key=lambda r: -(r["ts"] or 0)):
        if not groups.match(g["rules"], m, rx):
            continue
        out["matched"] += 1
        if since and (m["ts"] or 0) <= since:
            skip("older_than_enabled")
            continue
        reason = _exception(m, a, ctx)
        if reason:
            skip(reason)
            continue
        out["covered"].add(m["id"])
        st = _state(m, a["action"], a, ctx)
        if st is None:
            out["items"].append(m)
            continue
        if a.get("action2") and st in ("already", "done_before"):   # prvá akcia vybavená → kandidát druhej (jeden dôvod per mail)
            if (now - (m["ts"] or 0)) < delay:
                skip("action2_wait")
            elif any(ts > since_iso for ts in ctx["reacted"].get(m["id"], [])):
                skip("user_reacted")
            elif _state(m, a["action2"], a, ctx) is None:
                out["items2"].append(m)
            else:
                skip("already")
            continue
        skip(st)
    return out


def plan_user(conn, user_id, autos, now=None, ctx=None):
    """Kandidáti všetkých automatík + kolízie (najmiernejšia akcia vyhrá) + strop 500/beh + denný limit → {aid: plan}."""
    ctx = ctx or build_ctx(conn, user_id, now)
    plans = {a["id"] or a["group_id"]: {"a": a, **candidates(conn, user_id, a, ctx)} for a in autos}
    claims = {}   # email_id → [(rank, created_at, aid)]
    for key, p in plans.items():
        a = p["a"]
        for m in p["items"]:
            claims.setdefault(m["id"], []).append((RANK[a["action"]], a.get("created_at") or "", key))
        for m in p["items2"]:
            claims.setdefault(m["id"], []).append((RANK[a["action2"]], a.get("created_at") or "", key))
    winners = {eid: min(c)[2] for eid, c in claims.items() if len(c) > 1}   # (rank, created_at, aid) → najmiernejšia, pri zhode staršia
    for key, p in plans.items():
        a = p["a"]
        keep1 = [m for m in p["items"] if winners.get(m["id"], key) == key]
        keep2 = [m for m in p["items2"] if winners.get(m["id"], key) == key]
        n_conf = (len(p["items"]) - len(keep1)) + (len(p["items2"]) - len(keep2))
        if n_conf:
            p["skipped"]["conflict"] = p["skipped"].get("conflict", 0) + n_conf
        used = ctx["today_applied"].get(a.get("id"), 0)
        cap_daily = max(0, a["daily_limit"] - used)
        cap = min(MAX_PER_RUN, cap_daily)
        total = len(keep1) + len(keep2)
        if total > cap:
            over = total - cap
            p["skipped"]["cap_daily" if cap_daily < MAX_PER_RUN else "cap_run"] = over
            if len(keep1) >= cap:
                keep1, keep2 = keep1[:cap], []
            else:
                keep2 = keep2[:cap - len(keep1)]
        p["items"], p["items2"], p["cap"], p["cap_daily"] = keep1, keep2, cap, cap_daily
    return plans


def covered_ids(conn, user_id):
    """{email_id} pod automatikou mode=on (v rozsahu, bez výnimiek) — autoproc.propose_new im nevytvára návrh. Nikdy nevyhodí."""
    try:
        autos = list_all(conn, user_id, modes=("on",))
        if not autos or not enabled(conn, user_id):
            return set()
        ctx = build_ctx(conn, user_id)
        out = set()
        for a in autos:
            out |= candidates(conn, user_id, a, ctx)["covered"]
        return out
    except Exception:
        return set()


# ── náhľad ───────────────────────────────────────────────────────────────────
def _sample(m, action):
    return {"rowid": str(m["rowid"]), "from": m["from_addr"] or "", "subject": (m["subject"] or "")[:80], "ts": m["ts"] or 0,
            "unread": bool(m["unread"]), "action": action}


def preview(conn, user_id, group_id, fields=None, now=None):
    """„Čo by sa stalo dnes" — nič nezapisuje. None = cudzia/neexistujúca skupina. ValueError pri zlých poliach."""
    g = groups.get_group(conn, user_id, group_id)
    if not g:
        return None
    cur = get(conn, user_id, group_id)
    base = cur or defaults(group_id, user_id)
    a = dict(base, **validate(fields or {}, base=base))
    a["id"] = base.get("id")
    now = int(now or time.time())
    if cur is None or cur["mode"] == "off" or not a["enabled_at"]:
        a["enabled_at"] = now          # rovnaký čas, aký by dostalo zapnutie teraz (rozsah „nové" = po tomto čase)
    a["mode"] = "on"
    others = [o for o in list_all(conn, user_id, modes=("on",)) if o["group_id"] != str(group_id)]
    plans = plan_user(conn, user_id, [a] + others, now)
    p = plans[a["id"] or a["group_id"]]
    samples = [_sample(m, a["action"]) for m in p["items"][:PREVIEW_SAMPLES]]
    samples += [_sample(m, a["action2"]) for m in p["items2"][:max(0, PREVIEW_SAMPLES - len(samples))]]
    return {"group_id": str(group_id), "matched": p["matched"], "would_apply": len(p["items"]), "would_apply2": len(p["items2"]),
            "skipped": {k: v for k, v in p["skipped"].items() if v}, "skipped_labels": nazvy(SKIP_LABEL), "samples": samples,
            "cap": p["cap"], "cap_daily": p["cap_daily"], "enabled_global": enabled(conn, user_id), "action": a["action"],
            "action2": a["action2"], "scope": a["scope"], "since": a["enabled_at"]}


# ── beh ──────────────────────────────────────────────────────────────────────
def _exec_mail_action(user_id, action, rows, run_id, group_id, actor):
    """Jedna hromadná akcia automatiky: bulk_log + súhrnný audit (vzor actions_bulk.start, ale synchrónne — beží pod run._lock
    vnútri fetch), vykonanie cez actions_bulk.run_action (IMAP-first), _finish; detail auditu doplnený o group/run."""
    from src.modules import actions_bulk, audit
    ids = [int(m["rowid"]) for m in rows]
    conn = db.get_conn()
    try:
        actions_bulk.ensure(conn)
        cur = conn.execute("INSERT INTO bulk_log(user_id, ts, actor, action, ids, status) VALUES (?,?,?,?,?,?)",
                           (user_id, int(time.time()), actor, action, json.dumps(ids), "running"))
        bulk_id = cur.lastrowid
        audit.log(conn, user_id, actor, f"bulk_{action}", f"bulk#{bulk_id}", None, ok=True,
                  detail=Txi("bulk n=0/{len(ids)} beží group={group_id} run={run_id}", group_id=group_id, run_id=run_id, **{"len(ids)": len(ids)}))
        audit_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute("UPDATE bulk_log SET audit_id=? WHERE id=?", (audit_id, bulk_id))
        conn.commit()
    finally:
        conn.close()
    try:
        res = actions_bulk.run_action(user_id, action, ids, actor)
        err = None if res.get("ok") else res.get("error")
    except Exception as e:   # noqa: BLE001
        res, err = {}, f"{type(e).__name__}: {str(e)[:160]}"
    actions_bulk._finish(bulk_id, user_id, res, error=err)
    conn = db.get_conn()
    try:
        conn.execute("UPDATE audit_log SET detail=substr(COALESCE(detail,'') || ?, 1, 500) WHERE id=? AND user_id=?",
                     (f" group={group_id} run={run_id}", audit_id, user_id))
        conn.commit()
    finally:
        conn.close()
    return {"bulk_id": bulk_id, "audit_id": audit_id, "applied": [int(x) for x in (res.get("applied") or [])],
            "failed": res.get("failed") or [], "error": err}


def _exec_senders(user_id, action, a, rows, run_id, group_id, actor):
    """case = cases.watch_from_mail per odosielateľ; policy = policy.set_policy per adresa. Bez IMAP, bez bulk_log (bez inverzie)."""
    from src.modules import audit
    seen, applied, failed = {}, [], []
    for m in rows:
        k = (m["from_addr"] or "").lower()
        if k:
            seen.setdefault(k, (m["domain"] or "").lower())
    ok_keys = set()
    if action == "case":
        from src.modules import cases
        for fa, dom in seen.items():
            try:
                r = cases.watch_from_mail(fa, dom, user_id)
                if r.get("ok"):
                    ok_keys.add(fa)
            except Exception as e:   # noqa: BLE001
                failed.append({"id": fa, "error": f"{type(e).__name__}: {str(e)[:100]}"})
    else:
        from src.modules import policy
        verdict = (a.get("params") or {}).get("policy_verdict")
        conn = db.get_conn()
        try:
            for fa in seen:
                try:
                    policy.set_policy(conn, user_id, "email:" + fa, verdict, source="user", reason=Txi("automatika skupiny {group_id}", group_id=group_id))
                    ok_keys.add(fa)
                except Exception as e:   # noqa: BLE001
                    failed.append({"id": fa, "error": str(e)[:100]})
            conn.commit()
        finally:
            conn.close()
    applied = [int(m["rowid"]) for m in rows if (m["from_addr"] or "").lower() in ok_keys]
    conn = db.get_conn()
    try:
        audit.log(conn, user_id, actor, f"group_auto_{action}", str(group_id), None, ok=bool(ok_keys) or not seen,
                  detail=f"group n={len(applied)}/{len(rows)} action={action} senders={len(ok_keys)}/{len(seen)} run={run_id}")
        audit_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    return {"bulk_id": None, "audit_id": audit_id, "applied": applied, "failed": failed, "error": None}


def _mark(conn, user_id, aid, run_id, action, rows, applied, start_iso):
    """Marker decisions(type='group_auto') per spracovaný mail — idempotencia + vlastné rozhodnutia (own) mimo „reakcie usera"."""
    by_rowid = {int(m["rowid"]): m for m in rows}
    for rid in applied:
        m = by_rowid.get(int(rid))
        if not m:
            continue
        own = [r[0] for r in conn.execute(
            "SELECT id FROM decisions WHERE user_id=? AND email_id=? AND type=? AND recorded_at>=?", (user_id, m["id"], action, start_iso))]
        now = db._now()
        conn.execute("INSERT INTO decisions(id, user_id, email_id, type, state, payload, recorded_at, executed_at) VALUES (?,?,?,?,'executed',?,?,?)",
                     (str(uuid.uuid4()), user_id, m["id"], DECISION_TYPE,
                      json.dumps({"source": SOURCE_PREFIX + str(aid), "action": action, "run": run_id, "own": own}), now, now))


def run_one(user_id, a, plan, actor=ACTOR, now=None):
    """Jeden beh automatiky: záznam group_automation_runs; mode=on vykoná (IMAP-first), mode=preview len zapíše. Vracia súhrn."""
    now = int(now or time.time())
    start_iso = datetime.now(timezone.utc).isoformat()
    mode = a["mode"]
    conn = db.get_conn()
    try:
        ensure(conn)
        cur = conn.execute(
            "INSERT INTO group_automation_runs(automation_id, user_id, group_id, ts, mode, action, matched, applied, skipped, actor) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (a["id"], user_id, a["group_id"], now, mode, a["action"], plan["matched"], 0, json.dumps(plan["skipped"]), actor))
        run_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    out = {"run_id": run_id, "mode": mode, "group_id": a["group_id"], "matched": plan["matched"], "would": len(plan["items"]) + len(plan["items2"]),
           "applied": 0, "failed": 0, "skipped": dict(plan["skipped"]), "bulk_ids": [], "audit_ids": [], "error": None}
    if mode != "on":
        return out
    errors = []
    for action, rows in ((a["action"], plan["items"]), (a["action2"], plan["items2"])):
        if not action or not rows:
            continue
        parts = []
        if action == "ai_proposals":
            ctx_props = plan.get("proposals") or {}
            by_act = {}
            for m in rows:
                pa = ctx_props.get(m["id"])
                if pa in PROPOSAL_ACTIONS:
                    by_act.setdefault(pa, []).append(m)
            parts = list(by_act.items())
        else:
            parts = [(action, rows)]
        for act, prow in parts:
            if act in MAIL_ACTIONS:
                r = _exec_mail_action(user_id, act, prow, run_id, a["group_id"], actor)
            else:
                r = _exec_senders(user_id, act, a, prow, run_id, a["group_id"], actor)
            out["applied"] += len(r["applied"]); out["failed"] += len(r["failed"])
            if r["bulk_id"]:
                out["bulk_ids"].append(r["bulk_id"])
            out["audit_ids"].append(r["audit_id"])
            if r["error"]:
                errors.append(r["error"])
            conn = db.get_conn()
            try:
                _mark(conn, user_id, a["id"], run_id, action, prow, r["applied"], start_iso)
                conn.commit()
            finally:
                conn.close()
    out["error"] = "; ".join(errors)[:300] or None
    conn = db.get_conn()
    try:
        conn.execute("UPDATE group_automation_runs SET applied=?, bulk_log_id=?, audit_id=?, error=? WHERE id=?",
                     (out["applied"], out["bulk_ids"][0] if out["bulk_ids"] else None, out["audit_ids"][0] if out["audit_ids"] else None,
                      out["error"], run_id))
        conn.commit()
    finally:
        conn.close()
    return out


def run_user(user_id, now=None, actor=ACTOR):
    """Všetky automatiky usera v režime preview|on (ak je globálny vypínač zapnutý). Vracia [súhrn behov]."""
    conn = db.get_conn()
    try:
        ensure(conn)
        if not enabled(conn, user_id):
            return []
        autos = list_all(conn, user_id, modes=("preview", "on"))
        if not autos:
            return []
        ctx = build_ctx(conn, user_id, now)
        plans = plan_user(conn, user_id, autos, now, ctx)
        props = ctx["proposals"]
    finally:
        conn.close()
    results = []
    for a in autos:
        p = plans[a["id"]]
        p["proposals"] = props
        if not p["items"] and not p["items2"] and a["mode"] == "on":
            continue   # nič na spracovanie → bez záznamu behu (idempotentné)
        try:
            results.append(run_one(user_id, a, p, actor=actor, now=now))
        except Exception as e:   # noqa: BLE001 — chyba jednej automatiky nezhodí ostatné ani fetch
            print(f"  ⚠️ groups_auto {a['group_id']} (user {user_id}): {type(e).__name__}: {e}")
    return results


def run_all(user_id=None, now=None, actor=ACTOR):
    """Hook po fetch (run.run_fetch, posledný za flow_wait). Nikdy nezhodí beh. {user_id: [behy]}."""
    conn = db.get_conn()
    try:
        uids = [user_id] if user_id is not None else [r[0] for r in conn.execute("SELECT id FROM users")]
    finally:
        conn.close()
    out = {}
    for uid in uids:
        try:
            res = run_user(uid, now=now, actor=actor)
        except Exception as e:   # noqa: BLE001
            print(f"  ⚠️ groups_auto (user {uid}): {type(e).__name__}: {e}")
            res = []
        out[uid] = res
        for r in res:
            if r["mode"] == "on":
                print(f"  🤖 automatika skupiny {r['group_id'][:8]} (user {uid}): {r['applied']} spracovaných" + (f", chyba: {r['error']}" if r["error"] else ""))
            else:
                print(f"  🤖 náhľad automatiky {r['group_id'][:8]} (user {uid}): spracovala by {r['would']}")
        try:
            _maybe_notify(uid, now)
        except Exception as e:   # noqa: BLE001
            print(f"  ⚠️ groups_auto notify (user {uid}): {type(e).__name__}: {e}")
    return out


# ── hlásenia ─────────────────────────────────────────────────────────────────
def _day0(now):
    return now - (now + time.localtime(now).tm_gmtoff) % 86400


def today(conn, user_id, now=None):
    """Behy mode=on dnes: [{run_id, group_id, name, icon, action, applied, bulk_log_id, audit_id, revertable}] (riadok Dnes)."""
    ensure(conn)
    now = int(now or time.time())
    names = {g["id"]: g for g in groups.list_groups(conn, user_id)}
    out = []
    for r in conn.execute("SELECT * FROM group_automation_runs WHERE user_id=? AND mode='on' AND ts>=? ORDER BY id DESC", (user_id, _day0(now))):
        g = names.get(r["group_id"]) or {}
        rev = False
        if r["audit_id"]:
            a = conn.execute("SELECT ok FROM audit_log WHERE id=? AND user_id=?", (r["audit_id"], user_id)).fetchone()
            undone = conn.execute("SELECT 1 FROM audit_log WHERE user_id=? AND detail LIKE ? LIMIT 1", (user_id, f"%undo_of={r['audit_id']}%")).fetchone()
            rev = bool(a and a["ok"] and r["bulk_log_id"] and not undone and int(r["applied"] or 0) > 0)
        out.append({"run_id": r["id"], "group_id": r["group_id"], "name": g.get("name") or r["group_id"][:8], "icon": g.get("icon") or "🧩",
                    "action": r["action"], "applied": int(r["applied"] or 0), "bulk_log_id": r["bulk_log_id"], "audit_id": r["audit_id"],
                    "ts": r["ts"], "revertable": rev, "error": r["error"]})
    return out


def recent_runs(conn, user_id, limit=20):
    ensure(conn)
    names = {g["id"]: g for g in groups.list_groups(conn, user_id)}
    rows = conn.execute("SELECT * FROM group_automation_runs WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, int(limit))).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["skipped"] = json.loads(d.get("skipped") or "{}")
        except (ValueError, TypeError):
            d["skipped"] = {}
        d["name"] = (names.get(r["group_id"]) or {}).get("name") or r["group_id"][:8]
        out.append(d)
    return out


def _maybe_notify(user_id, now=None):
    """Denný Telegram súhrn (max 1× denne, len ak groups.auto_notify=1, notify.enabled=1, OFFICE_AI_NOTIFY != 0 a dnes niečo prebehlo)."""
    if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0":
        return False
    from src.modules import notify
    now = int(now or time.time())
    conn = db.get_conn()
    try:
        if str(db.get_setting(conn, SETTING_NOTIFY, user_id) or "0") != "1" or not notify.enabled(conn, user_id):
            return False
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        runs = [r for r in today(conn, user_id, now) if r["applied"]]
        if not runs:
            return False
        lines = [Txi("🤖 Automatika skupín {day}: {1} mailov v {len(runs)} behoch", day=day, **{"1": sum(r['applied'] for r in runs), "len(runs)": len(runs)})]
        lines += [f"• {r['icon']} {r['name']}: {r['applied']} × {Txi(LABEL[r['action']]) if r['action'] in LABEL else r['action']}" for r in runs[:10]]
        lines.append(Txi("Späť: Nastavenia › Audit (vrátiť)."))
        try:   # F1 ranný súhrn (6. 11. 2026): JSON skupiny.json pre agregátor (reports.py zlúči do sekcie 📬 Pošta)
            from src.modules import reports
            reports.write_status(reports.GROUPS_SLUG, "ok", Txi("Automatika skupín"), lines[:-1], ts=reports.now_iso(now),
                                 meta={"runs": len(runs), "applied": sum(r["applied"] for r in runs)})
            if str(db.get_setting(conn, reports.SETTING_ENABLED, user_id) or "0") == "1":
                return False   # súhrn ide v rannom súhrne; samostatná TG správa len kým je report.enabled=0
        except Exception as e:   # noqa: BLE001 — zápis JSON nikdy nezastaví pôvodné správanie
            print(f"  ⚠️ groups_auto reports JSON: {type(e).__name__}: {e}")
        if db.get_setting(conn, SETTING_NOTIFY_DAY, user_id) == day:
            return False
        ok = notify.send_telegram("\n".join(lines), user_id, conn)
        if ok:
            db.set_settings(conn, {SETTING_NOTIFY_DAY: day}, user_id)
        return ok
    finally:
        conn.close()
