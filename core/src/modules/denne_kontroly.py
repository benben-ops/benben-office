"""A3 – denné kontroly úloh a kalendára (9. 11. 2026, plán plans/plan-automatizacia-v1-2026-11-09.md §2 bod 4 „čas“, §3 Denné kontroly,
§4 R5, §5 A3, Q5: 07:00 dnes + po termíne (aj riadok v rannom súhrne), 16:00 zajtra; recap v2 B4 (kalendár bez dát – kód pripravený), B11).

  compose(conn, user_id, kedy, now)      text správy pre Telegram (čistý text, bez obsahu mailov): kedy = "rano" | "poobede"
  zostav(conn, user_id, kedy, now)       {text, ulohy, udalosti, pocty, den} – podklad pre compose, klávesnicu a UI náhľad
  klavesnica(ulohy, conn, user_id)       reply klávesnica: „✅ Hotovo: <názov≤28>“ (max 4) + „📋 Všetky otvorené prípady“ (ako notify.claude_keyboard / tg_ask.py)
  poslat(conn, user_id, kedy, now, …)    beh v registri (beh_start → kroky → beh_koniec ok|warn) + notify.send_telegram; nikdy nevyhodí výnimku
  due(conn, user_id, kedy, now)          má sa teraz poslať? (enabled, register zapnutá, last_day ≠ dnes, čas ≤ now < čas + OKNO_SEC, backoff)
  tick(now)                              plánovač (app._scheduler, každých 30 s) – vlastný try/except (B11: chyba nesmie zhodiť ranný súhrn ani fetch)
  riadok_suhrn(conn, user_id, now)       „Úlohy: N dnes · M po termíne“ pre reports.produce_posta
  stav(conn, user_id, now)               pre manifest akciu `kontroly` (UI): nastavenia, posledné behy, náhľady

Nastavenia (settings admina – rovnaký vzor ako reports): kontroly.enabled (predvolené 1), kontroly.rano (07:00), kontroly.poobede (16:00);
interné: kontroly.last_rano_day / kontroly.last_poobede_day (dedup = 1 odoslanie denne), kontroly.last_try_<kedy>, kontroly.fail_<kedy>.
Okno odoslania: len OKNO_SEC (90 min) po nastavenom čase – po reštarte služby neskôr v ten deň sa stará kontrola spätne NEPOSIELA
(dedup kľúč sa neoznačí, nasledujúci deň pôjde normálne). Rešpektuje OFFICE_AI_NOTIFY=0 a notify.enabled. Register: kľúče KEY_RANO /
KEY_POOBEDE vznikajú pri prvom ticku/akcii (nie pri init_db – počty registra pri init_db sa nemenia); `zapnuta`=0 v registri (dlaždica) = nič sa nepošle.
Behy neobsahujú názvy úloh (len počty) – obsah úloh ide len do TG správy a UI náhľadu.
"""
import os
import re
import time
from datetime import date, datetime, timedelta

from src.store import db
from src.i18n import Tx, Txi, Txn, Tx_, den as _den_kratko, instalacne

KEY_RANO = "denna-kontrola-rano"
KEY_POOBEDE = "denna-kontrola-poobede"
KEDY = ("rano", "poobede")
KEYS = {"rano": KEY_RANO, "poobede": KEY_POOBEDE}

SETTING_ENABLED = "kontroly.enabled"
SETTING_CAS = {"rano": "kontroly.rano", "poobede": "kontroly.poobede"}
SETTING_LAST_DAY = {"rano": "kontroly.last_rano_day", "poobede": "kontroly.last_poobede_day"}
SETTING_LAST_TRY = {"rano": "kontroly.last_try_rano", "poobede": "kontroly.last_try_poobede"}
SETTING_FAIL_N = {"rano": "kontroly.fail_rano", "poobede": "kontroly.fail_poobede"}
DEFAULT_CAS = {"rano": (7, 0), "poobede": (16, 0)}

OKNO_SEC = 90 * 60                 # odoslať len do 90 min po čase (štart služby neskôr = kontrola sa už neposiela)
RETRY_SEC = 600                    # po neúspechu ďalší pokus najskôr o 10 min (vzor reports)
MAX_FAILS = 3                      # po 3 neúspechoch deň uzavrieť
MAX_RIADKOV = 12                   # riadkov na sekciu, zvyšok „… a N ďalších“
MAX_TLACIDIEL = 4
TLACIDLO_MAX = 28                  # znakov názvu úlohy na tlačidle (mobil oreže dlhé texty)
TLACIDLO_PREFIX = Tx_("✅ Hotovo: ")
TLACIDLO_PRIPADY = Tx_("📋 Všetky otvorené prípady")   # rovnaký text ako notify.claude_keyboard a tg_ask.py (klávesnica prípadov ostáva funkčná)
NAZOV_MAX = 60
ACTOR = "automation"
DAYS = (Tx_("pondelok"), Tx_("utorok"), Tx_("streda"), Tx_("štvrtok"), Tx_("piatok"), Tx_("sobota"), Tx_("nedeľa"))
PRIORITA = {"crit": Tx_("kritická"), "high": Tx_("vysoká"), "act": Tx_("akcia"), "info": "info", "noise": Tx_("nízka")}
_CAS_RE = re.compile(r"^(\d{1,2}):(\d{2})$")

KROKY = [Tx_("načítať úlohy"), Tx_("zostaviť správu"), Tx_("poslať TG")]
REGISTER = {
    "rano": {"key": KEY_RANO, "nazov": Tx_("Denná kontrola ráno – úlohy dnes a po termíne"), "zdroj": "cas",
             "kde": "v6 _scheduler", "kroky": KROKY, "vlastnik": "office-core", "rezim": "auto",
             "vystup": Tx_("1 Telegram správa: úlohy dnes + po termíne (+ kalendár dnes), tlačidlá „✅ Hotovo“; riadok v rannom súhrne")},
    "poobede": {"key": KEY_POOBEDE, "nazov": Tx_("Denná kontrola poobede – úlohy na zajtra"), "zdroj": "cas",
                "kde": "v6 _scheduler", "kroky": KROKY, "vlastnik": "office-core", "rezim": "auto",
                "vystup": Tx_("1 Telegram správa: úlohy na zajtra (+ kalendár zajtra)")},
}


# ── nastavenia ────────────────────────────────────────────────────────────────
def enabled(conn, user_id):
    return str(db.get_setting(conn, SETTING_ENABLED, user_id) or "1") == "1"


def parse_cas(raw):
    """'HH:MM' → (hh, mm) | None pri chybnom formáte."""
    m = _CAS_RE.match(str(raw or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return int(m.group(1)), int(m.group(2))


def cas(conn, user_id, kedy):
    """(hh, mm) z kontroly.rano / kontroly.poobede; chybný formát → predvolené 07:00 / 16:00."""
    return parse_cas(db.get_setting(conn, SETTING_CAS[kedy], user_id)) or DEFAULT_CAS[kedy]


def fmt_cas(hm):
    return f"{hm[0]:02d}:{hm[1]:02d}"


def _check_kedy(kedy):
    if kedy not in KEDY:
        raise ValueError(Tx("kedy: {kedy} (povolené rano|poobede)", kedy=repr(kedy)))


def _day(now):
    return date.fromtimestamp(now)


def _fmt_den(d, s_rokom=False):
    # krok 4c (23. 11. 2026): správa odchádza správcovi → deň a dátum v jazyku inštalácie (slovensky znak po znaku ako doteraz)
    return f"{Txi(DAYS[d.weekday()])} {_datum(d)}" + (f" {d.year}" if s_rokom else "")


def _datum(d):
    return instalacne(lambda: _den_kratko(d, f"{d.day}. {d.month}."))


def _clip(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


# ── dáta ──────────────────────────────────────────────────────────────────────
def ulohy_na_den(conn, user_id, den):
    """Otvorené úlohy s termínom v daný deň (due 'YYYY-MM-DD' alebo s časom – porovnáva sa prvých 10 znakov)."""
    rows = conn.execute(
        "SELECT id, title, due, priority FROM tasks WHERE user_id=? AND status='open' AND due IS NOT NULL AND due!='' "
        "AND substr(due,1,10)=? ORDER BY CASE priority WHEN 'crit' THEN 0 WHEN 'high' THEN 1 WHEN 'act' THEN 2 ELSE 3 END, due, title",
        (int(user_id), den.isoformat())).fetchall()
    return [dict(r) for r in rows]


def ulohy_po_termine(conn, user_id, den):
    """Otvorené úlohy s termínom pred daným dňom (najstaršie prvé)."""
    rows = conn.execute(
        "SELECT id, title, due, priority FROM tasks WHERE user_id=? AND status='open' AND due IS NOT NULL AND due!='' "
        "AND substr(due,1,10)<? ORDER BY due, title", (int(user_id), den.isoformat())).fetchall()
    return [dict(r) for r in rows]


def udalosti_na_den(conn, user_id, den):
    """Udalosti kalendára začínajúce v daný deň (events.start ISO 'YYYY-MM-DDTHH:MM:SS'). Tabuľka chýba / iné stĺpce → [] (fail-open)."""
    try:
        rows = conn.execute("SELECT id, summary, start, location FROM events WHERE user_id=? AND substr(start,1,10)=? ORDER BY start",
                            (int(user_id), den.isoformat())).fetchall()
    except Exception:   # noqa: BLE001 — kalendár zatiaľ bez dát/stĺpcov (B4) → sekcia sa vynechá
        return []
    return [dict(r) for r in rows]


def _riadok_ulohy(u, den):
    """„• názov (termín, priorita)“ – termín: dnes/zajtra = len priorita; po termíne = dátum + počet dní."""
    casti = []
    d = None
    try:
        d = date.fromisoformat(str(u.get("due") or "")[:10])
    except ValueError:
        pass
    if d is not None and d < den:
        n = (den - d).days
        casti.append(Txi("{datum}, {n} {dni} po termíne", datum=_datum(d), n=n,
                         dni=instalacne(lambda: Txn(n, 'deň' if n == 1 else ('dni' if n < 5 else 'dní')))))
    elif d is not None and d != den:
        casti.append(_datum(d))
    k = u.get("priority") or ""
    p = PRIORITA.get(k)
    if p:
        casti.append(p if k == "info" else Txi(p))      # „info“ je v oboch jazykoch rovnaké a v slovníku nie je
    return f"• {_clip(u.get('title') or Txi('(bez názvu)'), NAZOV_MAX)}" + (f" ({', '.join(casti)})" if casti else "")


def _riadok_udalosti(e):
    t = str(e.get("start") or "")
    hhmm = t[11:16] if len(t) >= 16 else ""
    kde = f" – {_clip(e.get('location'), 30)}" if e.get("location") else ""
    return f"• {hhmm + ' ' if hhmm else ''}{_clip(e.get('summary') or Txi('(bez názvu)'), NAZOV_MAX)}{kde}"


def _sekcia(nadpis, riadky):
    out = [f"{nadpis} ({len(riadky)})"] + riadky[:MAX_RIADKOV]
    if len(riadky) > MAX_RIADKOV:
        out.append(Txi("… a {len(riadky) - MAX_RIADKOV} ďalších", **{"len(riadky) - MAX_RIADKOV": len(riadky) - MAX_RIADKOV}))
    return out


def zostav(conn, user_id, kedy, now=None):
    """Podklad správy: {kedy, den, text, ulohy (pre tlačidlá: dnes + po termíne | zajtra), udalosti, pocty{dnes, po_termine, zajtra, udalosti}}."""
    _check_kedy(kedy)
    now = time.time() if now is None else now
    uid = int(user_id)
    dnes = _day(now)
    if kedy == "rano":
        dnes_u = ulohy_na_den(conn, uid, dnes)
        po = ulohy_po_termine(conn, uid, dnes)
        ev = udalosti_na_den(conn, uid, dnes)
        lines = [Txi("🗓 Ranná kontrola · {_fmt_den(dnes, True)}", **{"_fmt_den(dnes, True)": _fmt_den(dnes, True)})]
        if dnes_u:
            lines += _sekcia(Txi("📌 Úlohy dnes"), [_riadok_ulohy(u, dnes) for u in dnes_u])
        if po:
            lines += _sekcia(Txi("⏰ Po termíne"), [_riadok_ulohy(u, dnes) for u in po])
        if ev:
            lines += _sekcia(Txi("📅 Kalendár dnes"), [_riadok_udalosti(e) for e in ev])
        if not dnes_u and not po and not ev:
            lines.append(Txi("Žiadne úlohy na dnes ani po termíne. 👍"))
        ulohy = dnes_u + po
        pocty = {"dnes": len(dnes_u), "po_termine": len(po), "zajtra": 0, "udalosti": len(ev)}
        den = dnes
    else:
        zajtra = dnes + timedelta(days=1)
        zaj_u = ulohy_na_den(conn, uid, zajtra)
        ev = udalosti_na_den(conn, uid, zajtra)
        lines = [Txi("🗓 Poobedná kontrola · zajtra {_fmt_den(zajtra)}", **{"_fmt_den(zajtra)": _fmt_den(zajtra)})]
        if zaj_u:
            lines += _sekcia(Txi("📌 Úlohy na zajtra"), [_riadok_ulohy(u, zajtra) for u in zaj_u])
        if ev:
            lines += _sekcia(Txi("📅 Kalendár zajtra"), [_riadok_udalosti(e) for e in ev])
        if not zaj_u and not ev:
            lines.append(Txi("Žiadne úlohy na zajtra. 👍"))
        ulohy = zaj_u
        pocty = {"dnes": 0, "po_termine": 0, "zajtra": len(zaj_u), "udalosti": len(ev)}
        den = zajtra
    return {"kedy": kedy, "den": den.isoformat(), "text": "\n".join(lines)[:4000], "ulohy": ulohy, "udalosti": ev, "pocty": pocty}


def compose(conn, user_id, kedy, now=None):
    """Text správy pre Telegram (čistý text). kedy = 'rano' (dnes + po termíne + kalendár dnes) | 'poobede' (zajtra)."""
    return zostav(conn, user_id, kedy, now)["text"]


def vysledok_text(pocty, kedy):
    if kedy == "rano":
        s = Txi("{1} úloh dnes, {2} po termíne", **{"1": pocty['dnes'], "2": pocty['po_termine']})
    else:
        s = Txi("{1} úloh zajtra", **{"1": pocty['zajtra']})
    return s + (Txi(", {1} udalostí", **{"1": pocty['udalosti']}) if pocty.get("udalosti") else "")


def riadok_suhrn(conn, user_id, now=None):
    """Riadok do ranného súhrnu (reports.produce_posta): „Úlohy: N dnes · M po termíne“."""
    now = time.time() if now is None else now
    d = _day(now)
    return Txi("Úlohy: {len(ulohy_na_den(conn, user_id, d))} dnes · {len(ulohy_po_termine(conn, user_id, d))} po termíne", **{"len(ulohy_na_den(conn, user_id, d))": len(ulohy_na_den(conn, user_id, d)), "len(ulohy_po_termine(conn, user_id, d))": len(ulohy_po_termine(conn, user_id, d))})


# ── klávesnica ────────────────────────────────────────────────────────────────
def tlacidlo(title):
    return Txi(TLACIDLO_PREFIX) + _clip(title or Txi("(bez názvu)"), TLACIDLO_MAX)   # krok 4e: jazyk inštalácie; rozpoznanie hotovo_sluzba.prefixy()


def klavesnica(ulohy, conn=None, user_id=1):
    """ReplyKeyboardMarkup: otvorená otázka centrály navrchu (notify.claude_question_rows – ako každá notifikácia v6), potom
    „✅ Hotovo: <názov>“ 1 na riadok pre max MAX_TLACIDIEL úloh, nakoniec „📋 Všetky otvorené prípady“. Texty tlačidiel príde ako
    bežná správa usera do centrály (Telegram plugin) – spracovanie: sessions/…-A3.md „Pre centrálu“."""
    rows = []
    if conn is not None:
        try:
            from src.modules import notify
            rows += notify.claude_question_rows(conn, user_id)
        except Exception:   # noqa: BLE001
            pass
    rows += [[{"text": tlacidlo(u.get("title"))}] for u in (ulohy or [])[:MAX_TLACIDIEL]]
    rows.append([{"text": Txi(TLACIDLO_PRIPADY)}])
    return {"keyboard": rows, "one_time_keyboard": False, "resize_keyboard": True,
            "input_field_placeholder": Txi("✅ Hotovo: <úloha> alebo správa…")}


# ── register + beh + odoslanie ────────────────────────────────────────────────
def zaregistruj(conn, user_id, kedy):
    """Založí/aktualizuje záznam registra (spúšťač podľa nastaveného času). `zapnuta` len pri prvom založení (1) – vypnutie z dlaždice ostáva."""
    from src.modules import automatizacia
    r = REGISTER[kedy]     # názov, kroky a výstup sa ukladajú do registra automatizácií → jazyk inštalácie
    rec = dict(r, nazov=Txi(r["nazov"]), kroky=[Txi(k) for k in r["kroky"]], vystup=Txi(r["vystup"]), spustac=Txi("{fmt_cas(cas(conn, user_id, kedy))} denne", **{"fmt_cas(cas(conn, user_id, kedy))": fmt_cas(cas(conn, user_id, kedy))}))
    a = automatizacia.get_automation(conn, rec["key"])
    rec["zapnuta"] = 1 if a is None else int(bool(a.get("zapnuta")))   # NOT NULL v schéme → pri existujúcom zázname sa hodnota prenáša (vypnutie z dlaždice ostáva)
    return automatizacia.register_upsert(conn, rec)


def zapnuta_v_registri(conn, kedy):
    from src.modules import automatizacia
    a = automatizacia.get_automation(conn, KEYS[kedy])
    return True if a is None else bool(a.get("zapnuta"))


def poslat(conn, user_id, kedy, now=None, actor=ACTOR, trigger_ref=None):
    """Zostaví a pošle kontrolu, zapíše beh (ok | warn pri zlyhaní TG | error pri výnimke). Nikdy nevyhodí výnimku.
    → {ok, sent, reason, run_id, text, pocty, status}. OFFICE_AI_NOTIFY=0 alebo notify.enabled=0 → beh skipped, nič sa neposiela."""
    from src.modules import automatizacia, notify
    _check_kedy(kedy)
    now = time.time() if now is None else now
    uid = int(user_id)
    out = {"ok": False, "sent": False, "reason": "", "run_id": None, "text": "", "pocty": {}, "status": "error", "kedy": kedy}
    run_id = None
    try:
        zaregistruj(conn, uid, kedy)
        run_id = automatizacia.beh_start(conn, KEYS[kedy], trigger_ref=trigger_ref, actor=actor, user_id=uid)
        out["run_id"] = run_id
        t0 = time.time()
        z = zostav(conn, uid, kedy, now)
        out["text"], out["pocty"] = z["text"], z["pocty"]
        automatizacia.beh_krok(conn, run_id, Txi(KROKY[0]), "ok", ms=int((time.time() - t0) * 1000), detail=vysledok_text(z["pocty"], kedy))
        automatizacia.beh_krok(conn, run_id, Txi(KROKY[1]), "ok", detail=Txi("{1} zn., {2} tlačidiel", **{"1": len(z['text']), "2": min(len(z['ulohy']), MAX_TLACIDIEL)}))
        if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0" or not notify.enabled(conn, uid):
            out["reason"] = "OFFICE_AI_NOTIFY=0" if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0" else "notify.enabled=0"
            automatizacia.beh_krok(conn, run_id, Txi(KROKY[2]), "skipped", detail=out["reason"])
            automatizacia.beh_koniec(conn, run_id, "skipped", vysledok=vysledok_text(z["pocty"], kedy) + Txi(" (neposlané)"), chyba=out["reason"])
            out["status"] = "skipped"
            conn.commit()
            return out
        t1 = time.time()
        sent = bool(notify.send_telegram(z["text"], uid, conn, reply_markup=klavesnica(z["ulohy"], conn, uid)))
        ms = int((time.time() - t1) * 1000)
        if sent:
            automatizacia.beh_krok(conn, run_id, Txi(KROKY[2]), "ok", ms=ms)
            automatizacia.beh_koniec(conn, run_id, "ok", vysledok=vysledok_text(z["pocty"], kedy))
            out.update(ok=True, sent=True, status="ok")
        else:
            out["reason"] = Tx("Telegram neprijal (pozri log servera)")
            automatizacia.beh_krok(conn, run_id, Txi(KROKY[2]), "warn", ms=ms, detail=out["reason"])
            automatizacia.beh_koniec(conn, run_id, "warn", vysledok=vysledok_text(z["pocty"], kedy), chyba=out["reason"])
            out["status"] = "warn"
        conn.commit()
    except Exception as e:   # noqa: BLE001 — fail-open: beh error, volajúci (scheduler) beží ďalej
        out["reason"] = f"{type(e).__name__}: {str(e)[:160]}"
        print(f"⚠️ denné kontroly {kedy}: {out['reason']}")
        try:
            if run_id is not None:
                automatizacia.beh_koniec(conn, run_id, "error", chyba=out["reason"])
            conn.commit()
        except Exception:   # noqa: BLE001
            pass
    return out


def due(conn, user_id, kedy, now=None):
    """Má sa teraz poslať? → (bool, dôvod). enabled, register zapnutá, dnes neposlané (last_day), čas ≤ now < čas + OKNO_SEC, backoff po chybe."""
    now = time.time() if now is None else now
    if not enabled(conn, user_id):
        return False, f"{SETTING_ENABLED}=0"
    if not zapnuta_v_registri(conn, kedy):
        return False, Tx("vypnutá v registri")
    lt = time.localtime(now)
    day = time.strftime("%Y-%m-%d", lt)
    if str(db.get_setting(conn, SETTING_LAST_DAY[kedy], user_id) or "") == day:
        return False, Tx("dnes už poslané")
    hh, mm = cas(conn, user_id, kedy)
    start = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, 0, 0, -1))
    if now < start:
        return False, Tx("pred {hh}:{mm}", hh=format(hh, "02d"), mm=format(mm, "02d"))
    if now >= start + OKNO_SEC:
        return False, Tx("mimo okna ({hh}:{mm} + {OKNO_SEC // 60} min) – dnes sa už neposiela", hh=format(hh, "02d"), mm=format(mm, "02d"), **{"OKNO_SEC // 60": OKNO_SEC // 60})
    try:
        last_try = float(db.get_setting(conn, SETTING_LAST_TRY[kedy], user_id) or 0)
    except ValueError:
        last_try = 0
    if now - last_try < RETRY_SEC:
        return False, Tx("čaká na ďalší pokus")
    return True, ""


def tick(now=None):
    """Volané zo scheduler slučky app.py (každých 30 s). Pošle rannú a poobednú kontrolu adminovi raz denne po nastavenom čase
    (len v okne OKNO_SEC). Vlastný try/except – chyba nikdy nezhodí ranný súhrn ani fetch v tom istom tiku (recap B11).
    → {kedy: výsledok poslat} | None."""
    now = time.time() if now is None else now
    if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0":
        return None
    out = None
    try:
        conn = db.get_conn()
        try:
            from src.modules import reports, notify
            uid = reports.admin_uid(conn)
            if not notify.enabled(conn, uid):
                return None
            lt = time.localtime(now)
            day = time.strftime("%Y-%m-%d", lt)
            for kedy in KEDY:
                ok, _why = due(conn, uid, kedy, now)
                if not ok:
                    continue
                res = poslat(conn, uid, kedy, now)
                out = dict(out or {}, **{kedy: res})
                try:
                    fails = int(db.get_setting(conn, SETTING_FAIL_N[kedy], uid) or 0)
                except ValueError:
                    fails = 0
                if res["sent"]:
                    db.set_settings(conn, {SETTING_LAST_DAY[kedy]: day, SETTING_LAST_TRY[kedy]: str(int(now)), SETTING_FAIL_N[kedy]: "0"}, uid)
                    print(f"⏱ denná kontrola {kedy} {day}: odoslaná ({vysledok_text(res['pocty'], kedy)})")
                else:
                    fails += 1
                    upd = {SETTING_LAST_TRY[kedy]: str(int(now)), SETTING_FAIL_N[kedy]: str(fails)}
                    if fails >= MAX_FAILS:
                        upd[SETTING_LAST_DAY[kedy]] = day
                        upd[SETTING_FAIL_N[kedy]] = "0"
                    db.set_settings(conn, upd, uid)
                    print(f"⚠️ denná kontrola {kedy} {day}: neodoslaná ({res['reason']}), pokus {fails}/{MAX_FAILS}")
        finally:
            conn.close()
    except Exception as e:   # noqa: BLE001
        print(f"⚠️ denné kontroly tick: {type(e).__name__}: {str(e)[:160]}")
    return out


# ── stav pre UI (manifest akcia `kontroly`) ───────────────────────────────────
def stav(conn, user_id, now=None):
    """Nastavenia, posledné behy oboch kľúčov, náhľady textov (len compose, bez odoslania), stav dedup pre dnešok."""
    from src.modules import automatizacia
    now = time.time() if now is None else now
    uid = int(user_id)
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    out = {"enabled": enabled(conn, uid), "rano": fmt_cas(cas(conn, uid, "rano")), "poobede": fmt_cas(cas(conn, uid, "poobede")),
           "okno_min": OKNO_SEC // 60, "den": day, "notify_enabled": db.get_setting(conn, "notify.enabled", uid) == "1",
           "notify_env": os.environ.get("OFFICE_AI_NOTIFY", "1") != "0", "kluce": dict(KEYS), "behy": {}, "nahlad": {}, "pocty": {},
           "dnes_poslane": {}, "zapnuta_v_registri": {}}
    for kedy in KEDY:
        z = zostav(conn, uid, kedy, now)
        out["nahlad"][kedy] = z["text"]
        out["pocty"][kedy] = z["pocty"]
        out["behy"][kedy] = automatizacia.posledny_beh(conn, KEYS[kedy])
        out["dnes_poslane"][kedy] = str(db.get_setting(conn, SETTING_LAST_DAY[kedy], uid) or "") == day
        out["zapnuta_v_registri"][kedy] = zapnuta_v_registri(conn, kedy)
    return out
