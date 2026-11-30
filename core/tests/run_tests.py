#!/usr/bin/env python3
"""run_tests.py – spustenie testov jadra (P1c, 17. 11. 2026).

V pôvodnej inštalácii (existuje tests/fixtures so skutočnými podkladmi) spustí VŠETKY testy – rovnako ako
`python3 -m unittest discover -s tests -p 'test_*.py'`.
V kópii (aj po čistej inštalácii) preskočí testy zo zoznamu tests/bez-instalacie.txt (každý riadok má dôvod):
potrebujú skript susedného projektu, skutočné výpisy, zoznam automatizácií inštalácie alebo ostrú databázu.
Použitie:  python3 tests/run_tests.py [-v]
"""
import os
import sys
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(TESTS)
ZOZNAM = os.path.join(TESTS, "bez-instalacie.txt")


def nacitaj_zoznam():
    """Vráti [(predpona id testu, dôvod)] – riadky „<modul>[.<Trieda>[.<test>]]   # dôvod“."""
    von = []
    if os.path.isfile(ZOZNAM):
        with open(ZOZNAM, encoding="utf-8") as f:
            for riadok in f:
                kod, _, dovod = riadok.partition("#")
                if kod.strip():
                    von.append((kod.strip(), dovod.strip() or "potrebuje nastavenia inštalácie"))
    return von


def oznac(suite, zoznam):
    """Testom zo zoznamu nastaví preskočenie s dôvodom; vráti počet."""
    n = 0
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            n += oznac(t, zoznam)
            continue
        tid = t.id()
        for predpona, dovod in zoznam:
            if tid == predpona or tid.startswith(predpona + "."):
                if tid != predpona:                    # zoznam uvádza celý modul alebo triedu → preskočí sa aj spoločná príprava triedy
                    type(t).__unittest_skip__ = True
                    type(t).__unittest_skip_why__ = "bez inštalácie: " + dovod
                metoda = getattr(t, t._testMethodName, None)
                if metoda is not None:
                    setattr(t, t._testMethodName, unittest.skip("bez inštalácie: " + dovod)(metoda))
                    n += 1
                break
    return n


def docasne_do_pamate(tests=None, base=None):
    """Dočasné dáta testov (tests/_tmp) do pamäte – 17. 11. 2026: testy stoja skoro celý čas na potvrdenom zápise na disk
    (408 testov: v pamäti 14 s, na rýchlom disku 204 s, na platňovom 952 s). tests/_tmp sa stane odkazom do /dev/shm.
    Kedy: v kópii samo (ak priečinok tests/_tmp ešte nie je alebo je prázdny a v pamäti je aspoň 256 MB voľného);
    v pôvodnej inštalácii len na žiadosť OFFICE_TESTS_IN_MEMORY=1 (jej dočasné dáta obsahujú kópie ostrej databázy).
    Vypnutie: OFFICE_TESTS_ON_DISK=1. Vráti text pre výpis alebo None.
    25. 11. 2026 (nález N4 opakovanej skúšky 0.18.11): volá ho aj tests/helpers.py pri načítaní – samostatný
    `python3 -m unittest tests.test_…` v čerstvej kópii preto tiež založí odkaz do pamäte a nie obyčajný priečinok na disku,
    ktorý by potom celej sade vzal pamäť. tests/base = iný koreň (len skúška tests/test_testy_cistota.py)."""
    import shutil
    tests, base = tests or TESTS, base or BASE
    tmp, shm, moj = os.path.join(tests, "_tmp"), "/dev/shm", ciel_pamate(base)
    if os.environ.get("OFFICE_TESTS_ON_DISK") == "1":
        return None
    if os.path.isdir(os.path.join(tests, "fixtures")) and os.environ.get("OFFICE_TESTS_IN_MEMORY") != "1":
        return None
    if not os.path.islink(tmp):
        if not (os.path.isdir(shm) and os.access(shm, os.W_OK)) or shutil.disk_usage(shm).free < 256 * 1024 ** 2:
            return None
        if os.path.isdir(tmp):
            if os.listdir(tmp):
                return None                      # sú v ňom dáta na disku – nič nepresúvam ani nemažem (main to povie)
            try:
                os.rmdir(tmp)
            except OSError:                      # medzitým doň súbežný beh zapísal
                return None
        elif os.path.exists(tmp):
            return None
        try:
            os.symlink(moj, tmp)
        except FileExistsError:                  # súbežný beh ho založil o chvíľu skôr
            if not os.path.islink(tmp):
                return None
    ciel = os.readlink(tmp)
    if not ciel.startswith(shm + "/"):
        return None
    if ciel == moj:
        prevezmi_pamat(tmp, ciel)                   # založí priečinok (po reštarte stroja je pamäť prázdna) a upratanie pri skončení
    os.makedirs(ciel, mode=0o700, exist_ok=True)
    return ciel


def tmp_na_disku(tests=None):
    """Nález N4: tests/_tmp je obyčajný priečinok s dátami (napr. zo staršieho behu) → veta pre výpis, inak None."""
    tests = tests or TESTS
    tmp = os.path.join(tests, "_tmp")
    if os.path.islink(tmp) or not os.path.isdir(tmp) or not os.listdir(tmp) or os.environ.get("OFFICE_TESTS_ON_DISK") == "1":
        return None
    if os.path.isdir(os.path.join(tests, "fixtures")) and os.environ.get("OFFICE_TESTS_IN_MEMORY") != "1":
        return None
    return ("▸ tests/_tmp je priečinok na disku a sú v ňom dáta – nechávam ho tak, testy pobežia na disku (pomalšie). "
            "Ak sú to len staré dočasné dáta testov, zmaž ho a spusti testy znova (dáta pôjdu do pamäte).")


ZNACKA_BEHU = ".beh-pid"     # v priečinku v pamäti: číslo procesu, ktorý ho založil alebo prevzal (25. 11. 2026)
_prevzate = {}


def ciel_pamate(base=None):
    """Priečinok tejto kópie v pamäti: /dev/shm/office-tests-<uid>-<8 znakov sha1 cesty kópie> – iná kópia má iný."""
    import hashlib
    return os.path.join("/dev/shm", "office-tests-%d-%s" % (os.getuid(), hashlib.sha1((base or BASE).encode()).hexdigest()[:8]))


def _zije(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _pid_znacky(ciel):
    try:
        with open(os.path.join(ciel, ZNACKA_BEHU), encoding="ascii") as f:
            return int(f.read().strip() or "0")
    except (OSError, ValueError):
        return None


def prevezmi_pamat(tmp=None, ciel=None):
    """25. 11. 2026: upratanie pamäte aj pri `python3 -m unittest discover` (volá tests/helpers.py pri načítaní) a pri ukončení signálom.
    Len keď tests/_tmp je odkaz presne na priečinok tejto kópie v pamäti (`ciel`). Priečinok, ktorý ešte nie je, tento proces založí;
    existujúci prevezme len so značkou procesu, ktorý už nebeží (beh prerušený napr. príkazom timeout). Priečinok bez značky alebo so
    značkou živého procesu (súbežný beh tej istej kópie) sa nechá tak. Prevzatý priečinok sa pri skončení procesu zmaže aj s odkazom
    (uprac_pamat) – ak je v ňom stále značka tohto procesu. → cieľ | None."""
    import atexit
    import signal
    tmp, ciel = tmp or os.path.join(TESTS, "_tmp"), ciel or ciel_pamate()
    if not (os.path.islink(tmp) and os.readlink(tmp) == ciel and ciel.startswith("/dev/shm/office-tests-")):
        return None
    if _prevzate.get(ciel):
        return ciel
    try:
        os.mkdir(ciel, 0o700)
    except FileExistsError:
        pid = _pid_znacky(ciel)
        if pid is None or (pid != os.getpid() and _zije(pid)):
            return None
    except OSError:
        return None
    with open(os.path.join(ciel, ZNACKA_BEHU), "w", encoding="ascii") as f:
        f.write(str(os.getpid()))
    _prevzate[ciel] = True

    def upratanie():
        if _pid_znacky(ciel) == os.getpid():
            uprac_pamat(ciel, tmp)
    atexit.register(upratanie)
    try:   # ukončenie signálom (timeout, kill) atexit nespustí: obsluha uprace a skončí kódom 128 + signál
        import threading
        if threading.current_thread() is threading.main_thread() and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL:
            def pri_signale(cislo, _ramec):
                upratanie()
                os._exit(128 + cislo)
            signal.signal(signal.SIGTERM, pri_signale)
    except (ValueError, OSError):
        pass
    return ciel


def uprac_pamat(ciel, tmp=None):
    """20. 11. 2026: po behu zmaže dočasné dáta testov z pamäte (desiatky MB – na malom stroji idú z pamäte služby) aj odkaz
    tests/_tmp, ktorý na ne ukazuje. Maže len priečinok /dev/shm/office-tests-…, na ktorý odkaz naozaj ukazuje; dáta na disku
    (pôvodná inštalácia) nikdy. Pri ďalšom behu sa priečinok aj odkaz založia znova. Vráti True, ak sa mazalo."""
    import shutil
    tmp = tmp or os.path.join(TESTS, "_tmp")
    if not (os.path.islink(tmp) and os.readlink(tmp) == ciel and ciel.startswith("/dev/shm/office-tests-")):
        return False
    shutil.rmtree(ciel, ignore_errors=True)
    os.remove(tmp)
    return True


def main():
    sys.path.insert(0, BASE)
    pamat = docasne_do_pamate()
    if pamat:
        print(f"▸ dočasné dáta testov sú v pamäti ({pamat})")
    elif tmp_na_disku():
        print(tmp_na_disku())
    suite = unittest.defaultTestLoader.discover(TESTS, pattern="test_*.py", top_level_dir=TESTS)
    if not os.path.isdir(os.path.join(TESTS, "fixtures")):   # skutočné podklady testov má len pôvodná inštalácia (nie nastavenia – tie vzniknú aj pri čistej inštalácii)
        n = oznac(suite, nacitaj_zoznam())
        print(f"▸ čerstvá kópia bez nastavení inštalácie – preskakujem {n} testov (tests/bez-instalacie.txt)")
    vysl = unittest.TextTestRunner(verbosity=2 if "-v" in sys.argv else 1).run(suite)
    if pamat and uprac_pamat(pamat):
        print("▸ dočasné dáta testov z pamäte zmazané")
    return 0 if vysl.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
