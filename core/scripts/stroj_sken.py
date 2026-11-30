#!/usr/bin/env python3
"""Sken tohto počítača z príkazového riadka – modul „Hardvér a systém“ (19. 11. 2026, krok 1 plánu).

Spúšťa ho denný časovač, inštalátor (prvý krok – ešte pred inštaláciou jadra), tlačidlo „Skenovať teraz“, ranný súhrn Hlásení,
keď je posledný sken starší než dve hodiny, a aktualizácia produktu (install/update.sh – hneď po nej). Len štandardná knižnica,
bez databázy; na systéme nič nemení a zapisuje len do priečinka skenov. Program Claude nikdy nespúšťa.
Po skene z denného časovača (--zdroj casovac) pošle pri červenom stave upozornenie správcovi (src/modules/stroj_upozornenia.py,
vypínač "stroj.upozornenia"); len vtedy sa načíta databáza a upozornenia služby. Zlyhanie upozornenia sken nezhodí.
Po tom istom skene (len --zdroj casovac, len nad priečinkom skenov z nastavení inštalácie – nie s --dir) overí novšie verzie programov
cez internet (src/modules/stroj_verzie.py, vypínač "stroj.overenie_verzii"; výsledok verzie.json). Zlyhanie overenia sken nezhodí.
V tom istom kroku a s tým istým vypínačom prečíta dátum konca platnosti certifikátu vlastného webu – len keď má inštalácia verejnú
adresu s https ("server.public_base"; src/modules/stroj_certifikat.py, výsledok certifikat.json). Zlyhanie spojenia sken nezhodí.

  python3 scripts/stroj_sken.py [--profil] [--dir PRIEČINOK] [--zdroj casovac|tlacidlo|instalator|hlasenia|aktualizacia|rucne] [--ticho]

  bez --profil  režim „sken“: zapíše posledny.json, denný súbor, pri zmene profil; vypíše jednu vetu.
                Návratový kód: 0 zapísané · 2 sken nie je nastavený, iný sken práve beží alebo chyba.
  --profil      režim „profil“ (inštalátor): to isté + vypíše tabuľku stroja, verdikt a prispôsobenia.
                Návratový kód: 0 podporované · 1 chýba povinná vec · 3 nepodporovaný systém · 4 neskúšané · 2 chyba.
  --dir         priečinok skenov; bez neho platí nastavenie inštalácie "stroj.priecinok" (config/local-defaults.json).
                Prázdne oboje = „sken nie je nastavený“ (žiadna náhradná cesta).
"""
import argparse
import json
import os
import platform
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from src import i18n   # noqa: E402
from src.modules import stroj_jazyk, stroj_sken, stroj_stav   # noqa: E402 – len štandardná knižnica, databázu nenačítajú
from src.i18n import Tx

ZDROJE = ("casovac", "tlacidlo", "instalator", "hlasenia", "aktualizacia", "rucne")


def _subor(cesta):
    try:
        with open(cesta, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def nacitaj_nastavenia(base=BASE_DIR, env=None):
    """Nastavenia inštalácie a služby priamo zo súborov (bez databázy); chýbajúci súbor = prázdne nastavenia. → (local, server, cesta k databáze)."""
    env = os.environ if env is None else env
    cesta = env.get("OFFICE_LOCAL_DEFAULTS") or os.path.join(base, "config", "local-defaults.json")
    local = {k: v for k, v in _subor(cesta if os.path.isabs(cesta) else os.path.join(base, cesta)).items() if not k.startswith("_")}
    sluzba = _subor(os.path.join(base, "config", "settings.json"))
    db = env.get("V6_DB_PATH") or sluzba.get("db_path") or os.path.join("data", "emailtasks.db")
    return local, sluzba.get("server") if isinstance(sluzba.get("server"), dict) else {}, db if os.path.isabs(db) else os.path.join(base, db)


def tabulka(sken, vysledok):
    i, h, s = sken.get("identita") or {}, sken.get("hardver") or {}, sken.get("system") or {}
    R = [(Tx("Systém"), s.get("distribucia")), (Tx("Jadro"), s.get("jadro")), (Tx("Prostredie"), Tx(stroj_stav.PROSTREDIE[i["prostredie"]]) if i.get("prostredie") in stroj_stav.PROSTREDIE else None),
         (Tx("Procesor"), h.get("procesor")), (Tx("Jadier"), h.get("jadra_dostupne") or h.get("jadra")), (Tx("Architektúra"), h.get("architektura")),
         (Tx("Pamäť"), stroj_stav.velkost(h["pamat_kb"] * 1024) if h.get("pamat_kb") else None)]
    for b in (sken.get("ulozisko") or {}).get("body") or []:
        if b.get("volne") is not None:
            R.append((Tx("Voľné miesto (%s)") % ", ".join(stroj_jazyk.zoznam(b["ucely"])), stroj_stav.velkost(b["volne"])))
    for k, v in (sken.get("programy") or {}).items():
        R.append((k, (v.get("verzia") or Tx("nainštalovaný")) if v.get("pritomny") else Tx("CHÝBA")))
    L = ["%-34s %s" % (n + ":", v if v not in (None, "") else Tx("nedá sa zistiť")) for n, v in R]
    ver = vysledok.get("verdikt") or {}
    L += ["", Tx("VERDIKT: ") + (ver.get("veta") or "")] + ["  - " + p for p in ver.get("prisposobenia") or []]
    if sken.get("nezistene"):
        L += ["", Tx("Nedalo sa zistiť: %d údajov (zoznam v PROFIL.md).") % len(sken["nezistene"])]
    return "\n".join(L)


def main(argv=None, zber=None, base=BASE_DIR, env=None, system=None, odosli=None, stiahni=None, certifikat=None):
    """Beh skriptu v jazyku inštalácie (nastavenie "ui.language" priamo zo súboru nastavení inštalácie – nastavenia služby sa nenačítajú).
    Do súborov skenu sa aj tak zapisuje slovensky (src/modules/stroj_stav.uloz); jazyk platí pre vety, ktoré skript vypíše, a pre PROFIL.md."""
    kod = str(nacitaj_nastavenia(base, env)[0].get(i18n.KLUC_NASTAVENIA) or "").strip().lower()
    with i18n.v_jazyku(kod if kod in i18n.JAZYKY else i18n.ZDROJOVY):
        return _main(argv, zber, base, env, system, odosli, stiahni, certifikat)


def _main(argv, zber, base, env, system, odosli, stiahni, certifikat):
    ap = argparse.ArgumentParser(description=Tx("Sken tohto počítača (modul Hardvér a systém). Na systéme nič nemení."))
    ap.add_argument("--profil", action="store_true", help=Tx("režim profil: tabuľka stroja, verdikt, návratový kód podľa verdiktu"))
    ap.add_argument("--dir", default="", help=Tx("priečinok skenov (inak nastavenie inštalácie stroj.priecinok)"))
    ap.add_argument("--zdroj", default="rucne", choices=ZDROJE, help=Tx("kto sken spustil (do záznamu skenu)"))
    ap.add_argument("--ticho", action="store_true", help=Tx("nič nevypisovať (len návratový kód)"))
    a = ap.parse_args(argv)
    povedz = (lambda *x: None) if a.ticho else print
    local, server, db = nacitaj_nastavenia(base, env)
    if a.dir:
        local = dict(local, **{"stroj.priecinok": os.path.abspath(a.dir)})
    nast = stroj_stav.nastavenia(local)
    for ch in nast["chyby"]:
        povedz(Tx("POZOR nastavenie: ") + ch)
    if not nast["priecinok"]:
        povedz(Tx("Sken nie je nastavený: chýba nastavenie inštalácie stroj.priecinok (alebo parameter --dir)."))
        return 2
    drzany = {}

    def _zber(cfg):
        drzany["sken"] = stroj_sken.iny_system() if (system or platform.system()) != "Linux" else (zber or stroj_sken.zber)(cfg)
        return drzany["sken"]

    try:
        vysledok = stroj_stav.vykonaj(nast, stroj_stav.sken_cfg(base, nast, server, db), a.zdroj, _zber)
    except Exception as e:   # noqa: BLE001 – časovač a inštalátor potrebujú vetu a návratový kód, nie výpis chyby programu
        povedz(Tx("Sken sa nepodaril: %s: %s") % (e.__class__.__name__, e))
        return 2
    if not vysledok.get("ok"):
        povedz(Tx("Sken sa nepodaril: ") + str(vysledok.get("error")))
        return 2
    # Upozornenie pri červenom stave – len sken z časovača. Odoslanie ide službou TEJTO inštalácie; nad iným priečinkom (skúšky) len s náhradou `odosli`.
    if a.zdroj == "casovac" and (odosli is not None or os.path.abspath(base) == BASE_DIR):
        from src.modules import stroj_upozornenia   # noqa: E402 – nikdy nevyhodí výnimku
        u = stroj_upozornenia.po_skene(local, nast["priecinok"], a.zdroj, odosli=odosli)
        if u["odoslane"]:
            povedz(Tx("Upozornenia správcovi: odoslané %d.") % u["odoslane"])
    # Overenie novších verzií cez internet – len sken z časovača nad priečinkom skenov TEJTO inštalácie; inde (skúšky, --dir) len s náhradou `stiahni`.
    if a.zdroj == "casovac" and (stiahni is not None or (os.path.abspath(base) == BASE_DIR and not a.dir)):
        from src.modules import stroj_verzie   # noqa: E402 – nikdy nevyhodí výnimku
        stroj_verzie.over(local, nast["priecinok"], a.zdroj, stiahni=stiahni)
    # Certifikát vlastného webu – tie isté podmienky ako overenie verzií; inde (skúšky, --dir) len s náhradou spojenia `certifikat`.
    if a.zdroj == "casovac" and (certifikat is not None or (os.path.abspath(base) == BASE_DIR and not a.dir)):
        from src.modules import stroj_certifikat   # noqa: E402 – nikdy nevyhodí výnimku
        stroj_certifikat.over(local, nast["priecinok"], a.zdroj, spoj=certifikat)
    if not a.profil:
        povedz(Tx("Sken zapísaný do %s · stav: %s · %s") % (nast["priecinok"], Tx(stroj_stav.STAV_TEXT[vysledok["stav"]]) if vysledok["stav"] in stroj_stav.STAV_TEXT else vysledok["stav"], vysledok["veta"]))
        return 0
    povedz(tabulka(drzany["sken"], vysledok))
    ver = vysledok["verdikt"]
    return 3 if ver["kod"] == "nepodporovane" else 1 if ver["chyba_povinne"] else 4 if ver["kod"] == "neskusane" else 0


if __name__ == "__main__":
    sys.exit(main())
