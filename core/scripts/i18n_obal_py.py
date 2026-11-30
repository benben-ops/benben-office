#!/usr/bin/env python3
"""i18n_obal_py.py – hromadné obalenie textov súboru služby (.py) prekladovou funkciou podľa registra. Len štandardná knižnica.

Pre každý text súboru, ktorý register drží na preklad, doplní prekladovú funkciu (podrobne scripts/i18n_lib/obal_py.py):
  "Text" → Tx("Text") · f"Prípad {cid}" → Tx("Prípad {cid}", cid=cid) · "… %s" % x → Tx("… %s") % x · tvary podľa počtu → Txn(počet, …).
Ktorou funkciou: predvolene Tx (odpoveď rozhrania v jazyku požiadavky); miesta vymenované v i18n/zaradenie/<oblasť>.json dostanú
Txi (text sa ukladá do dát alebo auditu, alebo odchádza inej osobe – jazyk inštalácie) alebo Tx_ (len označenie, preklad pri výstupe).
Text mimo funkcie (úroveň modulu, predvolená hodnota parametra) dostane Tx_ a vypíše sa ako MODUL – preklad treba doplniť pri použití.
Textov, ktoré sa neprekladajú (rozpoznávanie, pokyny pre AI, technické hodnoty), sa nedotkne. Nebezpečné miesta nechá a vypíše RUČNE.
Sám si overí výsledok – inak NEZAPÍŠE nič: (1) znenia textov, ktoré register v súbore nájde, sú rovnaké ako pred úpravou; (2) súbor sa dá
preložiť (compile); (3) strom programu po odstránení obalov je zhodný so stromom pôvodného súboru (slovenské znenie ani logika sa nezmenili).

Použitie:
  python3 scripts/i18n_obal_py.py SÚBOR [SÚBOR…]          nasucho: súhrn, zoznam miest MODUL a RUČNE a rozdiel (nič nezapíše)
  python3 scripts/i18n_obal_py.py SÚBOR… --zapis          zapíše; pôvodný súbor odloží ako SÚBOR.bak-<RRRRMMDD>-<meno> (voľba --zaloha)
     --okrem 12,40   riadky na ručnú úpravu (pri viacerých súboroch súbor:riadok)   --bez-rozdielu   --json
  python3 scripts/i18n_obal_py.py SÚBOR… --zhoda COMMIT   dôkaz po ručných úpravách: ktoré funkcie sa po odstránení obalov líšia od stavu v gite
  python3 scripts/i18n_obal_py.py --oblast OBLASŤ         všetky súbory .py oblasti registra (namiesto zoznamu súborov)
Potom: python3 scripts/i18n_register.py --obnov (0 nových, 0 zaniknutých), i18n_slovnik.py, zápis do i18n/prevedene.json, i18n_kontrola.py.
Kód: 0 = v poriadku, 1 = niektorý súbor sa nedal bezpečne upraviť (nezapísaný) alebo sa pri --zhoda líši, 2 = chyba použitia.
"""
import argparse
import collections
import datetime
import difflib
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys

KOREN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(KOREN, "scripts"))
from i18n_lib import register, triedenie, zdroje                     # noqa: E402
from i18n_lib.obal_py import obal_py, rozdiely                       # noqa: E402

AKO = ("Txi", "Tx_", "rucne")


def nacitaj_zaradenie(koren):
    """i18n/zaradenie/<oblasť>.json → {oblasť: [miesto]}; miesto = {"subor", aspoň jedno z "texty" (presné znenia) / "funkcia" (meno funkcie) / "kontext" (výraz riadku kódu), "ako": Txi | Tx_ | rucne, "dovod"}."""
    von, p = {}, os.path.join(koren, "i18n", "zaradenie")
    for f in sorted(os.listdir(p)) if os.path.isdir(p) else []:
        if f.endswith(".json"):
            with open(os.path.join(p, f), encoding="utf-8") as h:
                von[f[:-5]] = json.load(h).get("miesta", [])
    return von


def miesto_sedi(m, k):
    if not fnmatch.fnmatch(k.subor, m.get("subor", "*")) or not (m.get("texty") or m.get("funkcia") or m.get("kontext")):
        return False
    return (not m.get("texty") or k.sk in m["texty"]) and (not m.get("funkcia") or m["funkcia"] == k.funkcia) \
        and (not m.get("kontext") or bool(re.search(m["kontext"], k.kontext)))


class Prostredie:
    """Register, pravidlá a zaradenie jedného koreňa projektu – čo sa prekladá, ktorou funkciou a ktorý text potrebuje meno oblasti."""

    def __init__(self, koren):
        self.koren = koren
        self.nast, self.pravidla, self.reg = zdroje.nacitaj_nastavenie(koren), triedenie.nacitaj_pravidla(koren), register.nacitaj(koren)
        self.typy, self.zaradenie = dict(zdroje.subory(koren, self.nast)[0]), nacitaj_zaradenie(koren)
        self.viac_zneni = collections.defaultdict(set)              # text služby → rôzne anglické znenia v oblastiach mimo ui_*
        for obl, zaznamy in self.reg.items():
            if not obl.startswith("ui_"):
                for sk, z in zaznamy.items():
                    if z.get("stav") == "skontrolovany" and z.get("en"):
                        self.viac_zneni[sk].add(z["en"])

    def rozhodni(self, cesta):
        obl = zdroje.oblast(cesta, self.nast)

        def f(k):
            z = self.reg.get(obl, {}).get(k.sk)
            if triedenie.zatried(k, self.pravidla)[1] == "neprekladat" or (z or {}).get("stav") == "neprekladat":
                return "nie"
            return "obal" if z is not None else "chyba"
        return f

    def zarad(self, cesta):
        miesta = self.zaradenie.get(zdroje.oblast(cesta, self.nast), [])

        def f(k):
            m = next((m for m in miesta if miesto_sedi(m, k)), None)
            ako = (m or {}).get("ako", "Tx")
            return ako if ako != "rucne" else "ručne podľa i18n/zaradenie (%s)" % (m.get("dovod") or "bez dôvodu")[:120]
        return f

    def kontext(self, cesta):
        obl = zdroje.oblast(cesta, self.nast)
        return lambda sk: obl if len(self.viac_zneni.get(sk, ())) > 1 else None

    def kandidati(self, cesta, src):
        return zdroje.z_py(src, cesta, cesta.startswith("scripts/"), None, zdroje.urcene(self.nast, cesta))


def spracuj(p, cesta, okrem=()):
    """→ (výsledok obalenia, pôvodný zdroj, [chyby – s nimi sa súbor nezapíše])."""
    if p.typy.get(cesta) != "py":
        return None, "", ["register tento súbor neprechádza alebo to nie je súbor služby (.py)"]
    with open(os.path.join(p.koren, cesta), encoding="utf-8") as f:
        src = f.read()
    roz = p.rozhodni(cesta)
    v = obal_py(src, cesta, roz, p.zarad(cesta), p.kontext(cesta), zdroje.urcene(p.nast, cesta), okrem, cesta.startswith("scripts/"))
    chyby = []
    try:
        compile(v.novy, cesta, "exec")
    except SyntaxError as e:
        return v, src, ["súbor by sa po úprave nedal preložiť: %s (riadok %s)" % (e.msg, e.lineno)]
    pred, po = p.kandidati(cesta, src), p.kandidati(cesta, v.novy)
    a, b = collections.Counter(k.sk for k in pred), collections.Counter(k.sk for k in po)
    if a != b:
        chyby.append("znenie textov by sa zmenilo – ubudlo: %s; pribudlo: %s (riadok vynechaj voľbou --okrem a uprav ručne)"
                     % ([t[:60] for t in (a - b)], [t[:60] for t in (b - a)]))
    ostalo = sum(1 for k in po if not k.obal and roz(k) != "nie")
    if ostalo != len(v.rucne):
        chyby.append("po úprave ostalo neobalených %d textov, na ručnú úpravu je vypísaných %d" % (ostalo, len(v.rucne)))
    lisi = rozdiely(src, v.novy)
    if lisi:
        chyby.append("strom programu sa po odstránení obalov líši od pôvodného: " + ", ".join("%s (r. %d)" % (m, r) for r, m in lisi[:8]))
    return v, src, chyby


def zhoda(koren, cesta, commit):
    """Dôkaz po ručných úpravách: funkcie, ktoré sa po odstránení obalov líšia od stavu v gite → zoznam alebo None (súbor v gite nie je)."""
    stary = subprocess.run(["git", "-C", koren, "show", "%s:%s" % (commit, cesta)], capture_output=True, text=True, encoding="utf-8")
    if stary.returncode:
        return None
    with open(os.path.join(koren, cesta), encoding="utf-8") as f:
        return rozdiely(stary.stdout, f.read())


def main(argv=None):
    ap = argparse.ArgumentParser(description="Hromadné obalenie textov súboru služby prekladovou funkciou podľa registra.")
    ap.add_argument("subory", nargs="*")
    ap.add_argument("--oblast", help="všetky súbory .py tejto oblasti registra")
    ap.add_argument("--zapis", action="store_true", help="zapísať (inak nasucho)")
    ap.add_argument("--zaloha", default="obal", help="meno do prípony zálohy: SÚBOR.bak-<RRRRMMDD>-<meno>")
    ap.add_argument("--okrem", default="", help="riadky na ručnú úpravu: 12,40 alebo súbor:riadok")
    ap.add_argument("--zhoda", metavar="COMMIT", help="len porovnať súbory so stavom v gite po odstránení obalov")
    ap.add_argument("--bez-rozdielu", action="store_true")
    ap.add_argument("--json", action="store_true", help="súhrn ako JSON (na počítanie)")
    ap.add_argument("--koren", default=KOREN)
    a = ap.parse_args(argv)
    koren = os.path.abspath(a.koren)
    p, kod, suhrn = Prostredie(koren), 0, []
    subory = [os.path.relpath(os.path.abspath(os.path.join(koren, c)), koren).replace(os.sep, "/") for c in a.subory]
    if a.oblast:
        subory += [c for c, t in sorted(p.typy.items()) if t == "py" and zdroje.oblast(c, p.nast) == a.oblast]
    if not subory:
        ap.error("chýba súbor alebo --oblast")
    okrem = collections.defaultdict(set)
    for x in a.okrem.split(","):
        s, _, r = x.strip().rpartition(":")
        if r.isdigit():
            okrem[s].add(int(r))
    for cesta in subory:
        if a.zhoda:
            lisi = zhoda(koren, cesta, a.zhoda)
            print("%s: %s" % (cesta, "v %s nie je" % a.zhoda if lisi is None else "po odstránení obalov zhodné s %s" % a.zhoda if not lisi
                              else "líši sa %d: %s" % (len(lisi), ", ".join("%s (r. %d)" % (m, r) for r, m in lisi))))
            kod = kod or (1 if lisi else 0)
            continue
        v, src, chyby = spracuj(p, cesta, okrem[""] | okrem[cesta])
        if v is None:
            print("%s: %s" % (cesta, chyby[0]))
            kod = 2
            continue
        suhrn.append({"subor": cesta, "mechanicky": v.mech, "tvary_podla_poctu": v.mnozne, "sablony": v.sablony, "rucne": len(v.rucne),
                      "modul": len(v.modul), "neprekladat": v.neprekladat, "uz_obalene": v.uz, "funkcie": v.podla, "chyby": chyby})
        print("%s: obalené strojovo %d (mechanicky %d, tvary podľa počtu %d, f-reťazce %d; Tx %d, Txi %d, Tx_ %d) · na ručnú úpravu %d · neprekladá sa %d"
              " · už obalené %d" % (cesta, v.mech + v.mnozne + v.sablony, v.mech, v.mnozne, v.sablony, v.podla["Tx"], v.podla["Txi"], v.podla["Tx_"],
                                    len(v.rucne), v.neprekladat, v.uz))
        for riadok, text in sorted(v.modul):
            print("   MODUL %s:%d  „%s“ – označené Tx_ (vyhodnotí sa pri importe); preklad doplniť pri použití" % (cesta, riadok, text[:70].replace("\n", "\\n")))
        for riadok, dovod, text in sorted(v.rucne):
            print("   RUČNE %s:%d – %s  „%s“" % (cesta, riadok, dovod, text[:70].replace("\n", "\\n")))
        for c in chyby:
            print("   CHYBA – súbor sa nezapíše: " + c)
        if chyby:
            kod = kod or 1
        elif a.zapis and v.novy != src:
            plna = os.path.join(koren, cesta)
            zaloha = "%s.bak-%s-%s" % (plna, datetime.date.today().strftime("%Y%m%d"), a.zaloha)
            if not os.path.exists(zaloha):
                shutil.copy2(plna, zaloha)
            with open(plna, "w", encoding="utf-8") as f:
                f.write(v.novy)
            print("   zapísané; pôvodný súbor: " + os.path.relpath(zaloha, koren))
        elif not a.zapis and not a.bez_rozdielu:
            for r in difflib.unified_diff(src.split("\n"), v.novy.split("\n"), cesta, cesta + " (po obalení)", lineterm="", n=0):
                print("   " + r[:700])
    if a.json:
        print(json.dumps(suhrn, ensure_ascii=False))
    return kod


if __name__ == "__main__":
    sys.exit(main())
