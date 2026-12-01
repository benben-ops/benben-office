"""AI Orchestrátor — agentický chat, ktorý ovláda appku cez server-orchestrated JSON akcie.

Princíp (NIE MCP/Bash — oba nepoužiteľné/vypnuté): AI vráti JSON {reply, tool_calls[], done}.
Server VALIDUJE (whitelist + schéma + ownership) a vykoná:
  - READ nástroje → vykoná hneď, výsledok vráti AI do ďalšieho kola (bounded loop).
  - WRITE nástroje → NEVYKONÁ; vráti ako `proposed_actions` s podpísaným tokenom → user potvrdí.
Untrusted vstup vždy cez sanitize. Owner-scoped. Žiadny zápis bez potvrdenia.
"""
import json
import re
import secrets
import threading
import uuid
from datetime import datetime, timedelta, timezone

from src.store import db
from src.ai import engine, jazyk_vystupov, sanitize
from src.api import serialize
from src.modules import actions
from src.modules import povod   # O6 (30. 11. 2026): overený ľudský pôvod potvrdenia
from src.i18n import Tx, Txi, Tx_

MAX_ROUNDS = 5            # max kôl AI↔server (bounded loop proti runaway/tokenom)
MAX_TOOLS_PER_TURN = 12   # max tool-callov spolu za turn
_PROPOSAL_TTL = 1800      # sekúnd platnosti návrhu akcie (chat_proposals)
VYHRADENI_AKTERI = ("sluzba-auto",)   # krok 3 (18. 11. 2026): aktér, ktorým odosiela služba sama (case_auto.ACTOR_SLUZBA) – run_action ani confirm_action ho neprijmú

# ── Rate-limit: per user max turnov za okno (proti runaway token spendu) ──
_RATE_MAX = 20
_RATE_WINDOW = 300        # sekúnd
_RATE = {}
_RLOCK = threading.Lock()


def _rate_ok(user_id):
    """True ak user nepresiahol limit turnov v okne. In-memory, single-process."""
    import time as _t
    now = _t.time()
    with _RLOCK:
        q = [t for t in _RATE.get(user_id, []) if now - t < _RATE_WINDOW]
        if len(q) >= _RATE_MAX:
            _RATE[user_id] = q
            return False
        q.append(now)
        _RATE[user_id] = q
        return True


def _now():
    return datetime.now(timezone.utc).isoformat()


# ── READ executory (owner-scoped, kompaktný výstup pre AI) ──────────────────
def _read_list_mails(conn, user_id, folder=None, state=None, limit=20):
    accts = serialize.accounts(conn, user_id)
    ml = serialize.mails(conn, accts, user_id, folder=folder if folder in ("archived", "trash") else None)
    if state == "unread":
        ml = [m for m in ml if m["unread"]]
    elif state == "read":
        ml = [m for m in ml if not m["unread"]]
    out = [{"id": m["id"], "from": m["from"], "subject": m["subj"], "unread": m["unread"],
            "priority": m["priority"], "date": m["time"]} for m in ml[:min(int(limit or 20), 50)]]
    return {"count": len(ml), "shown": len(out), "mails": out}


def _read_search_mails(conn, user_id, terms=None, query=None, limit=12):
    if not terms and query:
        terms = [t for t in str(query).split() if t]
    rows = actions._search_by_terms(conn, user_id, terms or [], "", min(int(limit or 12), 25))
    return {"found": len(rows), "mails": [
        {"id": str(r["rowid"]), "from": r["from_name"] or r["from_addr"], "subject": r["subject"],
         "snippet": (r["snippet"] or "")[:200]} for r in rows]}


def _read_mail_detail(conn, user_id, rowid=None, id=None):
    rid = rowid if rowid is not None else id
    m = serialize.mail_detail(conn, int(rid), user_id)
    if not m or m.get("error"):
        return {"error": Tx("správa nenájdená")}
    return {"id": m["id"], "from": m.get("from"), "from_addr": m.get("from_addr"),
            "subject": m.get("subj"), "date": m.get("date"), "body": (m.get("body") or "")[:4000],
            "has_attachment": m.get("has_attachment")}


def _read_list_attachments(conn, user_id, rowid=None, **_):
    """Zoznam príloh daného mailu (att_id, názov, veľkosť, stiahnutá?). Owner-scoped.
    Lazy: ak prílohy ešte neboli stiahnuté z IMAP, stiahne ich (vzor cases._ensure_case_attachments) —
    inak by AI dostala prázdny zoznam a vymýšľala si att_id."""
    try:
        rid = int(rowid)
    except (TypeError, ValueError):
        return {"error": Tx("list_attachments vyžaduje rowid")}
    r = conn.execute("SELECT rowid, id, account_id, raw_uid, attachments_fetched, subject "
                     "FROM emails WHERE rowid=? AND user_id=?", (rid, user_id)).fetchone()
    if not r:
        return {"error": Tx("neplatný alebo cudzí rowid")}
    if r["raw_uid"] is not None and not r["attachments_fetched"]:
        res = actions.fetch_full_with_heal(conn, user_id, r)
        if res:
            db.save_attachments(conn, r["id"], user_id, res.get("attachments") or [],
                                dir_key=r["rowid"], account_id=r["account_id"])
            conn.commit()
    atts = db.get_attachments(conn, r["id"], user_id)
    return {"rowid": rid, "subject": r["subject"], "attachments": [
        {"att_id": a["id"], "filename": a["filename"], "mime_type": a["mime_type"],
         "size_bytes": a["size_bytes"], "downloaded": bool(a["file_path"])} for a in atts]}


def _read_list_tasks(conn, user_id, **_):
    t = serialize.tasks(conn, user_id)
    return {"today": [x["title"] for x in t["today"]], "week": [x["title"] for x in t["week"]],
            "later": [x["title"] for x in t["later"]]}


def _read_list_events(conn, user_id, **_):
    return {"events": [{"summary": e["summary"], "when": e.get("when")} for e in serialize.events(conn, user_id)[:20]]}


def _read_list_cases(conn, user_id, **_):
    return {"cases": [{"id": c["id"], "mails": c.get("mails"), "ai": c.get("ai_summary")} for c in serialize.cases(conn, user_id)]}


_EKONOMIKA_APP = db.APP_DEFAULTS.get("ekonomika.app_dir") or ""   # P1b: cesta je nastavenie inštalácie (config/local-defaults.json)


def _read_ekonomika_qa(conn, user_id, question=None, **_):
    """Cross-app grounded QA — reuse aplikácie Ekonomika chat.ask (read-only nad ekonomika.db). Lazy import."""
    q = (question or "").strip()
    if not q:
        return {"error": Tx("prázdna otázka pre ekonomiku")}
    if not _EKONOMIKA_APP:
        return {"error": Tx("modul Ekonomika nie je pripojený (nastavenie ekonomika.app_dir)")}
    import sys
    import importlib
    if _EKONOMIKA_APP not in sys.path:
        sys.path.insert(0, _EKONOMIKA_APP)
    try:
        ekochat = importlib.import_module("chat")
        res = ekochat.ask(q)
    except Exception as e:
        return {"error": Tx("ekonomika nedostupná: {type(e).__name__}: {str(e)[:160]}", **{"type(e).__name__": type(e).__name__, "str(e)[:160]": str(e)[:160]})}
    if res and res.get("ok"):
        return {"answer": res.get("answer")}
    return {"error": (res or {}).get("error", Tx("ekonomika QA zlyhalo"))}


# ── Registry: name → spec ───────────────────────────────────────────────────
# kind: read|write ; handler(read)=executor ; action(write)=callable(actions) ; destructive ; label
ALLOWED_ACTIONS = {
    # READ (AI vykoná sám)
    "list_mails":    {"kind": "read", "handler": _read_list_mails},
    "search_mails":  {"kind": "read", "handler": _read_search_mails},
    "mail_detail":   {"kind": "read", "handler": _read_mail_detail},
    "list_attachments": {"kind": "read", "handler": _read_list_attachments},
    "list_tasks":    {"kind": "read", "handler": _read_list_tasks},
    "list_events":   {"kind": "read", "handler": _read_list_events},
    "list_cases":    {"kind": "read", "handler": _read_list_cases},
    "ekonomika_qa":  {"kind": "read", "handler": _read_ekonomika_qa},
    # WRITE (návrh + potvrdenie) — nedeštruktívne
    "mark_read":     {"kind": "write", "destructive": False, "label": Tx_("Označiť ako prečítané"),
                      "exec": lambda uid, a: actions.mark_read(int(a["rowid"]), uid, actor="chat")},
    "mark_all_read": {"kind": "write", "destructive": False, "label": Tx_("Označiť VŠETKY neprečítané (Doručené) ako prečítané"),
                      "exec": lambda uid, a: actions.mark_all_read(uid, actor="chat")},
    "mark_unread":   {"kind": "write", "destructive": False, "label": Tx_("Označiť ako neprečítané"),
                      "exec": lambda uid, a: actions.mark_unread(int(a["rowid"]), uid, actor="chat")},
    "archive":       {"kind": "write", "destructive": False, "label": Tx_("Archivovať"),
                      "exec": lambda uid, a: actions.archive(int(a["rowid"]), uid, actor="chat")},
    "create_task":   {"kind": "write", "destructive": False, "label": Tx_("Vytvoriť úlohu"),
                      "exec": lambda uid, a: actions.create_task(int(a["rowid"]), uid, a.get("title"))},
    "create_event":  {"kind": "write", "destructive": False, "label": Tx_("Vytvoriť udalosť"),
                      "exec": lambda uid, a: actions.create_event(int(a["rowid"]), uid, a.get("summary", ""),
                                                                  a.get("date", ""), a.get("time", ""),
                                                                  a.get("duration_min", 60), a.get("location", ""))},
    "save_draft":    {"kind": "write", "destructive": False, "label": Tx_("Uložiť návrh odpovede → Navrhnuté odpovede"), "actor_arg": True,
                      "exec": lambda uid, a, actor: actions.save_reply_draft(uid, int(a["rowid"]), a.get("body", ""),
                                                                      a.get("to_addr"), a.get("subject"),
                                                                      a.get("attach"), source="assistant",
                                                                      reason=(a.get("reason") or Txi("návrh z AI Asistenta")), actor=actor)},   # actor: Výsledky krok 1 (19. 11. 2026) – kto návrh vyžiadal
    # WRITE — deštruktívne / odchodzie (UI extra „naozaj?")
    "delete":        {"kind": "write", "destructive": True, "label": Tx_("Presunúť do Koša"),
                      "exec": lambda uid, a: actions.delete_mail(int(a["rowid"]), uid, actor="chat")},
    "send_reply":    {"kind": "write", "destructive": True, "label": Tx_("Odoslať odpoveď"), "actor_arg": True,
                      "exec": lambda uid, a, actor: actions.send_reply(int(a["rowid"]), uid, a.get("body", ""),
                                                                a.get("subject"), a.get("attach"),
                                                                a.get("to_addr"), cc=a.get("cc"),
                                                                vybavene=a.get("_vybavene", True), actor=actor,   # actor, _navrh, _hlas: Výsledky krok 1 – príznak odoslania
                                                                navrh=a.get("_navrh"), hlas=bool(a.get("_hlas")))},   # cc: F1 firewall 11. 11. 2026; _vybavene: len interne z auto_send
    "forward":       {"kind": "write", "destructive": True, "label": Tx_("Preposlať mail (s prílohami)"), "actor_arg": True,
                      "exec": lambda uid, a, actor: actions.forward_mail(int(a["rowid"]), uid, a.get("to_addr", ""), a.get("note", ""), cc=a.get("cc"), actor=actor)},   # cc: 2026-09-24 (kópia userovi)
    "batch_approve": {"kind": "write", "destructive": True, "label": Tx_("Schváliť odporúčané (spam→Kôš, šum→Archív, ≥90%→Prečítané)"),
                      "exec": lambda uid, a: actions.batch_approve(uid, actor="chat")},
    "batch_delete":  {"kind": "write", "destructive": True, "label": Tx_("Hromadne vymazať skupinu do Koša"),
                      "exec": lambda uid, a: actions.batch_delete(uid, a.get("group"), actor="chat")},
    "empty_trash":   {"kind": "write", "destructive": True, "label": Tx_("Natrvalo vyprázdniť Kôš"),
                      "exec": lambda uid, a: actions.empty_trash(uid, actor="chat")},
}

_TOOL_CATALOG = """Dostupné nástroje (volaj cez pole tool_calls):
READ (vykonajú sa hneď, výsledok dostaneš v ďalšom kole):
- list_mails {folder?: "archived"|"trash", state?: "unread"|"read", limit?} — zoznam mailov (default Doručené).
- search_mails {terms: [reťazce]} — nájde maily v schránke podľa výrazov (mená firiem, kľúčové slová; doplň synonymá/anglické varianty).
- mail_detail {rowid} — plné telo jedného mailu.
- list_attachments {rowid} — zoznam príloh mailu (att_id, názov, veľkosť, downloaded). Použi PRED send_reply s attach, aby si vedel čo prikladáš.
- list_tasks {} / list_events {} / list_cases {} — úlohy / udalosti / sledované prípady.
- ekonomika_qa {question} — otázka na ekonomiku firmy (read-only).
WRITE (NEVYKONAJÚ sa hneď — navrhneš ich, user potvrdí tlačidlom):
- save_draft {rowid, body, subject?, to_addr?, attach?, reason?} — PREFEROVANÁ cesta pre odpovede: uloží KOMPLETNÚ pripravenú odpoveď (vrátane príloh z iných mailov cez attach — rovnaký formát ako send_reply) do priečinka „Navrhnuté odpovede", kde ju user skontroluje a odošle 1 klikom. Nič neodosiela. Použi ju namiesto send_reply vždy, keď user výslovne nežiada okamžité odoslanie.
- mark_read {rowid} / mark_unread {rowid} / archive {rowid} / create_task {rowid, title?} / create_event {rowid, summary, date?, time?}
- mark_all_read {} — označí VŠETKY neprečítané v Doručených (hromadne; použi keď user chce „označiť všetko prečítané")
- delete {rowid} / batch_approve {} / batch_delete {group: "spam"|"noise"} / empty_trash {}
- send_reply {rowid, body, subject?, attach?, to_addr?} — odpoveď odosielateľovi mailu `rowid`. `attach` = voliteľný zoznam príloh z INÝCH mailov: [{"rowid": N} = všetky prílohy mailu N | {"att_id": id} = konkrétna príloha | {"dok": id, "n": 1} = súbor dokladu z archívu Ekonomiky (osoba musí mať povolené posielanie príloh)]. Použi keď user chce odpovedať a priložiť dokumenty (faktúry, potvrdenia) nájdené v schránke — najprv ich over cez search_mails + list_attachments a v texte odpovede vymenuj priložené súbory. `to_addr` = voliteľný INÝ príjemca (napr. user chce „pošli to najprv mne na kontrolu" — pošli na jeho adresu namiesto odosielateľa).
- forward {rowid, to_addr, note?} — prepošle mail (vrátane pôvodných príloh) inému príjemcovi; `note` = voliteľný sprievodný text. Použi keď user chce „preposlať / forward / poslať doklad niekomu".

FORMÁT ODPOVEDE:
Najprv napíš odpoveď pre používateľa ako NORMÁLNY TEXT (slovensky, môže byť viacriadkový, bez JSON).
Ak potrebuješ nástroje alebo navrhuješ akcie, pripoj na ÚPLNÝ KONIEC blok (a nič za ním):
```actions
{"tool_calls": [{"name": "search_mails", "args": {"terms": ["anthropic"]}}], "done": false}
```
- `done`: false = ešte čakáš na výsledky READ nástrojov (budeš pokračovať v ďalšom kole); true = si hotový.
- Ak nepotrebuješ žiadne nástroje ani akcie, blok ÚPLNE VYNECHAJ.
- Najprv si READ nástrojmi over fakty (nevymýšľaj). Potom navrhni WRITE akcie a daj done=true.
- WRITE akcie iba NAVRHUJEŠ (používateľovi sa zobrazia ako tlačidlá na potvrdenie); NIKDY netvrď, že sú vykonané."""


def _ownership_ok(conn, user_id, rowid):
    try:
        return bool(conn.execute("SELECT 1 FROM emails WHERE rowid=? AND user_id=?",
                                 (int(rowid), user_id)).fetchone())
    except (TypeError, ValueError):
        return False


def _validate_write_args(name, args, conn, user_id, actor="chat", stage="navrh"):
    """Vráti (ok, err). Pre akcie nad konkrétnym mailom vynúti ownership. V6 akcie (so `schema`) → orchestrator_v6.
    actor/stage: F1 komunikačný firewall (11. 11. 2026, src/modules/comm_firewall.py) — stage navrh|vykonanie (confirm)."""
    if (ALLOWED_ACTIONS.get(name) or {}).get("schema") is not None:
        return _v6.validate_write(ALLOWED_ACTIONS[name], args, conn, user_id, actor=actor, stage=stage)
    if name in ("mark_read", "mark_unread", "archive", "delete", "create_task", "create_event",
                "send_reply", "forward", "save_draft"):
        if not _ownership_ok(conn, user_id, args.get("rowid")):
            return False, Tx("neplatný alebo cudzí rowid")
    if name == "batch_delete" and args.get("group") not in ("spam", "noise"):
        return False, Tx("group musí byť spam|noise")
    if name in ("send_reply", "save_draft") and not (args.get("body") or "").strip():
        return False, Tx("{name} vyžaduje body", name=name)
    if name in ("send_reply", "save_draft") and (args.get("to_addr") or "").strip() and \
            not actions._EMAIL_RE.match((args.get("to_addr") or "").strip()):
        return False, Tx("{name} to_addr musí byť platná e-mailová adresa", name=name)
    if name in ("send_reply", "save_draft") and args.get("attach") is not None:
        att = args["attach"]
        if not isinstance(att, list) or not att or len(att) > 20 or not all(
                isinstance(x, dict) and (x.get("att_id") or x.get("rowid") is not None or x.get("dok") or x.get("hlas")) for x in att):
            return False, Tx("attach musí byť neprázdny zoznam (max 20) položiek {att_id}, {rowid} alebo {dok, n} (doklad z archívu)")
        for x in att:
            if x.get("hlas"):   # K3 (19. 11. 2026): hlasová verzia odpovede vyrobená službou (src/modules/hlas_odpoved.py) — len send_reply
                from src.modules import hlas_odpoved
                if name != "send_reply" or not hlas_odpoved.subor(x["hlas"]):
                    return False, Tx("attach {hlas}: hlasový súbor neexistuje alebo ho akcia nepodporuje (len send_reply)")
                continue
            if x.get("dok"):   # menu Komunikácia M4 (16. 11. 2026): príloha z archívu Ekonomiky — len send_reply, overenie už pri návrhu
                if name != "send_reply":
                    return False, Tx("attach {dok} (doklad z archívu) podporuje len send_reply")
                from src.modules import archiv_prilohy
                try:
                    archiv_prilohy.subor(conn, user_id, x["dok"], x.get("n") or 1)
                except ValueError as e:
                    return False, f"attach: {e}"
                continue
            if x.get("rowid") is not None and not _ownership_ok(conn, user_id, x.get("rowid")):
                return False, Tx("attach obsahuje neplatný alebo cudzí rowid")
            if x.get("att_id"):
                a = db.get_attachment(conn, x["att_id"])
                if not a or a["user_id"] != user_id or not (a["file_path"] or ""):
                    # {rowid} vo vete je doslovný zápis argumentu nástroja – vrstva dosadí len miesto {1}
                    return False, Tx("attach: príloha {1} neexistuje alebo nie je stiahnutá — použi list_attachments {rowid} a vezmi att_id z výsledku",
                                     **{"1": x['att_id']})
    if name == "forward" and not actions._EMAIL_RE.match((args.get("to_addr") or "").strip()):
        return False, Tx("forward vyžaduje platnú e-mailovú adresu (to_addr)")
    if name in ("send_reply", "forward"):
        return _firewall_mail(name, args, conn, user_id, actor, stage)
    return True, None


def _firewall_mail(name, args, conn, user_id, actor, stage):
    """F1 firewall (11. 11. 2026): To = to_addr alebo odosielateľ mailu (send_reply), + Cc; deny → "firewall: …";
    skupina AUTO bez povinnej kópie → cc sa DOPLNÍ do args (nezamieta sa)."""
    from src.modules import comm_firewall
    to, acct = (args.get("to_addr") or "").strip(), None
    if name == "send_reply" and not to:
        r = conn.execute("SELECT from_addr, account_id FROM emails WHERE rowid=? AND user_id=?", (int(args.get("rowid")), user_id)).fetchone()
        to, acct = ((r["from_addr"] or "") if r else ""), (r["account_id"] if r else None)
    # M3 (16. 11. 2026): počet príloh pre firewall — send_reply = položky attach; forward = prílohy preposielaného mailu
    if name == "send_reply":
        n_att, spec = len(args.get("attach") or []), args.get("attach")
    else:
        e = conn.execute("SELECT id FROM emails WHERE rowid=? AND user_id=?", (int(args.get("rowid")), user_id)).fetchone()
        n_att, spec = (len(db.get_attachments(conn, e["id"], user_id)) if e else 0), [{"rowid": args.get("rowid")}]
    # Komunikácia v2 krok 4 (16. 11. 2026): poistke ide zoznam typov a veľkostí SKUTOČNÝCH súborov (tie isté, čo odídu); ak sa žiadny súbor
    # nenašiel na disku, ostáva počet ako doteraz (hlavný prepínač osoby platí rovnako)
    from src.modules import prilohy_typy
    att = (prilohy_typy.opis(actions._collect_attach_files(conn, user_id, spec)[0]) if n_att else []) or n_att
    fw = comm_firewall.check(conn, actor, "email", to, cc=args.get("cc"), account=acct, action=name, stage=stage, attachments=att)
    if not fw["allowed"]:
        return False, comm_firewall.error_text(fw)
    if fw.get("cc_add"):
        args["cc"] = ",".join([x for x in [(args.get("cc") or "").strip()] if x] + fw["cc_add"])
    return True, None


def popis_akcie(spec):
    """Popis akcie pre človeka v jazyku požiadavky (mimo požiadavky v jazyku inštalácie)."""
    return Tx(spec["label"])


def _akter(actor):
    return str(actor or "").strip().lower()


def _stlpec_aktera(conn):
    """Stĺpec chat_proposals.actor dopĺňa migrácia pri štarte služby (db_schema_v6.COLUMNS_V6). Skript centrály (scripts/claude_case.py)
    však pracuje nad databázou bežiacej služby aj skôr, než ju reštart prevedie – chýbajúci stĺpec sa preto doplní tou istou migráciou tu."""
    if "actor" not in db._columns(conn, "chat_proposals"):
        from src.store import db_schema_v6
        db_schema_v6.ensure_columns(conn)
        conn.commit()


def _adresat_navrhu(conn, user_id, name, args):
    """A2 (1. 12. 2026): komu alebo čomu akcia otvára cestu – ide do popisu návrhu vždy, nie len pri presmerovanej odpovedi. Človek tak
    pred potvrdením vidí adresáta preposlania, konceptu, odpovede, lístka poistky a prípad, ktorému sa zapína alebo vypína Auto."""
    if name in ("send_reply", "save_draft", "forward"):
        to = str(args.get("to_addr") or "").strip()
        if not to and name != "forward":   # odpoveď a koncept bez to_addr idú odosielateľovi pôvodnej správy
            try:
                r = conn.execute("SELECT from_addr FROM emails WHERE rowid=? AND user_id=?", (int(args.get("rowid")), user_id)).fetchone()
            except (TypeError, ValueError):
                r = None
            to = ((r["from_addr"] if r else "") or "").strip()
        return to
    if name == "comm_ticket_set":
        return str(args.get("adresa") or "").strip()
    if name == "case_auto_set":
        pripad = str(args.get("case_id") or "").strip()
        return Tx("{pripad}: zapnúť", pripad=pripad) if args.get("on") else Tx("{pripad}: vypnúť", pripad=pripad)
    return ""


def _mint_proposal(conn, user_id, name, args, spec, actor="chat"):
    """Uloží navrhnutú WRITE akciu do DB (prežije reštart) a vráti popis pre UI. O6 (30. 11. 2026): k návrhu sa uloží aktér, ktorý ho vytvoril."""
    _stlpec_aktera(conn)
    token = secrets.token_urlsafe(18)
    conn.execute("INSERT INTO chat_proposals(token,user_id,name,args,ts,actor) VALUES (?,?,?,?,?,?)",
                 (token, user_id, name, json.dumps(args, ensure_ascii=False), _now(), _akter(actor)))
    conn.commit()
    # krok 4e (23. 11. 2026): popis akcie v tabuľke ALLOWED_ACTIONS ostáva slovenský (je aj popisom nástroja pre AI – orchestrator_v6.registry);
    # pre človeka (tlačidlo návrhu, odpoveď robota v Telegrame) sa prekladá tu
    label = spec["label_fn"](conn, user_id, args) if spec.get("label_fn") else popis_akcie(spec)   # V6: mailbox_cleanup = dry-run v labeli
    if name in ("send_reply", "save_draft") and args.get("attach"):
        label += Tx(" + prílohy ({1})", **{"1": len(args['attach'])})
    komu = _adresat_navrhu(conn, user_id, name, args)   # A2: adresát vždy v popise (predtým len pri odpovedi s to_addr)
    if komu:
        label += f" → {komu}"
    return {"token": token, "name": name, "label": label,
            "destructive": bool(spec.get("destructive")), "args": {k: v for k, v in args.items() if not str(k).startswith("_")}}


def _history(conn, user_id, thread_id, limit=12):
    rows = conn.execute(
        "SELECT role, text FROM chats WHERE user_id=? AND thread_id=? ORDER BY ts DESC, rowid DESC LIMIT ?",
        (user_id, thread_id, limit)).fetchall()
    return list(reversed(rows))


def _save(conn, user_id, thread_id, role, text):
    conn.execute("INSERT INTO chats(id,user_id,thread_id,role,text,ts) VALUES (?,?,?,?,?,?)",
                 (str(uuid.uuid4()), user_id, thread_id, role, text, _now()))
    conn.commit()


def _parse(raw):
    """Kontrakt: voľný text (reply) + voliteľný ```actions {tool_calls, done} blok na konci.
    Reply ako text → žiadne JSON-escaping problémy. Fallback toleruje aj starý plný-JSON formát."""
    raw = (raw or "").strip()
    block, reply = None, raw
    m = re.search(r"```(?:actions|json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    if m:
        block = m.group(1)
        reply = (raw[:m.start()] + raw[m.end():]).strip()
    elif raw.startswith("{") and raw.endswith("}"):
        block, reply = raw, ""   # celé je JSON (starý formát)
    tool_calls, done = [], True
    if block is not None:
        d = None
        try:
            d = json.loads(block, strict=False)
        except Exception:
            try:
                d = engine.extract_json(block)
            except Exception:
                d = None
        if isinstance(d, dict):
            tc = d.get("tool_calls")
            tool_calls = tc if isinstance(tc, list) else []
            done = bool(d.get("done", True))
            if not reply:
                reply = (d.get("reply") or "").strip()
    return {"reply": reply[:4000], "tool_calls": tool_calls, "done": done}


def chat_turn(user_id, thread_id, question):
    """Jeden ťah orchestrátora. Vracia {ok, reply, proposed_actions[], results[]}."""
    question = (question or "").strip()
    if not question:
        return {"ok": False, "error": Tx("prázdna otázka")}
    if not _rate_ok(user_id):
        return {"ok": False, "error": Tx("príliš veľa požiadaviek — počkaj chvíľu (limit {_RATE_MAX}/{_RATE_WINDOW}s)", _RATE_MAX=_RATE_MAX, _RATE_WINDOW=_RATE_WINDOW)}
    thread_id = (thread_id or "main")[:60]
    conn = db.get_conn()
    try:
        settings = db.load_settings()
        hist = _history(conn, user_id, thread_id)
        _save(conn, user_id, thread_id, "user", question)
        hist_txt = "\n".join(f"{h['role']}: {h['text']}" for h in hist)
        transcript = (sanitize.wrap("HISTORIA", hist_txt) if hist_txt else "(žiadna)")
        results_log, proposed, tool_budget = [], [], MAX_TOOLS_PER_TURN
        reply_text, fed = "", ""
        for _round in range(MAX_ROUNDS):
            prompt = (
                "Si AI asistent integrovaný v aplikácii Email-Tasks (e-maily, úlohy, kalendár, prípady). "
                "Pomáhaš používateľovi spravovať schránku a vieš navrhnúť akcie nad ňou.\n\n"
                + sanitize.HARDENING + "\n\n" + jazyk_vystupov.pokyn("rozhovor", _TOOL_CATALOG) + "\n\n"   # krok 7: jazyk výstupov AI (slovensky bez zmeny)
                f"## Doterajšia konverzácia\n{transcript}\n\n"
                f"## Aktuálna požiadavka\n{sanitize.field(question, 4000)}\n\n"
                # A2 (1. 12. 2026): výsledky čítacích nástrojov nesú telá cudzích mailov → do výzvy idú v označenom bloku ako ostatné
                # nedôveryhodné údaje (ochranná veta sanitize.HARDENING hovorí práve o blokoch), nie ako voľný text
                + (f"## Výsledky nástrojov (z tohto ťahu)\n{sanitize.wrap('VYSLEDKY', json.dumps(results_log, ensure_ascii=False), 6000)}\n\n" if results_log else "")
                + "Napíš odpoveď ako text; akcie/nástroje (ak treba) daj do ```actions bloku na konci."
            )
            data = _parse(engine.run_claude(prompt, settings, ucel="rozhovor", user_id=user_id))
            reply_text = (data.get("reply") or reply_text or "").strip()
            calls = data.get("tool_calls") or []
            if not isinstance(calls, list) or not calls:
                break
            did_read = False
            for call in calls:
                if tool_budget <= 0:
                    break
                tool_budget -= 1
                name = (call or {}).get("name")
                args = (call or {}).get("args") or {}
                spec = ALLOWED_ACTIONS.get(name)
                if not spec:
                    results_log.append({"name": name, "error": Tx("neznámy nástroj")})
                    continue
                if spec["kind"] == "read":
                    ok, err = _v6.check_args(spec, args) if spec.get("schema") is not None else (True, None)   # V6: schéma READ args
                    if not ok:
                        results_log.append({"name": name, "error": err})
                        continue
                    try:
                        res = spec["handler"](conn, user_id, **(args if isinstance(args, dict) else {}))
                    except Exception as e:
                        res = {"error": f"{type(e).__name__}: {str(e)[:160]}"}
                    results_log.append({"name": name, "args": args, "result": res})
                    did_read = True
                else:
                    ok, err = _validate_write_args(name, args if isinstance(args, dict) else {}, conn, user_id)
                    if not ok:
                        results_log.append({"name": name, "error": err})
                        continue
                    proposed.append(_mint_proposal(conn, user_id, name, args, spec))
            if data.get("done") or not did_read:
                break
        _save(conn, user_id, thread_id, "assistant", reply_text or Txi("(bez odpovede)"))
        return {"ok": True, "reply": reply_text, "proposed_actions": proposed, "results": results_log}
    finally:
        conn.close()


def _zuzuje_hranice(row):
    """Vypnutie Auto prípadu (`case_auto_set` s `on` = false) hranice poistky len zužuje – je to vypínač, ktorý musí centrále ostať
    (pokyn správcu „vypni auto“). Zapnutie a všetky ostatné akcie hraníc ostávajú len na človeku.
    A9 (1. 12. 2026) – bežná práca centrály, ktorá hranice nemení, ostáva tiež: `case_party_set` BEZ adries (ciele, štýl, poznámky
    účastníka; adresy sa pri tom nemenia) a `case_tg_mode_set` späť na `service` (rozhovor sa vracia pod pravidlá služby; odovzdanie
    mostu = `local` potvrdí len človek)."""
    try:
        args = json.loads(row["args"] or "{}")
    except Exception:
        return False
    if row["name"] == "case_auto_set":
        return args.get("on") is False
    if row["name"] == "case_party_set":
        return "addresses" not in args
    if row["name"] == "case_tg_mode_set":
        return str(args.get("mode") or "service").strip().lower() == "service"
    return False


def _len_clovek(row):
    """Návrh akcie, ktorú vykoná len človek s overeným pôvodom (príznak `len_clovek` v registri, okrem zúženia hraníc)."""
    return bool((ALLOWED_ACTIONS.get(row["name"]) or {}).get("len_clovek")) and not _zuzuje_hranice(row)


def _potvrdenie_zamietnute(row, user_id, actor, cutoff):
    """O6 (30. 11. 2026): smie tento aktér návrh potvrdiť? → None alebo dôvod zamietnutia (návrh pri zamietnutí ostáva – nespáli sa).
    Človek s overeným pôvodom (relácia prehliadača, príkaz Telegramu) potvrdí každý svoj návrh. Bez neho: akciu, ktorá mení hranice
    komunikačnej poistky (`len_clovek` v registri), nepotvrdí nikto – ani aktér, ktorý ju navrhol; ostatné akcie len ten istý aktér
    (claude-auto teda potvrdí iba návrh, ktorý sám vytvoril). Meno aktéra samo nič nedokazuje (src/modules/povod.py).
    Neplatný, vypršaný alebo cudzí návrh tu neposudzuje – rieši ho volajúci ako doteraz."""
    if not row or (row["ts"] or "") < cutoff or row["user_id"] != user_id or povod.overeny():
        return None
    if _len_clovek(row):
        return Tx("akciu {name} vykoná len človek s overeným pôvodom – potvrď ju v aplikácii alebo príkazom v Telegrame", name=row["name"])
    if _akter(row["actor"]) != _akter(actor):
        return Tx("návrh vytvoril iný aktér – potvrdiť ho smie len ten istý aktér alebo človek v aplikácii")
    return None


def confirm_action(user_id, token, actor="chat"):
    """Vykoná predtým navrhnutú WRITE akciu po potvrdení userom (z chat_proposals). Re-validuje ownership + TTL.
    actor ∈ chat|telegram|mcp — V6 akcie (actor_arg) ho dostanú do auditu; V5 akcie ostávajú actor=chat."""
    if str(actor or "").strip().lower() in VYHRADENI_AKTERI:   # krok 3 (18. 11. 2026): aktér služby sa zvonka použiť nedá
        return {"ok": False, "error": Tx("aktér {actor} je vyhradený pre službu", actor=actor)}
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=_PROPOSAL_TTL)).isoformat()
    conn = db.get_conn()
    try:
        _stlpec_aktera(conn)
        row = conn.execute("SELECT user_id, name, args, ts, actor FROM chat_proposals WHERE token=?", (token,)).fetchone()
        zamietnute = _potvrdenie_zamietnute(row, user_id, actor, cutoff)   # O6: pôvod a aktér potvrdenia – pred spotrebovaním návrhu
        if zamietnute:   # A10 (1. 12. 2026): zamietnutý pokus ide do denníka – kto, akú akciu, prečo (kľúč návrhu sa nezapisuje, návrh ostáva platný)
            try:
                from src.modules import audit
                audit.log(conn, user_id, _akter(actor) or "?", "confirm_denied", row["name"], None, ok=False, commit=True,
                          detail="dovod=%s navrhol=%s" % ("len_clovek" if _len_clovek(row) else "iny_akter", _akter(row["actor"]) or "-"))
            except Exception as e:   # noqa: BLE001 — chyba zápisu do denníka nesmie zmeniť výsledok (zamietnutie platí)
                print(f"⚠️ záznam zamietnutého potvrdenia: {type(e).__name__}: {e}", flush=True)
            return {"ok": False, "error": zamietnute}
        conn.execute("DELETE FROM chat_proposals WHERE (token=? AND user_id=?) OR ts < ?", (token, user_id, cutoff))  # spotrebuj LEN vlastný + TTL cleanup (V6: cudzí pokus token nespáli)
        conn.commit()
        if not row or (row["ts"] or "") < cutoff:
            return {"ok": False, "error": Tx("návrh vypršal alebo neexistuje")}
        if row["user_id"] != user_id:
            return {"ok": False, "error": Tx("návrh patrí inému užívateľovi")}
        name = row["name"]
        try:
            args = json.loads(row["args"] or "{}")
        except Exception:
            args = {}
        spec = ALLOWED_ACTIONS.get(name)
        if not spec or spec["kind"] != "write":
            return {"ok": False, "error": Tx("neplatná akcia")}
        ok, err = _validate_write_args(name, args, conn, user_id, actor=actor, stage="vykonanie")   # F1 firewall: kontrola aj pri vykonaní
        if not ok:
            return {"ok": False, "error": err}
    finally:
        conn.close()
    try:
        res = spec["exec"](user_id, args, actor) if spec.get("actor_arg") else spec["exec"](user_id, args)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}
    if isinstance(res, dict) and res.get("ok") is False:
        # akcia vnútorne zlyhala — NEmaskovať ako úspech (UI by ukázalo „Vykonané")
        return {"ok": False, "error": res.get("error") or Tx("akcia zlyhala"), "action": name}
    _uvolni_znamenia(user_id, name)
    try:   # K3 (19. 11. 2026): osoba poslala hlasovú správu → výsledok nesie `hlas: {treba, dovod, akcia, args}` (centrála zavolá hlas_odpoved)
        from src.modules import hlas_odpoved
        hlas = hlas_odpoved.priznak(user_id, name, args, res, actor)
        if hlas is not None:
            res["hlas"] = hlas
    except Exception as e:   # noqa: BLE001 — akcia už prebehla; chyba príznaku sa len vypíše
        print(f"⚠️ príznak hlasu po akcii {name}: {type(e).__name__}: {e}", flush=True)
    return {"ok": True, "action": name, "result": res}


def _uvolni_znamenia(user_id, name):
    """Krok 2 centrály (18. 11. 2026): po potvrdenej akcii odoslania sa hneď uvoľnia znamenia Auto, na ktoré odpoveď už odišla
    (aj ručná – aktér claude po súhlase správcu). Chyba uvoľnenia nesmie pokaziť výsledok akcie, ktorá už prebehla – vypíše sa do logu."""
    from src.modules import centrala_znamenia
    if name not in centrala_znamenia.AKCIE_ODOSLANIA:
        return
    try:
        centrala_znamenia.uvolni_po_odpovedi(user_id)
    except Exception as e:   # noqa: BLE001
        print(f"⚠️ uvoľnenie znamení po {name}: {type(e).__name__}: {e}", flush=True)


# ── Sessions (konverzačné vlákna chatu) — owner-scoped ──────────────────────
def chat_history(user_id, thread_id):
    """Celá história jedného vlákna chronologicky (pre načítanie po reloade/prepnutí)."""
    thread_id = (thread_id or "main")[:60]
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT role, text, ts FROM chats WHERE user_id=? AND thread_id=? ORDER BY ts ASC, rowid ASC LIMIT 500",
            (user_id, thread_id)).fetchall()
        return {"ok": True, "thread_id": thread_id,
                "history": [{"role": r["role"], "text": r["text"], "ts": r["ts"]} for r in rows]}
    finally:
        conn.close()


def list_threads(user_id):
    """Zoznam vlákien usera: thread_id, title (prvá user-správa), count, last_ts. Najnovšie prvé."""
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT thread_id, role, text, ts FROM chats WHERE user_id=? ORDER BY ts ASC, rowid ASC",
            (user_id,)).fetchall()
        threads = {}
        for r in rows:
            t = threads.setdefault(r["thread_id"],
                                   {"thread_id": r["thread_id"], "title": None, "count": 0, "last_ts": None})
            t["count"] += 1
            t["last_ts"] = r["ts"]
            if t["title"] is None and r["role"] == "user":
                t["title"] = (r["text"] or "").strip()[:60]
        out = sorted(threads.values(), key=lambda x: x["last_ts"] or "", reverse=True)
        for t in out:
            if not t["title"]:
                t["title"] = Tx("(bez názvu)")
        return {"ok": True, "threads": out}
    finally:
        conn.close()


def delete_thread(user_id, thread_id):
    """Zmaže celé vlákno usera. Nevyriešené chat_proposals (bez thread_id) dožijú cez TTL."""
    thread_id = (thread_id or "").strip()[:60]
    if not thread_id:
        return {"ok": False, "error": Tx("chýba thread_id")}
    conn = db.get_conn()
    try:
        n = conn.execute("DELETE FROM chats WHERE user_id=? AND thread_id=?", (user_id, thread_id)).rowcount
        conn.commit()
        return {"ok": True, "deleted": n}
    finally:
        conn.close()


# ── V6 F4: nové akcie (orchestrator_v6) — registrácia do whitelistu + katalóg pre AI ─────────
from src.ai import orchestrator_v6 as _v6   # noqa: E402  (na konci: _v6 importuje moduly, ktoré importujú orchestrator lazy)
ALLOWED_ACTIONS.update(_v6.ACTIONS)
_TOOL_CATALOG += _v6.TOOL_CATALOG_ADDENDUM
