#!/usr/bin/env python3
"""hlas_poznamka.py – hlásenie centrály do prebiehajúceho hovoru s hlasovou asistentkou (24. 11. 2026, pokyn Bohuslava TG).
Použitie:  python3 skripty/hlas_poznamka.py "<krátky text, najviac 3 vety, hovorený>" ["<plné znenie>"]
Zapíše do fronty asistentky (outbox) záznam typu `poznamka`; stránka asistentky ho pri zapnutom tlačidle „Hlásenia centrály" povie nahlas
(v tichom režime hneď, pri „Nerušiť" po jeho vypnutí). Keď hovor neprebieha (chýba značka queue/aktivny), NEZAPÍŠE nič a skončí kódom 3 –
hlásenie by inak zaznelo oneskorene pri ďalšom hovore. Hlásiť len dokončené kroky a veci čakajúce na rozhodnutie, nie medzikroky.
Text ide dodávateľovi hlasu (vonkajšia služba) – žiadne heslá, kľúče ani osobné údaje tretích osôb."""
import json
import os
import secrets
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nastavenia  # noqa: E402 – cesty sú v config/centrala.json

QUEUE = nastavenia.daj("hlas_queue_dir")
MAX_KRATKY = 400   # HARDCODED: hovorené hlásenie má byť krátke (najviac asi 3 vety)


def main():
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        print("použitie: hlas_poznamka.py \"<krátky text>\" [\"<plné znenie>\"]")
        return 2
    if not os.path.exists(os.path.join(QUEUE, "aktivny")):
        print("hovor neprebieha – hlásenie sa nezapísalo")
        return 3
    kratky = sys.argv[1].strip()[:MAX_KRATKY]
    plny = (sys.argv[2].strip() if len(sys.argv) > 2 else "") or kratky
    teraz = datetime.now().astimezone()
    ident = "p-" + teraz.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
    rec = {"id": ident, "k_id": "", "typ": "poznamka", "stav": "hotovo", "text_kratky": kratky, "text": plny,
           "cas": teraz.isoformat(timespec="seconds")}
    outbox = os.path.join(QUEUE, "outbox")
    os.makedirs(outbox, exist_ok=True)
    tmp = os.path.join(outbox, ident + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(outbox, ident + ".json"))
    print("hlásenie zapísané: " + ident)
    return 0


if __name__ == "__main__":
    sys.exit(main())
