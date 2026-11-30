#!/usr/bin/env python3
"""straz_centraly.py – strážca centrály a limitov MIMO Clauda (19. 11. 2026, pokyn správcu TG, 6972, 6976).

Spúšťa ho časovač systému každých 10 minút (nie Claude). Číta súbor data/limit-stav.json, ktorý po každej dokončenej časti práce prepisuje stavový riadok
centrály (skripty/stav_limitu_statusline.py), a posiela správcovi upozornenia na Telegram cez tg_ask.py:

  1. LIMIT: 5-hodinový alebo 7-dňový limit prekročil prah (predvolene 80, 90, 95 %) → upozornenie, každý prah raz za okno limitu.
     Pri najvyššom prahu zapíše súbor data/limit-stop.json – centrála ho pred každou dlhou prácou číta a NEPOKRAČUJE bez súhlasu
     (zastavenie, odovzdávka, otázka správcovi). Súbor zmizne, keď percentá klesnú pod najnižší prah (okno sa obnovilo).
  2. OBNOVA: okno limitu, ktoré bolo nad najvyšším prahom, sa obnovilo → upozornenie „limit je znova voľný".
  3. CENTRÁLA NEBEŽÍ: okno tmux „centrala" s programom Claude neexistuje → upozornenie raz; po návrate „znova beží".
     (Zaseknutú alebo čakajúcu centrálu takto nespozná – stavový riadok sa zapisuje len po práci, nie podľa hodín.)
Nič iné nerobí: nespúšťa Clauda, nič nemení v nastaveniach, nečíta správy. Stav si pamätá v data/straz-centraly.json.

  python3 straz_centraly.py            jeden beh (pre časovač)
  python3 straz_centraly.py --sucho    nič neposiela, len vypíše, čo by poslal
"""
import json
import os
import subprocess
import sys
import time

TU = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(TU), "data")
STAV, PAMAT, STOP = (os.path.join(DATA, n) for n in ("limit-stav.json", "straz-centraly.json", "limit-stop.json"))
PRAHY = (80, 90, 95)      # percentá, pri ktorých príde upozornenie; posledný = zastaviť prácu
OKNA = (("limit_5h", "5-hodinový limit"), ("limit_7d", "7-dňový limit"))
SUCHO = "--sucho" in sys.argv
PAMAT_UPRAC, PAMAT_HLAS = 60, 80     # % zaplnenia /tmp alebo /dev/shm: upratať hneď / napísať správcovi
SLEDOVANIA = {"auto_watch.py": "signály z kancelárie", "hlas_watch.py": "frontu hlasovej asistentky"}


def nacitaj(cesta, nahrada):
    try:
        return json.load(open(cesta, encoding="utf-8"))
    except Exception:
        return nahrada


def zapis(cesta, obsah):
    tmp = cesta + ".tmp"
    json.dump(obsah, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, cesta)


def posli(text):
    print("→", text.replace("\n", " | "))
    if SUCHO:
        return
    subor = os.path.join(DATA, ".straz-centraly.sprava")
    open(subor, "w", encoding="utf-8").write(text)
    subprocess.run([sys.executable, os.path.join(TU, "tg_ask.py"), "@" + subor, "--no-open"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)


def cas(epocha):
    return time.strftime("%d. %m. %H:%M", time.localtime(epocha)) if epocha else "neznámy čas"


def uprac_stav(*argumenty):
    """Spustí uprac_pamat.py s argumentmi; s --stav vráti jeho JSON, inak None."""
    try:
        r = subprocess.run([sys.executable, os.path.join(TU, "uprac_pamat.py"), *argumenty], capture_output=True, text=True, timeout=300)
        return json.loads(r.stdout) if "--stav" in argumenty else None
    except Exception:
        return None


def sledovania_bezia():
    """Ktoré sledovania centrály bežia (podľa príkazového riadku procesov tohto účtu)."""
    najdene = set()
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            prikaz = open("/proc/%s/cmdline" % pid, "rb").read().decode("utf-8", "replace")
        except OSError:
            continue
        for meno in SLEDOVANIA:
            if meno in prikaz:
                najdene.add(meno)
    return najdene


def najvacsie(korene=("/tmp", "/dev/shm"), kolko=3):
    """Najväčšie priečinky tohto účtu v pamäti (do druhej úrovne) – do správy pre správcu."""
    velkosti = []
    for koren in korene:
        try:
            r = subprocess.run(["du", "-x", "-m", "--max-depth=3", koren], capture_output=True, text=True, timeout=60)
        except Exception:
            continue
        for riadok in r.stdout.splitlines():
            mb, _, cesta = riadok.partition("\t")
            if mb.isdigit() and cesta.count("/") >= koren.count("/") + 2:
                velkosti.append((int(mb), cesta))
    velkosti.sort(reverse=True)
    von, videne = [], []
    for mb, cesta in velkosti:                                  # nevypisovať priečinok aj jeho rodiča
        if any(cesta.startswith(v + "/") or v.startswith(cesta + "/") for v in videne):
            continue
        videne.append(cesta)
        von.append("%s – %d MB" % (cesta, mb))
        if len(von) >= kolko:
            break
    return von


def pamat_stroja(pamat, teraz, centrala_bezi):
    """5. pamäť stroja (25. 11. 2026, TG, 8421): /tmp a /dev/shm ležia v pamäti. Raz za hodinu upratať (uprac_pamat.py), pri zaplnení
    nad PAMAT_UPRAC % hneď; ak ani potom neklesne pod PAMAT_HLAS % (alebo je odkladací priestor nad ním), jedna správa správcovi
    najviac raz za 6 hodín a nie v noci. 6. sledovania centrály nebežia dlhšie ako 30 minút, hoci centrála beží → jedna správa."""
    p = pamat.setdefault("pamat", {})
    s = uprac_stav("--stav")
    if s is not None:
        plne = max(s.get("tmp", 0), s.get("shm", 0))
        if not SUCHO and (plne >= PAMAT_UPRAC or teraz - p.get("upratane", 0) >= 3600):
            uprac_stav()
            p["upratane"] = teraz
            s = uprac_stav("--stav") or s
            plne = max(s.get("tmp", 0), s.get("shm", 0))
        print(f"pamäť: /tmp {s.get('tmp')} %, /dev/shm {s.get('shm')} %, odkladací priestor {s.get('swap')} %, dostupných {s.get('dostupna_mb')} MB")
        hodina = time.localtime(teraz).tm_hour
        if (plne >= PAMAT_HLAS or s.get("swap", 0) >= PAMAT_HLAS) and teraz - p.get("hlasene", 0) >= 6 * 3600 and 7 <= hodina < 22:
            p["hlasene"] = teraz
            posli("⚠️ Pamäť počítača sa plní aj po upratovaní\n"
                  f"• dočasný priečinok {s.get('tmp'):.0f} %, pamäť testov {s.get('shm'):.0f} %, odkladací priestor {s.get('swap'):.0f} %\n"
                  f"• dostupná pamäť {s.get('dostupna_mb')} MB\n"
                  "Najviac zaberá:\n" + "\n".join("• " + r for r in najvacsie()))
    if centrala_bezi:
        chyba = [SLEDOVANIA[m] for m in SLEDOVANIA if m not in sledovania_bezia()]
        if not chyba:
            p.pop("sledovania_od", None)
            if p.pop("sledovania_hlasene", None):
                posli("✅ Sledovania centrály znova bežia.")
        else:
            od = p.setdefault("sledovania_od", teraz)
            if teraz - od >= 1800 and not p.get("sledovania_hlasene"):
                p["sledovania_hlasene"] = teraz
                posli("⚠️ Centrála beží, ale už 30 minút nesleduje: " + ", ".join(chyba)
                      + ". Napíš jej čokoľvek – pri najbližšej správe ich spustí znova.")


def main():
    teraz = int(time.time())
    pamat = nacitaj(PAMAT, {})
    stav = nacitaj(STAV, None)
    # 3. beží centrála? (stavový riadok sa zapisuje len po práci centrály, preto sa nedá súdiť podľa veku súboru – pozerám proces)
    bezi = subprocess.run(["tmux", "has-session", "-t", "centrala"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    if bezi:
        okno = subprocess.run(["tmux", "list-panes", "-t", "centrala", "-F", "#{pane_dead} #{pane_current_command}"],
                              capture_output=True, text=True).stdout.strip().splitlines()
        bezi = any(r.startswith("0 ") and "claude" in r for r in okno)
    if not bezi:
        if not pamat.get("ticho_hlasene"):
            posli("⚠️ Centrála NEBEŽÍ: okno „centrala“ s programom Claude neexistuje. Spusti ju znova (služba claude-telegram) alebo skontroluj počítač.")
            pamat["ticho_hlasene"] = teraz
    elif pamat.pop("ticho_hlasene", None):
        posli("✅ Centrála znova beží.")

    pamat_stroja(pamat, teraz, bezi)

    if stav is None:
        print("súbor so stavom limitov ešte neexistuje (stavový riadok centrály nie je zapnutý) – limity nestrážim")
        if not SUCHO:
            zapis(PAMAT, pamat)
        return

    # 1. a 2. limity
    stop = {}
    for kluc, nazov in OKNA:
        o = stav.get(kluc) or {}
        p, obnova = o.get("percent"), o.get("obnova")
        zap = pamat.setdefault(kluc, {"obnova": None, "hlasene": []})
        if p is None:
            continue
        if obnova != zap.get("obnova"):                       # nové okno limitu
            if zap.get("hlasene") and max(zap["hlasene"]) >= PRAHY[-1] and p < PRAHY[0]:
                posli(f"🔔 {nazov} je znova voľný ({p:.0f} % minutých). Ak centrála beží na nižšom modeli alebo stojí, "
                      "môže pokračovať – opýta sa ťa.")
            zap.update(obnova=obnova, hlasene=[])
        nove = [prah for prah in PRAHY if p >= prah and prah not in zap["hlasene"]]
        if nove:                                              # pri skoku cez viac prahov len jedno upozornenie – najvyšší prah
            zap["hlasene"] += nove
            prah = nove[-1]
            koniec = " Centrála teraz NEPOKRAČUJE v dlhej práci bez tvojho súhlasu." if prah == PRAHY[-1] else ""
            posli(f"{'🛑' if prah == PRAHY[-1] else '⚠️'} {nazov}: minutých {p:.0f} % (prah {prah} %). Obnoví sa {cas(obnova)}.{koniec}")
        if p >= PRAHY[-1]:
            stop[kluc] = {"percent": p, "obnova": obnova, "obnova_text": cas(obnova)}
    # 4. zaplnenie kontextu centrály (údaj zo stavového riadku): upozornenie pri 75 a 90 %, každý prah raz, kým kontext neklesne pod 60 %
    k = stav.get("kontext_percent")
    if isinstance(k, (int, float)):
        hl = pamat.setdefault("kontext_hlasene", [])
        if k < 60:
            hl.clear()
        nove = [prah for prah in (75, 90) if k >= prah and prah not in hl]
        if nove:
            hl += nove
            posli(f"📋 Kontext centrály je na {k:.0f} % (prah {nove[-1]} %). "
                  + ("Treba čo najskôr /compact alebo reštart centrály – odovzdávku má centrála uložiť." if nove[-1] >= 90
                     else "Centrála má uložiť odovzdávku; /compact, keď sa ti hodí."))
    if not SUCHO:
        if stop:
            zapis(STOP, {"zapisane": teraz, "dovod": stop})
        elif os.path.exists(STOP):
            os.remove(STOP)
        zapis(PAMAT, pamat)
    print(f"stav z {stav.get('zapisane_text')}: 5 h {(stav.get('limit_5h') or {}).get('percent')} %, "
          f"7 dní {(stav.get('limit_7d') or {}).get('percent')} %, stop: {'áno' if stop else 'nie'}")


if __name__ == "__main__":
    main()
