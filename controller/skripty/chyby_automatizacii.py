#!/usr/bin/env python3
"""chyby_automatizacii.py (27. 11. 2026, pokyn správcu Telegram 8919 + 8920) — ranný sken chýb VŠETKÝCH automatizácií systému.

Len ČÍTA a vypíše príčiny zoskupené podľa automatizácie; nič neopravuje a nič neposiela. Návrh opravy píše centrála
(docs/CLAUDE-SIGNAL.md, časť „Ranný sken chýb automatizácií") a opravu robí až po súhlase správcu.

Zdroje (celý systém, nielen pošta):
  behy     automation_runs kancelárie so stavom error alebo warn (evidencia behov všetkých automatizácií registra)
  úkony    audit_log kancelárie s ok = 0 (neúspešný úkon automatu alebo človeka nad mailom, prípadom, správou)
  služby   jednotky systemd používateľa v stave failed (časovače a služby projektov)

Použitie:
  chyby_automatizacii.py                sken za včerajšok a dnešok doteraz (ranný beh)
  chyby_automatizacii.py --dni 7        sken za posledných 7 dní
  chyby_automatizacii.py --json         výstup ako JSON (pre ďalšie spracovanie)

Príčina = text chyby s číslami nahradenými N a adresami nahradenými …@… (aby sa rovnaká príčina spočítala spolu a von nešli adresy).
Pri každej príčine: koľkokrát v okne, koľkokrát za 30 dní, kedy prvý a posledný raz, či je NOVÁ (pred oknom sa za 30 dní nevyskytla).
Známe príčiny, o ktorých správca rozhodol, že sa nemajú hlásiť: config/chyby-zname.json (zoznam {"vzor": regulárny výraz, "poznamka", "do": "RRRR-MM-DD"}).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nastavenia  # noqa: E402 – cesta k službe je v config/centrala.json (27. 11. 2026, prenos do produktu)
V6 = nastavenia.daj("v6_dir")
ZNAME = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "chyby-zname.json")
OKNO_30 = 30 * 86400
_ADRESA = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SEK = "CAST(strftime('%s', started) AS INTEGER)"


def pricina(text):
    t = _ADRESA.sub("…@…", str(text or "").strip())
    return re.sub(r"\d+", "N", t)[:160] or "(bez textu chyby)"


def zname():
    if not os.path.exists(ZNAME):
        return []
    dnes = time.strftime("%Y-%m-%d")
    return [(re.compile(z["vzor"]), z.get("poznamka", "")) for z in json.load(open(ZNAME, encoding="utf-8"))
            if not z.get("do") or z["do"] >= dnes]


def sken(od, teraz):
    sys.path.insert(0, V6)
    os.chdir(V6)
    from src.store import db
    conn = db.get_conn()
    sk = defaultdict(lambda: {"okno": 0, "d30": 0, "prvy": None, "posledny": None, "pred_oknom": 0})

    def pridaj(kluc, ts):
        g = sk[kluc]
        g["d30"] += 1
        if ts >= od:
            g["okno"] += 1
            g["prvy"] = ts if g["prvy"] is None else min(g["prvy"], ts)
            g["posledny"] = ts if g["posledny"] is None else max(g["posledny"], ts)
        else:
            g["pred_oknom"] += 1
    try:
        nazvy = {r["key"]: r["nazov"] or r["key"] for r in conn.execute("SELECT key, nazov FROM automations")}
        for r in conn.execute(f"SELECT key, status, chyba, vysledok, {_SEK} AS s FROM automation_runs WHERE status IN ('error','warn') AND {_SEK} >= ?",
                              (teraz - OKNO_30,)):
            pridaj(("beh", r["status"], nazvy.get(r["key"], r["key"]), pricina(r["chyba"] or r["vysledok"])), r["s"])
        for r in conn.execute("SELECT actor, action, detail, ts FROM audit_log WHERE ok = 0 AND ts >= ?", (teraz - OKNO_30,)):
            pridaj(("ukon", "error", f"{r['actor']} · {r['action']}", pricina(r["detail"])), r["ts"])
    finally:
        conn.close()
    return sk


def sluzby():
    try:
        r = subprocess.run(["systemctl", "--user", "list-units", "--state=failed", "--plain", "--no-legend"], capture_output=True, text=True, timeout=20)
        return [l.split()[0] for l in r.stdout.splitlines() if l.strip()]
    except Exception as e:
        return [f"(stav služieb sa nepodarilo zistiť: {type(e).__name__})"]


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--dni", type=int, default=None)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    teraz = int(time.time())
    if a.dni:
        od = teraz - a.dni * 86400
    else:                                       # včerajšok od polnoci + dnešok doteraz
        t = time.localtime(teraz)
        od = int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))) - 86400
    vzory = zname()
    riadky = []
    for (druh, stav, kto, text), g in sken(od, teraz).items():
        if not g["okno"]:
            continue
        znama = next((p for v, p in vzory if v.search(f"{kto} {text}")), None)
        riadky.append({"druh": druh, "stav": stav, "kto": kto, "pricina": text, "v_okne": g["okno"], "za_30_dni": g["d30"],
                       "nova": g["pred_oknom"] == 0, "znama": znama,
                       "prvy": time.strftime("%d. %m. %H:%M", time.localtime(g["prvy"])), "posledny": time.strftime("%d. %m. %H:%M", time.localtime(g["posledny"]))})
    riadky.sort(key=lambda r: (r["znama"] is not None, r["stav"] != "error", not r["nova"], -r["v_okne"]))
    zlyhane = sluzby()
    if a.json:
        print(json.dumps({"od": time.strftime("%Y-%m-%d %H:%M", time.localtime(od)), "priciny": riadky, "sluzby_failed": zlyhane}, ensure_ascii=False, indent=1))
        return
    hlasit = [r for r in riadky if r["znama"] is None]
    print(f"Sken chýb automatizácií od {time.strftime('%d. %m. %Y %H:%M', time.localtime(od))}: "
          f"{len(hlasit)} príčin na riešenie ({sum(1 for r in hlasit if r['nova'])} nových), {len(riadky) - len(hlasit)} známych, služby v stave failed: {len(zlyhane)}")
    for r in hlasit:
        print(f"- [{'CHYBA' if r['stav'] == 'error' else 'výhrada'}{' · NOVÁ' if r['nova'] else ''}] {r['kto']}: {r['pricina']}\n"
              f"    {r['v_okne']}× v okne ({r['prvy']} – {r['posledny']}), {r['za_30_dni']}× za 30 dní · zdroj: {'beh automatizácie' if r['druh'] == 'beh' else 'záznam udalostí'}")
    for s in zlyhane:
        print(f"- [SLUŽBA] {s} je v stave failed")
    for r in riadky:
        if r["znama"] is not None:
            print(f"  (známe, nehlási sa: {r['kto']}: {r['pricina'][:70]} – {r['znama']})")


if __name__ == "__main__":
    main()
