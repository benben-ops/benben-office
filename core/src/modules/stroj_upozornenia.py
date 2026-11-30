"""Hardvér a systém – okamžité upozornenie správcovi pri červenom stave (20. 11. 2026, krok 9 plánu v2, časť D doplnok 2).

Po skene z DENNÉHO ČASOVAČA (zdroj „casovac“; nie z tlačidla, z Hlásení, z inštalátora ani po aktualizácii) dostane správca za každý
červený riadok jednu správu: „🔴 Hardvér a systém: <riadok> – <veta>. Čo spraviť: <úkon>.“ + príkaz (úkon a príkaz z stroj_ukony).
Oranžový stav sa neposiela – ostáva v rannej správe. Ranná správa sa týmto modulom nemení a nič sa do nej nepridáva.

Cesta správy = systémové upozornenia služby, tá istá ako ranná správa: notify.send_telegram správcovi (používateľ 1; chat určuje
nastavenie služby notify.telegram_chat_id, zapnutie notify.enabled), po posúdení poistkou komunikácie ako systémová správa
(comm_firewall.posud_system → záznam comm_system). OFFICE_AI_NOTIFY=0 = nič sa neposiela.

Nastavenia inštalácie (LEN súbor config/local-defaults.json):
  "stroj.upozornenia"         "1" zapnuté · "0" vypnuté · kľúč chýba = NEPOSIELA SA a obrazovka píše „upozornenia nie sú nastavené“
                              (žiadna tichá predvolená hodnota v kóde; produktu zapíše "1" inštalátor)
  "stroj.upozornenia_limity"  {"ta_ista_vec_denne": 1, "spolu_denne": 3} – prepíše pevné predvolené limity; neplatná hodnota = viditeľná chyba

Pamäť odoslaných: súbor upozornenia.json v priečinku skenov (nie pamäť procesu – po reštarte sa neposiela znova). Drží len dnešný deň
a posledné odoslané upozornenie, takže nerastie.

  nastavenie(local)                       → {rezim: zapnute|vypnute|nenastavene|neplatne, limity, chyby}
  po_skene(local, priecinok, zdroj, …)    odošle, čo treba; NIKDY nevyhodí výnimku (zlyhanie odoslania nesmie zhodiť sken)
  stav(local, priecinok)                  riadok pre obrazovku: zapnuté / vypnuté / nenastavené, posledné odoslané kedy a čo"""
import json
import os
import time

from src.modules import stroj_jazyk
from src.i18n import Tx, Txi, Tx_

KLUC = "stroj.upozornenia"
KLUC_LIMITY = "stroj.upozornenia_limity"
SUBOR = "upozornenia.json"
# HARDCODED predvolené limity (plán v2, časť 5: „tá istá vec najviac raz denne, spolu najviac 3 správy denne“) – prepíše `stroj.upozornenia_limity`
LIMITY = {"ta_ista_vec_denne": 1, "spolu_denne": 3}
LIMIT_MAX = 50            # HARDCODED: najvyššia hodnota, ktorú limit v nastavení prijme
ZDROJ = "casovac"         # upozornenia len po skene z denného časovača
AKCIA = "stroj_upozornenie"   # názov akcie v zázname poistky komunikácie
SPRAVCA = 1               # HARDCODED: správca inštalácie = používateľ 1 (rovnako ako ostatné systémové správy služby)
TEXT_OBRAZOVKA = 160      # HARDCODED: najviac znakov posledného upozornenia v riadku obrazovky
AKO_NASTAVIT = Tx_("Zapneš ich v súbore nastavení inštalácie config/local-defaults.json kľúčom \"%s\": \"1\" (vypneš \"0\"); platí od najbližšieho denného skenu.") % KLUC


def _ss():
    from src.modules import stroj_stav   # až pri volaní – stroj_stav tento modul sám dováža
    return stroj_stav


def nastavenie(local):
    """Vypínač a limity zo slovníka nastavení inštalácie. Chýbajúci kľúč = „nenastavene“ (neposiela sa), nie tichá predvolená hodnota."""
    local, chyby, limity = local or {}, [], dict(LIMITY)
    v = local.get(KLUC)
    rezim = "nenastavene" if v is None else {"1": "zapnute", "0": "vypnute"}.get(v if isinstance(v, str) else None, "neplatne")
    if rezim == "neplatne":
        chyby.append(Tx("%s musí byť \"1\" alebo \"0\" (text v úvodzovkách) – upozornenia sa preto neposielajú") % KLUC)
    vlastne = local.get(KLUC_LIMITY)
    if vlastne is not None and not isinstance(vlastne, dict):
        chyby.append(Tx("%s musí byť slovník – platia predvolené limity") % KLUC_LIMITY)
        vlastne = {}
    for k, x in (vlastne or {}).items():
        if str(k).startswith("_"):
            continue
        if k not in LIMITY:
            chyby.append(Tx("%s: neznámy limit „%s“") % (KLUC_LIMITY, str(k)[:40]))
        elif isinstance(x, bool) or not isinstance(x, int) or not 1 <= x <= LIMIT_MAX:
            chyby.append(Tx("%s: limit „%s“ musí byť celé číslo 1 až %d – platí predvolená hodnota %d") % (KLUC_LIMITY, k, LIMIT_MAX, LIMITY[k]))
        else:
            limity[k] = x
    return {"rezim": rezim, "limity": limity, "chyby": chyby}


def _cas(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _den(ts):
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def _bez_bodky(text):
    return str(text or "").strip().rstrip(".").strip()


def veci(sken):
    """Červené riadky skenu → [{vec, riadok, text}] v poradí obrazovky. „vec“ = skupina|názov riadku (kľúč pamäte odoslaných);
    riadky s tým istým úkonom a príkazom dajú jednu vec (rovnako ako zoznam „Čo treba spraviť“)."""
    if not any(isinstance(x, dict) and x.get("stav") == "zle" for x in (sken.get("vyhodnotenie") or {}).get("riadky") or []):
        return []
    with stroj_jazyk.instalacne():          # správa odchádza správcovi – v jazyku inštalácie; súbor skenu ostáva slovenský
        return _veci(sken, (_ss().zobrazenie(sken) or {}).get("riadky") or [])


def _veci(sken, riadky):
    from src.modules import stroj_ukony
    out, videne = [], set()
    for x in riadky:
        if not isinstance(x, dict) or x.get("stav") != "zle" or not x.get("nazov"):
            continue
        x = dict(x, skupina=x.get("skupina") or "", hodnota=x.get("hodnota") or "")
        u = (stroj_ukony.ukony([x], sken) or [None])[0]
        if u:
            if (u["ukon"], u["prikaz"]) in videne:
                continue
            videne.add((u["ukon"], u["prikaz"]))
        text = Txi("🔴 Hardvér a systém: %s%s – %s. Čo spraviť: %s.") % (
            x["nazov"], " (%s)" % x["hodnota"] if x["hodnota"] else "", _bez_bodky(x.get("veta")) or Txi("treba zasiahnuť"),
            _bez_bodky(u["ukon"]) if u else Txi("pozri obrazovku Hardvér a systém"))
        if u and u.get("prikaz"):
            text += Txi("\nPríkaz: ") + u["prikaz"]
        if u and u.get("poznamka"):
            text += "\n" + u["poznamka"]
        out.append({"vec": "%s|%s" % (x["skupina"], stroj_jazyk.ident(x)["nazov"]), "riadok": x["nazov"], "text": text})   # kľúč pamäte = slovenský názov riadku
    return out


def odosli_sluzbou(text, akcia=AKCIA):
    """Jedna správa správcovi systémovou cestou služby. → (odoslané, dôvod neodoslania). Databázu a moduly služby načíta až tu –
    sken sám ostáva bez databázy. `akcia` = názov v zázname poistky (analýza aktualizácií posiela pod vlastným, 20. 11. 2026)."""
    if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0":
        return False, Tx_("odosielanie správ je vypnuté (OFFICE_AI_NOTIFY=0)")
    from src.store import db
    from src.modules import comm_firewall, notify
    if not os.path.isfile(db.db_path()):      # chýbajúca databáza sa tu nezakladá (sken beží aj pred inštaláciou jadra)
        return False, Tx_("databáza služby neexistuje")
    conn = db.get_conn()
    try:
        if not notify.enabled(conn, SPRAVCA):
            return False, Tx_("upozornenia služby sú vypnuté (nastavenie notify.enabled)")
        chat = notify._chat_id(conn, SPRAVCA)
        if not chat:
            return False, Tx_("správca nemá nastavený chat pre upozornenia (nastavenie notify.telegram_chat_id)")
        posudok = comm_firewall.posud_system(conn, "stroj", "tg", chat, akcia)
        if not posudok.get("allowed"):
            return False, Tx_("poistka komunikácie správu zamietla (%s)") % (posudok.get("reason") or Tx_("bez dôvodu"))
        if notify.send_telegram(text, SPRAVCA, conn):
            return True, ""
        return False, Tx_("správu sa nepodarilo doručiť (podrobnosti v zázname behu skenu)")
    finally:
        conn.close()


def _pamat(priecinok, den):
    """Pamäť odoslaných; iný deň než dnešný sa zahodí (ostáva len posledné odoslané upozornenie)."""
    d = _ss()._json(os.path.join(priecinok, SUBOR))
    d = d if isinstance(d, dict) else {}
    dnes = [x for x in d.get("odoslane") or [] if isinstance(x, dict)] if d.get("den") == den else []
    return {"den": den, "odoslane": dnes, "posledne": d.get("posledne") if isinstance(d.get("posledne"), dict) else None,
            "pokus": d.get("pokus") if isinstance(d.get("pokus"), dict) else None}


def _vysledok(vratene):
    if isinstance(vratene, tuple):
        return bool(vratene[0]), str(vratene[1] or "") if len(vratene) > 1 else ""
    return bool(vratene), ""


def _po_skene(local, priecinok, zdroj, teraz, odosli):
    if zdroj != ZDROJ:
        return {"odoslane": 0, "dovod": Tx_("sken nespustil denný časovač")}
    nast = nastavenie(local)
    if nast["rezim"] != "zapnute":
        return {"odoslane": 0, "dovod": {"vypnute": Tx_("upozornenia sú vypnuté"), "nenastavene": Tx_("upozornenia nie sú nastavené")}.get(nast["rezim"], Tx_("neplatné nastavenie upozornení"))}
    if not priecinok:
        return {"odoslane": 0, "dovod": Tx_("sken nie je nastavený")}
    ss = _ss()
    sken = ss._json(os.path.join(priecinok, "posledny.json"))
    if not isinstance(sken, dict) or sken.get("zdroj") != ZDROJ or not isinstance(sken.get("vyhodnotenie"), dict):
        return {"odoslane": 0, "dovod": Tx_("posledný sken nie je čitateľný sken z denného časovača")}
    cervene = veci(sken)
    if not cervene:
        return {"odoslane": 0, "dovod": Tx_("žiadny červený riadok")}
    teraz = time.time() if teraz is None else teraz
    pam, lim, odoslane, dovod, zmena = _pamat(priecinok, _den(teraz)), nast["limity"], 0, "", False
    for v in cervene:
        if sum(1 for x in pam["odoslane"] if x.get("vec") == v["vec"]) >= lim["ta_ista_vec_denne"]:
            dovod = dovod or Tx_("tá istá vec už dnes odišla")
            continue
        if len(pam["odoslane"]) >= lim["spolu_denne"]:
            dovod = Tx_("dnešný limit správ je vyčerpaný (%d)") % lim["spolu_denne"]
            break
        try:
            ok, preco = _vysledok((odosli or odosli_sluzbou)(v["text"]))
        except Exception as e:   # noqa: BLE001 – zlyhanie odoslania nesmie zhodiť sken
            ok, preco = False, Tx_("odoslanie zlyhalo (%s)") % e.__class__.__name__
        zmena = True
        if not ok:               # ďalšie veci by zlyhali rovnako – skúsi ich najbližší denný sken
            dovod = preco or Tx_("správu sa nepodarilo odoslať")
            pam["pokus"] = {"cas": _cas(teraz), "cas_ts": int(teraz), "ok": False, "dovod": dovod}
            break
        odoslane += 1
        zaznam = {"vec": v["vec"], "riadok": v["riadok"], "text": v["text"], "cas": _cas(teraz), "cas_ts": int(teraz)}
        pam["odoslane"].append(zaznam)
        pam["posledne"], pam["pokus"] = zaznam, {"cas": _cas(teraz), "cas_ts": int(teraz), "ok": True, "dovod": ""}
    if zmena:
        ss._zapis(os.path.join(priecinok, SUBOR), json.dumps(pam, ensure_ascii=False, indent=1))
    ss._log(priecinok, "%s upozornenia cervene=%d odoslane=%d%s" % (_cas(teraz), len(cervene), odoslane, " dovod=" + dovod if dovod else ""))
    return {"odoslane": odoslane, "dovod": dovod}


def po_skene(local, priecinok, zdroj, teraz=None, odosli=None):
    """Po skene: červené riadky → správy správcovi v rámci limitov. `odosli(text)` → bool | (bool, dôvod) nahrádza odoslanie v testoch.
    → {odoslane: počet, dovod: prečo nič alebo nie všetko}. Nikdy nevyhodí výnimku."""
    try:
        return _po_skene(local, priecinok, zdroj, teraz, odosli)
    except Exception as e:   # noqa: BLE001 – upozornenie je doplnok skenu; sken ostáva platný
        return {"odoslane": 0, "dovod": Tx_("upozornenia zlyhali (%s: %s)") % (e.__class__.__name__, str(e)[:120])}


def stav(local, priecinok):
    """Riadok pre obrazovku. → {rezim, veta, posledne: veta | None, pokus: veta | None}. Nič nezapisuje, nikdy nevyhodí výnimku."""
    nast = nastavenie(local)
    lim = nast["limity"]
    veta = {"zapnute": Tx("zapnuté – po dennom skene príde správcovi správa za každý červený riadok (tá istá vec najviac %d× denne, spolu najviac %d denne%s). Oranžový stav ostáva v rannej správe.")
                       % (lim["ta_ista_vec_denne"], lim["spolu_denne"], "" if lim == LIMITY else Tx("; limity zmenené nastavením inštalácie")),
            "vypnute": Tx("vypnuté nastavením inštalácie – pri červenom stave nepríde žiadna správa."),
            "nenastavene": Tx("upozornenia nie sú nastavené – pri červenom stave nepríde žiadna správa. ") + stroj_jazyk.ulozeny(AKO_NASTAVIT),
            "neplatne": Tx("nastavenie má neplatnú hodnotu – upozornenia sa neposielajú. ") + stroj_jazyk.ulozeny(AKO_NASTAVIT)}[nast["rezim"]]
    out = {"rezim": nast["rezim"], "veta": Tx("Upozornenia pri červenom stave: ") + veta, "posledne": None, "pokus": None}
    try:
        d = _ss()._json(os.path.join(priecinok, SUBOR)) if priecinok else None
        d = d if isinstance(d, dict) else {}
        p, k = d.get("posledne"), d.get("pokus")
        if isinstance(p, dict) and p.get("cas"):
            text = " ".join(str(p.get("text") or p.get("riadok") or "").split())
            out["posledne"] = Tx("Posledné odoslané upozornenie: %s – %s") % (str(p["cas"])[:16], text[:TEXT_OBRAZOVKA] + ("…" if len(text) > TEXT_OBRAZOVKA else ""))
        elif nast["rezim"] == "zapnute":
            out["posledne"] = Tx("Zatiaľ neodišlo žiadne upozornenie.")
        if isinstance(k, dict) and k.get("ok") is False and k.get("cas"):
            out["pokus"] = Tx("Posledný pokus %s sa nepodaril: %s.") % (str(k["cas"])[:16], stroj_jazyk.ulozeny(_bez_bodky(k.get("dovod"))) or Tx("dôvod nie je známy"))
    except Exception:   # noqa: BLE001 – riadok o upozorneniach nesmie zhodiť obrazovku
        pass
    return out
