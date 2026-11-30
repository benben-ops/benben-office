"""F3 komunikačný firewall (11. 11. 2026, plans/plan-komunikacny-firewall-v1-2026-11-11.md) — HTTP routy pre UI kartu
„🛡 Komunikácia" (Nastavenia › Politika, ui/policy.js), mimo app.py kvôli limitu 800 riadkov. Vzor: routes_users.py.

handle_get vracia True ak cestu obslúžil; volá sa AŽ PO overení prihlásenia. Len admin (403 inak).
  GET /api/comm/stav → {ok, firewall, groups, auto[{case_id, count_today, limit, exists}], interne{clenovia, ucty, tg_chaty},
                        system{clenovia, len_akcie}, tickets[{adresa, platnost_do, dovod, vytvoril}], limit_ticket, decisions[≤ 20],
                        auto_bez_nastrojov (Komunikácia v2 krok 1: akcie auto_draft / auto_send sú k dispozícii)}
  decisions = posledné rozhodnutia firewallu z audit_log (comm_allow / comm_deny): {id, ts, ok, actor, target, stage, skupina, kanal,
              akcia, to, cc, cc_add, dovod, ticket_mozny} — detail parsovaný z comm_firewall._log.
Zápisy NIE sú tu (minimálny zásah): ticket = existujúca akcia `comm_ticket_set` (POST /api/chat/action + /api/chat/confirm),
príznak auto = existujúci POST /api/case/auto. Neplatná konfigurácia comm.* → {ok: true, chyba: "…"} (žiadny tichý fallback).
PII: len adresy členov skupín a adresáti rozhodnutí (audit target) — žiadne telá správ.
Komunikácia v2 krok 10a (16. 11. 2026, plans/plan-komunikacia-v2-krok10a-2026-11-16.md): /api/comm/stav má navyše
  odosielanie{rezim: zapisuj|vynucuj, zaznamy[≤ 30: {id, ts, typ: system|human, zdroj, akcia, kanal, adresat (skrátene), prilohy,
              vysledok: povolene|bolo_by_zamietnute|zamietnute|chyba|odoslane, dovod}]} — audit comm_system / comm_human všetkých používateľov.

Overený pôvod aktéra (23. 11. 2026, docs/plans/plan-poistka-overeny-povod-aktera-v1-2026-11-23.md): /api/comm/stav má navyše
  povod{rezim: zapisuj|vynucuj, zaznamy[≤ 30: {id, ts, akter, akcia, kanal, adresat (skrátene), stage,
        vysledok: povolene_pravidlami|bolo_by_zamietnute|zamietnute|bez_znacky|chyba, dovod}]} — audit comm_povod všetkých používateľov.
  Režim mení akcia `comm_povod_rezim_set` (prepínač v záložke Poistka; POST /api/chat/action + /api/chat/confirm).

Menu Komunikácia v1 (16. 11. 2026, plans/plan-menu-komunikacia-v1-2026-11-16.md, ui/komunikacia.js) — len admin, len čítanie:
  GET /api/comm/osoby        → {ok, osoby[{id, meno, stav, aktivny, auto, model, limit_den, dnes, profil, profil_nazov, odoslanie,
                                media_odoslanie, kanaly[{kanal, zdroj}], moduly, spravca, prilohy_von[typy] (krok 4),
                                stupen 1|2|3, stupen_predvoleny (krok 5)}], profily[{id, nazov}], modely[]}
  GET /api/comm/osoba?id=    → {ok, osoba{karta osoby bez textu pre AI + limit_vlastny + nastroje_chatu{strop, volba, plati, neobmedzeny}
                                (krok 3; len osoba s účtom) + prilohy{von{typ: {povolene, max_mb}}, dnu{…}} (krok 4)
                                + stupen, stupen_nazov, stupen_predvoleny (krok 5: čo AI smie pre osobu robiť)
                                + ciel, oneskorenie_s, kontext_n, limit_hod (krok 6: nastavenia prenesené z mosta; null = nezadané)},
                                zmeny[≤ 10 z auditu]}
  GET /api/comm/profily      → {ok, profily[{id, nazov, popis, pre_stav, odoslanie_zakazane, text, osoby}]}
Komunikácia v2 krok 2 (16. 11. 2026, plans/plan-komunikacia-v2-krok02-2026-11-16.md) — Štít vstupu – Antiphishing, len admin:
  GET /api/comm/stit         → {ok, vrstvy[{id, nazov, ok, stav, popis, polozky?, nikdy?}], zakazane[{nazov, popis}],
                                zasahy[≤ 50: {id, ts, typ, kanal, pripad, zachytene, vysledok}]} — bez textu správ (src/modules/stit.py)
Komunikácia v2 krok 8 (16. 11. 2026, plans/plan-komunikacia-v2-krok08-2026-11-16.md) — záložka Kanály, len admin, len čítanie (src/modules/kanaly.py):
  GET /api/comm/kanaly       → {ok, boty[{id, nazov, kde, stav: bezi|nebezi|neznamy|nedostupny, dovod, model, obsluhuje, udaje{…}}],
                                skupiny[{chat_id, chat_kratke, bot, nazov, osobnost, spustac[], rezim_povoleni, nastroje, kontext, temy,
                                kviz{zapnuty, verzia, ziadosti}|null, integracie[{nazov, zapnuta}], komunikacia{povolene, prilohy_von[],
                                prilohy_predvolene, poznamka, ulozene}, clenovia[{osoba_id, meno, rola, poznamka}]}], skupiny_dovod (null = načítané),
                                schranky{spolu, ucty[{meno, pocet, spravca}]}} — žiadne kľúče API, žiadne adresy schránok
                                krok 7: pri zapnutom kanáli osobného bota vo v6 navyše neznami[{chat_id, chat_kratke, meno, prva, posledna, pocet}]
  Zápisy = akcie skupina_set / skupina_priloha_set / skupina_clen_add / skupina_clen_del (src/ai/actions_kanaly.py).
Komunikácia v2 krok 8b (16. 11. 2026, plans/plan-komunikacia-v2-krok08b-2026-11-16.md) — záložka Skupiny, len admin, len čítanie (src/modules/skupiny.py):
  GET /api/comm/skupiny      → {ok, skupiny[{…polia skupiny z /api/comm/kanaly…, clenovia[{osoba_id, meno, rola, poznamka, stav}],
                                pravidla{chat_id, nazov, bot, ulozene, povolene, profil{id, nazov, popis, odoslanie_zakazane}|null, profil_chyba,
                                model, stupen, stupen_nazov, limit_den, limit_hod, oneskorenie_s, kontext_n, ciel, sukromne,
                                opravnenia{prijem, odoslanie, media_prijem, media_odoslanie}, prilohy{von{typ: {povolene, max_mb}}, dnu{…}}, poznamka}}],
                                skupiny_dovod, profily[{id, nazov}], modely[]}; karta osoby má navyše skupiny[{chat_id, nazov, rola}]
Zápisy osôb = akcie osoba_set / osoba_nova (krok 6) / osoba_opravnenie_set / osoba_kanal_add / osoba_kanal_del (POST /api/chat/action + /api/chat/confirm).
"""
import json
import re

from src.store import db
from urllib.parse import urlparse, parse_qs

from src.modules import case_auto, comm_firewall, kanaly, komunikacia, prilohy_typy, skupiny, stit
from src.i18n import Tx

PATH = "/api/comm/stav"
PATHS = (PATH, "/api/comm/osoby", "/api/comm/osoba", "/api/comm/profily", "/api/comm/stit", "/api/comm/kanaly", "/api/comm/skupiny")
DECISIONS_LIMIT = 20
ODOSIELANIE_LIMIT = 30
_DETAIL_KEYS = ("stage", "skupina", "kanal", "actor", "akcia", "to", "cc", "cc_add", "dovod")   # poradie z comm_firewall._log; dovod je posledný


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def parse_detail(detail, keys=_DETAIL_KEYS):
    """`stage=… skupina=… kanal=… actor=… akcia=… to=… cc=… [cc_add=…] dovod=…` → dict (dovod smie obsahovať medzery)."""
    s = str(detail or "")
    found = []
    for k in keys:
        m = re.search(r"(?:^| )" + re.escape(k) + "=", s)
        if m:
            found.append((m.start(), m.end(), k))
    found.sort()
    out = {}
    for i, (st, en, k) in enumerate(found):
        end = found[i + 1][0] if i + 1 < len(found) else len(s)
        v = s[en:end].strip()
        out[k] = "" if v == "-" else v
    return out


def decisions(conn, user_id, limit=DECISIONS_LIMIT):
    rows = conn.execute("SELECT id, ts, actor, action, target, ok, detail FROM audit_log WHERE user_id=? AND action IN (?, ?) "
                        "ORDER BY id DESC LIMIT ?", (int(user_id), comm_firewall.ALLOW, comm_firewall.DENY, int(limit))).fetchall()
    out = []
    for r in rows:
        d = parse_detail(r["detail"])
        ok = bool(r["ok"])
        tgt = str(r["target"] or "")
        out.append({"id": int(r["id"]), "ts": int(r["ts"]), "ok": ok, "actor": r["actor"], "target": tgt,
                    "stage": d.get("stage", ""), "skupina": d.get("skupina", ""), "kanal": d.get("kanal", ""), "akcia": d.get("akcia", ""),
                    "to": d.get("to", ""), "cc": d.get("cc", ""), "cc_add": d.get("cc_add", ""), "dovod": d.get("dovod", ""),
                    "ticket_mozny": (not ok) and tgt not in ("", "-") and d.get("kanal", "") in ("email", "tg")})
    return out


def odosielanie(conn, limit=ODOSIELANIE_LIMIT):
    """Krok 10a: režim poistky systémového odosielania + posledné záznamy comm_system (moduly, systémové správy) a comm_human (ručné
    odoslania z aplikácie; zdroj = meno používateľa). Bez textu správ; adresát je už v audite len skrátene."""
    rows = conn.execute("SELECT a.id, a.ts, a.action, a.detail, u.name FROM audit_log a LEFT JOIN users u ON u.id = a.user_id "
                        "WHERE a.action IN (?, ?) ORDER BY a.id DESC LIMIT ?",
                        (comm_firewall.AUDIT_SYSTEM, comm_firewall.AUDIT_HUMAN, int(limit))).fetchall()
    out = []
    for r in rows:
        d = parse_detail(r["detail"], comm_firewall.PREHLAD_KLUCE)
        human = r["action"] == comm_firewall.AUDIT_HUMAN
        out.append({"id": int(r["id"]), "ts": int(r["ts"]), "typ": "human" if human else "system",
                    "zdroj": (r["name"] or Tx("používateľ")) if human else d.get("zdroj", ""), "akcia": d.get("akcia", ""), "kanal": d.get("kanal", ""),
                    "adresat": d.get("adresat", ""), "prilohy": int(d["prilohy"]) if str(d.get("prilohy") or "").isdigit() else 0,
                    "vysledok": d.get("vysledok", ""), "dovod": d.get("dovod", "")})
    return {"rezim": comm_firewall.system_rezim(conn), "zaznamy": out}


def povod_prehlad(conn, limit=ODOSIELANIE_LIMIT):
    """Overený pôvod aktéra: režim + posledné záznamy comm_povod (ľudské meno aktéra bez značky pôvodu). Bez textu správ, adresát skrátene."""
    rows = conn.execute("SELECT id, ts, detail FROM audit_log WHERE action=? ORDER BY id DESC LIMIT ?", (comm_firewall.AUDIT_POVOD, int(limit))).fetchall()
    out = []
    for r in rows:
        d = parse_detail(r["detail"], comm_firewall.POVOD_KLUCE)
        out.append({"id": int(r["id"]), "ts": int(r["ts"]), "akter": d.get("akter", ""), "akcia": d.get("akcia", ""), "kanal": d.get("kanal", ""),
                    "adresat": d.get("adresat", ""), "stage": d.get("stage", ""), "vysledok": d.get("vysledok", ""), "dovod": d.get("dovod", "")})
    return {"rezim": comm_firewall.povod_rezim(conn), "zaznamy": out}


def stav(conn, user_id):
    res = {"ok": True, "firewall": {}, "groups": {}, "auto": [], "interne": {"clenovia": [], "ucty": [], "tg_chaty": 0},
           "system": {"clenovia": [], "len_akcie": []}, "tickets": [], "limit_ticket": None, "decisions": []}
    try:
        res["firewall"] = comm_firewall._cfg(conn, comm_firewall.FIREWALL_KEY, user_id)
        g = comm_firewall.groups(conn, user_id)
        res["groups"] = g
        g_int, g_sys, g_once = (g.get("INTERNE") or {}), (g.get("SYSTEM") or {}), (g.get("JEDNORAZOVO") or {})
        res["interne"] = {"clenovia": [comm_firewall._norm(x) for x in (g_int.get("clenovia") or [])],
                          "ucty": [comm_firewall._norm(r["email"]) for r in conn.execute(   # M5 (16. 11. 2026): len schránky účtov typu správca
                              "SELECT a.email FROM accounts a JOIN users u ON u.id = a.user_id WHERE COALESCE(a.email,'')<>'' AND u.role='admin' ORDER BY a.email")],
                          "tg_chaty": int(conn.execute("SELECT COUNT(*) FROM settings WHERE key='notify.telegram_chat_id' AND COALESCE(value,'')<>''").fetchone()[0])}
        sys_members = [comm_firewall._norm(x) for x in (g_sys.get("clenovia") or [])]
        rev = comm_firewall._norm(db.get_setting(conn, "reviews.to_addr", user_id))
        if rev and rev not in sys_members:
            sys_members.append(rev)
        res["system"] = {"clenovia": sys_members, "len_akcie": list(g_sys.get("len_akcie") or [])}
        res["tickets"] = comm_firewall.tickets(conn, user_id)
        res["limit_ticket"] = g_once.get("limit_den")
    except ValueError as e:   # neplatná / chýbajúca konfigurácia = firewall všetko zamieta; UI to ukáže
        res["chyba"] = str(e)
    for cid in case_auto.effective_auto_cases(conn, user_id):   # v3.1 (16. 11. 2026): čo naozaj platí + počítadlo osoby
        res["auto"].append({"case_id": cid, "count_today": case_auto.count_effective(conn, cid, user_id),
                            "limit": case_auto.daily_limit(conn, user_id, cid), "exists": db.get_case(conn, cid, user_id) is not None})
    res["decisions"] = decisions(conn, user_id)
    try:   # krok 10a: systémové a ručné odosielanie (režim + posledných 30 záznamov); chyba prehľadu nesmie zhodiť kartu poistky
        res["odosielanie"] = odosielanie(conn)
    except Exception as e:   # noqa: BLE001 — napr. služba ešte beží so starším modulom poistky (pred reštartom); obrazovka blok vynechá
        print(f"  ⚠️ prehľad systémového odosielania: {type(e).__name__}: {e}")
    try:   # overený pôvod aktéra (23. 11. 2026): režim + posledných 30 záznamov; chyba prehľadu nesmie zhodiť kartu poistky
        res["povod"] = povod_prehlad(conn)
    except Exception as e:   # noqa: BLE001 — obrazovka blok vynechá
        print(f"  ⚠️ prehľad overeného pôvodu: {type(e).__name__}: {e}")
    # Komunikácia v2 krok 1 (16. 11. 2026): automatické odpovede píše AI motor služby bez nástrojov (akcie auto_draft / auto_send + tabuľka návrhov)
    from src.ai import orchestrator as orch
    from src.modules import auto_odpoved
    res["auto_bez_nastrojov"] = bool("auto_draft" in orch.ALLOWED_ACTIONS and "auto_send" in orch.ALLOWED_ACTIONS and auto_odpoved._tabulka(conn))
    return res


def osoby(conn, user_id):
    zoznam = komunikacia.zoznam_osob(conn, user_id)
    for o in zoznam:   # Komunikácia v2 krok 4 (16. 11. 2026): typy príloh, ktoré AI smie osobe poslať (prázdne pri vypnutom hlavnom prepínači)
        o["prilohy_von"] = prilohy_typy.povolene_typy(conn, o["id"], "von") if o["media_odoslanie"] else []
    return {"ok": True, "osoby": zoznam, "modely": list(komunikacia.MODELY),
            "profily": [{"id": r["id"], "nazov": r["nazov"], "bez_odpovede": int(r["odoslanie_zakazane"] or 0)}   # bez_odpovede: profil sa nedá prideliť ako ďalší
                        for r in conn.execute("SELECT id, nazov, odoslanie_zakazane FROM charaktery ORDER BY nazov COLLATE NOCASE")]}


def osoba(conn, user_id, osoba_id):
    o = komunikacia.osoba_get(conn, str(osoba_id or "").strip())
    if not o:
        return None
    k = komunikacia.karta_osoby(conn, user_id, o)
    k.pop("text_profilu_pre_ai", None)
    if k.get("charakter"):
        k["charakter"].pop("text", None)
    for p in k.get("dalsie_profily") or []:   # viac profilov (18. 11. 2026): karta v UI bez textov profilov
        p.pop("text", None)
    k["limit_vlastny"] = o["limit_den"]   # None = predvolený limit (karta.limit_den je účinný limit)
    # spojenie 4c × 4d (23. 11. 2026): názov modulu na karte v jazyku požiadavky – tak ako karta Moduly (mods.pre_spravu: len názov, ktorý sedí
    # s manifestom; iný je údaj). Pokyn pre AI (text_profilu_pre_ai) sa skladá skôr, zo slovenských názvov, a tu sa nemení.
    from src import mods as _mods
    k["moduly_nazvy"] = {kluc: _mods.pre_spravu({"key": kluc, "name": nazov})["name"] for kluc, nazov in (k.get("moduly_nazvy") or {}).items()}
    if o.get("ucet_user_id"):   # Komunikácia v2 krok 3 (16. 11. 2026): nástroje AI chatu — strop správcu, voľba používateľa, čo platí
        k["nastroje_chatu"] = komunikacia.nastroje_chatu(conn, o["ucet_user_id"])
    k["prilohy"] = prilohy_typy.povolenia(conn, o["id"])   # Komunikácia v2 krok 4: {von: {typ: {povolene, max_mb}}, dnu: {typ: {povolene, max_mb: None}}}
    from src.modules import hlas_odpoved   # K3 (19. 11. 2026): pravidlo „hlas dnu → text aj hlas von“ a či je výroba hlasu v inštalácii nastavená
    k["hlas_odpoved"] = hlas_odpoved.stav_pre_kartu(conn)
    from src.modules import hlas_hlasy     # hlas odpovedí podľa osoby (19. 11. 2026): zoznam hlasov inštalácie, výber osoby, skúška
    k["hlasy"] = hlas_hlasy.pre_kartu(conn, user_id, o)
    k["skupiny"] = skupiny.skupiny_osoby(conn, o["id"])   # Komunikácia v2 krok 8b: v ktorých skupinách je osoba členom (tam platia pravidlá skupiny)
    return {"ok": True, "osoba": k, "zmeny": komunikacia.zmeny_osoby(conn, user_id, o["id"])}


def handle_get(h, path):
    if path not in PATHS:
        return False
    user = h._auth_user()
    if (user.get("role") or "") != "admin":
        return _json(h, {"ok": False, "error": Tx("len admin")}, 403)
    conn = db.get_conn()
    try:
        uid = int(user["id"])
        if path == PATH:
            return _json(h, stav(conn, uid))
        if path == "/api/comm/osoby":
            return _json(h, osoby(conn, uid))
        if path == "/api/comm/profily":
            return _json(h, {"ok": True, "profily": komunikacia.profily(conn)})
        if path == "/api/comm/stit":
            return _json(h, {"ok": True, "vrstvy": stit.stav(conn, uid), "zakazane": stit.zakazane(), "zasahy": stit.zasahy(conn, uid)})
        if path == "/api/comm/kanaly":   # Komunikácia v2 krok 8 (16. 11. 2026): boty, Telegram skupiny a ich členovia, počet schránok
            sk, dovod = kanaly.skupiny(conn)
            res = {"ok": True, "boty": kanaly.boty(conn), "skupiny": sk, "skupiny_dovod": dovod, "schranky": kanaly.schranky(conn)}
            from src.modules import tg_kanal
            if tg_kanal.zapnuty(conn):   # krok 7: neznáme chaty osobného bota (bez textu správ) — len pri zapnutom kanáli vo v6
                res["neznami"] = kanaly.neznami(conn)
            return _json(h, res)
        if path == "/api/comm/skupiny":   # Komunikácia v2 krok 8b (16. 11. 2026): skupiny s vlastnými pravidlami a členmi
            return _json(h, skupiny.prehlad(conn))
        oid = (parse_qs(urlparse(h.path).query).get("id") or [""])[0]
        res = osoba(conn, uid, oid)
        return _json(h, res) if res else _json(h, {"ok": False, "error": Tx("osoba neexistuje")}, 404)
    finally:
        conn.close()
