"""Hardvér a systém – prahy, vyhodnotenie, verdikt, zápis súborov, čistenie histórie a čítanie pre obrazovku (19. 11. 2026, krok 1 plánu).

Len štandardná knižnica, bez databázy (používa ho aj scripts/stroj_sken.py pred inštaláciou jadra). Zber údajov: src/modules/stroj_sken.py.

Nastavenia inštalácie (LEN zo súboru config/local-defaults.json – akciou služby sa zmeniť nedajú):
  "stroj.priecinok"     celá cesta k priečinku skenov; prázdne = „sken nie je nastavený“ (žiadna náhradná cesta)
  "stroj.historia_dni"  koľko dní sa držia denné súbory (predvolene 90)
  "stroj.prahy"         {"<kľúč z PRAHY>": [oranžová, červená], …} – prepíše pevné predvolené hodnoty; neplatná hodnota = viditeľná chyba
  "stroj.jednotky"      {"sluzba": "<názov>.service", "casovace": ["<názov>.timer", …], "zaloha": "<názov>.timer"} – sledované jednotky účtu
  "stroj.upozornenia", "stroj.upozornenia_limity"  okamžité upozornenie správcovi pri červenom stave (src/modules/stroj_upozornenia.py)
  "stroj.overenie_verzii"  denné overenie novších verzií programov cez internet (src/modules/stroj_verzie.py)
  "centrala.prihlasenie_plati_do"  dátum RRRR-MM-DD, do kedy platí prihlásenie centrály (zapisuje správca ručne; krok 8 plánu v2).
                        Číta sa len v inštalácii s centrálou ("centrala.tmux_session"); prázdne = „nedá sa zistiť“, neplatné = viditeľná chyba

Súbory v priečinku skenov (priečinok 700, súbory 600, zápis cez dočasný súbor a premenovanie):
  profil.json, PROFIL.md      trvalé údaje stroja + verdikt a prispôsobenia; prepíšu sa, len keď sa niečo zmenilo
  profil-zmeny.jsonl          čo sa v profile zmenilo a kedy; najviac ZMENY_MAX riadkov
  posledny.json               posledný úplný sken s vyhodnotením
  skeny/sken-RRRR-MM-DD.json  jeden súbor na deň (neskorší sken dňa ho prepíše); staršie než `stroj.historia_dni` sa mažú
  sken.log                    jeden riadok na beh; rotácia LOG_MAX × 2
  upozornenia.json            pamäť odoslaných upozornení (dnešný deň + posledné odoslané) – zapisuje src/modules/stroj_upozornenia.py
  verzie.json                 posledný výsledok denného overenia novších verzií s časom overenia – zapisuje src/modules/stroj_verzie.py
  certifikat.json             posledný výsledok denného overenia certifikátu webu – zapisuje src/modules/stroj_certifikat.py (len pri verejnej
                              adrese s https v nastavení "server.public_base" a zapnutom "stroj.overenie_verzii"), sken ho len číta
  aktualizacie/analyza-*.json  analýzy čakajúcich aktualizácií systému z tlačidla (src/modules/stroj_aktualizacie.py), posledných 30
  overenie-zalohy.json        posledný výsledok týždenného overenia zálohy databázy – zapisuje src/modules/stroj_zaloha.py, sken ho len číta
  prihlasenie-motor.json      dátum konca prihlásenia AI motora – zapisuje služba (src/modules/ai_motor_stav.py), sken ho len číta
Doplnkové riadky (aktualizácie systému, čas, teplota, prihlásenie), zoznam „Čo treba spraviť“, zmeny na stroji a stav na dlaždici
Portálu: src/modules/stroj_ukony.py (kroky 7 a 8 plánu v2).

Stavy riadku: ok (zelená) · pozor (oranžová) · zle (červená) · neviem (sivá – nedá sa zistiť; celkový stav nezlepšuje ani nezhoršuje)
· info (údaj bez prahu – len na vedomie).

Jazyk (23. 11. 2026, angličtina krok 4b): všetko, čo sa zapisuje do súborov, je slovenské (uloz) – slovenský názov skupiny a riadku je
identita, podľa ktorej program riadky vyberá. V inom jazyku nesie každý riadok z vyhodnot() slovenskú podobu v poli „_sk“
(stroj_jazyk.ident) a prehlad() uložené vyhodnotenie pre čitateľa vyhodnotí znova zo zapísaných údajov (zobrazenie)."""
import json
import os
import re
import time

from src import i18n
from src.modules import stroj_aktualizacie, stroj_certifikat, stroj_grafy, stroj_jazyk, stroj_miesto, stroj_sken, stroj_sken_dopln, stroj_ukony, stroj_upozornenia, stroj_verzie, stroj_zaloha
from src.i18n import Tx, Txn, Tx_

GB = 1024 ** 3
ZMENY_MAX = 200             # HARDCODED (plán, časť C): riadkov v profil-zmeny.jsonl
LOG_MAX = 256 * 1024        # HARDCODED: veľkosť sken.log pred rotáciou (× 2 staršie súbory)
HISTORIA_DNI = 90           # HARDCODED predvolená hodnota; prepíše `stroj.historia_dni`
HISTORIA_OBRAZOVKA = 14     # HARDCODED: dní histórie na obrazovke
# HARDCODED predvolené prahy (plán, časť B) – prepíše nastavenie inštalácie `stroj.prahy`: kľúč → (názov, (oranžová, červená), smer, jednotka)
PRAHY = {
    "disk_pct": (Tx_("obsadené miesto na disku"), (85, 95), ">=", "%"),
    "disk_zaplnenie_dni": (Tx_("odhad dní do zaplnenia disku"), (60, 14), "<", Tx_("dní")),                   # plán v2, časť D, doplnok 4
    "disk_volne_gb": (Tx_("voľné miesto na disku"), (5, 1), "<", "GB"),
    "inody_volne_pct": (Tx_("voľné miesta na súbory (i-uzly)"), (10, 3), "<", "%"),
    "pamat_dostupna_pct": (Tx_("dostupná pamäť"), (15, 5), "<", "%"),
    "zataz15_na_jadro": (Tx_("zaťaženie za 15 minút na jadro"), (1.5, 3), ">", ""),
    "zaloha_h": (Tx_("vek poslednej zálohy databázy"), (26, 50), ">", "h"),
    "sken_h": (Tx_("vek samotného skenu"), (26, 72), ">", "h"),
    "teplota_c": (Tx_("teplota počítača"), (85, 95), ">=", "°C"),                                       # plán v2, časť D
    "aktualizacie_dni": (Tx_("ako dlho čakajú bezpečnostné aktualizácie"), (0, 14), ">=", Tx_("dní")),       # plán v2, časť B2: čakajú = oranžová
    "restart_dni": (Tx_("ako dlho sa čaká na reštart po aktualizácii"), (0, 14), ">=", Tx_("dní")),
    "prihlasenie_dni": (Tx_("dní do konca platnosti prihlásenia"), (7, 1), "<=", Tx_("dní")),                # plán v2, časť D, doplnok 3
    "certifikat_dni": (Tx_("dní do konca platnosti certifikátu webu"), (14, 3), "<=", Tx_("dní")),           # plán v2, časť D, doplnok 6
}
# HARDCODED predvolené názvy jednotiek produktu (zapisuje ich inštalátor produktu); iná inštalácia ich prepíše nastavením `stroj.jednotky`
JEDNOTKY = {"sluzba": "benben-office-core.service", "casovace": ["office-core-backup.timer", "office-mailbox-clean.timer"], "zaloha": "office-core-backup.timer"}
PORADIE = {"zle": 3, "pozor": 2, "ok": 1, "info": 0, "neviem": 0}
STAV_TEXT = {"ok": Tx_("v poriadku"), "pozor": Tx_("pozor"), "zle": Tx_("treba zasiahnuť"), "neviem": Tx_("nedá sa zistiť"), "info": Tx_("na vedomie")}
PROSTREDIE = {"fyzicky": Tx_("fyzický počítač"), "virtualny": Tx_("virtuálny stroj"), "kontajner": Tx_("kontajner"), "wsl": Tx_("Linux vo Windows (WSL)")}
JEDNOTKY_SLOVOM = (Tx_("dní"),)      # jednotka prahu, ktorá je slovo – prekladá sa pri výpise (ostatné sú značky: %, GB, h, °C)
DEN_RE = re.compile(r"^sken-(\d{4})-(\d{2})-(\d{2})\.json$")
AKO_ZAPNUT = (Tx_("Sken zapneš v súbore nastavení inštalácie config/local-defaults.json: doplň kľúč \"stroj.priecinok\" s celou cestou k priečinku, "
              "kam sa majú výsledky ukladať, a reštartuj službu. Potom stlač „Skenovať teraz“."))


# ── nastavenia ────────────────────────────────────────────────────────────────
def nastavenia(local):
    """Nastavenia modulu zo slovníka nastavení inštalácie. → {priecinok, historia_dni, prahy, jednotky, chyby: [veta, …]}."""
    local, chyby = local or {}, []
    p = str(local.get("stroj.priecinok") or "").strip()
    if p:
        p = os.path.expanduser(p)
        if not os.path.isabs(p):
            chyby.append(Tx("stroj.priecinok musí byť celá cesta (začína /) – sken je preto vypnutý"))
            p = ""
    dni = local.get("stroj.historia_dni", HISTORIA_DNI)
    if isinstance(dni, bool) or not isinstance(dni, int) or not 1 <= dni <= 3650:
        chyby.append(Tx("stroj.historia_dni musí byť celé číslo 1 až 3650 – platí predvolená hodnota %d") % HISTORIA_DNI)
        dni = HISTORIA_DNI
    prahy = {k: list(v[1]) for k, v in PRAHY.items()}
    vlastne = local.get("stroj.prahy")
    if vlastne is not None and not isinstance(vlastne, dict):
        chyby.append(Tx("stroj.prahy musí byť slovník – platia predvolené prahy"))
        vlastne = {}
    for k, v in (vlastne or {}).items():
        if k.startswith("_"):
            continue
        if k not in PRAHY:
            chyby.append(Tx("stroj.prahy: neznámy prah „%s“") % str(k)[:40])
            continue
        cisla = isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0 for x in v)
        smer = PRAHY[k][2]
        if not cisla or (smer in ("<", "<=") and v[0] < v[1]) or (smer not in ("<", "<=") and v[0] > v[1]) or (PRAHY[k][3] == "%" and max(v) > 100):
            chyby.append(Tx("stroj.prahy: prah „%s“ má neplatnú hodnotu (čakajú sa dve čísla: oranžová, červená) – platí predvolená %s") % (k, list(PRAHY[k][1])))
            continue
        prahy[k] = [v[0], v[1]]
    jed = local.get("stroj.jednotky")
    if jed is None:
        jed = JEDNOTKY
    elif not isinstance(jed, dict):
        chyby.append(Tx("stroj.jednotky musí byť slovník – jednotky sa nesledujú"))
        jed = {}
    mena = [str(n) for n in ([jed.get("sluzba")] + list(jed.get("casovace") or []) + [jed.get("zaloha")]) if n] if isinstance(jed.get("casovace") or [], list) else None
    if mena is None:
        chyby.append(Tx("stroj.jednotky: „casovace“ musí byť zoznam – časovače sa nesledujú"))
        jed = {"sluzba": jed.get("sluzba"), "casovace": [], "zaloha": None}
        mena = [str(jed["sluzba"])] if jed.get("sluzba") else []
    for n in mena:
        if not stroj_sken.JEDNOTKA_RE.match(n):
            chyby.append(Tx("stroj.jednotky: názov „%s“ nemá platný tvar (písmená, číslice, . _ - @ : a koncovka .service alebo .timer)") % n[:60])
    plati_do = str(local.get(stroj_sken_dopln.KLUC_CENTRALA) or "").strip()
    ma_centralu = bool(str(local.get("centrala.tmux_session") or "").strip())
    if ma_centralu and plati_do and stroj_sken_dopln.datum_ts(plati_do) is None:
        chyby.append(Tx("%s musí byť platný dátum v tvare RRRR-MM-DD – platnosť prihlásenia centrály sa preto nedá strážiť") % stroj_sken_dopln.KLUC_CENTRALA)
    chyby += stroj_upozornenia.nastavenie(local)["chyby"]   # vypínač a limity upozornení (krok 9 plánu v2)
    chyby += stroj_verzie.nastavenie(local)["chyby"]        # vypínač denného overenia novších verzií (krok 11 plánu v2)
    return {"priecinok": p, "historia_dni": dni, "prahy": prahy, "chyby": chyby, "centrala": {"ma": ma_centralu, "plati_do": plati_do},
            "certifikat": stroj_certifikat.nastavenie(local),   # vlastná adresa s https | None (krok 13 plánu v2)
            "jednotky": {"sluzba": str(jed.get("sluzba") or ""), "casovace": [str(n) for n in (jed.get("casovace") or [])], "zaloha": str(jed.get("zaloha") or "")}}


def sken_cfg(base_dir, nast, server=None, db_path=None):
    """Cesty a názvy pre zber: priečinok inštalácie = base_dir; dáta, prílohy, zálohy a logy na miestach, kam ich ukladá jadro."""
    server = server or {}
    db_path = db_path or os.path.join(base_dir, "data", "emailtasks.db")
    data = os.path.dirname(db_path)
    return {"instalacia": base_dir, "data": data, "databaza": db_path, "prilohy": os.path.join(data, "attachments"),
            "zalohy": os.path.join(data, "backups", "db"), "logy": os.path.join(base_dir, "logs"), "domov": os.path.expanduser("~"),
            "port": server.get("port"), "host": server.get("host"), "jednotky": nast["jednotky"], "centrala": nast.get("centrala") or {}, "priecinok": nast.get("priecinok") or None, "certifikat": nast.get("certifikat"),
            "prihlasenie_motor_subor": os.path.join(nast["priecinok"], stroj_sken_dopln.SUBOR_MOTOR) if nast.get("priecinok") else None}


# ── vyhodnotenie ──────────────────────────────────────────────────────────────
def _c(x, miest=1):
    return stroj_jazyk.desatinne(("%.*f" % (miest, x)).replace(".", ","))


def velkost(b):
    if b is None:
        return "—"
    for jednotka, delitel in (("GB", GB), ("MB", 1024 ** 2), ("kB", 1024)):
        if b >= delitel:
            return _c(b / delitel) + " " + jednotka
    return "%d B" % b


def trvanie(s):
    s = int(s)
    if s >= 2 * 86400:
        return Tx("%d dní") % (s // 86400)
    if s >= 2 * 3600:
        return "%d h" % (s // 3600)
    return "%d min" % max(1, s // 60)


def pred(s):
    return Tx("pred chvíľou") if s < 60 else Tx("pred {trvanie}", trvanie=trvanie(s))


def stupen(hodnota, prah, smer):
    """Stav podľa prahu [oranžová, červená]; smer „>=“ / „>“ = vyššie je horšie, „<“ / „<=“ = nižšie je horšie."""
    o, c = prah
    if smer == "<=":
        return "zle" if hodnota <= c else "pozor" if hodnota <= o else "ok"
    if smer == ">=":
        return "zle" if hodnota >= c else "pozor" if hodnota >= o else "ok"
    if smer == ">":
        return "zle" if hodnota > c else "pozor" if hodnota > o else "ok"
    return "zle" if hodnota < c else "pozor" if hodnota < o else "ok"


def horsi(*stavy):
    return max(stavy, key=lambda s: PORADIE.get(s, 0))


def _jednotka_riadok(j, sluzba):
    druh = Tx("Služba jadra") if sluzba else Tx("Časovač")
    nazov = "%s %s" % (druh, j.get("nazov") or "")
    if not j.get("platny"):
        return nazov, Tx("neplatný názov"), "neviem", Tx("Názov jednotky v nastavení stroj.jednotky nemá platný tvar – nedá sa skontrolovať.")
    if not j.get("zistene"):
        return nazov, Tx("nedá sa zistiť"), "neviem", Tx("Stav jednotky sa nepodarilo prečítať.")
    if not j.get("existuje"):
        return nazov, Tx("v účte neexistuje"), "neviem", Tx("Jednotka s týmto názvom v účte nie je – skontroluj nastavenie stroj.jednotky, alebo ešte nebola nainštalovaná.")
    if sluzba:
        if j.get("aktivna") == "active":
            return nazov, Tx("beží"), "ok", Tx("Služba beží.") + ("" if j.get("zapnuta") == "enabled" else Tx(" Po reštarte počítača sa však sama nespustí (nie je zapnutá)."))
        return nazov, Tx("zlyhala") if j.get("aktivna") == "failed" else Tx("nebeží"), "zle", Tx("Služba jadra nebeží – aplikácia nie je dostupná, kým ju správca systému nespustí.")
    posl = j.get("posledny_vysledok")
    if j.get("aktivna") != "active" or j.get("zapnuta") not in ("enabled", "enabled-runtime", "static"):
        return nazov, Tx("vypnutý"), "pozor", Tx("Časovač je vypnutý – jeho úloha sa sama nespúšťa.")
    if posl and posl != "success":
        return nazov, Tx("zapnutý, posledný beh zlyhal"), "pozor", Tx("Časovač beží, ale posledný beh jeho úlohy skončil chybou (%s).") % posl
    return nazov, Tx("zapnutý") + (Tx(" · ďalší beh ") + j["dalsi_beh"] if j.get("dalsi_beh") else ""), "ok", Tx("Časovač je zapnutý a spúšťa svoju úlohu sám.")


def vyhodnot(sken, prahy, teraz=None):
    """Riadky obrazovky s farbou a vetou + celkový stav. Čo sa nedalo zistiť, je sivé – nikdy zelené."""
    teraz = sken.get("cas_ts") if teraz is None else teraz
    nez, R = sken.get("nezistene") or {}, []

    def r(skupina, nazov, hodnota, stav, veta):
        R.append({"skupina": skupina, "nazov": nazov, "hodnota": hodnota, "stav": stav, "veta": veta})

    def neviem(skupina, nazov, kluc, nahrada=Tx("údaj sa nedal prečítať")):
        dovod = stroj_jazyk.ulozeny(nez.get(kluc)) or nahrada
        r(skupina, nazov, Tx("nedá sa zistiť"), "neviem", dovod[:1].upper() + dovod[1:] + ".")

    S, i, h, s = Tx_("Stroj"), sken.get("identita") or {}, sken.get("hardver") or {}, sken.get("system") or {}
    for nazov, kluc, veta in ((Tx("Názov počítača"), "nazov_stroja", Tx("Meno tohto počítača v sieti.")), (Tx("Účet služby"), "ucet", Tx("Účet systému, pod ktorým sken a služba bežia."))):
        r(S, nazov, i[kluc], "info", veta) if i.get(kluc) else neviem(S, nazov, "identita." + kluc)
    if i.get("vyrobca") or i.get("model"):
        r(S, Tx("Počítač"), " ".join(x for x in (i.get("vyrobca"), i.get("model")) if x) + (" · " + stroj_jazyk.ulozeny(i["typ"]) if i.get("typ") else ""), "info", Tx("Výrobca, model a typ podľa údajov základnej dosky."))
    else:
        neviem(S, Tx("Počítač"), "identita.model")
    if i.get("prostredie"):
        veta = {"kontajner": Tx("Kontajner: pamäť a disk patria hostiteľovi, platia limity kontajnera."), "wsl": Tx("Linux vo Windows: po vypnutí Windows nič nebeží."),
                "virtualny": Tx("Virtuálny stroj alebo prenajatý server."), "fyzicky": Tx("Skutočný počítač, nie virtuálny stroj.")}[i["prostredie"]]
        r(S, Tx("Prostredie"), Tx(PROSTREDIE[i["prostredie"]]) + (" (%s)" % stroj_jazyk.ulozeny(i["prostredie_detail"]) if i.get("prostredie_detail") else ""), "info", veta)
    else:
        neviem(S, Tx("Prostredie"), "identita.prostredie")
    if h.get("procesor") or h.get("jadra"):
        r(S, Tx("Procesor"), Tx("%s · jadier: %s · %s") % (h.get("procesor") or Tx("model nezistený"), h.get("jadra_dostupne") or h.get("jadra") or "?", h.get("architektura") or "?"), "info", Tx("Model procesora a počet jadier, ktoré môže služba použiť."))
    else:
        neviem(S, Tx("Procesor"), "hardver.procesor")
    if h.get("pamat_kb"):
        limit = h.get("pamat_limit_kb")
        r(S, Tx("Pamäť spolu"), velkost(h["pamat_kb"] * 1024) + (Tx(" · limit kontajnera ") + velkost(limit * 1024) if limit and limit < h["pamat_kb"] else ""), "info",
          Tx("Platí limit kontajnera, nie pamäť hostiteľa.") if limit and limit < h["pamat_kb"] else Tx("Celková pamäť počítača."))
    else:
        neviem(S, Tx("Pamäť spolu"), "hardver.pamat_kb")
    if h.get("disky"):
        r(S, Tx("Disky"), "; ".join("%s: %s%s%s" % (d["nazov"], velkost(d["velkost"]), " " + stroj_jazyk.ulozeny(d["druh"]) if d.get("druh") else "", " (%s)" % d["model"] if d.get("model") else "") for d in h["disky"]), "info",
          Tx("Zabudované disky. Ich zdravie (SMART) sa bez práv správcu systému zistiť nedá."))
    elif h.get("disky") is None:
        neviem(S, Tx("Disky"), "hardver.disky")
    stroj_ukony.teplota(h, prahy, r, neviem)
    if s.get("distribucia"):
        r(S, Tx("Systém"), Tx("%s · jadro %s") % (s["distribucia"], s.get("jadro") or Tx("nezistené")), "info", Tx("Distribúcia Linuxu a verzia jadra."))
    else:
        neviem(S, Tx("Systém"), "system.distribucia")
    stroj_ukony.beh_a_cas(s, r, neviem)
    if s.get("sluzby_uctu") is None:
        neviem(S, Tx("Služby účtu"), "system.sluzby_uctu")
    elif s["sluzby_uctu"]:
        r(S, Tx("Služby účtu"), Tx("dostupné"), "ok", Tx("Účet vie spúšťať vlastné služby a časovače."))
    else:
        r(S, Tx("Služby účtu"), Tx("nedostupné"), "pozor", Tx("Účet nevie spúšťať vlastné služby – služba a časovače sa nezapnú samy (%s).") % (stroj_jazyk.ulozeny(s.get("sluzby_uctu_dovod")) or Tx("systemd účtu neodpovedá")))
    if s.get("zotrvanie") is None:
        neviem(S, Tx("Zotrvanie účtu po reštarte"), "system.zotrvanie")
    elif s["zotrvanie"]:
        r(S, Tx("Zotrvanie účtu po reštarte"), Tx("zapnuté"), "ok", Tx("Služby účtu nabehnú po reštarte počítača samy, aj bez prihlásenia."))
    else:
        r(S, Tx("Zotrvanie účtu po reštarte"), Tx("vypnuté"), "pozor", Tx("Po reštarte počítača nič nenabehne, kým sa účet neprihlási. Zapne to správca systému jedným príkazom."))
    stroj_ukony.restart(s, prahy, teraz, r, neviem)
    stroj_ukony.aktualizacie(s, prahy, teraz, r, neviem)   # skupina „Aktualizácie systému“ (len sken, ktorý údaj nesie)

    S, u = Tx_("Úložisko"), sken.get("ulozisko") or {}
    for b in u.get("body") or []:
        nazov = "Disk: " + ", ".join(stroj_jazyk.zoznam(b["ucely"]))
        if b.get("sietovy"):
            r(S, nazov, Tx("sieťový disk – nesleduje sa"), "neviem", Tx("Priečinok leží na sieťovom disku; ten sken zámerne nemeria."))
        elif b.get("chyba") or b.get("percent") is None:
            neviem(S, nazov, "ulozisko." + b["ucely"][0], Tx("miesto na disku sa nedalo prečítať"))
        else:
            stav = horsi(stupen(b["percent"], prahy["disk_pct"], ">="), stupen(b["volne"] / GB, prahy["disk_volne_gb"], "<"))
            veta = {"ok": Tx("Miesta je dosť."), "pozor": Tx("Miesto sa míňa – uvoľni ho alebo pridaj disk."), "zle": Tx("Miesto je takmer vyčerpané – služba môže prestať zapisovať.")}[stav]
            r(S, nazov, Tx("obsadené %s %% · voľné %s z %s") % (_c(b["percent"]), velkost(b["volne"]), velkost(b["velkost"])), stav, veta)
            if b.get("inody_volne_pct") is not None:
                st = stupen(b["inody_volne_pct"], prahy["inody_volne_pct"], "<")
                r(S, Tx("Miesta na súbory: ") + ", ".join(stroj_jazyk.zoznam(b["ucely"])), Tx("voľných %s %%") % _c(b["inody_volne_pct"]), st,
                  Tx("Disk má dosť voľných miest na nové súbory.") if st == "ok" else Tx("Disku dochádzajú miesta na nové súbory (i-uzly) – aj pri voľnom mieste nemusí ísť zapísať nový súbor."))
    for kluc, nazov, veta in (("databaza", Tx("Databáza"), Tx("Veľkosť databázy služby.")), ("prilohy", Tx("Prílohy"), Tx("Veľkosť uložených príloh.")),
                              ("zalohy", Tx("Zálohy databázy"), Tx("Miesto, ktoré zaberajú uložené zálohy.")), ("logy", Tx("Záznamy služby"), Tx("Veľkosť priečinka so záznamami (logmi)."))):
        v = (u.get("velkosti") or {}).get(kluc)
        r(S, nazov, velkost(v), "info", veta) if v is not None else neviem(S, nazov, "ulozisko.velkost_" + kluc, Tx("nezmerané"))
    stroj_miesto.riadky(sken, prahy, teraz, r, neviem)   # odhad zaplnenia disku a najväčšie priečinky inštalácie (krok 12 plánu v2)

    S, p = Tx_("Pamäť a zaťaženie"), sken.get("pamat") or {}
    if p.get("dostupna_pct") is None:
        neviem(S, Tx("Dostupná pamäť"), "pamat.dostupna")
    else:
        st = stupen(p["dostupna_pct"], prahy["pamat_dostupna_pct"], "<")
        r(S, Tx("Dostupná pamäť"), "%s (%s %%)%s" % (velkost(p["dostupna_kb"] * 1024), _c(p["dostupna_pct"]), Tx(" z limitu kontajnera") if p.get("plati_limit") else ""), st,
          {"ok": Tx("Pamäte je dosť."), "pozor": Tx("Pamäte je málo – počítač môže spomaľovať."), "zle": Tx("Pamäť je takmer vyčerpaná – systém môže ukončovať programy.")}[st])
    if p.get("swap_pouzite_pct") is not None:
        r(S, Tx("Odkladací priestor"), Tx("využitý na %s %%") % _c(p["swap_pouzite_pct"]), "info", Tx("Časť disku, ktorú systém používa, keď nestačí pamäť."))
    elif h.get("swap_kb") == 0:
        r(S, Tx("Odkladací priestor"), Tx("nie je zapnutý"), "info", Tx("Počítač nemá odkladací priestor; pri nedostatku pamäte systém ukončí program."))
    else:
        neviem(S, Tx("Odkladací priestor"), "hardver.swap_kb")
    if p.get("zataz15_na_jadro") is None:
        neviem(S, Tx("Zaťaženie"), "pamat.zataz")
    else:
        st = stupen(p["zataz15_na_jadro"], prahy["zataz15_na_jadro"], ">")
        r(S, Tx("Zaťaženie"), Tx("%s na jadro za 15 min (1 min %s · 5 min %s · 15 min %s)") % (_c(p["zataz15_na_jadro"], 2), _c(p["zataz"][0], 2), _c(p["zataz"][1], 2), _c(p["zataz"][2], 2)), st,
          {"ok": Tx("Procesor stíha."), "pozor": Tx("Procesor je dlhodobo vyťažený."), "zle": Tx("Procesor je dlhodobo preťažený – všetko bude pomalé.")}[st])

    S, g = Tx_("Programy"), sken.get("programy") or {}
    for kluc, chyba, veta in (("python3", "zle", Tx("Bez neho služba nebeží.")), ("git", "zle", Tx("Bez neho sa produkt nedá aktualizovať.")), ("tmux", "pozor", Tx("Potrebný len pre centrálu.")),
                              ("unzip", "pozor", Tx("Potrebný len pre centrálu.")), ("bun", "pozor", Tx("Potrebný len pre centrálu.")), ("systemd", "pozor", Tx("Bez neho sa služba a časovače nespúšťajú samy."))):
        x = g.get(kluc) or {}
        if x.get("pritomny"):
            verzia = x.get("verzia") or Tx("verzia nezistená")
            r(S, kluc, verzia + (" · sqlite " + x["sqlite"] if x.get("sqlite") else ""), "ok", Tx("Nainštalovaný."))
        else:
            r(S, kluc, Tx("chýba"), chyba, Tx("Program chýba. ") + veta + (Tx(" Inštaluje sa do účtu inštalácie, nie správcom systému.") if kluc == "bun" else Tx(" Doplní ho správca systému.")))
    cl = g.get("claude") or {}
    if cl.get("pritomny") and cl.get("verzia"):
        r(S, "Claude", str(cl["verzia"]), "info", Tx("Verzia prečítaná z miesta, kde je program nainštalovaný – program sa pri skene nespúšťa."))
    else:
        r(S, "Claude", Tx("nainštalovaný (verzia sa bez spustenia nedá zistiť)") if cl.get("pritomny") else Tx("nenájdený"), "info",
          Tx("Program sa pri skene zámerne nespúšťa – druhý proces by odpojil centrálu; verzia sa číta len z odkazu na priečinok verzií a ten tu nie je.")
          if cl.get("pritomny") else Tx("Bez programu Claude ostane AI motor nenastavený."))

    S, j = Tx_("Služby a časovače"), sken.get("jednotky") or {}
    if j.get("sluzba"):
        r(S, *_jednotka_riadok(j["sluzba"], True))
    for c in j.get("casovace") or []:
        r(S, *_jednotka_riadok(c, False))
    if j.get("zlyhane") is None:
        neviem(S, Tx("Ostatné zlyhané jednotky účtu"), "jednotky.zlyhane")
    elif j["zlyhane"]:
        r(S, Tx("Ostatné zlyhané jednotky účtu"), "%d: %s" % (len(j["zlyhane"]), ", ".join(j["zlyhane"][:10])), "pozor", Tx("Tieto služby účtu skončili chybou. Nepatria k jadru, ale stoja za pozretie."))
    else:
        r(S, Tx("Ostatné zlyhané jednotky účtu"), Tx("žiadne"), "ok", Tx("Žiadna iná služba účtu neskončila chybou."))
    n = sken.get("siet") or {}
    if n.get("port") is None:
        neviem(S, Tx("Port služby"), "siet.port")
    elif n.get("pocuva") is None:
        neviem(S, Tx("Port služby %s") % n["port"], "siet.pocuva")
    elif n["pocuva"]:
        r(S, Tx("Port služby %s") % n["port"], Tx("počúva · ") + stroj_jazyk.ulozeny(n.get("rozsah") or ""), "ok",
          Tx("Služba je dostupná len z tohto počítača (ďalej ju sprístupňuje brána).") if n.get("rozsah") == "len tento počítač" else Tx("Služba odpovedá; podľa nastavenia je dostupná aj z iných počítačov v sieti."))
    else:
        r(S, Tx("Port služby %s") % n["port"], Tx("nepočúva"), "pozor", Tx("Na porte služby nič neodpovedá – služba nebeží alebo má nastavený iný port."))
    stroj_certifikat.riadok(sken, prahy, teraz, r, neviem)   # platnosť certifikátu webu (krok 13 plánu v2; len inštalácia s verejnou adresou)

    S, zl = Tx_("Zálohy"), sken.get("zalohy") or {}
    if zl.get("pocet") is None:
        neviem(S, Tx("Posledná záloha databázy"), "zalohy.posledna")
    elif not zl.get("posledna_ts"):
        r(S, Tx("Posledná záloha databázy"), Tx("ešte nikdy nebežala"), "pozor", Tx("Databáza zatiaľ nemá žiadnu zálohu."))
    else:
        vek_h = max(0, teraz - zl["posledna_ts"]) / 3600.0
        st = stupen(vek_h, prahy["zaloha_h"], ">")
        r(S, Tx("Posledná záloha databázy"), "%s · %s" % (pred(vek_h * 3600), velkost(zl.get("posledna_velkost"))), st,
          {"ok": Tx("Záloha je čerstvá."), "pozor": Tx("Záloha je staršia, než má byť – skontroluj časovač zálohy."), "zle": Tx("Záloha je príliš stará – pri poruche by sa stratili dáta za viac dní.")}[st])
        r(S, Tx("Počet uložených záloh"), str(zl["pocet"]), "info", Tx("Koľko záloh databázy je uložených."))
    cz = next((c for c in j.get("casovace") or [] if c.get("nazov") == j.get("zaloha")), None)
    if cz:
        _n, hodnota, st, veta = _jednotka_riadok(cz, False)
        r(S, Tx("Časovač zálohy"), hodnota, st, veta)
    else:
        r(S, Tx("Časovač zálohy"), Tx("nedá sa zistiť"), "neviem", Tx("V nastavení stroj.jednotky nie je určený časovač zálohy."))
    stroj_zaloha.riadok(sken, teraz, r, neviem)             # týždenné overenie zálohy (krok 12 plánu v2)

    stroj_ukony.prihlasenie(sken, prahy, teraz, r, neviem)   # skupina „Prihlásenie“ (len sken, ktorý údaj nesie)

    S, v = Tx_("Verzia produktu"), sken.get("verzia") or {}
    r(S, Tx("Verzia"), v["produkt"], "info", Tx("Verzia nainštalovaného produktu.")) if v.get("produkt") else neviem(S, Tx("Verzia"), "verzia.produkt")
    r(S, Tx("Posledná zmena"), v["zmena"], "info", Tx("Skratka poslednej zmeny v priečinku inštalácie.")) if v.get("zmena") else neviem(S, Tx("Posledná zmena"), "verzia.zmena")

    hodnotene = [x["stav"] for x in R if x["stav"] in ("ok", "pozor", "zle")]
    stav = horsi(*hodnotene) if hodnotene else "neviem"
    _identita(R, sken, prahy, teraz)
    stroj_ukony.dopln(R, sken)
    return {"riadky": R, "stav": stav, "veta": veta_stavu(stav, R), "ukony": stroj_ukony.ukony(R, sken)}


def _identita(R, sken, prahy, teraz):
    """V inom jazyku než slovenčina dostane každý riadok slovenskú podobu „_sk“ (to isté vyhodnotenie po slovensky) – na nej sa porovnáva.
    Keby sa riadky nezhodli počtom, skupinou alebo stavom (nemá nastať), ostanú slovenské: radšej nepreložené než bez identity."""
    if i18n.jazyk() == i18n.ZDROJOVY:
        return
    with stroj_jazyk.slovensky():
        I = vyhodnot(sken, prahy, teraz)["riadky"]
    if len(I) != len(R) or any(a["skupina"] != b["skupina"] or a["stav"] != b["stav"] for a, b in zip(I, R)):
        R[:] = I
        return
    for a, b in zip(I, R):
        b["_sk"] = a


def zobrazenie(sken):
    """Uložené vyhodnotenie skenu pre čitateľa. V slovenčine tak, ako je v súbore. V inom jazyku sa riadky vyhodnotia znova zo zapísaných
    údajov (prahy a čas zápisu) a použijú sa len vtedy, keď ich slovenská podoba presne sedí s uloženými riadkami; inak (sken zapísala
    iná verzia programu) ostáva uložené slovenské znenie. Nikdy nevyhodí výnimku."""
    vyh = sken.get("vyhodnotenie")
    if i18n.jazyk() == i18n.ZDROJOVY or not isinstance(vyh, dict):
        return vyh
    try:
        if sken.get("iny_system"):
            with stroj_jazyk.slovensky():
                sedi = verdikt(sken)["veta"] == vyh.get("veta")
            return dict(vyh, veta=verdikt(sken)["veta"]) if sedi else vyh
        nove = vyhodnot(sken, sken.get("prahy"), sken.get("cas_ts"))
        if nove["riadky"] and all("_sk" in x for x in nove["riadky"]) and [x["_sk"] for x in nove["riadky"]] == (vyh.get("riadky") or []):
            return dict(vyh, riadky=nove["riadky"], veta=nove["veta"])
    except Exception:   # noqa: BLE001 – starší alebo poškodený sken: ostáva uložené znenie
        pass
    return vyh


def veta_stavu(stav, riadky):
    zle, pozor = [x["nazov"] for x in riadky if x["stav"] == "zle"], [x["nazov"] for x in riadky if x["stav"] == "pozor"]
    nezn = sum(1 for x in riadky if x["stav"] == "neviem")
    if stav == "zle":
        veta = Tx("Treba zasiahnuť: %s.") % ", ".join(zle[:4]) + (Tx(" Pozornosť si pýta aj: %s.") % ", ".join(pozor[:4]) if pozor else "")
    elif stav == "pozor":
        veta = Tx("Počítač funguje, pozornosť si pýta: %s.") % ", ".join(pozor[:5])
    elif stav == "ok":
        veta = Tx("Všetko, čo sa dá skontrolovať, je v poriadku.")
    else:
        return Tx("Stav sa nedá vyhodnotiť – žiadny sledovaný údaj sa nepodarilo zistiť.")
    return veta + (Tx(" Údajov, ktoré sa nedajú zistiť: %d.") % nezn if nezn else "")


def verdikt(sken):
    """Verdikt pre inštaláciu (plán, časť E) → {kod: podporovane|neskusane|nepodporovane, veta, prisposobenia: [veta, …], chyba_povinne: bool}."""
    if sken.get("iny_system"):
        return {"kod": "nepodporovane", "chyba_povinne": False, "prisposobenia": [],
                "veta": Tx("Nepodporované: inštalácia je dnes len pre Linux so systemd (skúšané: Ubuntu 24.04). Možnosti: počítač alebo prenajatý server s Ubuntu 24.04; Linux vo Windows (WSL) je neskúšaný.")}
    i, h, s, g = sken.get("identita") or {}, sken.get("hardver") or {}, sken.get("system") or {}, sken.get("programy") or {}
    P, dovody = [], []
    py = tuple(int(x) for x in re.findall(r"\d+", (g.get("python3") or {}).get("verzia") or "")[:2])
    povinne = not (g.get("git") or {}).get("pritomny") or (py and py < (3, 10))
    if py and py < (3, 10):
        P.append(Tx("Python je starší než 3.10 – jadro sa nespustí, kým ho správca systému neaktualizuje."))
    if not (g.get("git") or {}).get("pritomny"):
        P.append(Tx("Chýba program git – produkt sa nedá stiahnuť ani aktualizovať."))
    if not (s.get("id") == "ubuntu" and s.get("verzia") == "24.04"):
        dovody.append(Tx("iný systém než Ubuntu 24.04"))
    if s.get("sluzby_uctu") is not True:
        dovody.append(Tx("služby účtu nie sú dostupné"))
        P.append(Tx("Služba a časovače sa nezapnú samy – treba ručné spúšťanie; sken len na požiadanie."))
    if i.get("prostredie") == "wsl":
        dovody.append(Tx("Linux vo Windows (WSL)"))
        P.append(Tx("Linux vo Windows: po vypnutí Windows nič nebeží."))
    if i.get("prostredie") == "kontajner":
        P.append(Tx("Kontajner: pamäť a disk patria hostiteľovi, platia limity kontajnera."))
    if i.get("prostredie") == "virtualny":
        P.append(Tx("Virtuálny stroj alebo prenajatý server – podporované."))
    pamat = min(x for x in (h.get("pamat_kb"), h.get("pamat_limit_kb")) if x) if (h.get("pamat_kb") or h.get("pamat_limit_kb")) else None
    if pamat is not None and pamat < 2 * 1024 * 1024:
        P.append(Tx("Pamäť je menšia než 2 GB – pod minimom z návodu."))
    elif pamat is not None and pamat < 4 * 1024 * 1024:
        P.append(Tx("Pamäť je menšia než odporúčané 4 GB."))
    volne = [b["volne"] for b in (sken.get("ulozisko") or {}).get("body") or [] if b.get("volne") is not None and "priečinok inštalácie" in b["ucely"]]
    if volne and volne[0] < 10 * GB:
        P.append(Tx("Voľné miesto pre inštaláciu je menšie než 10 GB."))
    chyba = [n for n in ("tmux", "unzip") if not (g.get(n) or {}).get("pritomny")]   # balíky systému – doplní ich správca systému
    if chyba:
        P.append(Tx("Chýba %s – centrála sa nedá zapnúť, kým %s správca systému nedoplní; jadro áno.") % (", ".join(chyba), Txn(len(chyba), "ho" if len(chyba) == 1 else "ich")))
    if not (g.get("bun") or {}).get("pritomny"):                                      # bun nie je balík systému (nález 6 čistej inštalácie 0.18.3)
        P.append(Tx("Chýba bun – centrála sa nedá zapnúť, kým ho účet inštalácie nemá. ") + Tx(stroj_ukony.VETA_BUN) + Tx(" Jadro áno."))
    if not (g.get("claude") or {}).get("pritomny"):
        P.append(Tx("Chýba program Claude – AI motor ostane nenastavený."))
    if s.get("zotrvanie") is False:
        P.append(Tx("Zotrvanie účtu je vypnuté – po reštarte počítača nič nenabehne; zapne ho správca systému."))
    sl, n = (sken.get("jednotky") or {}).get("sluzba") or {}, sken.get("siet") or {}
    if n.get("pocuva") and sl.get("aktivna") != "active":
        P.append(Tx("Na porte %s už niečo počúva a služba jadra pod sledovaným názvom nebeží – ak to nie je jadro pod iným názvom jednotky, treba preň zvoliť iný port.") % n.get("port"))
    if povinne:
        return {"kod": "neskusane" if dovody else "podporovane", "chyba_povinne": True, "prisposobenia": P, "veta": Tx("Chýba povinná vec – inštalácia nemôže pokračovať, kým sa nedoplní.")}
    if dovody:
        return {"kod": "neskusane", "chyba_povinne": False, "prisposobenia": P, "veta": Tx("Neskúšané (%s) – pokračovať len po súhlase.") % ", ".join(dovody)}
    return {"kod": "podporovane", "chyba_povinne": False, "prisposobenia": P, "veta": Tx("Podporované: Ubuntu 24.04 so službami účtu.")}


# ── súbory ────────────────────────────────────────────────────────────────────
def _zapis(cesta, text):
    """Atomický zápis s právami 600: dočasný súbor v tom istom priečinku + premenovanie."""
    tmp = "%s.tmp-%d" % (cesta, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, cesta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _json(cesta):
    try:
        with open(cesta, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _plochy(d, predpona=""):
    out = {}
    for k, v in (d or {}).items():
        if isinstance(v, dict):
            out.update(_plochy(v, predpona + k + "."))
        else:
            out[predpona + k] = v
    return out


def profil_zo_skenu(sken, ver):
    """Trvalé údaje stroja (bez času, teploty, doby behu a zaťaženia) + verdikt a prispôsobenia."""
    if sken.get("iny_system"):
        return {"system": sken.get("system"), "hardver": sken.get("hardver"), "verdikt": ver["kod"], "verdikt_veta": ver["veta"], "prisposobenia": ver["prisposobenia"]}
    h, s = sken.get("hardver") or {}, sken.get("system") or {}
    return {"identita": {k: v for k, v in (sken.get("identita") or {}).items() if k != "prostredie_detail"},
            "hardver": {k: h.get(k) for k in ("procesor", "jadra", "jadra_dostupne", "architektura", "pamat_kb", "swap_kb", "pamat_limit_kb", "disky")},
            "system": {k: s.get(k) for k in ("distribucia", "id", "verzia", "jadro", "sluzby_uctu", "zotrvanie")},
            "programy": {k: {a: b for a, b in (v or {}).items() if a in ("pritomny", "verzia", "cesta", "sqlite")} for k, v in (sken.get("programy") or {}).items()},
            "verdikt": ver["kod"], "verdikt_veta": ver["veta"], "prisposobenia": ver["prisposobenia"]}


def _profil_md_iny_jazyk(cesta):
    """Krok 9 angličtiny (24. 11. 2026): PROFIL.md je napísaný v inom jazyku, než v akom sa píše teraz (prvý profil z kroku C1 vzniká pred
    zápisom jazyka inštalácie) – prvý riadok sa nezhoduje s nadpisom v tomto jazyku. Vtedy sa súbor pre človeka napíše znova (údaje sa nemenia).
    V slovenskej inštalácii je nadpis vždy „# Profil stroja“, takže sa nič nemení."""
    try:
        with open(cesta, encoding="utf-8") as f:
            return f.readline().rstrip("\n") != Tx("# Profil stroja")
    except OSError:
        return False


def profil_md(profil, sken, cas):
    i, h, s = profil.get("identita") or {}, profil.get("hardver") or {}, profil.get("system") or {}
    L = [Tx("# Profil stroja"), "", Tx("Zapísal sken modulu „Hardvér a systém“ %s. Súbor sa prepíše, len keď sa niečo z údajov nižšie zmení (zmeny: profil-zmeny.jsonl).") % cas,
         Tx("Aktuálny stav (miesto na disku, pamäť, služby, zálohy) je v súbore posledny.json."), "",
         Tx("## Verdikt"), "", profil.get("verdikt_veta") or "", ""]
    if profil.get("prisposobenia"):
        L += [Tx("## Prispôsobenia inštalácie"), ""] + ["- " + p for p in profil["prisposobenia"]] + [""]
    L += [Tx("## Stroj"), ""]
    for nazov, v in ((Tx("Názov počítača"), i.get("nazov_stroja")), (Tx("Účet služby"), i.get("ucet")), (Tx("Časové pásmo"), i.get("pasmo")), (Tx("Výrobca a model"), " ".join(x for x in (i.get("vyrobca"), i.get("model")) if x) or None),
                     (Tx("Typ"), stroj_jazyk.ulozeny(i.get("typ"))), (Tx("Prostredie"), Tx(PROSTREDIE[i["prostredie"]]) if i.get("prostredie") in PROSTREDIE else None), (Tx("Procesor"), h.get("procesor")), (Tx("Jadier"), h.get("jadra_dostupne") or h.get("jadra")),
                     (Tx("Architektúra"), h.get("architektura")), (Tx("Pamäť"), velkost(h["pamat_kb"] * 1024) if h.get("pamat_kb") else None),
                     (Tx("Limit pamäte kontajnera"), velkost(h["pamat_limit_kb"] * 1024) if h.get("pamat_limit_kb") else Tx("bez limitu")),
                     (Tx("Odkladací priestor"), velkost(h["swap_kb"] * 1024) if h.get("swap_kb") else (Tx("nie je zapnutý") if h.get("swap_kb") == 0 else None)),
                     (Tx("Disky"), "; ".join("%s %s %s" % (d["nazov"], velkost(d["velkost"]), stroj_jazyk.ulozeny(d.get("druh") or "")) for d in h.get("disky") or []) or None)):
        L.append("- %s: %s" % (nazov, v if v not in (None, "") else Tx("nedá sa zistiť")))
    L += ["", Tx("## Systém"), ""]
    for nazov, v in ((Tx("Distribúcia"), s.get("distribucia")), (Tx("Jadro"), s.get("jadro")),
                     (Tx("Služby účtu"), {True: Tx("dostupné"), False: Tx("nedostupné")}.get(s.get("sluzby_uctu"))), (Tx("Zotrvanie účtu po reštarte"), {True: Tx("zapnuté"), False: Tx("vypnuté")}.get(s.get("zotrvanie")))):
        L.append("- %s: %s" % (nazov, v if v not in (None, "") else Tx("nedá sa zistiť")))
    L += ["", Tx("## Programy"), ""]
    for k, v in (profil.get("programy") or {}).items():
        L.append("- %s: %s" % (k, ((v.get("verzia") or (Tx("verzia nezistená bez spustenia") if k == "claude" else Tx("verzia nezistená"))) + (" · " + v["cesta"] if v.get("cesta") else "")) if v.get("pritomny") else Tx("chýba")))
    nez = sken.get("nezistene") or {}
    L += ["", Tx("## Čo sa nedalo zistiť"), ""] + (["- %s: %s" % (k, stroj_jazyk.ulozeny(v)) for k, v in sorted(nez.items())] or [Tx("- nič")])
    L += ["", Tx("Bez práv správcu systému sa nedá zistiť vôbec: ") + "; ".join(stroj_jazyk.zoznam(sken.get("bez_prav") or stroj_sken.BEZ_PRAV)) + ".", ""]
    return "\n".join(L)


def _log(priecinok, riadok):
    cesta = os.path.join(priecinok, "sken.log")
    try:
        if os.path.getsize(cesta) > LOG_MAX:
            if os.path.exists(cesta + ".1"):
                os.replace(cesta + ".1", cesta + ".2")
            os.replace(cesta, cesta + ".1")
    except OSError:
        pass
    fd = os.open(cesta, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(riadok.replace("\n", " ") + "\n")


def vycisti(priecinok, dni, teraz=None):
    """Zmaže denné súbory staršie než `dni` dní (podľa dátumu v názve). → počet zmazaných."""
    hranica, n = time.strftime("%Y-%m-%d", time.localtime((time.time() if teraz is None else teraz) - dni * 86400)), 0
    skeny = os.path.join(priecinok, "skeny")
    for m in os.listdir(skeny) if os.path.isdir(skeny) else []:
        d = DEN_RE.match(m)
        if d and "-".join(d.groups()) < hranica:
            try:
                os.unlink(os.path.join(skeny, m))
                n += 1
            except OSError:
                pass
    return n


def uloz(sken, nast, zdroj="rucne", teraz=None):
    """Zapíše výsledok skenu do priečinka skenov. → {ok, stav, veta, profil: vytvoreny|zmeneny|bez-zmeny, zmazane, verdikt}."""
    priecinok = nast["priecinok"]
    if not priecinok:
        return {"ok": False, "error": Tx("sken nie je nastavený (chýba stroj.priecinok)")}
    teraz = sken.get("cas_ts") if teraz is None else teraz
    for p in (priecinok, os.path.join(priecinok, "skeny")):
        os.makedirs(p, mode=0o700, exist_ok=True)
        os.chmod(p, 0o700)
    with stroj_jazyk.slovensky():           # do súborov vždy slovensky – jazyk inštalácie ani požiadavky zapísané údaje nemení
        ver = verdikt(sken)
    stroj_ukony.prenes(sken, _json(os.path.join(priecinok, "posledny.json")), teraz)   # odkedy čakajú bezpečnostné aktualizácie a reštart
    with stroj_jazyk.slovensky():
        vyh = {"riadky": [], "stav": "neviem", "veta": ver["veta"]} if sken.get("iny_system") else vyhodnot(sken, nast["prahy"], teraz)
    cely = dict(sken, zdroj=zdroj, vyhodnotenie=vyh, prahy=nast["prahy"], verdikt=ver, chyby_nastaveni=nast["chyby"])
    text = json.dumps(cely, ensure_ascii=False, indent=1)
    _zapis(os.path.join(priecinok, "posledny.json"), text)
    _zapis(os.path.join(priecinok, "skeny", "sken-%s.json" % time.strftime("%Y-%m-%d", time.localtime(teraz))), text)
    novy, cesta_p = profil_zo_skenu(sken, ver), os.path.join(priecinok, "profil.json")
    stary = (_json(cesta_p) or {}).get("profil")
    zmena = "bez-zmeny"
    if stary != novy or not os.path.isfile(os.path.join(priecinok, "PROFIL.md")) or _profil_md_iny_jazyk(os.path.join(priecinok, "PROFIL.md")):
        a, b = _plochy(stary or {}), _plochy(novy)
        zmeny = [{"co": k, "z": a.get(k), "na": b.get(k)} for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
        zmena = "vytvoreny" if stary is None else "zmeneny" if zmeny else "bez-zmeny"
        _zapis(cesta_p, json.dumps({"schema": stroj_sken.SCHEMA, "zapisane": sken.get("cas"), "profil": novy}, ensure_ascii=False, indent=1))
        # súbor pre človeka – v jazyku volajúceho (skript skenu beží v jazyku inštalácie); profil.json ostáva slovenský
        _zapis(os.path.join(priecinok, "PROFIL.md"), profil_md(novy if i18n.jazyk() == i18n.ZDROJOVY else profil_zo_skenu(sken, verdikt(sken)), sken, sken.get("cas") or ""))
        if zmena != "bez-zmeny":
            cesta_z = os.path.join(priecinok, "profil-zmeny.jsonl")
            try:
                with open(cesta_z, encoding="utf-8") as f:
                    riadky = [x for x in f.read().splitlines() if x.strip()]
            except OSError:
                riadky = []
            riadky.append(json.dumps({"cas": sken.get("cas"), "udalost": Tx_("profil vytvorený") if stary is None else Tx_("profil zmenený"), "zmeny": [] if stary is None else zmeny[:100]}, ensure_ascii=False))
            _zapis(cesta_z, "\n".join(riadky[-ZMENY_MAX:]) + "\n")
    zmazane = vycisti(priecinok, nast["historia_dni"], teraz)
    _log(priecinok, "%s zdroj=%s stav=%s trvanie=%ss prikazov=%s nezistene=%d profil=%s zmazane=%d" % (
        sken.get("cas"), zdroj, vyh["stav"], sken.get("trvanie_s", "?"), sken.get("prikazov", "?"), len(sken.get("nezistene") or {}), zmena, zmazane))
    if i18n.jazyk() != i18n.ZDROJOVY:       # výsledok pre volajúceho (veta skriptu, tabuľka inštalátora) v jeho jazyku; súbory ostali slovenské
        ver = verdikt(sken)
        vyh = dict(vyh, veta=ver["veta"] if sken.get("iny_system") else vyhodnot(sken, nast["prahy"], teraz)["veta"])
    return {"ok": True, "stav": vyh["stav"], "veta": vyh["veta"], "profil": zmena, "zmazane": zmazane, "verdikt": ver}


def vykonaj(nast, cfg, zdroj="rucne", zber=None):
    """Celý beh: zámok proti súbehu → zber → zápis. Dva skeny naraz nebežia (druhý skončí s vetou)."""
    if not nast["priecinok"]:
        return {"ok": False, "error": Tx("sken nie je nastavený (chýba stroj.priecinok)")}
    try:
        import fcntl
    except ImportError:   # systém bez zámkov súborov (nie Linux) – tam sa zapisuje len krátky profil
        fcntl = None
    os.makedirs(nast["priecinok"], mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(nast["priecinok"], "sken.zamok"), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        try:
            if fcntl:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"ok": False, "error": Tx("iný sken práve beží")}
        return uloz((zber or stroj_sken.zber)(cfg), nast, zdroj)
    finally:
        os.close(fd)


# ── čítanie pre obrazovku ─────────────────────────────────────────────────────
def _historia(priecinok, n=HISTORIA_OBRAZOVKA):
    skeny, out = os.path.join(priecinok, "skeny"), []
    for m in sorted((x for x in (os.listdir(skeny) if os.path.isdir(skeny) else []) if DEN_RE.match(x)), reverse=True)[:n]:
        d = _json(os.path.join(skeny, m))
        if not isinstance(d, dict):
            continue
        body = [b for b in (d.get("ulozisko") or {}).get("body") or [] if b.get("percent") is not None]
        out.append({"datum": m[5:15], "stav": (d.get("vyhodnotenie") or {}).get("stav") or "neviem",
                    "disk_pct": max((b["percent"] for b in body), default=None), "volne": min((b["volne"] for b in body), default=None),
                    "pamat_pct": (d.get("pamat") or {}).get("dostupna_pct")})
    return out


def prehlad(local, teraz=None):
    """Údaje pre obrazovku: posledný sken s vyhodnotením, profil, história, platné prahy, vek skenu. Nič nezapisuje."""
    nast, teraz = nastavenia(local), time.time() if teraz is None else teraz
    prahy = [{"kluc": k, "nazov": Tx(PRAHY[k][0]), "pozor": v[0], "zle": v[1], "smer": PRAHY[k][2], "jednotka": Tx(PRAHY[k][3]) if PRAHY[k][3] in JEDNOTKY_SLOVOM else PRAHY[k][3], "predvolene": list(PRAHY[k][1]) == list(v)} for k, v in nast["prahy"].items()]
    out = {"ok": True, "nastavene": bool(nast["priecinok"]), "chyby_nastaveni": nast["chyby"], "prahy": prahy, "historia_dni": nast["historia_dni"],
           "bez_prav": [Tx(x) for x in stroj_sken.BEZ_PRAV], "sken": None, "profil": None, "historia": [], "stav_text": {k: Tx(v) for k, v in STAV_TEXT.items()}, "ukony": None, "zmeny": []}
    out["upozornenia"] = stroj_upozornenia.stav(local, nast["priecinok"])   # zapnuté / vypnuté / nenastavené + posledné odoslané
    out["overenie_verzii"] = stroj_verzie.stav(local, nast["priecinok"], teraz)   # zapnuté / vypnuté / nenastavené + kedy naposledy a výsledok
    out["aktualizacie"] = stroj_aktualizacie.stav(nast["priecinok"])   # posledná analýza čakajúcich aktualizácií (len číta súbory, 20. 11. 2026)
    if not nast["priecinok"]:
        out["celkovo"] = {"stav": "neviem", "veta": Tx("Sken tohto počítača nie je nastavený – o stave stroja preto nie je čo ukázať.")}
        out["ako_zapnut"] = Tx(AKO_ZAPNUT)
        return out
    sken = _json(os.path.join(nast["priecinok"], "posledny.json"))
    if not isinstance(sken, dict) or not isinstance(sken.get("vyhodnotenie"), dict):
        out["celkovo"] = {"stav": "neviem", "veta": Tx("Posledný sken sa nedá prečítať – spusti nový.") if os.path.exists(os.path.join(nast["priecinok"], "posledny.json")) else Tx("Sken je nastavený, ale ešte ani raz neprebehol.")}
        out["ako_zapnut"] = Tx("Stlač „Skenovať teraz“. Denný sken na pozadí zapína časovač (pripravuje ho inštalátor).")
        return out
    vek_h = max(0, teraz - (sken.get("cas_ts") or 0)) / 3600.0
    vek_stav = stupen(vek_h, nast["prahy"]["sken_h"], ">")
    vek = {"stav": vek_stav, "hodin": round(vek_h, 1), "text": pred(vek_h * 3600),
           "veta": {"ok": Tx("Sken je čerstvý."), "pozor": Tx("Sken je starší než deň – hodnoty nemusia platiť. Spusti nový."), "zle": Tx("Sken je veľmi starý – hodnoty nižšie už neplatia. Spusti nový a skontroluj denný časovač skenu.")}[vek_stav]}
    vyh = zobrazenie(sken)       # v slovenčine uložené vyhodnotenie; v inom jazyku tie isté riadky v jazyku čitateľa
    stav = horsi(vyh.get("stav") or "neviem", vek_stav) if vek_stav != "ok" else vyh.get("stav") or "neviem"
    if nast["chyby"]:   # neplatné nastavenie je viditeľná chyba – celkový stav nemôže ostať zelený
        stav = horsi(stav, "pozor")
    out.update({"sken": {"cas": sken.get("cas"), "cas_ts": sken.get("cas_ts"), "zdroj": sken.get("zdroj"), "trvanie_s": sken.get("trvanie_s"), "riadky": vyh.get("riadky") or [],
                         "nezistene": sken.get("nezistene") or {}, "verdikt": sken.get("verdikt")},
                "vek": vek, "celkovo": {"stav": stav, "veta": (Tx("V nastavení modulu je chyba (pozri nižšie). ") if nast["chyby"] else "") + (vek["veta"] + " " if vek_stav != "ok" else "") + (vyh.get("veta") or "")},
                "profil": (_json(os.path.join(nast["priecinok"], "profil.json")) or {}).get("profil"), "historia": _historia(nast["priecinok"])})
    out["ukony"] = stroj_ukony.ukony(vyh.get("riadky") or [], sken)   # z uložených riadkov – funguje aj nad starším skenom
    stroj_verzie.pouzi(local, nast["priecinok"], out["sken"]["riadky"], sken, out["ukony"], teraz)   # posledný výsledok overenia verzií (len číta súbor)
    if vek_stav != "ok":
        out["ukony"].insert(0, {"stav": vek_stav, "ukon": Tx("Spusti nový sken"), "veta": vek["veta"], "prikaz": None, "poznamka": Tx("Tlačidlo „Skenovať teraz“ na tejto obrazovke.")})
    stroj_aktualizacie.oznac(out["ukony"])   # pri úkone „Aktualizuj systém“ tlačidlo „Najprv analyzuj aktualizácie“
    out["zmeny"] = stroj_ukony.zmeny(nast["priecinok"])
    out["grafy"] = stroj_grafy.rady(nast["priecinok"], teraz)   # rady čísel za 14 a 90 dní z denných súborov skenu (krok 13 plánu v2)
    out["sken"]["riadky"] = stroj_jazyk.bez_identity(out["sken"]["riadky"])   # pomocná slovenská podoba riadku na obrazovku nejde
    if sken.get("chyby_nastaveni") and not nast["chyby"]:
        out["poznamka"] = Tx("Posledný sken prebehol ešte s chybou v nastavení; nastavenie je už v poriadku – spusti nový sken.")
    return out
