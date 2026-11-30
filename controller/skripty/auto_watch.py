#!/usr/bin/env python3
"""Sledovanie auto signálov služby office-core pre centrálu (režim AUTO, 5. 10. 2026).
Prečo: upozornenie „🤖 Auto: <prípad>" posiela služba ako správu bota — Telegram plugin centrály vidí len správy usera,
takže signál by sa k Claude nedostal. Tento skript číta (len čítanie) nastavenia `cases.auto_pending.<prípad>` v DB služby
a vypíše riadok pri každom novom signáli: `AUTO <prípad> ts=…`, `PRESKUMAT <prípad> ts=…`, `SIGNAL <slug> <rutina> ts=…`
(rutina projektu: nastavenie `signal.<slug>.<rutina>`, v1.1), chyba sledovania `ERR …`. Centrála ho spúšťa na pozadí
s `--once` (skončí po prvej udalosti, v1.2) a po riadku koná podľa protokolu signálov (docs/CLAUDE-SIGNAL.md); bez `--once`
beží, kým ho neukončí ten, kto ho spustil (každý riadok = udalosť).
Použitie: auto_watch.py [interval_s] [--once] | --odloz <DRUH> <kľúč> <ts> [minúty] | --odlozene — odklad visiaceho znamenia (v1.3, popis nižšie).
v1.4 (24. 11. 2026): výpisy pre človeka (odklady, použitie, chyby) v jazyku inštalácie – OFFICE_LANG → ui.language
v <v6_dir>/config/local-defaults.json → sk; riadky AUTO / PRESKUMAT / SIGNAL / ERR a ich tvar sa nemenia. Súbor odkladov má práva 600."""
import json
import os
import sqlite3
import sys
import time

# v1.2 (28. 10. 2026, úspora limitu modelu): `--once` = skript skončí hneď po vypísaní prvej udalosti
# (AUTO / PRESKUMAT / SIGNAL). Centrála ho tak spúšťa ako úlohu na pozadí (Bash run_in_background) namiesto Monitora,
# ktorý vynucoval odpoveď centrály každých 30 min naprázdno (25 % spotreby). Bez `--once` správanie nezmenené.
ONCE = "--once" in sys.argv
emitted = False


def emit(line):
    global emitted
    print(line, flush=True)
    emitted = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nastavenia  # noqa: E402 – cesty a predvolené hodnoty sú v config/centrala.json (17. 11. 2026)
DB = os.path.join(nastavenia.daj("v6_dir"), "data", "emailtasks.db")


def _jazyk():
    """v1.4: jazyk výpisov pre človeka rovnako ako skripty balíka centrály: OFFICE_LANG → ui.language inštalácie → sk."""
    kod = (os.environ.get("OFFICE_LANG") or "").strip().lower()
    if kod not in ("sk", "en"):
        try:
            with open(os.path.join(nastavenia.daj("v6_dir"), "config", "local-defaults.json"), encoding="utf-8") as f:
                kod = str(json.load(f).get("ui.language") or "").strip().lower()
        except Exception:  # noqa: BLE001 – chýbajúci alebo nečitateľný súbor = slovenčina (predvolený jazyk produktu)
            kod = ""
    return kod if kod in ("sk", "en") else "sk"


EN = _jazyk() == "en"


def t(sk, en):
    """Text výpisu v jazyku inštalácie; slovenské znenie je presne pôvodné."""
    return en if EN else sk


PREFIX ="cases.auto_pending."
PREFIX2 = "cases.preskumat_pending."   # F11: 🔎 z office.local (vypisuje sa aj pri štarte — čakajúci signál sa nesmie stratiť)
PREFIX3 = "signal."                     # v1.1: rutiny projektov `signal.<slug>.<rutina>` = ts (riadenie projektov v2, F1 krok 7)

# v1.3 (18. 11. 2026, krok 2 plánu Centrala/docs/plan-implementacie-v1): ODKLAD znamenia. Čakajúce znamenie sa pri štarte vypisuje vždy
# (zámer z 12. 10. – nesmie sa stratiť), a preto ho `--once` vypísal pri KAŽDOM spustení, kým viselo (odoslanie zamietnuté povolením,
# čaká sa na správcu) → centrála musela sledovanie vypnúť a nevidela iné osoby. Odklad: `auto_watch.py --odloz <DRUH> <kľúč> <ts> [minúty]`
# (DRUH = AUTO | PRESKUMAT | SIGNAL; kľúč = prípad, pri SIGNAL `<slug>.<rutina>`; ts = hodnota z vypísaného riadku; predvolene ODKLAD_MIN)
# zapíše odklad do súboru stavu; sledovanie znamenie s TÝM ISTÝM ts počas odkladu nevypíše, po uplynutí alebo pri novom ts áno.
# `--odlozene` vypíše platné odklady. Bez odkladu sa správanie nemení. Do DB služby sa nič nezapisuje.
STAV = os.environ.get("AUTO_WATCH_STAV") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs", "auto_watch_odlozene.json")
DRUHY = ("AUTO", "PRESKUMAT", "SIGNAL")
ODKLAD_MIN = 30            # predvolená dĺžka odkladu v minútach
ODKLAD_MAX_MIN = 1440      # najdlhší odklad (1 deň)
STAV_MAX = 200             # najviac záznamov v súbore stavu
STAV_DNI = 7               # záznam starší než toľko dní sa pri zápise zahodí
_stav_chyba = [False]


def nacitaj_odklady():
    """Záznamy zo súboru stavu [{druh, kluc, ts, do, zapisane}]; súbor ešte nevznikol → []. Nečitateľný súbor = výnimka (rieši volajúci)."""
    if not os.path.exists(STAV):
        return []
    with open(STAV, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list) or not all(isinstance(z, dict) and {"druh", "kluc", "ts", "do", "zapisane"} <= set(z) for z in data):
        raise ValueError(t("súbor stavu nemá očakávaný tvar", "the state file does not have the expected form"))
    return data


def platne_odklady():
    """Pre sledovanie: množina (druh, kľúč, ts), ktorých odklad ešte beží. Nečitateľný súbor = žiadny odklad + jeden riadok ERR
    (znamenie sa radšej vypíše, než aby sa stratilo); riadok ERR beh `--once` neukončuje."""
    try:
        now = time.time()
        return {(z["druh"], z["kluc"], str(z["ts"])) for z in nacitaj_odklady() if float(z["do"]) > now}
    except Exception as e:  # noqa: BLE001
        if not _stav_chyba[0]:
            print("ERR " + t(f"odklady sa nedajú načítať ({STAV})", f"the postponements cannot be read ({STAV})") + f": {type(e).__name__}: {e}", flush=True)
            _stav_chyba[0] = True
        return set()


def odloz(argv):
    if len(argv) not in (3, 4) or argv[0] not in DRUHY:
        sys.exit(t("použitie: auto_watch.py --odloz <AUTO|PRESKUMAT|SIGNAL> <kľúč> <ts> [minúty]   (pri SIGNAL kľúč = <slug>.<rutina>)",
                   "usage: auto_watch.py --odloz <AUTO|PRESKUMAT|SIGNAL> <key> <ts> [minutes]   (for SIGNAL key = <slug>.<routine>)"))
    druh, kluc, ts = argv[0], argv[1].strip().lower() if argv[0] != "SIGNAL" else argv[1].strip(), argv[2].strip()
    ts = ts[3:] if ts.startswith("ts=") else ts
    try:
        minuty = int(argv[3]) if len(argv) == 4 else ODKLAD_MIN
    except ValueError:
        sys.exit(t("minúty musia byť celé číslo", "minutes must be a whole number"))
    if not kluc or not ts or not 1 <= minuty <= ODKLAD_MAX_MIN:
        sys.exit(t(f"kľúč a ts nesmú byť prázdne, minúty 1 až {ODKLAD_MAX_MIN}", f"key and ts must not be empty, minutes 1 to {ODKLAD_MAX_MIN}"))
    try:
        zaznamy = nacitaj_odklady()
    except Exception as e:  # noqa: BLE001 – poškodený súbor sa neprepisuje naslepo
        sys.exit(t(f"súbor stavu {STAV} sa nedá načítať ({type(e).__name__}: {e}) – oprav ho alebo zmaž a skús znova",
                   f"the state file {STAV} cannot be read ({type(e).__name__}: {e}) – fix it or delete it and try again"))
    now = int(time.time())
    zaznamy = [z for z in zaznamy if (z["druh"], z["kluc"]) != (druh, kluc) and now - float(z["zapisane"]) <= STAV_DNI * 86400]
    zaznamy.append({"druh": druh, "kluc": kluc, "ts": ts, "do": now + minuty * 60, "zapisane": now})
    zaznamy = sorted(zaznamy, key=lambda z: float(z["zapisane"]))[-STAV_MAX:]
    os.makedirs(os.path.dirname(STAV), exist_ok=True)
    tmp = STAV + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(zaznamy, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)   # v1.4: súbor stavu číta len tento účet (priečinok logs/ je 700, súbor bol 644)
    os.replace(tmp, STAV)
    do = time.strftime('%H:%M', time.localtime(now + minuty * 60))
    print(t(f"odložené {druh} {kluc} ts={ts} do {do} ({minuty} min)", f"postponed {druh} {kluc} ts={ts} until {do} ({minuty} min)"))


def vypis_odlozene():
    try:
        zaznamy = nacitaj_odklady()
    except Exception as e:  # noqa: BLE001
        sys.exit(t(f"súbor stavu {STAV} sa nedá načítať ({type(e).__name__}: {e})", f"the state file {STAV} cannot be read ({type(e).__name__}: {e})"))
    now = time.time()
    platne = [z for z in zaznamy if float(z["do"]) > now]
    for z in platne:
        do, zost = time.strftime('%d.%m. %H:%M', time.localtime(float(z['do']))), int((float(z['do']) - now) // 60) + 1
        print(t(f"{z['druh']} {z['kluc']} ts={z['ts']} do {do} (ešte {zost} min)", f"{z['druh']} {z['kluc']} ts={z['ts']} until {do} ({zost} min left)"))
    print(t(f"platných odkladov: {len(platne)} (záznamov v súbore: {len(zaznamy)})", f"valid postponements: {len(platne)} (records in the file: {len(zaznamy)})"))


if "--odloz" in sys.argv:
    odloz(sys.argv[sys.argv.index("--odloz") + 1:])
    sys.exit(0)
if "--odlozene" in sys.argv:
    vypis_odlozene()
    sys.exit(0)
if "--help" in sys.argv or "-h" in sys.argv:
    print(t("použitie: auto_watch.py [sekundy] [--once] | --odloz <AUTO|PRESKUMAT|SIGNAL> <kľúč> <ts> [minúty] | --odlozene\n"
            "Sleduje signály služby a vypíše riadok AUTO / PRESKUMAT / SIGNAL / ERR; s --once skončí po prvej udalosti.",
            "usage: auto_watch.py [seconds] [--once] | --odloz <AUTO|PRESKUMAT|SIGNAL> <key> <ts> [minutes] | --odlozene\n"
            "Watches the signals of the service and prints a line AUTO / PRESKUMAT / SIGNAL / ERR; with --once it ends after the first event."))
    sys.exit(0)
nezname = [a for a in sys.argv[1:] if a.startswith("-") and a not in ("--once",)]
if nezname:
    sys.exit(t("neznáma voľba: " + " ".join(nezname) + " (auto_watch.py --help)", "unknown option: " + " ".join(nezname) + " (auto_watch.py --help)"))
try:
    interval = int(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else 60
except ValueError:
    sys.exit(t("prvý argument má byť počet sekúnd (auto_watch.py --help)", "the first argument must be a number of seconds (auto_watch.py --help)"))
seen = {}
seen2 = {}
seen3 = {}
first = True
while True:
    try:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        rows = c.execute("SELECT key, value FROM settings WHERE key LIKE ? AND user_id=1", (PREFIX + "%",)).fetchall()
        c.close()
        cur = {k[len(PREFIX):]: v for k, v in rows if (v or "").strip()}
        odlozene = platne_odklady()   # v1.3: odložené znamenie sa nevypíše ani nezapamätá → po uplynutí odkladu sa vypíše znova
        for cid, ts in cur.items():
            # 12. 10. 2026 19:05: čakajúci signál sa vypisuje AJ pri štarte (predtým „not first" → signál z 18:53 pre Damia sa stratil,
            # lebo prišiel tesne pred expiráciou Monitora a nový beh ho považoval za videný). Pending sa maže až po odpovedi, takže
            # signál pri štarte = naozaj nevybavený. Interval: centrála spúšťa s 10 s (Damius – odpovede do ~30 s).
            if ("AUTO", cid, str(ts)) in odlozene:
                seen.pop(cid, None)
                continue
            if seen.get(cid) != ts:
                emit(f"AUTO {cid} ts={ts}")
            seen[cid] = ts
        for cid in list(seen):
            if cid not in cur:
                seen.pop(cid)
        # 12. 10. 2026 (F11): tlačidlo „🔎 Preskúmať" v office.local (Prípady / Správy) → cases.preskumat_pending.<prípad> = ts.
        # Riadok PRESKUMAT = centrála koná ako pri 🔎 z Telegramu (bežný režim, zápisy po „ok") a nastavenie vymaže (preskumat_clear).
        c2 = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        rows2 = c2.execute("SELECT key, value FROM settings WHERE key LIKE ? AND user_id=1", (PREFIX2 + "%",)).fetchall()
        c2.close()
        cur2 = {k[len(PREFIX2):]: v for k, v in rows2 if (v or "").strip()}
        for cid, ts in cur2.items():
            if ("PRESKUMAT", cid, str(ts)) in odlozene:
                seen2.pop(cid, None)
                continue
            if seen2.get(cid) != ts:
                emit(f"PRESKUMAT {cid} ts={ts}")
            seen2[cid] = ts
        for cid in list(seen2):
            if cid not in cur2:
                seen2.pop(cid)
        # v1.1 (24. 10. 2026): rutiny projektov — systemd user timer / skript zapíše cez office-control/scripts/signal.py
        # nastavenie `signal.<slug>.<rutina>` = ts; riadok SIGNAL = centrála deleguje agentovi projektu (register projekty.json,
        # DELEGACIA-SABLONA-v2) a po spracovaní signál vymaže (`signal.py <slug> <rutina> --clear`). Rovnaká logika ako PRESKUMAT.
        c3 = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        rows3 = c3.execute("SELECT key, value FROM settings WHERE key LIKE ? AND user_id=1", (PREFIX3 + "%",)).fetchall()
        c3.close()
        # 9. 11. 2026 (A2 AUTOMATIZÁCIA): `signal.payload.<slug>.<rutina>` = JSON dáta k signálu (mail_rules webshop.gsc/ads), nie signál → preskočiť
        cur3 = {k[len(PREFIX3):]: v for k, v in rows3 if (v or "").strip() and not k[len(PREFIX3):].startswith("payload.")}
        for key, ts in cur3.items():
            if ("SIGNAL", key, str(ts)) in odlozene:
                seen3.pop(key, None)
                continue
            if seen3.get(key) != ts:
                slug, _, rutina = key.partition(".")
                emit(f"SIGNAL {slug} {rutina or '?'} ts={ts}")
            seen3[key] = ts
        for key in list(seen3):
            if key not in cur3:
                seen3.pop(key)
        first = False
        if ONCE and emitted:
            sys.exit(0)
    except Exception as e:  # noqa: BLE001 — jedna chyba nesmie ukončiť sledovanie
        print(f"ERR {type(e).__name__}: {e}", flush=True)
    time.sleep(interval)
