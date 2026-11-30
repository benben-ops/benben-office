#!/usr/bin/env python3
"""claude_case.py — prístup Claude k prípadu priamo cez moduly služby (rovnaký stroj, bez HTTP tokenu). 2026-09-23
Pomoc (výpis bez príkazu) je v konštante POMOC nižšie – v jazyku inštalácie (krok 9 angličtiny; nález N2 čistej anglickej inštalácie 0.18.6).
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from src.store import db                                   # noqa: E402
from src.api import serialize                              # noqa: E402
from src.ai import orchestrator as orch, orchestrator_v6 as v6   # noqa: E402
from src.i18n import Tx, Tx_                                   # noqa: E402 – krok 9 angličtiny: výpisy v jazyku inštalácie (skript beží mimo požiadavky)

POMOC = Tx_("""claude_case.py — prístup Claude k prípadu priamo cez moduly služby (rovnaký stroj, bez HTTP tokenu). 2026-09-23, docs/CLAUDE-SIGNAL.md

  read <prípad> [n=5]           → JSON: context (F7: kontext prípadu po vrstvách — čítaj PRVÝ) + case_detail (stav, akcie #id, maily)
                                  + posledných n mailov s telom (telo sa dotiahne z IMAP, ak chýba — rovnako ako UI)
  context <prípad> [md]         → kontext prípadu (JSON; `md` = markdown export pre handoff / poznámky)
  act <akcia> '<json args>'     → READ akcia vráti výsledok; WRITE akcia vráti návrh {proposal:{token,...}} (vykoná sa až po confirm)
                                  F7 zápisy: case_context_set {case_id, section, content, mode?, reason?, lida_session?, lida_imprint?},
                                  case_link_set {case_id, related_case_id, relation}, case_party_set {case_id, name, goals?, …}
  confirm <token>               → vykoná navrhnutú WRITE akciu (audit actor=claude)
  actions                       → zoznam povolených akcií (whitelist orchestrátora)
  --actor <meno>                → audit actor (claude | claude-auto; F1 firewall 11. 11. 2026) — nahrádza env V6_ACTOR
                                  Overený pôvod aktéra (23. 11. 2026): INÉ meno (aj z env V6_ACTOR) = chyba a koniec. Skript je cesta centrály
                                  a nikdy nevystupuje ako človek (ui, chat, telegram, owner); značku pôvodu nenastavuje.
Invarianty služby ostávajú: IMAP-first, whitelist + schéma akcií, audit. Zápisy Claude spúšťa až po „ok" usera v chate.
""")   # pomoc pri spustení bez príkazu; vypisuje sa cez Tx (jazyk inštalácie)

# nález R8 opakovanej skúšky 0.18.7: čítacie akcie nemajú `label` (ten je len pri zápisoch – tlačidlo návrhu); krátky popis pre výpis `actions`
# (tabuľka slovenská, výpis cez Tx v jazyku inštalácie; popis nástroja pre AI ostáva v orchestrátore – `desc`)
POPIS_CITANIA = {
    "list_mails": Tx_("Zoznam mailov (predvolene Doručené)"),
    "search_mails": Tx_("Hľadá maily v schránke podľa výrazov"),
    "mail_detail": Tx_("Plné telo jedného mailu"),
    "list_attachments": Tx_("Zoznam príloh mailu"),
    "list_tasks": Tx_("Zoznam úloh"),
    "list_events": Tx_("Zoznam udalostí kalendára"),
    "list_cases": Tx_("Zoznam sledovaných prípadov"),
    "ekonomika_qa": Tx_("Otázka na ekonomiku firmy (len čítanie)"),
    "mailbox_report": Tx_("Prehľad schránky: priečinky, počty, veľkosť, najčastejší odosielatelia"),
    "list_policies": Tx_("Pravidlá odosielateľov a režimy podľa verdiktu"),
    "policy_simulate": Tx_("Skúška pravidiel na posledných mailoch bez zápisu"),
    "case_detail": Tx_("Detail prípadu: stav, akcie, posledné maily"),
    "list_groups": Tx_("Zoznam skupín mailov"),
    "msg_threads_read": Tx_("Vlákna Správ s poslednými správami"),
    "msg_thread_read": Tx_("Správy jedného vlákna"),
    "case_auto_check": Tx_("Smie centrála odpovedať v režime AUTO (limit, prednosť človeka)"),
    "case_context": Tx_("Kontext prípadu po vrstvách a účastníci"),
    "tg_case_lookup": Tx_("Prípad podľa čísla chatu Telegramu"),
    "osoba_karta": Tx_("Karta osoby: stav, rola, profil, oprávnenia, kanály"),
    "tg_outbox_pull": Tx_("Nevybavené odpovede pre Telegram"),
    "osoba_sablony_list": Tx_("Šablóny oprávnení osoby (len správca)"),
    "osoba_sablona_nahlad": Tx_("Čo by šablóna osobe zmenila, bez zápisu (len správca)"),
    "auto_draft": Tx_("Návrh odpovede osobe v režime AUTO od AI služby"),
    "kontext_get": Tx_("Čie pravidlá platia pre správu (len správca)"),
    "tg_kanal_stav": Tx_("Stav kanála osobného bota (len správca)"),
    "tasks_open": Tx_("Otvorené úlohy podľa predpony názvu a termínu"),
    "events_open": Tx_("Udalosti kalendára v rozsahu dátumov"),
    "trash_open": Tx_("Správy v Koši alebo v Archíve: id, od, predmet, dátum, kategória, hviezdička"),
}


def popis(k, v):
    """Popis akcie pre výpis `actions` v jazyku inštalácie: zápis = label (orch.popis_akcie), čítanie = POPIS_CITANIA; neznáma = prázdny."""
    if v.get("label"):
        return orch.popis_akcie(v)
    return Tx(POPIS_CITANIA[k]) if k in POPIS_CITANIA else ""


USER = int(os.environ.get("V6_USER_ID", "1")); ACTOR = os.environ.get("V6_ACTOR", "claude")   # F9: V6_ACTOR=claude-auto pri automatických odpovediach
if "--actor" in sys.argv:   # F1 firewall (11. 11. 2026): `--actor claude-auto` nahrádza env V6_ACTOR (env ostáva fallback); prepínač sa z argv odstráni
    _i = sys.argv.index("--actor")
    if _i + 1 >= len(sys.argv):
        print(Tx("--actor vyžaduje meno (napr. claude-auto)")); sys.exit(2)
    ACTOR = sys.argv[_i + 1]; del sys.argv[_i:_i + 2]
if ACTOR.strip().lower() in orch.VYHRADENI_AKTERI:   # krok 3 (18. 11. 2026): aktér služby (sluzba-auto) sa zo skriptu použiť nedá
    print(Tx("aktér {ACTOR} je vyhradený pre službu", ACTOR=ACTOR)); sys.exit(2)
POVOLENI_AKTERI = ("claude", "claude-auto")
if ACTOR not in POVOLENI_AKTERI:   # 23. 11. 2026 (plán overený pôvod aktéra v1, časť 3 bod 5): presná zhoda, žiadne iné meno – ani ľudské, ani vymyslené
    print(Tx("aktér {ACTOR} nie je povolený – skript centrály prijme len: {1}", ACTOR=repr(ACTOR), **{"1": ", ".join(POVOLENI_AKTERI)})); sys.exit(2)


def out(o):
    print(json.dumps(o, ensure_ascii=False, indent=1))


def mail_full(conn, rowid):
    """Detail mailu ako UI (/api/mail/<rowid>): ak telo/prílohy nie sú stiahnuté, dotiahne ich z IMAP (actions.fetch_full_with_heal)."""
    d = serialize.mail_detail(conn, str(rowid), USER)
    if d is None:
        return {"rowid": rowid, "error": "not found"}
    if (not d.get("body_fetched") or not d.get("attachments_fetched")) and d.get("raw_uid"):
        try:
            from src.modules import actions
            res = actions.fetch_full_with_heal(conn, USER, {"id": d["msg_id"], "account_id": d["acct"], "raw_uid": d["raw_uid"]})
            if res:
                if not d.get("body_fetched"):
                    db.set_body(conn, d["msg_id"], res["body"], res["snippet"], d["acct"])
                if not d.get("attachments_fetched"):
                    db.save_attachments(conn, d["msg_id"], USER, res.get("attachments") or [], dir_key=d["id"], account_id=d["acct"])
                conn.commit()
                d = serialize.mail_detail(conn, str(rowid), USER) or d
        except Exception as e:
            d["fetch_error"] = str(e)[:200]
    body = ""
    for k in ("body_text", "text", "body", "body_html", "html", "snippet"):
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            body = v; break
    keep = {k: d.get(k) for k in ("id", "msg_id", "acct", "from_addr", "from", "to_addr", "to", "cc", "subject", "subj", "date", "unread", "starred", "folder", "fetch_error") if k in d}
    keep.update({"rowid": rowid, "body": body[:8000], "attachments": [a.get("filename") for a in (d.get("attachments") or []) if isinstance(a, dict)]})
    return keep


def main(argv):
    if len(argv) < 2 or argv[1] not in ("read", "act", "confirm", "actions", "context"):
        print(Tx(POMOC)); return 2
    cmd = argv[1]
    if cmd == "actions":
        # nález S1 čistej anglickej inštalácie 0.18.6: popis akcie pre centrálu v jazyku inštalácie (tabuľka ALLOWED_ACTIONS ostáva slovenská – je aj popisom nástroja pre AI)
        out({k: {"kind": v["kind"], "label": popis(k, v), "destructive": v.get("destructive", False)} for k, v in orch.ALLOWED_ACTIONS.items()}); return 0
    if cmd == "confirm":
        r = orch.confirm_action(USER, argv[2], actor=ACTOR); out(r); return 0 if r.get("ok") else 1   # nález N1: neúspech (aj neplatný token) = kód 1 ako pri act
    conn = db.get_conn()
    try:
        from src.store import db_schema_ctx
        db_schema_ctx.ensure(conn)      # F7 tabuľky (idempotentné; služba ich vytvorí pri reštarte cez init_db)
        if cmd == "context":
            from src.modules import case_context
            ctx = case_context.get_context(conn, USER, argv[2])
            if len(argv) > 3 and argv[3] == "md":
                print(case_context.export_md(ctx))
            else:
                out(ctx)
            return 0
        if cmd == "read":
            from src.modules import case_context
            cid = argv[2].strip().lower(); n = int(argv[3]) if len(argv) > 3 else 5
            r = v6.run_action(conn, USER, "case_detail", {"case_id": cid}, actor=ACTOR)
            res = r.get("result") if r.get("ok") else None
            if not res or res.get("error"):
                out({"error": (res or r).get("error", Tx("prípad nenájdený")), "case_id": cid}); return 1
            mails = [mail_full(conn, m["rowid"]) for m in (res.get("mails") or [])[:n]]
            from src.modules import messages as msg_mod   # F8: správy z chatu viazané na prípad
            from src.modules import messages_tg            # F10: model per prípad + Telegram kontakt
            res["model"] = messages_tg.get_model(conn, USER, cid)             # fable|opus|sonnet|haiku|None → centrála deleguje písanie odpovede agentovi s týmto modelom
            res["telegram_chat_id"] = messages_tg.chat_for_case(conn, USER, cid)   # kanál Telegram (odpoveď = act tg_send)
            res["tg_mode"] = messages_tg.get_tg_mode(conn, USER, cid)             # F12: local = odpovedá most sám (centrála nekoná), service = centrála
            out({"context": case_context.get_context(conn, USER, cid), "case": res, "mails": mails, "messages": msg_mod.threads_for_case(conn, USER, cid)}); return 0
        if cmd == "act":
            args = json.loads(argv[3]) if len(argv) > 3 else {}
            r = v6.run_action(conn, USER, argv[2], args, actor=ACTOR); conn.commit(); out(r); return 0 if r.get("ok") else 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
