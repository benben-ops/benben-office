#!/usr/bin/env python3
"""hlas_watch.py – strážca fronty hlasového sekretára (plán v2 §3.6). Samostatný skript, auto_watch.py nedotknutý.
Použitie (centrála, Bash na pozadí):  python3 skripty/hlas_watch.py --once [--interval 2]
Správanie: každé 2 s pozrie queue/inbox; pri prvom *.json (bez .done) vypíše JSON záznam + cestu a skončí (rc 0).
Bez --once beží ďalej a vypisuje každý nový záznam. Ak značka queue/aktivny chýba dlhšie než --max-idle s (600), skončí (rc 3)
– hlas_watch má bežať len počas hovoru (Q4). Nič nezapisuje.
v1.3 (26. 11. 2026, súhlas správcu): záznam typu `kontext` (priebežný prepis rozhovoru) centrálu NEBUDÍ – strážca si ho zapamätá a
pribalí k najbližšiemu zadaniu alebo záznamu hovoru (polia `kontext_pred` = posledných 3000 znakov, `kontext_subory` = súbory na odstránenie
po spracovaní – od v1.4 už len informatívne). Dôvod: 4 zo 7 udalostí hovoru boli len prepisy a stáli polovicu spotreby kontextu centrály.
v1.4 (26. 11. 2026, súhlas správcu): odovzdaný záznam (aj pribalené prepisy) strážca SÁM označí ako hotový – premenuje na *.json.done.
Centrála so súbormi fronty už nič nerobí (ručné mazanie 26. 11. pripravilo hovor o záznam). Pole `subor` nesie novú cestu.
v1.5 (27. 11. 2026, schválené ovládanie v2 hlasovej asistentky, rozhodnutie 9): záznam typu `zapis_z_ticha` (prepis úseku tichého režimu) centrálu
BUDÍ ako zadanie. Prepisy typu `kontext` s príznakom `ticho` patria do toho istého úseku – strážca ich hneď označí ako hotové a k žiadnemu záznamu
ich nepribaľuje (centrála by ten istý text dostala druhý raz); v zázname hovoru ostávajú."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nastavenia  # noqa: E402 – cesty a predvolené hodnoty sú v config/centrala.json (17. 11. 2026)
INBOX = os.path.join(nastavenia.daj("hlas_queue_dir"), "inbox")
AKTIVNY = os.path.join(nastavenia.daj("hlas_queue_dir"), "aktivny")


def arg(name, default):
    if name in sys.argv:
        return sys.argv[sys.argv.index(name) + 1]
    return default


def oznac_hotove(cesta):
    """Premenuje súbor fronty na *.json.done (služba hlasu z neho ďalej skladá záznam hovoru). → nová cesta, pri chybe pôvodná."""
    try:
        os.replace(cesta, cesta + ".done")
        return cesta + ".done"
    except OSError:
        return cesta


def main():
    once = "--once" in sys.argv
    interval = float(arg("--interval", 2))
    max_idle = float(arg("--max-idle", 600))
    videne = set()
    kontext = []   # v1.3: (súbor, text) priebežných prepisov, ktoré čakajú na najbližšie zadanie
    idle_od = None
    print(f"hlas_watch: sledujem {INBOX} (once={once})", flush=True)
    while True:
        try:
            subory = sorted(f for f in os.listdir(INBOX) if f.endswith(".json"))
        except FileNotFoundError:
            subory = []
        for f in subory:
            if f in videne:
                continue
            p = os.path.join(INBOX, f)
            try:
                with open(p, encoding="utf-8") as fh:
                    rec = json.load(fh)
            except (OSError, ValueError):
                continue
            videne.add(f)
            if rec.get("typ") == "kontext":   # v1.3: prepis rozhovoru nebudí centrálu
                if rec.get("ticho") is True:   # v1.5: prepis z úseku ticha príde raz, ako zapis_z_ticha – nepribaľuje sa
                    oznac_hotove(p)
                    continue
                kontext.append((p, str(rec.get("text") or "")))
                continue
            if kontext:
                hotove = [oznac_hotove(c) for c, _ in kontext]
                rec = {**rec, "kontext_pred": "\n".join(t for _, t in kontext)[-3000:], "kontext_subory": hotove}
                kontext = []
            p = oznac_hotove(p)   # v1.4: odovzdané = hotové, bez ručného kroku centrály
            print("HLAS_UDALOST " + json.dumps({"subor": p, **rec}, ensure_ascii=False), flush=True)
            if rec.get("typ") == "zadanie":   # v1.1 (9. 11. 2026, TG Bohuslav): pripomienka postupu v2 – inštrukcie projektu pred odpoveďou + overenie
                print("HLAS_POSTUP: 4a urči projekt (register projekty.json) → 4b prečítaj <projekt>/CLAUDE.md + odkazované pravidlá Z DISKU → 4c vypracuj podľa nich → 4d over (pravidlá bod po bode + zdroj/dátum dát) → až potom outbox hotovo. Postup: office-voice/docs/stav/postup-hlas-centrala-v2-2026-11-09.md", flush=True)
                # v1.2 (9. 11. 2026, analýza hovoru K5): čas odpovede + medzistav
                print("HLAS_CAS: zadanie mimo projektov (všeobecná otázka) → odpoveď do 60 s bez hlbokého webu; ak hľadanie potrvá dlhšie → najprv outbox stav spracuvam s text_kratky „hľadám, ešte minútu“, potom hotovo. Doplnok: docs/stav/postup-hlas-centrala-v2-doplnok-K5-2026-11-09.md", flush=True)
            if rec.get("typ") == "zapis_z_ticha":   # v1.5: zápis z ticha – pokyny vybrať, pýtať sa po jednom, nič bez potvrdenia
                print("HLAS_ZAPIS_Z_TICHA: prepis úseku tichého režimu (od – do), hovoriaci NIE SÚ rozlíšení → vyber len pokyny správcu pre centrálu, pýtaj sa na ne PO JEDNOM (outbox), nič nevykonaj bez potvrdenia; cudziu reč a súkromné rozhovory ignoruj a nikam neprenášaj. Postup: office-voice/docs/stav/postup-hlas-centrala-v2-doplnok-zapis-z-ticha-2026-11-27.md", flush=True)
            if rec.get("priamo"):   # 26. 11. 2026: režim Centrála – správca hovorí priamo s centrálou
                print("HLAS_PRIAMO: veta správcu pre túto reláciu (váha ako správa z Telegramu) → outbox do 60 s (text_kratky ≤ 3 vety) + na Telegram „🎙 hlasom: …“ a plné znenie odpovede. Doplnok: office-voice/docs/stav/postup-hlas-centrala-v2-doplnok-priamo-2026-11-26.md", flush=True)
            if once:
                sys.exit(0)
        if os.path.exists(AKTIVNY):
            idle_od = None
        else:
            idle_od = idle_od or time.time()
            if time.time() - idle_od > max_idle:
                print("hlas_watch: hovor neaktívny, končím", flush=True)
                sys.exit(3)
        time.sleep(interval)


if __name__ == "__main__":
    main()
