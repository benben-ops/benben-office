#!/usr/bin/env python3
"""p_projekty.py v1 (18. 11. 2026) — ponuka projektov pre pravidlo „/p“ (Centrala/docs/pravidlo-p-projekt-v1-2026-11-18.md).
Použitie:
  p_projekty.py             pošle na Telegram tlačidlá „/p <slug>“ pre N naposledy používaných projektov + „/p ďalšie“
  p_projekty.py --vsetky    pošle zoznam všetkých projektov z registra (text, bez tlačidiel)
  p_projekty.py --najdi X   vypíše na výstup projekty, ktorých slug alebo názov obsahuje X (bez odoslania; pre centrálu)
Zdroj: register projektov (config/centrala.json → projekty_register). „Naposledy používaný“ = najnovšia zmena v priečinku projektu
(sessions/, plans/, handoffs/ alebo priečinok sám). Odosiela cez tg_ask.py (rovnaký robot ako centrála); nič iné nemení."""
import argparse, json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nastavenia  # noqa: E402

N_TLACIDIEL = 7   # + tlačidlo „/p ďalšie“ = 8 (najviac, čo tg_ask.py pošle)
TU = os.path.dirname(os.path.abspath(__file__))


def projekty():
    d = json.load(open(os.path.expanduser(nastavenia.daj("projekty_register")), encoding="utf-8"))
    return d.get("projekty", d) if isinstance(d, dict) else d


def _cas(p):
    cesta = p.get("cesta") or ""
    casy = []
    for sub in ("sessions", "plans", "handoffs", ""):
        try:
            casy.append(os.path.getmtime(os.path.join(cesta, sub)))
        except OSError:
            pass
    return max(casy) if casy else 0.0


def _ask(text, tlacidla):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write(text)
    try:
        return subprocess.run([sys.executable, os.path.join(TU, "tg_ask.py"), "@" + f.name, *tlacidla, "--rows", "1", "--no-open"]).returncode
    finally:
        os.unlink(f.name)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--vsetky", action="store_true"); ap.add_argument("--najdi")
    a = ap.parse_args()
    ps = sorted(projekty(), key=lambda p: (p.get("typ") == "aktivny", _cas(p)), reverse=True)   # aktívne projekty registra prvé, v skupine podľa poslednej zmeny
    if a.najdi:
        x = a.najdi.strip().lower()
        for p in ps:
            if x in p["slug"].lower() or x in (p.get("nazov") or "").lower():
                print(f"{p['slug']}\t{p.get('nazov') or ''}\t{p.get('cesta') or ''}\t{p.get('lida_ctx') or ''}")
        return 0
    if a.vsetky:
        ps = sorted(ps, key=lambda p: p["slug"].lower())   # zoznam všetkých podľa abecedy (pokyn správcu 18. 11. 2026, TG)
        riadky = [f"• {p['slug']}" + (f" – {p['nazov'][:45]}" if p.get("nazov") and p["nazov"] != p["slug"] else "") for p in ps]
        return _ask("📁 Všetky projekty (" + str(len(ps)) + "), podľa abecedy.\nNapíš: /p názov otázka\n\n" + "\n".join(riadky), [])
    return _ask("📁 Vyber projekt (naposledy používané) a potom napíš otázku alebo úlohu.", [f"/p {p['slug']}" for p in ps[:N_TLACIDIEL]] + ["/p ďalšie"])


if __name__ == "__main__":
    sys.exit(main())
