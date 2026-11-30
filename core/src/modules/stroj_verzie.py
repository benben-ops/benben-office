"""Hardvér a systém – denné overenie novších verzií programov cez internet (20. 11. 2026, krok 11 plánu v2, časti B1 a B3).

Po skene z DENNÉHO ČASOVAČA (zdroj „casovac“; nie z tlačidla, z Hlásení, z inštalátora ani po aktualizácii), až po uložení skenu,
sa modul opýta verejného zoznamu vydaní na najnovšiu verziu programov, ktoré sú na počítači nainštalované. Výsledok s časom overenia
zapíše do súboru verzie.json v priečinku skenov; obrazovka a tlačidlo „Skenovať teraz“ čítajú posledný výsledok (samy sa nepýtajú).

Čo sa posiela von: LEN obyčajná požiadavka na pevnú verejnú adresu zo zoznamu ZDROJE – bez parametrov, bez tela, bez vlastných
hlavičiek, bez mena inštalácie, jej verzie a akýchkoľvek údajov o nej. Jediné miesto, ktoré sa spája von, je funkcia stiahni().
Modul nič neaktualizuje a žiadny program nespúšťa (program Claude nikdy); príkazy sú len text na skopírovanie.

Nastavenie inštalácie (LEN súbor config/local-defaults.json):
  "stroj.overenie_verzii"   "1" zapnuté · "0" vypnuté · kľúč chýba = NEOVERUJE SA a obrazovka píše „overenie nie je nastavené“
                            (žiadna tichá predvolená hodnota v kóde; produktu zapíše "1" inštalátor)

Verzia PRODUKTU sa neoveruje: repo produktu nie je verejné, zdroj preto nie je určený. V inštalácii, ktorá nie je kópia produktu
s inštalátorom (sken: instalacia.koren_produktu je prázdne – plán, časť C), riadok píše „táto inštalácia je zdroj“.

  nastavenie(local)                    → {rezim: zapnute|vypnute|nenastavene|neplatne, chyby}
  over(local, priecinok, zdroj, …)     overí a zapíše verzie.json; NIKDY nevyhodí výnimku (internet nesmie zhodiť sken)
  stav(local, priecinok, teraz)        riadok pre obrazovku: zapnuté / vypnuté / nenastavené, kedy naposledy a s akým výsledkom
  pouzi(local, priecinok, riadky, …)   k riadkom programov doplní výsledok a do „Čo treba spraviť“ dostupné novšie verzie"""
import json
import os
import re
import threading
import time

from src.modules import stroj_jazyk
from src.i18n import Tx, Tx_

KLUC = "stroj.overenie_verzii"
SUBOR = "verzie.json"
ZDROJ = "casovac"            # overenie len po skene z denného časovača
LIMIT_ZDROJ_S = 5            # HARDCODED (plán v2, časť B3): najviac sekúnd na jeden zdroj
LIMIT_SPOLU_S = 15           # HARDCODED (plán v2, časť B3): najviac sekúnd na celé overenie
PLATNOST_DNI = 3             # HARDCODED (plán v2, časť B3): starší výsledok už neplatí
ODPOVED_MAX = 512 * 1024     # HARDCODED: väčšia odpoveď zdroja sa nečíta
# HARDCODED verejné zdroje verzií – JEDINÉ adresy, na ktoré sa modul spája. program → adresa (odpoveď JSON), pole s verziou a jeho tvar.
ZDROJE = {
    "claude": {"nazov": "Claude", "adresa": "https://registry.npmjs.org/@anthropic-ai/claude-code/latest", "pole": "version",
               "tvar": re.compile(r"^(\d+(?:\.\d+){1,3})$"), "ukon": Tx_("Aktualizuj program Claude")},
    "bun": {"nazov": "bun", "adresa": "https://api.github.com/repos/oven-sh/bun/releases/latest", "pole": "tag_name",
            "tvar": re.compile(r"^bun-v(\d+(?:\.\d+){1,3})$"), "ukon": Tx_("Aktualizuj bun")},
}
RIADOK = {z["nazov"]: meno for meno, z in ZDROJE.items()}   # názov riadku obrazovky → program
VERZIA_RE = re.compile(r"\d+(?:\.\d+){1,3}")
NEOVERUJE = Tx_("Novšia verzia sa neoveruje (%s) – over si ju sám príkazom nižšie.")
PRODUKT_BEZ_ZDROJA = Tx_("Novšia verzia sa neoveruje (zdroj nie je určený – repo produktu nie je verejné) – aktualizuj príkazom nižšie, keď vyjde nové vydanie.")
PRODUKT_ZDROJ = (Tx_("Novšia verzia produktu sa neoveruje – táto inštalácia je zdroj (nie je to kópia produktu s inštalátorom; "
                 "príkaz na aktualizáciu produktu tu neplatí)."))
AKO_NASTAVIT = Tx_("Zapneš ho v súbore nastavení inštalácie config/local-defaults.json kľúčom \"%s\": \"1\" (vypneš \"0\"); platí od najbližšieho denného skenu.") % KLUC
DOVOD_REZIMU = {"vypnute": Tx_("overenie je vypnuté nastavením inštalácie"), "nenastavene": Tx_("overenie nie je nastavené"),
                "neplatne": Tx_("nastavenie overenia má neplatnú hodnotu")}


def _ss():
    from src.modules import stroj_stav   # až pri volaní – stroj_stav tento modul sám dováža
    return stroj_stav


def nastavenie(local):
    """Vypínač zo slovníka nastavení inštalácie. Chýbajúci kľúč = „nenastavene“ (neoveruje sa), nie tichá predvolená hodnota."""
    v = (local or {}).get(KLUC)
    rezim = "nenastavene" if v is None else {"1": "zapnute", "0": "vypnute"}.get(v if isinstance(v, str) else None, "neplatne")
    return {"rezim": rezim, "chyby": [Tx("%s musí byť \"1\" alebo \"0\" (text v úvodzovkách) – novšie verzie sa preto neoverujú") % KLUC] if rezim == "neplatne" else []}


def stiahni(adresa, limit):
    """JEDINÉ miesto modulu, ktoré sa spája von: obyčajná požiadavka GET na verejnú adresu – bez parametrov, tela a vlastných hlavičiek."""
    import urllib.request
    with urllib.request.urlopen(adresa, timeout=limit) as r:
        return r.read(ODPOVED_MAX + 1)


def _s_limitom(fn, limit):
    """Výsledok fn() najneskôr do `limit` sekúnd; inak TimeoutError (vlákno na pozadí skončí samo s procesom)."""
    vysl = []

    def beh():
        try:
            vysl.append((True, fn()))
        except BaseException as e:   # noqa: BLE001 – chybu vyhodnotí volajúci
            vysl.append((False, e))
    t = threading.Thread(target=beh, daemon=True)
    t.start()
    t.join(limit)
    if not vysl:
        raise TimeoutError(Tx_("zdroj neodpovedal včas"))
    if not vysl[0][0]:
        raise vysl[0][1]
    return vysl[0][1]


def _dovod(e):
    import urllib.error
    if isinstance(e, urllib.error.HTTPError):
        return Tx_("zdroj odpovedal chybou %d") % e.code
    if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
        return Tx_("zdroj neodpovedal do %d s") % LIMIT_ZDROJ_S
    if isinstance(e, OSError):       # aj urllib.error.URLError: bez siete, neznáme meno, odmietnuté spojenie
        return Tx_("bez spojenia s internetom alebo so zdrojom")
    if isinstance(e, ValueError):
        return Tx_("odpoveď zdroja nemá očakávaný tvar")
    return Tx_("overenie zlyhalo (%s)") % e.__class__.__name__


def _jeden(z, limit, stiahni_fn):
    try:
        data = _s_limitom(lambda: stiahni_fn(z["adresa"], limit), limit)
        if not isinstance(data, bytes) or len(data) > ODPOVED_MAX:
            raise ValueError(Tx_("odpoveď", _kontext="sluzba_stroj_ukony"))
        d = json.loads(data.decode("utf-8"))
        m = z["tvar"].match(d.get(z["pole"])) if isinstance(d, dict) and isinstance(d.get(z["pole"]), str) else None
        if not m:
            raise ValueError(Tx_("verzia"))
        return {"ok": True, "najnovsia": m.group(1)}
    except Exception as e:   # noqa: BLE001 – zlyhanie jedného zdroja je len veta na obrazovke
        return {"ok": False, "dovod": _dovod(e)}


def _over(local, priecinok, zdroj, teraz, stiahni_fn):
    if zdroj != ZDROJ:
        return {"overene": 0, "dovod": Tx_("sken nespustil denný časovač")}
    rezim = nastavenie(local)["rezim"]
    if rezim != "zapnute":
        return {"overene": 0, "dovod": DOVOD_REZIMU[rezim]}
    if not priecinok:
        return {"overene": 0, "dovod": Tx_("sken nie je nastavený")}
    ss = _ss()
    sken = ss._json(os.path.join(priecinok, "posledny.json"))
    if not isinstance(sken, dict):
        return {"overene": 0, "dovod": Tx_("posledný sken sa nedá prečítať")}
    g, zac, programy = sken.get("programy") if isinstance(sken.get("programy"), dict) else {}, time.monotonic(), {}
    for meno, z in ZDROJE.items():
        if not (g.get(meno) or {}).get("pritomny"):      # na program, ktorý tu nie je, sa von nepýta
            continue
        zvysok = LIMIT_SPOLU_S - (time.monotonic() - zac)
        programy[meno] = _jeden(z, min(LIMIT_ZDROJ_S, zvysok), stiahni_fn or stiahni) if zvysok > 0 else {"ok": False, "dovod": Tx_("na overenie nezvýšil čas (limit %d s spolu)") % LIMIT_SPOLU_S}
    teraz = time.time() if teraz is None else teraz
    cas = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(teraz))
    ss._zapis(os.path.join(priecinok, SUBOR), json.dumps({"cas": cas, "cas_ts": int(teraz), "trvanie_s": round(time.monotonic() - zac, 2), "programy": programy}, ensure_ascii=False, indent=1))
    ok = sum(1 for p in programy.values() if p["ok"])
    dovod = "; ".join("%s: %s" % (m, p["dovod"]) for m, p in programy.items() if not p["ok"])
    ss._log(priecinok, "%s verzie pytane=%d overene=%d%s" % (cas, len(programy), ok, " dovod=" + dovod if dovod else ""))
    return {"overene": ok, "dovod": dovod}


def over(local, priecinok, zdroj, teraz=None, stiahni=None):
    """Po skene z časovača: najnovšie verzie nainštalovaných programov → verzie.json. `stiahni(adresa, limit)` → bytes nahrádza spojenie
    von v testoch. → {overene: počet, dovod: prečo nič alebo nie všetko}. Nikdy nevyhodí výnimku."""
    try:
        return _over(local, priecinok, zdroj, teraz, stiahni)
    except Exception as e:   # noqa: BLE001 – overenie je doplnok skenu; sken ostáva platný
        return {"overene": 0, "dovod": Tx_("overenie zlyhalo (%s: %s)") % (e.__class__.__name__, str(e)[:120])}


def _kedy(ts):
    from src.modules import stroj_ukony
    return stroj_ukony.datum(ts, True)


def _vysledok(priecinok, teraz):
    """Posledný výsledok overenia. → (slovník | None, dôvod, prečo neplatí). Starší než PLATNOST_DNI dní neplatí."""
    d = _ss()._json(os.path.join(priecinok, SUBOR)) if priecinok else None
    ts = d.get("cas_ts") if isinstance(d, dict) else None
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not isinstance(d.get("programy"), dict):
        return None, Tx("overenie zatiaľ neprebehlo – beží raz denne po dennom skene")
    if teraz - ts > PLATNOST_DNI * 86400:
        return None, Tx("posledné overenie %s je staršie než %d dni") % (_kedy(ts), PLATNOST_DNI)
    return d, ""


def _cisla(text):
    m = VERZIA_RE.search(text) if isinstance(text, str) else None
    return tuple(int(x) for x in m.group(0).split(".")) if m else None


def stav(local, priecinok, teraz=None):
    """Riadok pre obrazovku. → {rezim, veta, posledne: veta | None}. Nič nezapisuje, nikam sa nespája, nikdy nevyhodí výnimku."""
    rezim = nastavenie(local)["rezim"]
    veta = {"zapnute": Tx("zapnuté – raz denne po dennom skene sa verzie programov (%s) porovnajú s verejným zoznamom vydaní. Posiela sa len obyčajná požiadavka, bez údajov o inštalácii.")
                       % ", ".join(z["nazov"] for z in ZDROJE.values()),
            "vypnute": Tx("vypnuté nastavením inštalácie – na internet sa nič neposiela a novšie verzie sa neoverujú."),
            "nenastavene": Tx("nie je nastavené – na internet sa nič neposiela a novšie verzie sa neoverujú. ") + stroj_jazyk.ulozeny(AKO_NASTAVIT),
            "neplatne": Tx("nastavenie má neplatnú hodnotu – novšie verzie sa neoverujú. ") + stroj_jazyk.ulozeny(AKO_NASTAVIT)}[rezim]
    out = {"rezim": rezim, "veta": Tx("Overenie novších verzií cez internet: ") + veta, "posledne": None}
    try:
        teraz = time.time() if teraz is None else teraz
        d = _ss()._json(os.path.join(priecinok, SUBOR)) if priecinok else None
        ts = d.get("cas_ts") if isinstance(d, dict) else None
        if isinstance(ts, (int, float)) and not isinstance(ts, bool) and isinstance(d.get("programy"), dict):
            casti = []
            for meno, z in ZDROJE.items():
                p = d["programy"].get(meno)
                if isinstance(p, dict):
                    naj = p.get("najnovsia") if p.get("ok") and _cisla(p.get("najnovsia")) else None
                    casti.append("%s – %s" % (z["nazov"], Tx("najnovšia vydaná %s") % ".".join(map(str, _cisla(naj))) if naj else stroj_jazyk.ulozeny(str(p.get("dovod") or Tx("neoverené"))[:100])))
            out["posledne"] = Tx("Naposledy overené %s: %s.%s") % (_kedy(ts), "; ".join(casti) or Tx("žiadny sledovaný program nie je nainštalovaný"),
                                                              Tx(" Výsledok je starší než %d dni a už neplatí.") % PLATNOST_DNI if teraz - ts > PLATNOST_DNI * 86400 else "")
        elif rezim == "zapnute":
            out["posledne"] = Tx("Overenie zatiaľ neprebehlo – prebehne po najbližšom dennom skene.")
    except Exception:   # noqa: BLE001 – riadok o overení nesmie zhodiť obrazovku
        pass
    return out


def _pouzi(local, priecinok, riadky, sken, ukony, teraz):
    rezim = nastavenie(local)["rezim"]
    d, dovod = _vysledok(priecinok, teraz) if rezim == "zapnute" else (None, Tx(DOVOD_REZIMU[rezim]))
    g, inst = sken.get("programy") if isinstance(sken.get("programy"), dict) else {}, sken.get("instalacia")
    for x in riadky:
        i = stroj_jazyk.ident(x)                # porovnáva sa na slovenskej podobe riadku
        meno = RIADOK.get(i.get("nazov")) if i.get("skupina") == "Programy" else None
        if meno and x.get("prikaz"):                     # príkaz nesie len riadok nainštalovaného programu
            p = d["programy"].get(meno) if d else None
            if d is None:
                x["novsia"] = Tx(NEOVERUJE) % dovod
            elif not isinstance(p, dict):
                x["novsia"] = Tx(NEOVERUJE) % (Tx("pri overení %s program ešte nebol nainštalovaný") % _kedy(d["cas_ts"]))
            elif not p.get("ok") or not _cisla(p.get("najnovsia")):
                x["novsia"] = Tx(NEOVERUJE) % (Tx("overenie %s sa nepodarilo: %s") % (_kedy(d["cas_ts"]), stroj_jazyk.ulozeny(str(p.get("dovod") or Tx("dôvod nie je známy"))[:100])))
            else:
                naj, mam = _cisla(p["najnovsia"]), _cisla((g.get(meno) or {}).get("verzia"))
                najt, overene = ".".join(map(str, naj)), Tx("overené %s") % _kedy(d["cas_ts"])
                if not mam:
                    x["novsia"] = Tx("Najnovšia vydaná verzia je %s (%s). Nainštalovaná verzia sa nedá zistiť, preto sa nedá porovnať.") % (najt, overene)
                elif naj > mam:
                    x["novsia"] = Tx("Dostupná novšia verzia %s (%s).") % (najt, overene)
                    ukony.append({"stav": "novsia", "ukon": Tx(ZDROJE[meno]["ukon"]), "prikaz": x["prikaz"], "poznamka": x.get("poznamka") or "",
                                  "veta": Tx("%s: nainštalovaná verzia %s, dostupná novšia %s (%s).") % (x["nazov"], ".".join(map(str, mam)), najt, overene)})
                else:
                    x["novsia"] = Tx("Novšia verzia nie je – najnovšia vydaná je %s (%s).") % (najt, overene)
        elif i.get("skupina") == "Verzia produktu" and i.get("nazov") == "Verzia" and isinstance(inst, dict):
            x["novsia"] = Tx(PRODUKT_BEZ_ZDROJA) if inst.get("koren_produktu") else Tx(PRODUKT_ZDROJ)


def pouzi(local, priecinok, riadky, sken, ukony, teraz):
    """K riadkom posledného skenu doplní výsledok overenia (pole „novsia“) a do zoznamu `ukony` pridá dostupné novšie verzie
    (stav „novsia“ – celkový stav počítača nemení). Vypnuté, nenastavené, bez výsledku alebo výsledok starší než PLATNOST_DNI dní =
    „novšia verzia sa neoveruje (dôvod)“. Len číta súbor; nikam sa nespája. Nikdy nevyhodí výnimku."""
    try:
        _pouzi(local, priecinok, riadky or [], sken or {}, ukony, teraz)
    except Exception:   # noqa: BLE001 – riadky ostanú s vetou zo skenu („zatiaľ sa neoveruje“)
        pass
