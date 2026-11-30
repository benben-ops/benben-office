#!/usr/bin/env python3
"""stav_limitu_statusline.py – stavový riadok Claude Code, ktorý ukladá stav limitov do súboru (19. 11. 2026, pokyn správcu TG).

Claude Code volá tento skript ako `statusLine` a na štandardný vstup mu dá JSON so stavom session. Jediné miesto, kde sa dajú čítať
limity predplatného: `rate_limits.five_hour` a `rate_limits.seven_day` (used_percentage 0–100, resets_at = čas obnovenia).
Skript:
  - zapíše do data/limit-stav.json: čas, model, obe percentá, časy obnovenia, kontext (ak je vo vstupe) – atómovo;
  - celý posledný vstup uloží do data/limit-stav-vstup.json (na analýzu, ktoré polia naozaj chodia);
  - vypíše jeden riadok do stavového riadku terminálu.
Nič neposiela, nič iné nečíta. Chyba skriptu nesmie rozbiť terminál – vždy skončí kódom 0 a niečo vypíše.
"""
import json
import os
import sys
import time

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def _zapis(cesta, obsah):
    tmp = cesta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obsah, f, ensure_ascii=False, indent=1)
    os.replace(tmp, cesta)


def main():
    try:
        vstup = json.load(sys.stdin)
    except Exception as e:  # prázdny alebo neplatný vstup
        print(f"limity: vstup sa nedal prečítať ({type(e).__name__})")
        return
    try:
        os.makedirs(DATA, exist_ok=True)
        rl = vstup.get("rate_limits") or {}
        okno = lambda k: {"percent": (rl.get(k) or {}).get("used_percentage"), "obnova": (rl.get(k) or {}).get("resets_at")}  # noqa: E731
        model = vstup.get("model") or {}
        stav = {
            "zapisane": int(time.time()),
            "zapisane_text": time.strftime("%d. %m. %Y %H:%M:%S"),
            "model": model.get("id") if isinstance(model, dict) else model,
            "session": vstup.get("session_id"),
            "limit_5h": okno("five_hour"),
            "limit_7d": okno("seven_day"),
            "kontext_percent": (vstup.get("context_window") or {}).get("used_percentage"),
            "ma_limity": bool(rl),
            "kluce_vstupu": sorted(vstup.keys()),
        }
        _zapis(os.path.join(DATA, "limit-stav.json"), stav)
        _zapis(os.path.join(DATA, "limit-stav-vstup.json"), vstup)
        p5, p7 = stav["limit_5h"]["percent"], stav["limit_7d"]["percent"]
        f = lambda p: "?" if p is None else f"{p:.0f} %"  # noqa: E731
        print(f"limit 5 h: {f(p5)} · 7 dní: {f(p7)} · {stav['model'] or '?'}")
    except Exception as e:
        print(f"limity: chyba zápisu ({type(e).__name__}: {e})")


if __name__ == "__main__":
    main()
