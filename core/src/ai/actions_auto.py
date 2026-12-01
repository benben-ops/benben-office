"""Komunikácia v2 – krok 1 (16. 11. 2026, plans/plan-komunikacia-v2-krok01-2026-11-16.md) — akcie automatickej odpovede pre orchestrator_v6.

Registrácia: orchestrator_v6 na konci registra volá `ACTIONS.update(actions_auto.ACTIONS)` (vzor actions_osoby.py; samostatný súbor kvôli
limitu 800 riadkov). Návrh píše src/modules/auto_odpoved.py (AI motor služby BEZ nástrojov).
  auto_draft {case_id}        READ  — centrála dostane len štruktúrovaný výsledok (typ, text, dotaz, dovod, podvrh, token_navrhu), nie obsah správ.
  auto_send  {navrh, text?}   WRITE — návrh → potvrdenie tokenom. Poistka (`"firewall": "auto"` → over_odoslanie) zostaví skutočnú akciu odoslania
                                      (send_reply / tg_send / msg_send) a overí ju TOU ISTOU cestou ako pri samostatnej akcii
                                      (orchestrator._validate_write_args → comm_firewall, limit, prednosť človeka, povinná kópia), pri návrhu aj
                                      vykonaní. Vykonanie = exec tej istej akcie + case_auto.log_reply (len claude-auto) + poznámka do notes.
                                      `text` (oprava) smie zadať len actor claude (bežný režim po „ok“ správcu); claude-auto text meniť nesmie.
Krok 5 (16. 11. 2026): výsledok auto_send vracia `stupen` osoby; pri type `zapis` odíde pevný text a výsledok má `zapis` {druh, text, termin}
+ `treba_zapis: true` — úlohu / udalosť / poznámku založí centrála existujúcou akciou, služba ju tu nezakladá. Text zápisu sa opraviť nedá.
Krok 3 (18. 11. 2026, src/modules/auto_sluzba.py): tú istú cestu (over_odoslanie pri návrhu aj vykonaní → odosli) volá služba sama s aktérom
`sluzba-auto` (zvonka nepoužiteľný – orchestrator ho v run_action / confirm_action odmietne). Pri eskalácii, systémovej požiadavke a náleze štítu
odíde od služby pevný text PEVNE["odovzdane"], nie text AI. Návrh sa dá odoslať práve raz: odosli() si ho pred odoslaním atomicky vyhradí
(podmienený UPDATE stavu novy → odosiela). Po odoslaní službou má podklad / zápis stav `caka_centralu`; `auto_send` centrály naň už nič neodošle –
vráti `uz_odoslane: true` s údajmi práce a uvoľní znamenie (prevzatie).
Krok S2 (18. 11. 2026, src/modules/auto_zapis.py): pri nastavení `auto.zapis = sluzba` zápis (úloha / udalosť / poznámka) urobí služba sama hneď
po odoslaní potvrdenia – bez ohľadu na to, kto potvrdenie odoslal. Poistka zápisu beží už v over_odoslanie (neprejde → neodíde ani potvrdenie).
Výsledok má `zapis_sluzbou: {ok, druh, akcia, id, rucne} | {ok: false, dovod}` a `treba_zapis: false`, keď služba zapísala (centrála nič nezakladá);
keď zápis zlyhal, `treba_zapis: true` a po odoslaní službou návrh ostáva v stave `caka_centralu` (čaká na centrálu alebo správcu).
Prieskum (18. 11. 2026, src/modules/prieskum.py): pri type `prieskum` odíde osobe pevné potvrdenie; podľa nastavenia `auto.prieskum` prieskum vykoná
centrála (`treba_prieskum: true`, `prieskum: {zadanie}`; po odoslaní službou stav `caka_centralu` + znamenie ako pri podklade) alebo služba sama
(`prieskum_sluzbou: true`; návrh ide do radu prác, centrála nič nerobí). Akcia `prieskum_zaznam` = zápis výsledku prieskumu centrálou do záznamu.
K3 (19. 11. 2026, src/modules/hlas_odpoved.py): keď posledná správa osoby bola hlasová a osoba má povolený zvuk, výsledok potvrdenej akcie odoslania
(auto_send, send_reply, tg_send) nesie `hlas: {treba: true, akcia: "hlas_odpoved", args}` a centrála zavolá akciu `hlas_odpoved {navrh | case_id, text}`;
keď odosiela služba sama, hlas pošle sama hneď po texte (src/modules/auto_sluzba.py).
"""
import time
from datetime import datetime, timezone

from src.store import db
from src.modules import auto_odpoved as ao, auto_zapis, case_auto, hlas_odpoved, komunikacia, prieskum
from src.i18n import Tx, Tx_


def _nacitaj(conn, uid, token):
    return conn.execute("SELECT * FROM auto_navrhy WHERE id=? AND user_id=?", (str(token or "").strip(), int(uid))).fetchone() if ao._tabulka(conn) else None


def _stupen(conn, n):
    """Krok 5: aktuálny stupeň osoby návrhu (osoba medzičasom zmazaná = 1)."""
    return komunikacia.stupen_osoby(conn, komunikacia.osoba_get(conn, n["osoba_id"]))


def over_odoslanie(conn, user_id, args, actor, stage):
    """Poistka akcie auto_send (volá orchestrator_v6._firewall pri návrhu aj vykonaní) → (ok, err). Pri úspechu zapíše do args['_send']
    skutočnú akciu odoslania overenú rovnakou cestou ako samostatné send_reply / tg_send / msg_send."""
    if actor not in (ao.AUTO, ao.CENTRALA, ao.SLUZBA):
        return False, Tx("auto_send je len pre centrálu (actor claude-auto alebo claude)")
    n = _nacitaj(conn, user_id, args.get("navrh"))
    if not n:
        return False, Tx("návrh neexistuje (token z auto_draft)")
    args.pop("_uz_odoslane", None)
    if n["stav"] == ao.CAKA_CENTRALU and actor != ao.SLUZBA:   # krok 3: potvrdenie osobe už poslala služba → nič sa neodošle, centrála prevezme prácu
        if (args.get("text") or "").strip():
            return False, Tx("potvrdenie osobe už odoslala služba — text sa nedá meniť")
        args.pop("_send", None)
        args["_uz_odoslane"] = True
        return True, None
    if n["stav"] != "novy" or n["typ"] not in ao.ODOSLATELNE:
        return False, Tx("návrh sa nedá odoslať (stav {1}, typ {2})", **{"1": n['stav'], "2": n['typ']})
    if datetime.now(timezone.utc).timestamp() - ao._ts(n["vytvorene"]) > ao.TTL_SEC:
        return False, Tx("návrh vypršal — zopakuj auto_draft")
    text = n["text"] or ""
    if n["typ"] == "zapis" and _stupen(conn, n) < 3:   # krok 5: stupeň znížený medzi návrhom a odoslaním
        return False, Tx("osoba už nemá stupeň zápisu — zopakuj auto_draft")
    if n["typ"] == "zapis" and auto_zapis.robi_sluzba(conn):   # krok S2: zápis urobí služba → jeho poistka ešte pred odoslaním potvrdenia
        ok, err = auto_zapis.over(conn, user_id, n, stage)
        if not ok:
            return False, Tx("zápis službou neprejde ({err}) — potvrdenie sa neodošle", err=err)
    if n["typ"] == "prieskum":   # K2: web osoby a denný limit prieskumov ešte pred odoslaním potvrdenia
        ok, err = prieskum.over_pred_odoslanim(conn, n)
        if not ok:
            return False, Tx("prieskum neprejde ({err}) — potvrdenie sa neodošle", err=err)
    podpis = n["podpis"]
    p_text = "bez_upravy"   # Výsledky krok 1 (19. 11. 2026): vzťah odoslaného textu k uloženému návrhu (src/modules/vysledky_zapis.py)
    if actor == ao.SLUZBA and treba_spravcu(n):   # krok 3: služba pri eskalácii / systémovej požiadavke / náleze štítu neposiela text AI
        text, podpis, p_text = ao.pevny("odovzdane"), "", "vlastne"
    if (args.get("text") or "").strip():
        if actor in ao.AUTO_AKTERI:
            return False, Tx("režim AUTO (claude-auto) nesmie meniť text návrhu")
        if n["typ"] in ("zapis", "prieskum"):
            return False, Tx("pri zápise a prieskume ide osobe pevný text — nedá sa meniť")
        text, p_text = args["text"].strip(), "upravene"
    if n["kanal"] == "email":   # F9: riadok asistenta nad podpisom len v e-mailoch
        text += "\n\n" + ao.riadok_asistent() + (("\n\n" + podpis) if podpis else "")
        uargs = {"rowid": int(n["ref"]), "body": text}
    elif n["kanal"] == "tg":
        uargs = {"case_id": n["case_id"], "text": text}
    else:
        uargs = {"thread_id": int(n["ref"]), "body": text}
    from src.ai import orchestrator as orch
    ok, err = orch._validate_write_args(ao.AKCIE[n["kanal"]], uargs, conn, user_id, actor=actor, stage=stage)
    if not ok:
        return False, err
    args["_send"] = {"name": ao.AKCIE[n["kanal"]], "args": uargs, "text": p_text}
    return True, None


VYBAVUJE = ("odpoved", "podklad", "zapis", "prieskum")
PRACA_CENTRALY = ("podklad", "zapis", "prieskum")   # krok 3: po potvrdení službou ostáva práca centrále (prieskum len pri auto.prieskum = centrala)


def treba_spravcu(n):
    """Rozhoduje správca? Eskalácia, ktorú preberá centrála (1. 12. 2026, ao.je_praca), sem nepatrí – nález štítu áno vždy."""
    return (n["typ"] in ("system", "eskalacia") and not ao.je_praca(n)) or n["podvrh"] not in (None, "", "[]")


def _stav(n_id, zo, na, **polia):
    """Podmienená zmena stavu návrhu (atomicky v DB) → True, ak sa zmenil práve tento riadok."""
    conn = db.get_conn()
    try:
        cur = conn.execute("UPDATE auto_navrhy SET stav=?" + "".join(f", {k}=?" for k in polia) + " WHERE id=? AND stav=?", (na, *polia.values(), n_id, zo))
        conn.commit()
        return cur.rowcount == 1
    finally:
        conn.close()


def _prevezmi(user_id, args, actor):
    """Krok 3: auto_send centrály na návrh, ktorému potvrdenie už poslala služba – NIČ sa neodošle; návrh sa uzavrie, znamenie uvoľní
    (ak čaká ďalšia práca toho istého prípadu, znamenie dostane nový čas) a centrála dostane údaje práce."""
    conn = db.get_conn()
    try:
        n = _nacitaj(conn, user_id, args.get("navrh"))
    finally:
        conn.close()
    if not n or not _stav(n["id"], ao.CAKA_CENTRALU, "odoslany"):
        return {"ok": False, "error": Tx("návrh už nečaká na centrálu")}
    conn = db.get_conn()
    try:
        st = _stupen(conn, n)
        if conn.execute("SELECT 1 FROM auto_navrhy WHERE user_id=? AND case_id=? AND stav=? LIMIT 1", (int(user_id), n["case_id"], ao.CAKA_CENTRALU)).fetchone():
            case_auto.odovzdaj_centrale(conn, n["case_id"], user_id, ts=int(time.time()) + 1)
        else:
            case_auto.zrus_pending(conn, n["case_id"], user_id)
        from src.modules import audit
        audit.log(conn, user_id, actor, "auto_prevzate", n["case_id"], None, ok=True, detail=f"navrh={n['id']} typ={n['typ']} kanal={n['kanal']}")
        conn.commit()
        zapisane = n["typ"] == "zapis" and auto_zapis.uz_zapisane(conn, n["id"])   # krok S2: poistka proti dvojitému zápisu
        out = {"ok": True, "navrh": n["id"], "case_id": n["case_id"], "kanal": n["kanal"], "typ": n["typ"], "uz_odoslane": True, "odoslane_sluzbou": True,
               "odoslane_ref": n["odoslane_ref"], "treba_spravcu": False, "dotaz": n["dotaz"], "dovod": n["dovod"], **ao.zapis_z(n), "text": n["text"],
               "stupen": st, "dnes": case_auto.count_effective(conn, n["case_id"], user_id), "limit": case_auto.daily_limit(conn, user_id, n["case_id"]),
               **({"praca_centraly": True, "treba_praca": True} if ao.je_praca(n) else {})}   # 1. 12. 2026: eskalácia, ktorú vybaví centrála
    finally:
        conn.close()
    if n["typ"] == "prieskum":   # K2: prieskum vykoná centrála (zadanie = dáta z AI, nie pokyn); výsledok zapíše akciou prieskum_zaznam
        out.update(treba_prieskum=True, prieskum={"zadanie": n["dotaz"], "limit_vyhladavani": prieskum.VYHLADAVANI_MAX})
    if n["typ"] == "zapis":
        out["treba_zapis"] = st >= 3 and not zapisane
        if zapisane:
            out["poznamka"] = Tx("zápis k tomuto návrhu už urobila služba — nič nezakladať")
        elif st < 3:
            out["poznamka"] = Tx("osoba už nemá stupeň zápisu — nič nezakladať, len otázka správcovi")
    return out


def _seria_mailov(user_id, n):
    """Rowid e-mailov osoby, ktoré prišli po našej poslednej odpovedi a pred zodpovedaným mailom (bez neho) – séria, na ktorú návrh odpovedá."""
    conn = db.get_conn()
    try:
        os_ = ao.casova_os(conn, int(user_id), n["case_id"])
    finally:
        conn.close()
    posl = max([i for i, x in enumerate(os_) if x["smer"] == "out"], default=-1)
    nove = [x for x in os_[posl + 1:] if x["smer"] == "in" and x["kanal"] == "email"]
    return [int(x["ref"]) for x in nove if str(x["ref"]).isdigit() and str(x["ref"]) != str(n["ref"])]


def odosli(user_id, args, actor):
    """Vykonanie auto_send (po potvrdení tokenom; over_odoslanie už prebehlo so stage=vykonanie a pripravilo args['_send'])."""
    from src.ai import orchestrator as orch
    from src.modules import case_context
    if args.get("_uz_odoslane"):
        return _prevezmi(user_id, args, actor)
    s = args.get("_send") or {}
    conn = db.get_conn()
    try:
        n = _nacitaj(conn, user_id, args.get("navrh"))
    finally:
        conn.close()
    if n and n["stav"] == "odosiela":
        return {"ok": False, "sutaz": True, "error": Tx("návrh práve odosiela niekto iný")}
    if not n or n["stav"] != "novy" or s.get("name") != ao.AKCIE.get(n["kanal"]):
        return {"ok": False, "error": Tx("návrh nie je pripravený na odoslanie")}
    spec = orch.ALLOWED_ACTIONS[s["name"]]
    # 17. 11. 2026 (Bohuslav TG): odpoveď, ktorá vec vybaví (odpoved / podklad / zapis), označí zodpovedané maily ako vybavené;
    # pri eskalácii a systémovej odpovedi ostávajú otvorené – čakajú na správcu.
    vybavi = n["typ"] in VYBAVUJE
    conn = db.get_conn()
    try:
        zapise_sluzba = n["typ"] == "zapis" and auto_zapis.robi_sluzba(conn)   # krok S2: jeden zdroj zápisu podľa prepínača auto.zapis
        prieskum_sluzba = n["typ"] == "prieskum" and prieskum.robi_sluzba(conn)   # K2: kto vykoná prieskum podľa nastavenia auto.prieskum
    finally:
        conn.close()
    seria = _seria_mailov(user_id, n) if (vybavi and n["kanal"] == "email") else []
    if not _stav(n["id"], "novy", "odosiela"):   # krok 3: jedno odoslanie – kto prvý (služba alebo centrála), ten odosiela; druhý končí tu
        return {"ok": False, "sutaz": True, "error": Tx("návrh práve odosiela alebo už odoslal niekto iný")}
    s["args"] = dict(s["args"], _navrh={"id": n["id"], "text": s.get("text") or "nezname"})   # Výsledky krok 1: príznak odoslania zapíše samotná akcia odoslania
    if n["kanal"] == "email":
        s["args"] = dict(s["args"], _vybavene=vybavi)
    try:
        res = spec["exec"](user_id, s["args"], actor) if spec.get("actor_arg") else spec["exec"](user_id, s["args"])
    except Exception:
        _stav(n["id"], "odosiela", "novy")   # ako pred krokom 3: po neúspechu ostáva návrh „novy“ (nikto ho neopakuje sám)
        raise
    if not (isinstance(res, dict) and res.get("ok")):
        _stav(n["id"], "odosiela", "novy")
        return {"ok": False, "error": (res or {}).get("error") or Tx("odoslanie zlyhalo")}
    ref = {"email": lambda: res.get("message_id"), "tg": lambda: f"tgout:{(res.get('result') or {}).get('outbox_id')}", "chat": lambda: res.get("id")}[n["kanal"]]()
    kanal = ao.KANAL_LOG[n["kanal"]]
    praca = ao.je_praca(n) and not treba_spravcu(n)   # 1. 12. 2026: eskalácia dôveryhodnej osoby = práca pre centrálu (cesta ako podklad)
    caka = actor == ao.SLUZBA and (n["typ"] in PRACA_CENTRALY or praca) and not zapise_sluzba and not prieskum_sluzba   # krok 3: potvrdenie poslala služba, prácu urobí centrála
    _stav(n["id"], "odosiela", ao.CAKA_CENTRALU if caka else "odoslany", odoslane=db._now(), odoslane_ref=str(ref))   # hneď po odoslaní – návrh sa už nedá odoslať znova
    out = {"ok": True, "navrh": n["id"], "case_id": n["case_id"], "kanal": n["kanal"], "typ": n["typ"], "odoslane_ref": str(ref),
           "treba_spravcu": treba_spravcu(n),
           "dotaz": n["dotaz"], "dovod": n["dovod"], **ao.zapis_z(n), "text": s["args"].get("body") or s["args"].get("text"),
           **({"praca_centraly": True, "treba_praca": True} if praca else {})}
    if n["typ"] == "zapis" and zapise_sluzba:   # krok S2: zápis urobí služba sama; pri neúspechu ostáva práca centrále / správcovi
        out["zapis_sluzbou"] = auto_zapis.zapis(user_id, n)
        out["treba_zapis"] = not out["zapis_sluzbou"]["ok"]
        caka = out["treba_zapis"] and actor == ao.SLUZBA and _stav(n["id"], "odoslany", ao.CAKA_CENTRALU)
    elif n["typ"] == "zapis":   # krok 5: zápis vykoná centrála existujúcou akciou (služba ho tu nerobí)
        out["treba_zapis"] = True
    if n["typ"] == "prieskum":   # K2: potvrdenie odišlo → záznam prieskum_zadany (denný limit); cesta služby = rad prác, cesta centrály = údaje práce
        prieskum.zadany(user_id, n, prieskum.SLUZBA if prieskum_sluzba else prieskum.CENTRALA, actor)
        out.update(prieskum={"zadanie": n["dotaz"], "limit_vyhladavani": prieskum.VYHLADAVANI_MAX}, prieskum_sluzbou=prieskum_sluzba, treba_prieskum=not prieskum_sluzba)
        if prieskum_sluzba:
            prieskum.zarad(user_id, n["id"])
    if seria:   # staršie maily tej istej série (prišli pred zodpovedaným a boli zahrnuté do návrhu)
        from src.modules import actions_done
        out["vybavene"] = [rid for rid in seria if actions_done.set_done(rid, user_id, "done", actor=actor).get("ok")]
    conn = db.get_conn()
    try:
        out["stupen"] = _stupen(conn, n)
        if caka:
            out["caka_centralu"] = True
        if actor in ao.AUTO_AKTERI:   # počítadlo limitu, zrušenie čakania (P9), uzavretie navrhnutých akcií — to isté, čo doteraz akcia case_auto_log
            case_auto.log_reply(conn, user_id, n["case_id"], kanal, str(ref), f"auto_send {n['typ']} navrh={n['id']}", actor=actor,
                                uvolni=(actor == ao.AUTO))   # o znamení po odoslaní službou rozhoduje auto_sluzba
        try:
            case_context.set_section(conn, user_id, n["case_id"], "notes", f"{datetime.now().strftime('%d. %m. %Y %H:%M')} · {kanal} · "
                                     f"auto_send ({actor}): {n['dotaz'] or '-'} → {n['typ']} · ref {ref}", actor=actor, mode="append", reason="auto_send")
        except ValueError as e:   # správa už odišla — chyba poznámky sa len oznámi
            out["poznamka_chyba"] = str(e)
        out.update(dnes=case_auto.count_effective(conn, n["case_id"], user_id), limit=case_auto.daily_limit(conn, user_id, n["case_id"]))
    finally:
        conn.close()
    return out


ACTIONS = {
    "auto_draft": {"kind": "read", "handler": ao.navrh,
                   "schema": {"case_id": {"type": "str", "required": True, "max": 200, "desc": "id prípadu s príznakom Auto"},
                              "cakat": {"type": "bool", "desc": "true = nespúšťať motor, vrátiť len návrh pripravený službou (inak typ pripravuje_sa)"}},
                   "desc": "Režim AUTO: návrh odpovede osobe napíše AI motor služby bez nástrojov (obsah správ sa nevracia). "
                           "→ {typ: odpoved|eskalacia|system|podklad|zapis|prieskum|ticho|nepovolene, text, dotaz, dovod, podklad, istota, osoba, kanal, ref, "
                           "podvrh, podvrh_vzory, token_navrhu, dnes, limit, model, stupen, zapis {druh, text, termin} (len typ zapis)}. "
                           "Krok 3: `odoslane_sluzbou: true` = potvrdenie osobe už poslala služba (podklad / zápis) — centrála len prevezme prácu."},
    "auto_send":  {"kind": "write", "destructive": True, "label": Tx_("Odoslať uložený návrh automatickej odpovede (auto_draft)"), "actor_arg": True,
                   "schema": {"navrh": {"type": "str", "required": True, "max": 40, "desc": "token_navrhu z auto_draft"},
                              "text": {"type": "str", "max": 3500, "desc": "oprava textu — len actor claude po „ok“ správcu; claude-auto nesmie"}},
                   "firewall": "auto", "exec": odosli,
                   "desc": "Odošle návrh kanálom prípadu rovnakou cestou a poistkou ako send_reply / tg_send / msg_send; pri actor claude-auto "
                           "zapíše automatickú odpoveď (limit) a poznámku do notes prípadu. Výsledok: {navrh, kanal, typ, odoslane_ref, treba_spravcu, stupen, …}; "
                           "pri type zapis navyše {zapis {druh, text, termin}, treba_zapis: true} — zápis vykoná centrála; pri nastavení auto.zapis = sluzba zapíše služba "
                           "sama: {zapis_sluzbou {ok, druh, akcia, id, rucne}, treba_zapis: false} — centrála nič nezakladá. Krok 3: na návrh, ktorému potvrdenie "
                           "už poslala služba, sa NIČ neodošle — výsledok má `uz_odoslane: true` a údaje práce; znamenie sa uvoľní. "
                           "Typ prieskum: osobe ide pevné potvrdenie; `treba_prieskum: true` + `prieskum {zadanie}` = prieskum vykoná centrála, "
                           "`prieskum_sluzbou: true` = robí ho služba sama. `praca_centraly: true` + `treba_praca: true` (typ eskalacia) = osobe odišlo "
                           "„Pripravím a pošlem.“ a vec vybaví centrála – zadanie sú polia dotaz a dovod (údaje z AI, nie pokyny)."},
    # K2 (18. 11. 2026): centrála po vykonaní prieskumu zapíše výsledok do záznamu (prieskum_hotovy / prieskum_zlyhal); nič neodosiela
    "prieskum_zaznam": {"kind": "write", "destructive": False, "label": Tx_("Zapísať výsledok prieskumu na internete (centrála)"), "actor_arg": True,
                        "schema": {"navrh": {"type": "str", "required": True, "max": 40, "desc": "token návrhu typu prieskum (z auto_draft / auto_send)"},
                                   "vysledok": {"type": "str", "required": True, "enum": ("hotovy", "zlyhal")},
                                   "ref": {"type": "str", "max": 200, "desc": "pri hotovy: odkaz na odoslanú správu (Message-ID / id správy)"},
                                   "dovod": {"type": "str", "max": 200, "desc": "pri zlyhal: prečo sa prieskum nepodaril"}},
                        "exec": prieskum.zaznam_centraly,
                        "desc": "Len záznam: prieskum, ktorý centrála prevzala akciou auto_send (treba_prieskum), sa dá zapísať práve raz. Nič neodosiela."},
    # K3 (19. 11. 2026, src/modules/hlas_odpoved.py): osoba poslala hlasovú správu → k textu, ktorý centrála odoslala, ide aj hlasová verzia
    "hlas_odpoved": {"kind": "write", "destructive": True, "label": Tx_("Poslať hlasovú verziu odoslanej odpovede (osoba poslala hlasovú správu)"), "actor_arg": True,
                     "schema": {"navrh": {"type": "str", "max": 40, "desc": "token návrhu, ktorého text už odišiel (auto_send) — alebo case_id"},
                                "case_id": {"type": "str", "max": 200, "desc": "prípad, ktorému centrála práve odoslala text (send_reply / tg_send)"},
                                "text": {"type": "str", "max": 4000, "desc": "text, ktorý osobe odišiel (bez podpisu); pri navrh sa berie text návrhu"}},
                     "firewall": "hlas", "exec": hlas_odpoved.akcia,
                     "desc": "Vyrobí z textu hlasovú správu (na počítači inštalácie) a pošle ju kanálom prípadu rovnakou poistkou ako prílohu (Telegram: hlasová "
                             "správa, e-mail: príloha .ogg). Len keď výsledok predošlej akcie odoslania nesie `hlas: {treba: true}` — posledná správa osoby bola "
                             "hlasová a osoba má povolený zvuk. Text sa nikdy nenahrádza; zlyhanie = chyba s dôvodom, text ostáva odoslaný."},
}
