#!/usr/bin/env python3
"""tg_ask.py v1.2 (30. 9. 2026, --clear krátky text 13. 10. 2026, @súbor len z povolených priečinkov 1. 12. 2026) — správa na Telegram s tlačidlami rýchlej odpovede (reply keyboard).
Použitie: tg_ask.py "text správy" "tlačidlo 1" ["tlačidlo 2" ...]   (max 8 tlačidiel, prvé = najpravdepodobnejšia odpoveď podľa LIDA)
Voľby: --rows N (tlačidiel v riadku, default 2), --keep (klávesnica ostane aj po stlačení), --no-open (bez riadku „📋 Otvorené upozornenia").
Odosiela cez office-core notify.send_telegram (rovnaký bot ako plugin Claude Code; stlačenie tlačidla pošle text ako správu usera,
ktorú dostane Claude). Token a chat_id rieši v6 (notify.telegram_token_file, notify.telegram_chat_id) — skript ich nečíta.
Dôvod: user 30. 9. 2026: „keď vieš, že podľa LIDA je to najpravdepodobnejšia možnosť, vytvor tlačidlo, aby som stlačil len ok reštart"."""
import argparse, json, os, sys, tempfile
_KOREN = os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # priečinok centrály (určený pred os.chdir nižšie)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nastavenia  # noqa: E402 – cesty a predvolené hodnoty sú v config/centrala.json (17. 11. 2026)
V6 = nastavenia.daj("v6_dir")
sys.path.insert(0, V6); os.chdir(V6)
from src.store import db  # noqa: E402
from src.modules import notify  # noqa: E402


def precitaj_subor(cesta):
    """Text z „@súbor“ (1. 12. 2026, bezpečnostný nález: predtým sa dal na Telegram poslať ľubovoľný súbor účtu vrátane kľúčov).
    Číta sa len súbor, ktorého SKUTOČNÁ cesta (po rozvinutí odkazov) leží v priečinku centrály okrem jeho config/ a .claude/,
    v systémovom dočasnom priečinku, alebo v priečinku zo zoznamu „tg_ask_dirs“ v config/centrala.json (chýbajúci kľúč = žiadny ďalší)."""
    navyse = nastavenia._nacitaj().get("tg_ask_dirs") or []
    if not isinstance(navyse, list) or not all(isinstance(d, str) and d.strip() for d in navyse):
        sys.exit("tg_ask: „tg_ask_dirs“ v nastaveniach centrály musí byť zoznam ciest k priečinkom")
    vnutri = lambda c, d: c == d or c.startswith(d.rstrip(os.sep) + os.sep)
    skutocna = os.path.realpath(cesta)
    povolene = [_KOREN, os.path.realpath(tempfile.gettempdir())] + [os.path.realpath(os.path.expanduser(d.strip())) for d in navyse]
    zakazane = [os.path.join(_KOREN, "config"), os.path.join(_KOREN, ".claude")]
    if not any(vnutri(skutocna, d) for d in povolene) or any(vnutri(skutocna, d) for d in zakazane):
        sys.exit("tg_ask: súbor %s neleží v povolenom priečinku (priečinok centrály okrem config/ a .claude/, dočasný priečinok, "
                 "„tg_ask_dirs“ v config/centrala.json) – nič sa neodoslalo" % skutocna)
    with open(skutocna, encoding="utf-8") as f:
        return f.read()


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("text", help="text správy alebo @cesta_k_suboru (text sa načíta zo súboru – bezpečné pre úvodzovky)"); ap.add_argument("buttons", nargs="*")
    ap.add_argument("--rows", type=int, default=2); ap.add_argument("--keep", action="store_true"); ap.add_argument("--no-open", action="store_true"); ap.add_argument("--remove", action="store_true", help="skryť klávesnicu odpovedí (remove_keyboard)"); ap.add_argument("--clear", action="store_true", help="otázka zodpovedaná: zmazať ju z v6 a poslať len klávesnicu prípadov"); ap.add_argument("--inline", action="store_true", help="tlačidlá inline pod správou (callback ask:<text>, vyžaduje upravený plugin); reply klávesnica sa nemení")
    a = ap.parse_args()
    text = precitaj_subor(a.text[1:]) if a.text.startswith("@") else a.text
    if a.clear: text = "✅ Zodpovedané: " + text.strip().splitlines()[0].lstrip("🤖🔎📦🔁✉️ ").strip()[:80]   # 13. 10. 2026 (TG): --clear posielal celú otázku druhýkrát → len krátky riadok
    btn = [b.strip() for b in a.buttons if b.strip()][:8]
    rows = [[{"text": b} for b in btn[i:i + a.rows]] for i in range(0, len(btn), a.rows)]
    if not a.no_open: rows.append([{"text": "📋 Všetky otvorené prípady"}])   # 12. 10. 2026: rovnaký text ako notify.claude_keyboard
    if a.remove: rows = []
    conn0 = db.get_conn()
    try:   # 30. 9. 2026: otázka sa zapíše do v6 (notify.claude_question) → každá notifikácia v6 ju drží navrchu; tu sa pridajú aj riadky prípadov
        import json as _json, time as _time
        if a.remove or a.clear or a.inline or btn:   # F0 6. 11. 2026: oznam bez tlačidiel (cron_beh, register_sync, kontrola_repov) nesmie mazať otvorenú otázku centrály
            db.set_settings(conn0, {notify.QUESTION_KEY: ("" if a.remove or a.clear or a.inline or not btn else _json.dumps({"buttons": btn, "ts": _time.time()}, ensure_ascii=False))}, 1)
        conn0.commit()
        if a.clear: rows = [[{"text": "📋 Všetky otvorené prípady"}]]
        if not a.remove and not a.no_open:
            # 12. 10. 2026 (TG): rovnaké riadky prípadov ako notify.claude_keyboard — len „🔎 <prípad>" (2 na riadok, max 4, 14 dní);
            # dovtedy si tg_ask.py skladal vlastné riadky s „✍️" (preskúmať so zadaním), preto sa tie tlačidlá vracali pri každej otázke centrály
            cases = notify.open_notified_cases(conn0, 1, hours=14 * 24, limit=4)
            cb = [{"text": f"🔎 {notify._short_case(c)}"} for c in cases[:4]]
            rows = rows[:-1] + [cb[i:i + 2] for i in range(0, len(cb), 2)] + rows[-1:]
    finally:
        conn0.close()
    if a.inline and btn and not a.remove:
        ib = [b for b in btn if len(("ask:" + b).encode("utf-8")) <= 64]
        markup = {"inline_keyboard": [[{"text": b, "callback_data": "ask:" + b} for b in ib[i:i + a.rows]] for i in range(0, len(ib), a.rows)]}
    else:
        markup = {"remove_keyboard": True} if a.remove else {"keyboard": rows, "one_time_keyboard": False, "resize_keyboard": True, "input_field_placeholder": (btn[0] if btn else "odpoveď…")[:60]} if rows else None
    conn = db.get_conn()
    try:
        ok = notify.send_telegram(text[:4000], 1, conn, reply_markup=markup)
    finally:
        conn.close()
    print("sent" if ok else "FAILED"); sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
