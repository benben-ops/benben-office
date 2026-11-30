"""Komunikačný firewall F1 (11. 11. 2026, plans/plan-komunikacny-firewall-v1-2026-11-11.md, súhlas usera TG).

Princíp: VŠETKA odchádzajúca komunikácia služby a Claude (e-mail, Telegram, chat Správy) je zakázaná okrem
adresátov v povolených skupinách. Ľudský používateľ z UI (actor ui|chat|telegram|owner) je vždy povolený (skupina ADMIN,
len audit). Skupiny v settings user 1 (`comm.groups`, JSON; defaulty v db.APP_DEFAULTS — nikdy tiché fallbacky):
  AUTO        členovia = prípady s príznakom auto (`cases.auto`, modul case_auto); adresát e-mail/doména/účastník prípadu
              alebo Telegram kontakt prípadu (case_parties „tg:<chat_id>"); platí limit 40/deň + prednosť človeka
              (case_auto.check); chýbajúca povinná kópia (cc_povinne) sa NEzamieta — vráti sa `cc_add` a volajúci ju doplní.
  INTERNE     vlastné adresy usera (clenovia) + e-maily vlastných účtov (tabuľka accounts) + Telegram chaty používateľov
              služby (settings notify.telegram_chat_id) + chat Správy s používateľom v role admin; bez limitu.
  SYSTEM      len pre uvedené akcie (len_akcie: reviews, mail_unread_tick, reset_hesla, notify_admin); clenovia + reviews.to_addr;
              Telegram chat admina (notify._chat_id) je SYSTEM vždy.
  JEDNORAZOVO tickety `comm.tickets` (adresa alebo chat_id, platnosť 24 h; vznikajú len akciou comm_ticket_set), limit 5/deň.
Poradie vyhodnotenia: ADMIN → SYSTEM (ak akcia v len_akcie) → AUTO → INTERNE → JEDNORAZOVO → deny (comm.firewall.default).
Audit: každé rozhodnutie = audit_log akcia comm_allow / comm_deny (actor, kanál, adresát, skupina, dôvod, stage);
stage=navrh (návrh akcie v orchestrátore) | vykonanie (confirm / priame odoslanie) — limit JEDNORAZOVO počíta len vykonanie;
stage=hook (F2, 11. 11. 2026: PreToolUse hook Claude Code nad DB otvorenou read-only) — rozhodnutie BEZ auditu v DB, loguje ho hook sám.
Funkcie commitujú audit (commit=True) — rozhodnutie nesmie zmiznúť, ak volajúci spojenie zavrie bez commitu (confirm_action).
Menu Komunikácia v1 (16. 11. 2026, plans/plan-menu-komunikacia-v1-2026-11-16.md): M3 — `check(..., attachments=N)`: správa s prílohami
adresátovi-osobe s `media_odoslanie = 0` sa AI (každý actor mimo HUMAN_ACTORS) zamietne; interný adresát (INTERNE) a človek z UI sa
neobmedzujú. M5 — INTERNE „vlastné účty“ = len schránky účtov typu správca (users.role = 'admin').
Komunikácia v2 krok 4 (16. 11. 2026, plans/plan-komunikacia-v2-krok04-2026-11-16.md): `attachments` smie byť aj ZOZNAM `[{typ, size_bytes}]`
(src/modules/prilohy_typy.py) — po hlavnom prepínači sa posúdi typ a veľkosť každej prílohy podľa karty osoby; číslo = správanie ako doteraz.
Komunikácia v2 krok 10a (16. 11. 2026, plans/plan-komunikacia-v2-krok10a-2026-11-16.md): `posud_system` — systémové správy a moduly mimo `check`
(ranný súhrn Ekonomiky, report zálohy, monitor dropletov, upozornenie na neprečítanú správu, obnova hesla; volané aj cez scripts/comm_check.py).
Režim `comm.system_rezim`: `zapisuj` (predvolené — len zápis do prehľadu, NIČ sa nezastaví) | `vynucuj` (zamietnuté sa neodošle); mení ho
len akcia správcu `comm_system_rezim_set`. `zapis_human` — odoslanie človeka z aplikácie (len zápis, človek sa neobmedzuje).
Audit `comm_system` / `comm_human`: bez textu správy, adresát len skrátene (posledné 4 číslice chatu; prvé písmeno + doména e-mailu).
Overený pôvod aktéra (23. 11. 2026, docs/plans/plan-poistka-overeny-povod-aktera-v1-2026-11-23.md): ľudské meno aktéra (HUMAN_ACTORS) platí len
so značkou pôvodu (src/modules/povod.py – relácia prehliadača, príkaz Telegramu používateľa služby; pri doručení z fronty značka uložená pri
zaradení). Ľudské meno BEZ značky = neoverený aktér: posúdi sa podľa pravidiel ako AI a zapíše sa audit `comm_povod`. Režim `comm.povod_rezim`:
`zapisuj` (predvolené — rozhodnutie ostáva ako doteraz, zápis hovorí „bolo by zamietnuté“) | `vynucuj` (platí výsledok pravidiel).
Na `vynucuj` prepína len správca s overeným pôvodom (akcia `comm_povod_rezim_set`); späť na `zapisuj` každý správca."""
import datetime
import json
import re

from src.store import db
from src.modules import audit, case_auto, komunikacia, povod, prilohy_typy
from src import i18n
from src.i18n import Txi


class Dovod(str):
    """Dôvod rozhodnutia poistky v dvoch jazykoch (krok 7 angličtiny, 23. 11. 2026): hodnota = jazyk volajúceho (vracia sa mu),
    `audit` = to isté znenie v jazyku inštalácie (ide do detailu auditu). V slovenčine na slovenskej inštalácii sú obe rovnaké."""
    audit = None


def _audit(v):
    """Znenie do auditu: jazyk inštalácie pri dôvode poistky, inak text tak, ako je (dôvody iných modulov sú už v jazyku inštalácie)."""
    return v.audit if isinstance(v, Dovod) and v.audit is not None else v


def Tx(text, /, **hodnoty):
    """Dôvod poistky: ako i18n.Tx (jazyk volajúceho), navyše nesie znenie pre audit v jazyku inštalácie. Vnorený dôvod sa do auditu
    dosadí vo svojom znení pre audit."""
    d = Dovod(i18n.Tx(text, **hodnoty))
    d.audit = i18n.Txi(text, **{k: _audit(v) for k, v in hodnoty.items()})
    return d


def _chyba(e):
    """Text výnimky poistky aj s jej znením pre audit (str(e) by ho zahodilo)."""
    return e.args[0] if e.args and isinstance(e.args[0], Dovod) else str(e)


def _von(dovod):
    """Dôvod pre volajúceho ako obyčajný text (v jeho jazyku)."""
    return str.__str__(dovod) if isinstance(dovod, Dovod) else dovod


def _pripad_povoleny(conn, c, user_id):
    """case_auto.check + dôvod zamietnutia aj v jazyku inštalácie (modul prípadov ho skladá v jazyku volajúceho; len čítanie)."""
    ch = case_auto.check(conn, c, user_id)
    if not ch["allowed"] and i18n.jazyk() != i18n.jazyk_instalacie():
        d = Dovod(ch["reason"])
        d.audit = i18n.instalacne(lambda: case_auto.check(conn, c, user_id)["reason"])
        ch = {**ch, "reason": d}
    return ch

FIREWALL_KEY = "comm.firewall"
GROUPS_KEY = "comm.groups"
TICKETS_KEY = "comm.tickets"
TICKET_HOURS = 24
HUMAN_ACTORS = ("ui", "chat", "telegram", "owner")   # človek v UI / Telegram príkazy prihláseného usera; claude*, mcp, rule, system… = pravidlá
ADMIN_GROUP = "ADMIN"
ALLOW, DENY = "comm_allow", "comm_deny"
CHANNELS = ("email", "tg", "chat")


def _cfg(conn, key, user_id=1):
    """JSON nastavenie (settings user 1 → APP_DEFAULTS). Chýbajúci kľúč alebo neplatný JSON → ValueError (žiadny tichý fallback)."""
    raw = db.get_setting(conn, key, user_id)
    if raw in (None, ""):
        raise ValueError(Tx("chýba nastavenie {key}", key=key))
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        raise ValueError(Tx("neplatná konfigurácia {key} (JSON)", key=key))


def groups(conn, user_id=1):
    return _cfg(conn, GROUPS_KEY, user_id)


def _norm(v):
    return str(v or "").strip().lower().strip("<>")


def _addr_list(v):
    """to/cc: str (aj CSV) | list | int (chat_id) → zoznam normalizovaných reťazcov."""
    if v is None:
        return []
    if isinstance(v, (list, tuple, set)):
        items = list(v)
    else:
        items = str(v).split(",")
    return [_norm(x) for x in items if _norm(x)]


# ── tickety JEDNORAZOVO ──────────────────────────────────────────────────────
def tickets(conn, user_id=1, now=None):
    """Platné tickety [{adresa, platnost_do, dovod, vytvoril}] (expirované sa vynechajú)."""
    now = now or datetime.datetime.now()
    out = []
    for t in _cfg(conn, TICKETS_KEY, user_id) or []:
        try:
            if datetime.datetime.fromisoformat(str(t.get("platnost_do"))) > now:
                out.append(t)
        except (TypeError, ValueError):
            continue
    return out


def ticket_set(conn, user_id, adresa, dovod, vytvoril, hodiny=TICKET_HOURS):
    """Nový ticket (adresa e-mail alebo chat_id) na `hodiny` (default 24). Expirované tickety sa pri zápise odstránia. Audit comm_ticket_set."""
    a = _norm(adresa)
    if not a:
        raise ValueError(Tx("adresa je povinná"))
    now = datetime.datetime.now()
    cur = tickets(conn, user_id, now)
    until = (now + datetime.timedelta(hours=int(hodiny or TICKET_HOURS))).replace(microsecond=0).isoformat()
    cur = [t for t in cur if _norm(t.get("adresa") or t.get("chat_id")) != a]
    cur.append({"adresa": a, "platnost_do": until, "dovod": str(dovod or "")[:200], "vytvoril": str(vytvoril or "")[:40]})
    db.set_settings(conn, {TICKETS_KEY: json.dumps(cur, ensure_ascii=False)}, user_id)
    audit.log(conn, user_id, vytvoril, "comm_ticket_set", a, None, ok=True, detail=Txi("do {until} dovod={1}", until=until, **{"1": dovod or '-'}), commit=True)
    return {"adresa": a, "platnost_do": until, "pocet": len(cur)}


def _midnight_ts():
    return int(datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def _count_today(conn, user_id, group, target):
    row = conn.execute("SELECT COUNT(*) FROM audit_log WHERE user_id=? AND action=? AND target=? AND ts>=? AND detail LIKE ?",
                       (int(user_id), ALLOW, target, _midnight_ts(), f"stage=vykonanie skupina={group} %")).fetchone()
    return int(row[0] if row else 0)


# ── členstvá ────────────────────────────────────────────────────────────────
def _auto_case_for(conn, user_id, channel, rcpt, auto_cases):
    """Adresát → id prípadu v skupine AUTO alebo None. v3.1 (16. 11. 2026, plán v3.1 Z6) — jeden zdroj:
    adresát s osobou (kanál e-mail/tg v osoba_kanaly) → rozhoduje OSOBA: Auto, aktívna a oprávnenie odoslanie = 1, inak None;
    adresát bez osoby → doterajšia cesta cez prípad (_auto_case_cases), overená cez case_auto.is_auto.
    `auto_cases` = case_auto.effective_auto_cases (to, čo naozaj platí)."""
    o = komunikacia.osoba_by_kanal(conn, channel, rcpt) if channel in ("email", "tg") else None
    if o:
        if not (int(o["auto"] or 0) and int(o["aktivny"] or 0) and int(komunikacia.opravnenia(conn, o).get("odoslanie") or 0)):
            return None
        return (_auto_case_cases(conn, user_id, channel, rcpt, auto_cases) if auto_cases else None) \
            or komunikacia.case_id_for_kanal(conn, user_id, channel, rcpt)
    c = _auto_case_cases(conn, user_id, channel, rcpt, auto_cases) if auto_cases else None
    return c if c and case_auto.is_auto(conn, c, user_id) else None


def _odoslanie_vypnute(conn, channel, rcpt):
    """v3.1 (Z6): adresát patrí osobe, ktorá má vypnuté odoslanie (prepínač osoby alebo profil spamer/atacker)."""
    if channel not in ("email", "tg"):
        return False
    o = komunikacia.osoba_by_kanal(conn, channel, rcpt)
    return bool(o and not int(komunikacia.opravnenia(conn, o).get("odoslanie") or 0))


def _prilohy_vypnute(conn, channel, rcpt):
    """Menu Komunikácia M3: adresát patrí osobe, ktorá má vypnuté posielanie príloh (osoba_opravnenia.media_odoslanie = 0)."""
    if channel not in ("email", "tg"):
        return False
    o = komunikacia.osoba_by_kanal(conn, channel, rcpt)
    return bool(o and not int(komunikacia.opravnenia(conn, o).get("media_odoslanie") or 0))


def _auto_case_cases(conn, user_id, channel, rcpt, auto_cases):
    """cases.auto: e-mail: adresa | doména | kľúč prípadu (cases_v6.case_key_for) | účastník prípadu (case_parties.addresses);
    tg: kontakt prípadu (tg:<chat_id>); chat: adresát je priamo id prípadu vlákna."""
    if channel == "tg":
        from src.modules import messages_tg
        try:
            c = messages_tg.contact_case(conn, user_id, int(rcpt))
        except (TypeError, ValueError):
            c = None
        cid = _norm(c["case_id"]) if c else None
        return cid if cid in auto_cases else None
    if channel == "chat":
        return rcpt if rcpt in auto_cases else None
    cands = {rcpt}
    if "@" in rcpt:
        cands.add(rcpt.split("@", 1)[1])
        try:
            from src.modules import cases_v6
            key, _k = cases_v6.case_key_for(conn, rcpt)
            if key:
                cands.add(_norm(key))
        except Exception:   # kľúč prípadu je len ďalší kandidát; chyba nesmie zhodiť firewall
            pass
    for c in cands:
        if c in auto_cases:
            return c
    from src.modules import messages_tg
    for p in conn.execute("SELECT case_id, addresses FROM case_parties WHERE user_id=?", (int(user_id),)):
        if _norm(p["case_id"]) in auto_cases and rcpt in [_norm(a) for a in messages_tg._parse_addresses(p["addresses"])]:
            return _norm(p["case_id"])
    return None


def _interne(conn, user_id, channel, rcpt, cfg):
    members = {_norm(x) for x in (cfg.get("clenovia") or [])}
    if rcpt in members:
        return True
    # v3.1 (16. 11. 2026): INTERNE sa už NEodvodzuje z roly osoby (K0 komunikacia.is_interne) — len výslovný zoznam, vlastné účty a chat správcu
    if channel == "tg":
        for r in conn.execute("SELECT value FROM settings WHERE key='notify.telegram_chat_id' AND COALESCE(value,'')<>''"):
            if _norm(r["value"]) == rcpt:
                return True
        return False
    if "@" in rcpt:
        # M5 (16. 11. 2026, TG): vlastné účty = len schránky účtov typu správca (schránka bežného používateľa nie je interná)
        if conn.execute("SELECT 1 FROM accounts a JOIN users u ON u.id = a.user_id WHERE lower(a.email)=? AND u.role='admin'", (rcpt,)).fetchone():
            return True
        if channel == "chat" and conn.execute("SELECT 1 FROM users WHERE lower(email)=? AND role='admin'", (rcpt,)).fetchone():
            return True
    return False


def _system_member(conn, user_id, channel, rcpt, cfg):
    members = {_norm(x) for x in (cfg.get("clenovia") or [])}
    members.add(_norm(db.get_setting(conn, "reviews.to_addr", user_id)))
    if channel == "tg":
        from src.modules import notify
        return rcpt == _norm(notify._chat_id(conn, user_id))
    return rcpt in members


def _ticket_for(rcpt, valid):
    for t in valid:
        if _norm(t.get("adresa") or t.get("chat_id")) == rcpt:
            return t
    return None


# ── rozhodnutie ──────────────────────────────────────────────────────────────
def check(conn, actor, channel, to, cc=None, account=None, case_id=None, action=None, user_id=1, stage="vykonanie", attachments=0):
    """→ {allowed, group, reason, cc_add, case_id}. Zapíše audit comm_allow/comm_deny (ak comm.firewall.log).
    attachments = počet príloh správy (M3: osoba s vypnutým posielaním príloh ich od AI nedostane) alebo zoznam [{typ, size_bytes}]
    (krok 4: navyše typ a veľkosť každej prílohy podľa karty osoby)."""
    actor = str(actor or "").strip() or "?"
    channel = (channel or "").strip().lower()
    to_l, cc_l = _addr_list(to), _addr_list(cc)
    res = {"allowed": False, "group": None, "reason": "", "cc_add": [], "case_id": _norm(case_id) or None}
    fw = {"log": True}   # kým sa nenačíta comm.firewall: deny z chyby konfigurácie sa loguje vždy
    try:
        fw = _cfg(conn, FIREWALL_KEY, user_id)
        if actor in HUMAN_ACTORS and povod.overeny():
            res.update(allowed=True, group=ADMIN_GROUP, reason=Tx("ľudský používateľ (UI)"))
        elif actor in HUMAN_ACTORS:   # ľudské meno bez značky pôvodu = neoverený aktér (23. 11. 2026)
            res.update(_neovereny(conn, user_id, actor, channel, to_l, cc_l, action, res["case_id"], fw, attachments, stage))
        else:
            res.update(_pravidla(conn, user_id, actor, channel, to_l, cc_l, action, res["case_id"], fw, attachments))
    except ValueError as e:
        res.update(allowed=False, group=None, reason=_chyba(e))
    try:
        if res["allowed"] or res["reason"]:
            _log(conn, user_id, actor, channel, to_l, cc_l, action, res, stage, fw)
    except Exception as e:   # audit nesmie zhodiť rozhodnutie; deny ostáva deny
        print(f"⚠️ comm_firewall audit: {type(e).__name__}: {e}")
    res["reason"] = _von(res["reason"])   # volajúcemu obyčajný text v jeho jazyku; audit už je zapísaný v jazyku inštalácie
    return res


def _pravidla(conn, user_id, actor, channel, to_l, cc_l, action, case_id, fw, attachments=0):
    """Rozhodnutie podľa pravidiel (každý aktér, ktorý nie je overený človek) → časť výsledku `check`."""
    if channel not in CHANNELS:
        return {"reason": Tx("neznámy kanál {1}", **{"1": channel or '-'})}
    if not to_l:
        return {"reason": Tx("chýba adresát")}
    return _decide(conn, user_id, actor, channel, to_l, cc_l, action, case_id, fw, attachments=attachments)


def _neovereny(conn, user_id, actor, channel, to_l, cc_l, action, case_id, fw, attachments, stage):
    """Ľudské meno aktéra bez značky pôvodu → časť výsledku `check` + audit `comm_povod`.
    `vynucuj`: platí výsledok pravidiel (ako pri AI; chyba konfigurácie = zamietnuté ako doteraz pri AI).
    `zapisuj`: rozhodnutie ostáva ako pred zavedením pôvodu (skupina ADMIN); zápis povie, čo by pravidlá spravili. Chyba posúdenia nič nezastaví."""
    rezim = povod_rezim(conn)
    if rezim == "vynucuj":
        try:
            r = _pravidla(conn, user_id, actor, channel, to_l, cc_l, action, case_id, fw, attachments)
        except ValueError as e:
            r = {"allowed": False, "group": None, "reason": _chyba(e)}
        r = {"allowed": False, "group": None, **r}
        _zapis_povod(conn, user_id, actor, channel, (to_l or ["-"])[0], action, stage,
                     "povolene_pravidlami" if r["allowed"] else "zamietnute", rezim, r.get("reason"), skryt=to_l + cc_l)
        if not r["allowed"]:
            r["reason"] = Tx("neoverený pôvod aktéra {actor}: {1}", actor=actor, **{"1": r.get('reason') or Tx('zamietnuté')})
        return r
    try:
        r = {"allowed": False, **_pravidla(conn, user_id, actor, channel, to_l, cc_l, action, case_id, fw, attachments)}
        vysledok, dovod = ("povolene_pravidlami" if r["allowed"] else "bolo_by_zamietnute"), r.get("reason")
    except Exception as e:   # noqa: BLE001 — v režime zapisuj posúdenie nesmie zmeniť rozhodnutie
        vysledok, dovod = "chyba", Tx("posúdenie zlyhalo ({type(e).__name__})", **{"type(e).__name__": type(e).__name__})
    _zapis_povod(conn, user_id, actor, channel, (to_l or ["-"])[0], action, stage, vysledok, rezim, dovod, skryt=to_l + cc_l)
    return {"allowed": True, "group": ADMIN_GROUP, "reason": Tx("ľudský používateľ (UI)")}


def _decide(conn, user_id, actor, channel, to_l, cc_l, action, case_id, fw, attachments=0):
    g = groups(conn, user_id)
    g_auto, g_int, g_sys, g_once = (g.get("AUTO") or {}), (g.get("INTERNE") or {}), (g.get("SYSTEM") or {}), (g.get("JEDNORAZOVO") or {})
    cc_req = [_norm(x) for x in (g_auto.get("cc_povinne") or [])]
    all_r = to_l + cc_l

    def is_int(r):
        return _interne(conn, user_id, channel, r, g_int)

    # SYSTEM — len akcie zo zoznamu; adresáti SYSTEM alebo INTERNE
    if action and action in (g_sys.get("len_akcie") or []) and all(_system_member(conn, user_id, channel, r, g_sys) or is_int(r) for r in all_r):
        return {"allowed": True, "group": "SYSTEM", "reason": Tx("systémová akcia {action}", action=action)}
    if channel == "tg" and all(_system_member(conn, user_id, channel, r, g_sys) for r in all_r):
        return {"allowed": True, "group": "SYSTEM", "reason": Tx("Telegram chat admina")}
    # v3.1 (Z6): osoba s vypnutým odoslaním — AI jej nepíše žiadnou skupinou; výnimkou je len výslovný ticket (JEDNORAZOVO)
    valid_t = tickets(conn, user_id)
    blocked = [r for r in to_l if _odoslanie_vypnute(conn, channel, r) and not _ticket_for(r, valid_t)]
    if blocked:
        return {"allowed": False, "group": None, "reason": Tx("adresát {blocked[0]}: osoba má vypnuté odoslanie (karta osoby); jednorazovo len akciou comm_ticket_set", **{"blocked[0]": blocked[0]})}
    # M3 (menu Komunikácia v1): správa s prílohami — osoba s vypnutým posielaním príloh ich od AI nedostane (interný adresát sa neobmedzuje)
    zoznam = list(attachments) if isinstance(attachments, (list, tuple)) else None   # krok 4: zoznam [{typ, size_bytes}] namiesto počtu
    try:
        n_att = len(zoznam) if zoznam is not None else int(attachments or 0)
    except (TypeError, ValueError):
        n_att = 1   # nečitateľný údaj o prílohách = počítaj, že prílohy sú (bezpečnejšia strana)
    if n_att > 0:
        bez = [r for r in to_l if not is_int(r) and _prilohy_vypnute(conn, channel, r)]
        if bez:
            return {"allowed": False, "group": None, "reason": Tx("adresát {bez[0]}: osoba má vypnuté posielanie príloh (karta osoby)", **{"bez[0]": bez[0]})}
        if zoznam is not None and channel in ("email", "tg"):   # krok 4: typ a veľkosť príloh podľa karty osoby (interný adresát sa neobmedzuje)
            for r in to_l:
                o = None if is_int(r) else komunikacia.osoba_by_kanal(conn, channel, r)
                ok_p, dovod = prilohy_typy.posud(conn, o, "von", zoznam) if o else (True, "")
                if not ok_p:
                    return {"allowed": False, "group": None, "reason": Tx("adresát {r}: {dovod}", r=r, dovod=dovod)}
    # AUTO — všetci To sú prípady s príznakom auto; Cc = AUTO | cc_povinne | INTERNE
    auto_cases = set(case_auto.effective_auto_cases(conn, user_id))   # v3.1: osoba / cases.auto (jeden zdroj podľa is_auto)
    cases = {}
    for r in to_l:
        c = (case_id if case_id and case_id in auto_cases else None) if channel == "chat" else None
        c = c or _auto_case_for(conn, user_id, channel, r, auto_cases)
        if c:
            cases[r] = c
    if to_l and len(cases) == len(to_l):
        if channel not in (g_auto.get("kanaly") or []):
            return {"allowed": False, "group": "AUTO", "reason": Tx("skupina AUTO nemá povolený kanál {channel}", channel=channel)}
        bad = [r for r in cc_l if not (r in cc_req or _auto_case_for(conn, user_id, channel, r, auto_cases) or is_int(r))]
        if bad:
            return {"allowed": False, "group": "AUTO", "reason": Tx("kópia {bad[0]} nie je v skupine AUTO ani INTERNE", **{"bad[0]": bad[0]})}
        for r, c in cases.items():
            ch = _pripad_povoleny(conn, c, user_id)
            if not ch["allowed"]:
                return {"allowed": False, "group": "AUTO", "reason": Tx("prípad {c}: {1}", c=c, **{"1": ch['reason']}), "case_id": c}
            lim = g_auto.get("limit_den")   # strop skupiny; vlastný limit (osoby.limit_den — K0, alebo cases.auto_daily_limit.<id>, napr. damius 150) má prednosť
            if lim is not None and not case_auto.has_own_limit(conn, c, user_id) and ch["count_today"] >= int(lim):
                return {"allowed": False, "group": "AUTO", "reason": Tx("prípad {c}: denný limit skupiny AUTO {lim} vyčerpaný ({1})", c=c, lim=lim, **{"1": ch['count_today']}), "case_id": c}
        cc_add = [x for x in cc_req if x not in cc_l and x not in to_l] if channel == "email" else []
        return {"allowed": True, "group": "AUTO", "reason": Tx("prípad v skupine AUTO"), "cc_add": cc_add, "case_id": next(iter(cases.values()))}
    # INTERNE — všetci adresáti sú vlastné adresy / účty / používatelia služby
    if all(is_int(r) for r in all_r):
        if channel not in (g_int.get("kanaly") or []):
            return {"allowed": False, "group": "INTERNE", "reason": Tx("skupina INTERNE nemá povolený kanál {channel}", channel=channel)}
        return {"allowed": True, "group": "INTERNE", "reason": Tx("interný adresát")}
    # JEDNORAZOVO — platný ticket pre každého adresáta mimo INTERNE/cc_povinne; limit 5/deň na adresáta (len vykonanie)
    valid = tickets(conn, user_id)
    tk = {r: _ticket_for(r, valid) for r in all_r if not (is_int(r) or r in cc_req)}
    if tk and all(tk.values()):
        lim = g_once.get("limit_den")
        for r in tk:
            n = _count_today(conn, user_id, "JEDNORAZOVO", r)
            if lim is not None and n >= int(lim):
                return {"allowed": False, "group": "JEDNORAZOVO", "reason": Tx("adresát {r}: denný limit ticketu {lim} vyčerpaný ({n})", r=r, lim=lim, n=n)}
        return {"allowed": True, "group": "JEDNORAZOVO", "reason": _spoj(Tx("platný ticket do "), str(next(iter(tk.values())).get("platnost_do")))}
    if (fw.get("default") or "deny") != "deny":
        return {"allowed": True, "group": "DEFAULT", "reason": f"comm.firewall.default={fw.get('default')}"}
    first = next((r for r in all_r if not (is_int(r) or r in cc_req or r in cases)), all_r[0])
    if cases and first not in cases:
        return {"allowed": False, "group": None, "reason": Tx("adresát {first} nie je v skupine AUTO ani INTERNE (zmiešaní adresáti)", first=first)}
    return {"allowed": False, "group": None, "reason": Tx("adresát {first} nie je v žiadnej povolenej skupine (AUTO/INTERNE/SYSTEM/JEDNORAZOVO); povolenie na 24 h = akcia comm_ticket_set", first=first)}


def _log(conn, user_id, actor, channel, to_l, cc_l, action, res, stage, fw):
    if stage == "hook" or not (fw or {}).get("log", True):   # F2 hook: DB read-only → audit zapisuje hook do office-control/logs/comm-firewall-hook.jsonl
        return
    detail = (f"stage={stage} skupina={res.get('group') or '-'} kanal={channel} actor={actor} akcia={action or '-'} "
              f"to={','.join(to_l) or '-'} cc={','.join(cc_l) or '-'}" + (f" cc_add={','.join(res['cc_add'])}" if res.get("cc_add") else "")
              + f" dovod={_audit(res.get('reason')) or '-'}")   # krok 7: detail auditu vždy v jazyku inštalácie
    audit.log(conn, user_id, actor, ALLOW if res["allowed"] else DENY, (to_l[0] if to_l else "-")[:200], None, ok=res["allowed"], detail=detail, commit=True)


def over_dorucenie(conn, user_id, chat_id, actor, prilohy=None, povod_polozky=None):
    """Komunikácia v2 krok 7 (16. 11. 2026): POSLEDNÁ kontrola tesne pred doručením položky fronty kanálom osobného bota → (ok, dôvod).
    Nenahrádza `check` (tá prebehla pri návrhu aj vykonaní akcie tg_send) a limity NEPOČÍTA — denný a hodinový limit už zahŕňa práve
    zaradenú odpoveď. Človek (HUMAN_ACTORS) prejde. Pre AI: chat musí patriť osobe alebo správcovi (alebo mať platný jednorazový lístok);
    osoba nesmie mať vypnuté odoslanie (výnimka: platný lístok); príloha `[{typ, size_bytes}]` sa znova posúdi podľa karty osoby
    (hlavný prepínač + typ a veľkosť; správca sa neobmedzuje, lístok prílohy nepovoľuje). Zamietnutie = audit comm_deny so stage=dorucenie.
    Chyba kontroly = nedoručiť.
    Overený pôvod (23. 11. 2026): človek prejde len so značkou pôvodu – tohto vlákna (oznam z obrazovky) alebo uloženou pri zaradení do fronty
    (`povod_polozky`, doručuje iné vlákno). Ľudské meno bez značky sa posúdi ako AI: `vynucuj` = platí výsledok, `zapisuj` = doručí sa ako
    doteraz a zapíše sa audit `comm_povod`."""
    actor = str(actor or "").strip() or "?"
    rcpt = _norm(chat_id)
    dovod = ""
    neovereny = actor in HUMAN_ACTORS and not (povod.overeny() or str(povod_polozky or "").strip())
    try:
        if actor not in HUMAN_ACTORS or neovereny:
            from src.modules import notify
            spravca = rcpt == _norm(notify._chat_id(conn, user_id))
            o = None if spravca else komunikacia.osoba_by_kanal(conn, "tg", rcpt)
            listok = _ticket_for(rcpt, tickets(conn, user_id))
            if not (spravca or o or listok):
                dovod = Tx("chat nepatrí osobe ani správcovi")
            elif o and not listok and not int(komunikacia.opravnenia(conn, o).get("odoslanie") or 0):
                dovod = Tx("osoba má vypnuté odoslanie (karta osoby)")
            elif o and prilohy:
                if not int(komunikacia.opravnenia(conn, o).get("media_odoslanie") or 0):
                    dovod = Tx("osoba má vypnuté posielanie príloh (karta osoby)")
                else:
                    ok_p, d = prilohy_typy.posud(conn, o, "von", list(prilohy))
                    dovod = "" if ok_p else d
            elif prilohy and not spravca:
                dovod = Tx("príloha pre chat bez osoby")
    except Exception as e:   # noqa: BLE001 — bezpečnejšia strana: nedoručiť
        dovod = Tx("kontrola pri doručení zlyhala ({type(e).__name__})", **{"type(e).__name__": type(e).__name__})
    if neovereny:
        rezim = povod_rezim(conn)
        _zapis_povod(conn, user_id, actor, "tg", rcpt, "tg_send", "dorucenie",
                     ("zamietnute" if rezim == "vynucuj" else "bolo_by_zamietnute") if dovod else "povolene_pravidlami", rezim, dovod)
        if rezim != "vynucuj":
            return True, ""      # zapisuj: doručenie ako pred zavedením pôvodu
        dovod = Tx("neoverený pôvod aktéra {actor}: {dovod}", actor=actor, dovod=dovod) if dovod else ""
    if dovod:
        try:
            _log(conn, user_id, actor, "tg", [rcpt], [], "tg_send", {"allowed": False, "group": None, "reason": dovod}, "dorucenie", {"log": True})
        except Exception as e:   # noqa: BLE001 — audit nesmie zmeniť rozhodnutie
            print(f"⚠️ comm_firewall audit: {type(e).__name__}: {e}")
    return (not dovod), _von(dovod)


# ── Komunikácia v2 krok 10a: systémové a ručné odosielanie (posúdenie + zápis do prehľadu) ──
SYSTEM_REZIM_KEY = "comm.system_rezim"
REZIMY = ("zapisuj", "vynucuj")
AUDIT_SYSTEM, AUDIT_HUMAN, AUDIT_REZIM = "comm_system", "comm_human", "comm_system_rezim_set"
AKCIE_UCET = ("reset_hesla", "mail_unread_tick")   # správy služby používateľovi aplikácie na e-mail jeho účtu
PREHLAD_KLUCE = ("zdroj", "akcia", "kanal", "adresat", "prilohy", "vysledok", "rezim", "dovod")   # poradie v detaile auditu; dovod je posledný


def skrat_adresata(adresat):
    """Adresát do auditu a prehľadu: e-mail → prvé písmeno + doména, chat → posledné 4 číslice. Nikdy celá hodnota."""
    a = _norm(adresat)
    if not a:
        return "-"
    if "@" in a:
        meno, domena = a.split("@", 1)
        return (meno[:1] or "?") + "…@" + re.sub(r"[^a-z0-9.-]", "", domena)[:60]
    cisla = "".join(ch for ch in a if ch.isdigit())
    return "…" + cisla[-4:] if cisla else "…"


def _kluc(v):
    """Hodnota do detailu auditu bez medzier (detail = `kľúč=hodnota` oddelené medzerou)."""
    return re.sub(r"[^\w.-]", "_", str(v or "").strip())[:40] or "-"


def system_rezim(conn):
    """`zapisuj` | `vynucuj`. Neplatná hodnota nastavenia = `zapisuj` (nič sa nezastaví) + varovanie do logu."""
    v = (db.get_setting(conn, SYSTEM_REZIM_KEY, 1) or "").strip().lower()
    if v not in REZIMY:
        print(f"⚠️ comm_firewall: neplatné nastavenie {SYSTEM_REZIM_KEY} – systémové odosielanie sa len zapisuje")
        return REZIMY[0]
    return v


def _system_povoleny(conn, kanal, rcpt, akcia):
    """→ (povolené, dôvod). Povolený je chat alebo schránka správcu, pri AKCIE_UCET e-mail účtu používateľa aplikácie,
    inak kanál aktívnej osoby z Komunikácie s oprávnením „príjem správ“."""
    if kanal not in ("tg", "email"):
        return False, Tx("neznámy kanál {1}", **{"1": kanal or '-'})
    if not rcpt:
        return False, Tx("chýba adresát")
    if kanal == "tg":
        from src.modules import notify
        if rcpt == _norm(notify._chat_id(conn, 1)):
            return True, Tx("chat správcu")
    else:
        try:
            vlastne = {_norm(x) for x in ((groups(conn, 1).get("INTERNE") or {}).get("clenovia") or [])}
        except ValueError:   # neplatné comm.groups: vlastné adresy sa nedajú zistiť; schránky účtov správcu platia ďalej
            vlastne = set()
        if rcpt in vlastne or conn.execute("SELECT 1 FROM accounts a JOIN users u ON u.id = a.user_id WHERE lower(a.email)=? AND u.role='admin'", (rcpt,)).fetchone() \
                or conn.execute("SELECT 1 FROM users WHERE lower(email)=? AND role='admin'", (rcpt,)).fetchone():
            return True, Tx("schránka správcu")
        if akcia in AKCIE_UCET and conn.execute("SELECT 1 FROM users WHERE lower(email)=?", (rcpt,)).fetchone():
            return True, Tx("e-mail účtu používateľa")
    o = komunikacia.osoba_by_kanal(conn, kanal, rcpt)
    if not o:
        return False, Tx("adresát nie je osobou v Komunikácii")
    if not int(o.get("aktivny") or 0):
        return False, Tx("osoba v Komunikácii nie je aktívna")
    if not int(komunikacia.opravnenia(conn, o).get("prijem") or 0):
        return False, Tx("osoba má vypnutý príjem správ (karta osoby)")
    return True, Tx("osoba v Komunikácii")


def posud_system(conn, zdroj, kanal, adresat, akcia):
    """Krok 10a: posúdenie systémovej správy / správy modulu → {allowed, would_deny, reason, rezim[, chyba]} + audit `comm_system`.
    Režim `zapisuj`: allowed je VŽDY true; pri adresátovi mimo pravidiel would_deny = true a reason „bolo by zamietnuté: …“.
    Režim `vynucuj`: adresát mimo pravidiel → allowed = false. Chyba kontroly (v oboch režimoch) = allowed true + chyba true + varovanie
    do logu — výpadok poistky nesmie zastaviť systémové správy. Funkcia nikdy nevyhodí výnimku. Text správy sa sem neodovzdáva."""
    kanal = str(kanal or "").strip().lower()
    rcpt = _norm(adresat)
    akcia = str(akcia or "").strip()
    rezim, ok, dovod, chyba = REZIMY[0], True, "", False
    try:
        rezim = system_rezim(conn)
        ok, dovod = _system_povoleny(conn, kanal, rcpt, akcia)
    except Exception as e:   # noqa: BLE001 — chyba kontroly = odoslať ako doteraz
        ok, chyba, dovod = True, True, Tx("kontrola zlyhala ({type(e).__name__}) – odoslanie sa nezastavuje", **{"type(e).__name__": type(e).__name__})
        print(f"⚠️ comm_firewall posud_system: {type(e).__name__}: {e}")
    allowed = ok or rezim != "vynucuj"
    vysledok = "chyba" if chyba else "povolene" if ok else ("bolo_by_zamietnute" if allowed else "zamietnute")
    try:
        audit.log(conn, 1, _kluc(zdroj), AUDIT_SYSTEM, skrat_adresata(rcpt), None, ok=ok and not chyba,
                  detail=f"zdroj={_kluc(zdroj)} akcia={_kluc(akcia)} kanal={_kluc(kanal)} adresat={skrat_adresata(rcpt)} vysledok={vysledok} "
                         f"rezim={rezim} dovod={_audit(dovod) or '-'}", commit=True)
    except Exception as e:   # noqa: BLE001 — zápis do prehľadu nesmie zmeniť rozhodnutie
        print(f"⚠️ comm_firewall audit: {type(e).__name__}: {e}")
    res = {"allowed": allowed, "would_deny": not ok, "rezim": rezim,
           "reason": _von(dovod if ok or not allowed else Tx("bolo by zamietnuté: {dovod}", dovod=dovod))}
    if chyba:
        res["chyba"] = True
    return res


def zapis_human(conn, user_id, kanal, adresat, prilohy=0, akcia=None):
    """Krok 10a: odoslanie človeka z aplikácie — LEN zápis do prehľadu (audit `comm_human`: kanál, skrátený adresát, počet príloh).
    Človek sa neobmedzuje; funkcia nič nevracia a nikdy nevyhodí výnimku (volá sa až PO odoslaní)."""
    try:
        try:
            n = int(prilohy or 0)
        except (TypeError, ValueError):
            n = 0
        audit.log(conn, int(user_id), "ui", AUDIT_HUMAN, skrat_adresata(adresat), None, ok=True,
                  detail=f"zdroj=ui akcia={_kluc(akcia)} kanal={_kluc(kanal)} adresat={skrat_adresata(adresat)} prilohy={n} vysledok=odoslane", commit=True)
        if not povod.overeny():   # 23. 11. 2026: ručné odoslanie zapísané mimo overenej požiadavky – len záznam (správa už odišla)
            _zapis_povod(conn, int(user_id), "ui", kanal, adresat, akcia, "zapis", "bez_znacky", povod_rezim(conn),
                         Txi("ručné odoslanie zapísané bez overeného pôvodu"))
    except Exception as e:   # noqa: BLE001
        print(f"⚠️ comm_firewall zapis_human: {type(e).__name__}: {e}")


def zapis_human_vysledok(user_id, kanal, res, akcia):
    """Zápis ručného odoslania podľa výsledku akcie (`actions.send_reply` / `forward_mail` / `send_reply_draft` → {ok, to, attached});
    neúspešné odoslanie sa nezapisuje. Vlastné spojenie; nikdy nevyhodí výnimku."""
    if not (isinstance(res, dict) and res.get("ok") and res.get("to")):
        return
    try:
        conn = db.get_conn()
        try:
            zapis_human(conn, user_id, kanal, res.get("to"), res.get("attached"), akcia)
        finally:
            conn.close()
    except Exception as e:   # noqa: BLE001
        print(f"⚠️ comm_firewall zapis_human: {type(e).__name__}: {e}")


def system_rezim_set(conn, user_id, rezim, actor):
    """Akcia správcu `comm_system_rezim_set`: prepnutie `zapisuj` ↔ `vynucuj` (audit; bez zmeny = bez zápisu)."""
    novy = str(rezim or "").strip().lower()
    if novy not in REZIMY:
        raise ValueError(Tx("režim musí byť jeden z: {1}", **{"1": ', '.join(REZIMY)}))
    stary = system_rezim(conn)
    if novy != stary:
        audit.log(conn, user_id, actor, AUDIT_REZIM, SYSTEM_REZIM_KEY, None, ok=True, detail=f"{stary} → {novy}")
        db.set_settings(conn, {SYSTEM_REZIM_KEY: novy}, 1)   # commit
    return {"rezim": novy, "predtym": stary, "zmenene": novy != stary}


# ── overený pôvod aktéra (23. 11. 2026) ──────────────────────────────────────
POVOD_REZIM_KEY = "comm.povod_rezim"
AUDIT_POVOD, AUDIT_POVOD_REZIM = "comm_povod", "comm_povod_rezim_set"
POVOD_KLUCE = ("akter", "akcia", "kanal", "adresat", "stage", "vysledok", "rezim", "dovod")   # poradie v detaile auditu; dovod je posledný


def povod_rezim(conn):
    """`zapisuj` | `vynucuj`. Neplatná alebo nečitateľná hodnota = `zapisuj` (nič sa nezastaví) + varovanie do logu."""
    try:
        v = (db.get_setting(conn, POVOD_REZIM_KEY, 1) or "").strip().lower()
    except Exception as e:   # noqa: BLE001 — výpadok čítania nastavenia nesmie zastaviť odosielanie človeka
        print(f"⚠️ comm_firewall povod_rezim: {type(e).__name__}: {e}")
        return REZIMY[0]
    if v not in REZIMY:
        print(f"⚠️ comm_firewall: neplatné nastavenie {POVOD_REZIM_KEY} – neoverený pôvod aktéra sa len zapisuje")
        return REZIMY[0]
    return v


def _zapis_povod(conn, user_id, actor, kanal, adresat, akcia, stage, vysledok, rezim, dovod, skryt=()):
    """Audit `comm_povod`: ľudské meno aktéra bez značky pôvodu. Bez textu správy, adresát len skrátene – aj v dôvode (`skryt` = adresáti,
    ktorých môže dôvod pravidiel menovať celých). Nikdy nevyhodí výnimku; stage=hook (databáza otvorená len na čítanie) sa nezapisuje –
    rozhodnutie loguje hook sám."""
    if stage == "hook":
        return
    try:
        dovod = str(_audit(dovod) or "")   # krok 7: detail auditu vždy v jazyku inštalácie
        for a in sorted({x for x in skryt if x}, key=len, reverse=True):
            dovod = dovod.replace(a, skrat_adresata(a))
        audit.log(conn, int(user_id), actor, AUDIT_POVOD, skrat_adresata(adresat), None, ok=vysledok == "povolene_pravidlami",
                  detail=f"akter={_kluc(actor)} akcia={_kluc(akcia)} kanal={_kluc(kanal)} adresat={skrat_adresata(adresat)} stage={_kluc(stage)} "
                         f"vysledok={vysledok} rezim={rezim} dovod={dovod or '-'}", commit=True)
    except Exception as e:   # noqa: BLE001 — zápis nesmie zmeniť rozhodnutie
        print(f"⚠️ comm_firewall audit: {type(e).__name__}: {e}")


def povod_rezim_set(conn, user_id, rezim, actor):
    """Akcia správcu `comm_povod_rezim_set`: prepnutie `zapisuj` ↔ `vynucuj` (audit; bez zmeny = bez zápisu).
    Na `vynucuj` len s overeným pôvodom (človek v prehliadači alebo v Telegrame) – inak ValueError."""
    novy = str(rezim or "").strip().lower()
    if novy not in REZIMY:
        raise ValueError(Tx("režim musí byť jeden z: {1}", **{"1": ', '.join(REZIMY)}))
    stary = povod_rezim(conn)
    if novy == "vynucuj" and novy != stary and not povod.overeny():
        raise ValueError(Tx("na režim vynucuj prepína len správca z obrazovky (Komunikácia › Poistka)"))
    if novy != stary:
        audit.log(conn, user_id, actor, AUDIT_POVOD_REZIM, POVOD_REZIM_KEY, None, ok=True, detail=f"{stary} → {novy}")
        db.set_settings(conn, {POVOD_REZIM_KEY: novy}, 1)   # commit
    return {"rezim": novy, "predtym": stary, "zmenene": novy != stary}


def _spoj(dovod, pripoj):
    """Dôvod + hodnota za ním (dátum platnosti) v oboch zneniach."""
    d = Dovod(dovod + pripoj)
    d.audit = _audit(dovod) + pripoj
    return d


def error_text(res):
    """Jednotný text chyby pre orchestrátory: {"ok": false, "error": "firewall: …"}."""
    return f"firewall: {res.get('reason') or Tx('zamietnuté')}"
