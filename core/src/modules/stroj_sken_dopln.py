"""Hardvér a systém – doplnkový zber (19. 11. 2026, krok 7 a 8 plánu v2): verzia programu Claude BEZ spustenia, stav aktualizácií
systému, čakajúci reštart, synchronizácia času a platnosť prihlásenia. Volá ho src/modules/stroj_sken.zber.

Len štandardná knižnica, bez databázy. Všetko BEZ práv správcu systému a bez siete:
  - verzia programu Claude sa číta len z cieľa symbolického odkazu (…/versions/<číslo>); súbor sa neotvára ani nespúšťa,
  - aktualizácie systému sa čítajú zo súborov, ktoré si vedie systém sám (čitateľné každému účtu); iná distribúcia, chýbajúci
    súbor alebo iné znenie = None s dôvodom („nedá sa zistiť“), nikdy odhad,
  - platnosť prihlásenia: súbory prihlásenia sa NEČÍTAJÚ. AI motor: malý stavový súbor v priečinku skenov, ktorý si zapisuje
    služba (src/modules/ai_motor_stav.zapamataj_platnost) – len dátum, žiadne tajomstvo. Centrála: dátum, ktorý správca zapísal
    do nastavení inštalácie (kľúč KLUC_CENTRALA)."""
import json
import os
import re
import time
from src.i18n import Tx_

VERZIA_RE = re.compile(r"^\d+(?:\.\d+){1,3}$")
DATUM_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
SUBOR_AKTUALIZACIE = "/var/lib/update-notifier/updates-available"   # počet čakajúcich aktualizácií k poslednej kontrole systému
SUBOR_KONTROLA = "/var/lib/apt/periodic/update-success-stamp"       # čas poslednej úspešnej kontroly
SUBOR_AUTOMATICKE = "/etc/apt/apt.conf.d/20auto-upgrades"           # samočinné bezpečnostné aktualizácie
SUBOR_RESTART = "/var/run/reboot-required"                          # značka čakajúceho reštartu (+ .pkgs = kvôli čomu)
SUBOR_MOTOR = "prihlasenie-motor.json"                              # stavový súbor služby v priečinku skenov
KLUC_CENTRALA = "centrala.prihlasenie_plati_do"                     # nastavenie inštalácie: RRRR-MM-DD, zapisuje správca ručne
STAV_MAX = 4000                                                     # HARDCODED: znakov stavového súboru


def verzia_z_odkazu(cesta):
    """Verzia z cieľa symbolického odkazu (…/versions/<verzia>); inak None = bez spustenia sa nedá zistiť. Nič sa neotvára ani nespúšťa."""
    try:
        ciel = os.path.realpath(cesta or "")
    except (OSError, ValueError):
        return None
    meno = os.path.basename(ciel)
    return meno if os.path.basename(os.path.dirname(ciel)) == "versions" and VERZIA_RE.match(meno) else None


def _cas_suboru(z, p):
    try:
        return int(os.stat(z.cesta(p)).st_mtime)
    except OSError:
        return None


def aktualizacie(z, debian):
    """Stav aktualizácií systému k poslednej kontrole, ktorú si systém urobil sám. → slovník; čo sa nedá zistiť, je None s dôvodom."""
    o = {"cakaju": None, "bezpecnostne": None, "stav_ts": None, "kontrola_ts": None, "automaticke": None, "restart_ts": None, "restart_kvoli": []}
    if not debian:
        for k in ("cakaju", "kontrola", "automaticke"):
            z.neviem("aktualizacie." + k, Tx_("táto distribúcia súbory o aktualizáciách v známom tvare nevedie"))
        return o
    text = z.citaj(SUBOR_AKTUALIZACIE, 8000)
    spolu = re.search(r"^(\d+) updates? can be applied immediately", text or "", re.M)
    if text is None:
        z.neviem("aktualizacie.cakaju", Tx_("súbor systému s počtom čakajúcich aktualizácií chýba"))
    elif not spolu:
        z.neviem("aktualizacie.cakaju", Tx_("súbor systému s počtom čakajúcich aktualizácií má iné znenie, než sken pozná"))
    else:
        o["cakaju"] = int(spolu.group(1))
        o["bezpecnostne"] = sum(int(n) for n in re.findall(r"^(\d+) of these updates? (?:is|are) [^\n]*security updates?\.?\s*$", text, re.M))
        o["stav_ts"] = _cas_suboru(z, SUBOR_AKTUALIZACIE)
    o["kontrola_ts"] = _cas_suboru(z, SUBOR_KONTROLA)
    if o["kontrola_ts"] is None:
        z.neviem("aktualizacie.kontrola", Tx_("systém čas poslednej kontroly aktualizácií nevedie"))
    auto = re.search(r'^\s*APT::Periodic::Unattended-Upgrade\s+"(\d+)"', z.citaj(SUBOR_AUTOMATICKE, 4000) or "", re.M)
    o["automaticke"] = int(auto.group(1)) > 0 if auto else z.neviem("aktualizacie.automaticke", Tx_("nastavenie samočinných aktualizácií v systéme nie je"))
    if z.je(SUBOR_RESTART):
        o["restart_ts"] = _cas_suboru(z, SUBOR_RESTART)
        kvoli = []
        for r in (z.citaj(SUBOR_RESTART + ".pkgs", 4000) or "").splitlines():
            if r.strip() and r.strip()[:60] not in kvoli:
                kvoli.append(r.strip()[:60])
        o["restart_kvoli"] = kvoli[:10]
    return o


def cas_synchronizovany(z):
    """Či si počítač sám zosúlaďuje čas (čítací príkaz, bez práv). → True | False | None s dôvodom."""
    out, dovod = z.prikaz(["timedatectl", "show", "-p", "NTPSynchronized", "--value"])
    v = (out or "").strip()
    if v in ("yes", "no"):
        return v == "yes"
    return z.neviem("system.cas_synchronizovany", dovod or Tx_("program timedatectl vrátil nečakanú odpoveď"))


def datum_ts(text):
    """RRRR-MM-DD → čas konca toho dňa (miestny čas) | None pri neplatnom dátume."""
    m = DATUM_RE.match(str(text or "").strip())
    if not m:
        return None
    try:
        r, me, d = (int(x) for x in m.groups())
        t = time.mktime((r, me, d, 23, 59, 59, 0, 0, -1))
        return int(t) if time.localtime(t)[:3] == (r, me, d) else None
    except (ValueError, OverflowError):
        return None


def _stav_motora(cesta):
    try:
        with open(cesta, encoding="utf-8") as f:
            d = json.loads(f.read(STAV_MAX))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _cislo(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


def prihlasenie(z, cfg):
    """Platnosť prihlásenia AI motora (stavový súbor služby) a centrály (dátum z nastavení inštalácie). Tajné súbory sa nečítajú."""
    o = {}
    subor = cfg.get("prihlasenie_motor_subor")
    if subor:
        d = _stav_motora(subor)
        if d is None:
            z.neviem("prihlasenie.motor", Tx_("služba dátum konca prihlásenia AI motora zatiaľ nezapísala"))
            o["motor"] = {"plati_do_ts": None, "zapisane_ts": None, "prihlaseny": None, "sposob": ""}
        else:
            o["motor"] = {"plati_do_ts": _cislo(d.get("plati_do_ts")), "zapisane_ts": _cislo(d.get("zapisane_ts")),
                          "prihlaseny": d.get("prihlaseny") if isinstance(d.get("prihlaseny"), bool) else None, "sposob": str(d.get("sposob") or "")[:40]}
    cen = cfg.get("centrala") or {}
    if cen.get("ma"):
        zapisane = str(cen.get("plati_do") or "").strip()
        ts = datum_ts(zapisane)
        if not zapisane:
            z.neviem("prihlasenie.centrala", Tx_("dátum konca prihlásenia centrály nie je zapísaný v nastaveniach inštalácie"))
        elif ts is None:
            z.neviem("prihlasenie.centrala", Tx_("dátum konca prihlásenia centrály v nastaveniach inštalácie nie je platný dátum v tvare RRRR-MM-DD"))
        o["centrala"] = {"plati_do": zapisane[:10] if ts else None, "plati_do_ts": ts}
    return o
