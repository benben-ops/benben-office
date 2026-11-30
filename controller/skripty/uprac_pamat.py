#!/usr/bin/env python3
"""uprac_pamat.py – uvoľňovanie pamäte po práci centrály a testov (25. 11. 2026, pokyn správcu TG, schválené TG).

Na tomto stroji ležia /tmp aj /dev/shm v pamäti. Skript maže LEN súbory tohto účtu, LEN podľa pravidiel nižšie a NIKDY nič,
v čom má bežiaci proces otvorený súbor alebo pracovný priečinok. Vek priečinka = najnovšia zmena v ňom (do hĺbky HLBKA).
Návrh a dôvody: docs/centrala/navrh-automaticke-uvolnovanie-pamate-v1-2026-11-25.md.

  python3 uprac_pamat.py            upratať podľa pravidiel
  python3 uprac_pamat.py --sucho    nič nemazať, len vypísať, čo by zmazal
  python3 uprac_pamat.py --stav     vypísať zaplnenie /tmp, /dev/shm a odkladacieho priestoru (JSON)

Spúšťa ho strážca centrály (straz_centraly.py): raz za hodinu a hneď, keď zaplnenie prekročí prah.
"""
import glob
import json
import os
import shutil
import sys
import time

TU = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(TU), "data")
LOG = os.path.join(DATA, "uprac-pamat.log")
LOG_RIADKOV = 200
UID = os.getuid()
DOMOV = os.path.expanduser("~")
HOD, DEN = 3600, 86400
HLBKA = 3

# (popis, vzor cesty, lehota v sekundách, druh: "priecinok" | "subor")
PRAVIDLA = (
    ("zvyšky testov", "/dev/shm/office-tests-%d-*" % UID, 6 * HOD, "priecinok"),
    ("profil skúšobného prehliadača", "/tmp/puppeteer_dev_chrome_profile-*", 6 * HOD, "priecinok"),
    ("zvyšky testov kvízu", "/tmp/kviz-test-*", 6 * HOD, "priecinok"),
    ("pracovný priečinok skončenej relácie", "/tmp/claude-%d/*/*" % UID, 2 * DEN, "priecinok"),
    ("pracovná kópia", os.path.join(DOMOV, "Claude/work_dir/.pracovne/*"), 7 * DEN, "priecinok"),
    ("hlasová odpoveď centrály", "/tmp/claude-%d/*/*/scratchpad/hlas/odpoved-*.ogg" % UID, 1 * DEN, "subor"),
    ("prijatá príloha z Telegramu", os.path.join(DOMOV, ".claude/channels/telegram/inbox/*"), 30 * DEN, "subor"),
)


def pouzivane():
    """Cesty, ktoré majú bežiace procesy tohto účtu otvorené (súbory a pracovné priečinky)."""
    cesty = set()
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        zaklad = "/proc/" + pid
        try:
            if os.stat(zaklad).st_uid != UID:
                continue
            cesty.add(os.readlink(zaklad + "/cwd"))
            for fd in os.listdir(zaklad + "/fd"):
                try:
                    cesty.add(os.readlink(zaklad + "/fd/" + fd))
                except OSError:
                    pass
        except OSError:
            continue
    return {c for c in cesty if c.startswith("/")}


def najnovsia_zmena(cesta):
    naj = os.lstat(cesta).st_mtime
    if not os.path.isdir(cesta) or os.path.islink(cesta):
        return naj
    zaklad_hlbka = cesta.rstrip("/").count("/")
    for koren, priecinky, subory in os.walk(cesta):
        if koren.count("/") - zaklad_hlbka >= HLBKA:
            priecinky[:] = []
        for meno in priecinky + subory:
            try:
                naj = max(naj, os.lstat(os.path.join(koren, meno)).st_mtime)
            except OSError:
                pass
    return naj


def velkost(cesta):
    if not os.path.isdir(cesta) or os.path.islink(cesta):
        try:
            return os.lstat(cesta).st_size
        except OSError:
            return 0
    spolu = 0
    for koren, _, subory in os.walk(cesta):
        for meno in subory:
            try:
                spolu += os.lstat(os.path.join(koren, meno)).st_size
            except OSError:
                pass
    return spolu


def stav():
    von = {}
    for meno, cesta in (("tmp", "/tmp"), ("shm", "/dev/shm")):
        u = shutil.disk_usage(cesta)
        von[meno] = round(100.0 * u.used / u.total, 1) if u.total else 0.0
    mem = {}
    for riadok in open("/proc/meminfo"):
        k, _, v = riadok.partition(":")
        mem[k] = int(v.split()[0])
    celk = mem.get("SwapTotal", 0)
    von["swap"] = round(100.0 * (celk - mem.get("SwapFree", 0)) / celk, 1) if celk else 0.0
    von["dostupna_mb"] = mem.get("MemAvailable", 0) // 1024
    return von


def uprac(sucho=False):
    teraz = time.time()
    otvorene = pouzivane()
    zmazane, uvolnene, preskocene = [], 0, []
    for popis, vzor, lehota, druh in PRAVIDLA:
        for cesta in sorted(glob.glob(vzor)):
            try:
                st = os.lstat(cesta)
                if st.st_uid != UID or os.path.islink(cesta):
                    continue
                je_priecinok = os.path.isdir(cesta)
                if (druh == "priecinok") != je_priecinok:
                    continue
                if teraz - najnovsia_zmena(cesta) < lehota:
                    continue
                pref = cesta.rstrip("/") + "/"
                if any(c == cesta or c.startswith(pref) for c in otvorene):
                    preskocene.append(cesta)
                    continue
                kolko = velkost(cesta)
                if not sucho:
                    if je_priecinok:
                        shutil.rmtree(cesta, ignore_errors=True)
                    else:
                        os.remove(cesta)
                    if os.path.lexists(cesta):
                        preskocene.append(cesta)
                        continue
                zmazane.append((popis, cesta, kolko))
                uvolnene += kolko
            except OSError:
                continue
    return zmazane, uvolnene, preskocene


def zapis_log(riadok):
    os.makedirs(DATA, exist_ok=True)
    try:
        riadky = open(LOG, encoding="utf-8").read().splitlines()
    except OSError:
        riadky = []
    riadky.append(riadok)
    tmp = LOG + ".tmp"
    open(tmp, "w", encoding="utf-8").write("\n".join(riadky[-LOG_RIADKOV:]) + "\n")
    os.replace(tmp, LOG)


def main():
    if "--stav" in sys.argv:
        print(json.dumps(stav(), ensure_ascii=False))
        return
    sucho = "--sucho" in sys.argv
    pred = stav()
    zmazane, uvolnene, preskocene = uprac(sucho)
    po = stav()
    for popis, cesta, kolko in zmazane:
        print("%s %s: %s (%.1f MB)" % ("zmazal by som" if sucho else "zmazané", popis, cesta, kolko / 1e6))
    for cesta in preskocene:
        print("preskočené (používa sa alebo sa nedá zmazať): " + cesta)
    suhrn = "%s položiek %d, uvoľnené %.1f MB, /tmp %s → %s %%, /dev/shm %s → %s %%, odkladací priestor %s %%" % (
        "skúška:" if sucho else "upratané:", len(zmazane), uvolnene / 1e6, pred["tmp"], po["tmp"], pred["shm"], po["shm"], po["swap"])
    print(suhrn)
    if not sucho and zmazane:
        zapis_log(time.strftime("%Y-%m-%d %H:%M ") + suhrn + " | " + "; ".join(os.path.basename(c) for _, c, _ in zmazane[:12]))


if __name__ == "__main__":
    main()
