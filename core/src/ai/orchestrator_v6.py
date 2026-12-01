"""Orchestrátor V6 F4 — nové akcie pre jednu príkazovú plochu (web chat · Telegram · Claude Code MCP).

Registrácia: orchestrator.py na konci volá `ALLOWED_ACTIONS.update(ACTIONS)` a pripája TOOL_CATALOG_ADDENDUM.
Každá akcia má `schema` (typy, povinné, enum → check_args + JSON Schema pre MCP), `validate` (ownership:
rowid/account/case/action patrí user_id; admin pre set_role) a pre WRITE `exec(uid, args, actor)` s `actor_arg=True`
(actor ∈ chat|telegram|mcp → audit_log.actor). READ handler(conn, user_id, **args) — vykoná sa hneď, kompaktný výstup,
bez tiel mailov. WRITE = návrh v chat_proposals (orchestrator._mint_proposal) → confirm_action (rovnaká cesta ako UI).
run_action() = priame volanie jednej akcie mimo AI slučky (Telegram príkazy, POST /api/chat/action pre MCP).
Spec docs/V6-SPEC.md §3/F4 bod 1. Súbor je oddelený, aby orchestrator.py neprekročil 800 riadkov.
"""
import json   # A0 (9. 11. 2026): kroky akcie automation_run

from src.store import db
from src.modules import actions_flags, audit, cases_v6, maintenance, notify_matrix, policy, roles as roles_mod
from src.modules import groups as groups_mod   # F3 (5. 11. 2026)
from src.modules import komunikacia as komunikacia_mod   # K0 KOMUNIKÁCIA (12. 11. 2026)

_T = {"int": "integer", "str": "string", "bool": "boolean"}

# krok 12b (16. 11. 2026): súbor rozdelený bez zmeny logiky – obsluhy akcií sú v orchestrator_v6_core / orchestrator_v6_case;
# tu spätný import (register ACTIONS ich používa pod pôvodnými menami)
from src.ai.orchestrator_v6_core import (  # noqa: F401
    SIMULATE_MAX, CASE_MAILS, _is_admin, _owns_account, _owns_mail, _owns_case_action, _v_key, _v_rowid, _v_action, _v_account, _v_mute, _v_set_role,
    _read_mailbox_report, _read_list_policies, _read_policy_simulate, _read_case_detail, _exec_policy, _exec_watch, _exec_unwatch, _exec_case_status,
    _exec_mute, _exec_set_role, _exec_cleanup, _label_cleanup
)
from src.ai.orchestrator_v6_case import (  # noqa: F401
    _read_case_context, _v_case_ctx, _exec_ctx, _read_case_auto, _exec_auto, _v_admin_case, _exec_ticket, _exec_automation_run, _v_automation_key,
    _read_tg_lookup, _read_tg_outbox, _exec_tg, _read_msg_threads, _read_msg_thread, _v_msg_thread, _exec_msg_send
)
from src.i18n import Tx, Tx_


# ── schéma argumentov ────────────────────────────────────────────────────────
def check_args(spec, args):
    """Typová kontrola + normalizácia podľa spec['schema'] (in-place). → (ok, err). Kľúče začínajúce '_' = interné (preskočia sa)."""
    if not isinstance(args, dict):
        return False, Tx("args musí byť objekt")
    schema = spec.get("schema") or {}
    for k, rule in schema.items():
        v = args.get(k)
        if v is None or (isinstance(v, str) and not v.strip() and rule["type"] != "str"):
            if rule.get("required"):
                return False, Tx("chýba povinný argument {k}", k=k)
            args.pop(k, None)
            continue
        t = rule["type"]
        if t == "int":
            if isinstance(v, bool) or not (isinstance(v, int) or (isinstance(v, str) and v.strip().lstrip("-").isdigit())):
                return False, Tx("{k} musí byť celé číslo", k=k)
            v = int(v)
            if rule.get("min") is not None and v < rule["min"]:
                return False, Tx("{k} musí byť ≥ {1}", k=k, **{"1": rule['min']})
            if rule.get("max") is not None and v > rule["max"]:
                return False, Tx("{k} musí byť ≤ {1}", k=k, **{"1": rule['max']})
        elif t == "bool":
            v = v.strip().lower() in ("1", "true", "ano", "áno", "yes", "on") if isinstance(v, str) else bool(v)
        else:
            if not isinstance(v, (str, int)) or isinstance(v, bool):
                return False, Tx("{k} musí byť reťazec", k=k)
            v = str(v).strip()
            if rule.get("required") and not v:
                return False, Tx("{k} nesmie byť prázdny", k=k)
            if len(v) > rule.get("max", 500):
                return False, Tx("{k} je pridlhý (max {1})", k=k, **{"1": rule.get('max', 500)})
        if rule.get("enum") and v not in rule["enum"]:
            return False, Tx("{k} musí byť jedno z: {1}", k=k, **{"1": ', '.join(map(str, rule['enum']))})
        args[k] = v
    unknown = sorted(k for k in args if k not in schema and not str(k).startswith("_"))
    if unknown:
        return False, Tx("neznáme argumenty: {1}", **{"1": ', '.join(unknown)})
    return True, None


def json_schema(spec):
    """JSON Schema (MCP inputSchema) zo spec['schema']; akcie bez schémy → voľný objekt."""
    schema = spec.get("schema")
    if schema is None:
        return {"type": "object", "additionalProperties": True}
    props, req = {}, []
    for k, rule in schema.items():
        p = {"type": _T[rule["type"]]}
        if rule.get("desc"):
            p["description"] = rule["desc"]
        if rule.get("enum"):
            p["enum"] = list(rule["enum"])
        props[k] = p
        if rule.get("required"):
            req.append(k)
    out = {"type": "object", "properties": props, "additionalProperties": False}
    if req:
        out["required"] = req
    return out


def validate_write(spec, args, conn, user_id, actor="chat", stage="navrh"):
    ok, err = check_args(spec, args)
    if not ok:
        return False, err
    v = spec.get("validate")
    ok, err = v(conn, user_id, args) if v else (True, None)
    if ok and spec.get("firewall"):   # F1 komunikačný firewall (11. 11. 2026): msg_send (chat) / tg_send (tg)
        ok, err = _firewall(spec["firewall"], args, conn, user_id, actor, stage)
    return ok, err


def _firewall(channel, args, conn, user_id, actor, stage):
    """chat: adresát = prípad vlákna (msg_threads.case_id) alebo e-maily ostatných členov; tg: chat_id kontaktu prípadu."""
    from src.modules import comm_firewall
    if channel == "hlas":   # K3 (19. 11. 2026): hlasová verzia odoslanej odpovede – pravidlo a nastavenie tu, kanálová poistka pri odoslaní súboru
        from src.modules import hlas_odpoved
        return hlas_odpoved.over_akciu(conn, user_id, args, actor, stage)
    if channel == "auto":   # Komunikácia v2 krok 1 (16. 11. 2026): auto_send → poistka skutočnej akcie odoslania (send_reply / tg_send / msg_send)
        return actions_auto.over_odoslanie(conn, user_id, args, actor, stage)
    if channel == "chat":
        t = conn.execute("SELECT case_id FROM msg_threads WHERE id=?", (int(args["thread_id"]),)).fetchone()
        cid = ((t["case_id"] if t else "") or "").strip().lower()
        to = [cid] if cid else [r["email"] for r in conn.execute(
            "SELECT u.email FROM msg_members m JOIN users u ON u.id=m.user_id WHERE m.thread_id=? AND m.user_id<>?", (int(args["thread_id"]), int(user_id)))]
        fw = comm_firewall.check(conn, actor, "chat", to, case_id=cid or None, action="msg_send", stage=stage)
    else:
        from src.modules import messages_tg
        chat = messages_tg.chat_for_case(conn, user_id, args["case_id"])
        media, att = (args.get("media") or "").strip(), 0   # M3 (16. 11. 2026): obrázok = príloha
        if media:   # krok 4 (16. 11. 2026): typ a veľkosť skutočného súboru; súbor, ktorý na disku nie je = počet 1 ako doteraz
            import os
            from src.modules import prilohy_typy
            att = prilohy_typy.opis([{"path": media if os.path.isabs(media) else os.path.join(db.BASE_DIR, media)}]) or 1
        fw = comm_firewall.check(conn, actor, "tg", chat or "", case_id=args["case_id"], action="tg_send", stage=stage, attachments=att)
    return (True, None) if fw["allowed"] else (False, comm_firewall.error_text(fw))


# ── registry ─────────────────────────────────────────────────────────────────


_LIDA = {"lida_session": {"type": "str", "max": 40, "desc": "id LIDA session (z lida_init), prepojenie na históriu"},
         "lida_imprint": {"type": "str", "max": 20, "desc": "číslo LIDA odtlačku (#N)"}}
_CASE = {"case_id": {"type": "str", "required": True, "max": 200, "desc": "id prípadu (doména alebo e-mail); '*' = globálny profil užívateľa"}}


_KEY = {"key": {"type": "str", "required": True, "max": 200, "desc": "email:<adresa> | domain:<doména> (alebo holá adresa/doména)"}}
_ROWID = {"rowid": {"type": "int", "required": True, "min": 1, "desc": "rowid mailu (z list_mails/search_mails)"}}
_ACTION = {"action_id": {"type": "int", "required": True, "min": 1, "desc": "id vyžadovanej akcie prípadu (case_actions)"}}
_ACCOUNT = {"account_id": {"type": "str", "required": True, "max": 80, "desc": "id účtu (napr. example-org-example-org)"}}

ACTIONS = {
    "mailbox_report":   {"kind": "read", "handler": _read_mailbox_report, "schema": _ACCOUNT,
                         "desc": "Report schránky: priečinky, počty, MB, top odosielatelia INBOXu, kvóta (read-only IMAP)."},
    "list_policies":    {"kind": "read", "handler": _read_list_policies, "schema": {},
                         "desc": "Zoznam sender policy usera (kľúč, verdikt, zdroj, scope, hits) + režimy per verdikt."},
    "policy_simulate":  {"kind": "read", "handler": _read_policy_simulate,
                         "schema": {"limit": {"type": "int", "min": 1, "max": SIMULATE_MAX, "desc": "posledných N mailov (default 50)"}},
                         "desc": "Test mode: čo by policy urobila s poslednými N mailmi (bez zápisu)."},
    "case_detail":      {"kind": "read", "handler": _read_case_detail,
                         "schema": {"case_id": {"type": "str", "required": True, "max": 200, "desc": "id prípadu (doména alebo e-mail)"}},
                         "desc": "Detail prípadu: stav, úroveň, owner rola, sledovatelia, akcie, posledné maily (bez tiel)."},
    "list_groups":      {"kind": "read", "handler": groups_mod.orch_list_groups, "schema": {},   # F3 (5. 11. 2026): skupiny mailov (src/modules/groups.py)
                         "desc": "F3: zoznam skupín mailov usera (id, názov, auto/user, pravidlá, počty celkom/nepreč./otvorené)."},
    "group_set":        {"kind": "write", "destructive": False, "label": Tx_("Skupina mailov: vytvoriť / upraviť / skryť / zlúčiť"), "actor_arg": True,
                         "schema": groups_mod.GROUP_SET_SCHEMA, "validate": groups_mod.orch_v_group, "exec": groups_mod.orch_group_set,
                         "desc": "F3: zápis mail_groups (owner, audit group_set); skupina = pohľad, nič nevykonáva."},
    "set_sender_policy": {"kind": "write", "destructive": False, "label": Tx_("Nastaviť policy odosielateľa"), "actor_arg": True,
                          "schema": {**_KEY, "verdict": {"type": "str", "required": True, "enum": policy.VERDICTS},
                                     "force": {"type": "bool", "desc": "doména má prednosť pred email: pravidlami (all)"},
                                     "reason": {"type": "str", "max": 300}},
                          "validate": _v_key, "exec": lambda uid, a, actor: _exec_policy(uid, a, actor),
                          "desc": "Zapíše sender_policy (scope me, source user)."},
    "watch_sender":     {"kind": "write", "destructive": False, "label": Tx_("Sledovať odosielateľa (policy watch + prípad)"), "actor_arg": True,
                         "schema": {**_KEY, "reason": {"type": "str", "max": 300},
                                    "title": {"type": "str", "max": 120, "desc": "názov prípadu (nepovinné; aj existujúcemu prípadu)"}},   # 120 = cases_create.NAZOV_MAX
                         "validate": _v_key, "exec": _exec_watch,
                         "desc": "Policy watch + sledovaný prípad pre adresu/doménu; title = názov prípadu."},
    "unwatch_sender":   {"kind": "write", "destructive": False, "label": Tx_("Prestať sledovať odosielateľa"), "actor_arg": True,
                         "schema": dict(_KEY), "validate": _v_key, "exec": _exec_unwatch,
                         "desc": "Zruší policy watch/case a sledovanie prípadu."},
    "case_done":        {"kind": "write", "destructive": False, "label": Tx_("Akcia prípadu → hotová"), "actor_arg": True,
                         "schema": dict(_ACTION), "validate": _v_action, "exec": _exec_case_status("done"),
                         "desc": "Označí vyžadovanú akciu prípadu ako hotovú."},
    "case_reject":      {"kind": "write", "destructive": False, "label": Tx_("Akcia prípadu → zamietnutá"), "actor_arg": True,
                         "schema": dict(_ACTION), "validate": _v_action, "exec": _exec_case_status("rejected"),
                         "desc": "Zamietne vyžadovanú akciu prípadu."},
    "mute_event":       {"kind": "write", "destructive": False, "label": Tx_("Stíšiť udalosť (kanál none)"), "actor_arg": True,
                         "schema": {"role_id": {"type": "str", "required": True, "max": 40, "desc": "id roly usera"},
                                    "event": {"type": "str", "required": True, "enum": notify_matrix.EVENTS}},
                         "validate": _v_mute, "exec": _exec_mute, "desc": "notify_rules: kanál none pre rolu × udalosť."},
    "set_role":         {"kind": "write", "destructive": False, "label": Tx_("Priradiť/odobrať rolu (admin)"), "actor_arg": True,
                         "schema": {"user_id": {"type": "int", "min": 1, "desc": "cieľový user (default ja)"},
                                    "role_id": {"type": "str", "required": True, "max": 40},
                                    "on": {"type": "bool", "required": True, "desc": "true = priradiť, false = odobrať"}},
                         "validate": _v_set_role, "exec": _exec_set_role, "desc": "Len admin."},
    "flag_mail":        {"kind": "write", "destructive": False, "label": Tx_("Hviezdička (\\Flagged)"), "actor_arg": True,
                         "schema": dict(_ROWID), "validate": _v_rowid,
                         "exec": lambda uid, a, actor: actions_flags.flag(a["rowid"], uid, actor=actor),
                         "desc": "IMAP-first \\Flagged → policy watch + prípad úrovne 2."},
    "unflag_mail":      {"kind": "write", "destructive": False, "label": Tx_("Zrušiť hviezdičku"), "actor_arg": True,
                         "schema": dict(_ROWID), "validate": _v_rowid,
                         "exec": lambda uid, a, actor: actions_flags.unflag(a["rowid"], uid, actor=actor),
                         "desc": "IMAP-first odstránenie \\Flagged."},
    "msg_threads_read": {"kind": "read", "handler": _read_msg_threads,
                         "schema": {"case_id": {"type": "str", "max": 200, "desc": "prípad (voliteľné): vlákna viazané na prípad; bez neho moje vlákna"}},
                         "desc": "F8 Správy: vlákna chatu (viazané na prípad alebo všetky moje) s poslednými správami."},
    "msg_thread_read":  {"kind": "read", "handler": _read_msg_thread,
                         "schema": {"thread_id": {"type": "int", "required": True, "min": 1}, "after": {"type": "int", "min": 0, "desc": "len správy s id > after"}},
                         "desc": "F8 Správy: správy jedného vlákna (členovia, prílohy)."},
    "case_auto_check":  {"kind": "read", "handler": _read_case_auto, "schema": {**_CASE},
                         "desc": "F9 auto: smie Claude odpovedať automaticky? {allowed, reason, count_today, limit, human_replied}."},
    "case_auto_set":    {"kind": "write", "destructive": False, "label": Tx_("Zapnúť/vypnúť auto odpovede prípadu (len admin)"), "actor_arg": True,
                         "schema": {**_CASE, "on": {"type": "bool", "required": True}}, "validate": _v_admin_case,
                         "exec": _exec_auto(lambda m, conn, uid, a, actor: {"auto": m.set_auto(conn, uid, a["case_id"], bool(a["on"]), actor=actor)})},
    "case_auto_log":    {"kind": "write", "destructive": False, "label": Tx_("Zapísať automatickú odpoveď (e-mail) do auditu auto"), "actor_arg": True,
                         "schema": {**_CASE, "channel": {"type": "str", "required": True, "enum": ("email", "chat", "telegram")},
                                    "ref": {"type": "str", "required": True, "max": 200, "desc": "Message-ID alebo id správy"},
                                    "summary": {"type": "str", "max": 300}},
                         "exec": _exec_auto(lambda m, conn, uid, a, actor: {"count_today": m.log_reply(conn, uid, a["case_id"], a["channel"], a["ref"], a.get("summary") or "")})},
    "automation_run":   {"kind": "write", "destructive": False, "label": Tx_("Zapísať beh automatizácie"), "actor_arg": True,   # A0 (9. 11. 2026)
                         "schema": {"key": {"type": "str", "required": True, "max": 80, "desc": "key automatizácie z registra (automations.key)"},
                                    "status": {"type": "str", "required": True, "enum": ("ok", "warn", "error", "skipped")},
                                    "vysledok": {"type": "str", "max": 2000}, "odkaz": {"type": "str", "max": 500, "desc": "URL / cesta (session záznam)"},
                                    "chyba": {"type": "str", "max": 2000}, "trigger_ref": {"type": "str", "max": 200, "desc": "`<zdroj>:<id>` – dedup"},
                                    "kroky": {"type": "str", "max": 4000, "desc": "JSON zoznam krokov (texty alebo {nazov, stav, ms, detail}) alebo 'a → b → c'"}},
                         "validate": _v_automation_key, "exec": _exec_automation_run,
                         "desc": "A0: centrála/agent zapíše beh rutiny (automation_runs) – bez obsahu mailov a adries."},
    "msg_send":         {"kind": "write", "destructive": False, "label": Tx_("Odoslať správu do chatu (Správy)"), "actor_arg": True,
                         "schema": {"thread_id": {"type": "int", "required": True, "min": 1}, "body": {"type": "str", "required": True, "max": 20000}},
                         "validate": _v_msg_thread, "exec": _exec_msg_send, "firewall": "chat",   # F1 firewall 11. 11. 2026
                         "desc": "F8 Správy: odošle správu za admina (kind=claude) — až po potvrdení tokenom (rozhodnutie 30. 9. 2026: vždy po ok)."},
    "case_context":     {"kind": "read", "handler": _read_case_context, "schema": dict(_CASE),
                         "desc": "Kontext prípadu po vrstvách (* → doména → peers → prípad): inštrukcie, tón, ciele, stratégia, taktika, fakty, poznámky + účastníci a vzťahy."},
    "case_context_set": {"kind": "write", "destructive": False, "label": Tx_("Zapísať sekciu kontextu prípadu"), "actor_arg": True,
                         "schema": {**_CASE, "section": {"type": "str", "required": True, "enum": ("instructions", "tone", "goals", "strategy", "tactics", "facts", "notes")},
                                    "content": {"type": "str", "required": True, "max": 8000},
                                    "mode": {"type": "str", "enum": ("replace", "append"), "desc": "append = pripojí (denník notes); default replace"},
                                    "reason": {"type": "str", "max": 300}, **_LIDA},
                         "validate": _v_case_ctx,
                         "exec": _exec_ctx(lambda m, conn, uid, a, actor: m.set_section(
                             conn, uid, a["case_id"], a["section"], a["content"], actor=actor, mode=a.get("mode") or "replace",
                             reason=a.get("reason"), lida_session_id=a.get("lida_session"), lida_imprint_id=a.get("lida_imprint"))),
                         "desc": "Zapíše/pripojí sekciu kontextu prípadu (verzia + história + LIDA session)."},
    "case_link_set":    {"kind": "write", "destructive": False, "label": Tx_("Prepojiť prípady"), "actor_arg": True,
                         "schema": {**_CASE, "related_case_id": {"type": "str", "required": True, "max": 200},
                                    "relation": {"type": "str", "required": True, "enum": ("same_person", "child_of")}},
                         "validate": _v_case_ctx,
                         "exec": _exec_ctx(lambda m, conn, uid, a, actor: m.add_link(conn, uid, a["case_id"], a["related_case_id"], a["relation"], actor=actor)),
                         "desc": "same_person = dve adresy tej istej osoby; child_of = prípad patrí pod nadradený (doména)."},
    "case_party_set":   {"kind": "write", "destructive": False, "label": Tx_("Účastník prípadu a jeho ciele"), "actor_arg": True,
                         "schema": {**_CASE, "name": {"type": "str", "required": True, "max": 120},
                                    "addresses": {"type": "str", "max": 400, "desc": "e-maily oddelené čiarkou"},
                                    "role": {"type": "str", "max": 80}, "style": {"type": "str", "max": 1000},
                                    "goals": {"type": "str", "max": 4000, "desc": "JSON zoznam [{goal, status: identified|assumed, evidence, date}]"},
                                    "notes": {"type": "str", "max": 2000}, **_LIDA},
                         "validate": _v_case_ctx,
                         "exec": _exec_ctx(lambda m, conn, uid, a, actor: m.set_party(
                             conn, uid, a["case_id"], a["name"], addresses=a.get("addresses"), role=a.get("role"), style=a.get("style"),
                             goals=a.get("goals"), notes=a.get("notes"), actor=actor, lida_session_id=a.get("lida_session"),
                             lida_imprint_id=a.get("lida_imprint"))),
                         "desc": "Upsert účastníka (protistrany) prípadu s cieľmi identified/assumed."},
    # ── F10 (12. 10. 2026): Telegram ako tretí kanál prípadu (most na office-server ↔ služba), plán telegram-business-most/docs/plan-tri-kanaly-v1 ──
    "tg_case_lookup":   {"kind": "read", "handler": _read_tg_lookup, "schema": {"chat_id": {"type": "int", "required": True, "min": 1}},
                         "desc": "Telegram chat_id → prípad (case_parties.addresses obsahuje tg:<chat_id>) alebo {case_id: null}."},
    "osoba_karta":      {"kind": "read", "handler": komunikacia_mod.orch_osoba_karta,   # K0 KOMUNIKÁCIA (12. 11. 2026, plán v2 §5 K0)
                         "schema": {"kanal": {"type": "str", "required": True, "max": 10, "desc": "email | tg"},
                                    "hodnota": {"type": "str", "required": True, "max": 200, "desc": "e-mail adresa alebo Telegram chat_id"}},
                         "desc": "K0: karta osoby pre centrálu — stav, rola, profil (charakter + text), oprávnenia, moduly (rola_pristup), limit, dnešný počet, kanály, prípady; neznámy kanál → {stav: neznamy}."},
    "tg_in":            {"kind": "write", "destructive": False, "label": Tx_("Prijatá Telegram správa → vlákno prípadu"), "actor_arg": True,
                         "schema": {"chat_id": {"type": "int", "required": True, "min": 1}, "message_id": {"type": "int", "required": True, "min": 1},
                                    "text": {"type": "str", "required": True, "max": 8000}, "ts": {"type": "str", "max": 40, "desc": "ISO čas prijatia"},
                                    "sender_name": {"type": "str", "max": 120}, "from_owner": {"type": "bool", "desc": "true = odpoveď vlastníka v chate (prednosť človeka)"},
                                    "forma": {"type": "str", "enum": ("text", "hlas", "priloha"), "desc": "K3: forma vstupu; hlas = osoba poslala hlasovú správu (text je jej prepis)"}},
                         "exec": _exec_tg(lambda m, conn, uid, a, actor: m.record_in(conn, uid, a["chat_id"], a["message_id"], a["text"], ts=a.get("ts"), sender_name=a.get("sender_name"), from_owner=bool(a.get("from_owner")), forma=a.get("forma"))),
                         "desc": "Most: zapíše prijatú správu do hlavného vlákna prípadu (📱) a spustí upozornenie/auto ako chat; chat bez prípadu → case_id null."},
    "tg_send":          {"kind": "write", "destructive": False, "label": Tx_("Odoslať Telegram správu kontaktu prípadu (cez most)"), "actor_arg": True,
                         "schema": {**_CASE, "text": {"type": "str", "required": True, "max": 4000}, "media": {"type": "str", "max": 500}}, "validate": _v_case_ctx,   # F14: media = obrázok (sendPhoto); krok 7: pri zapnutom kanáli osobného bota 5 typov príloh do 50 MB
                         "firewall": "tg",   # F1 firewall 11. 11. 2026
                         "exec": _exec_tg(lambda m, conn, uid, a, actor: m.send(conn, uid, a["case_id"], a["text"], actor=actor, media_path=a.get("media"), hlas=bool(a.get("_hlas")), priznak=a.get("_navrh"))),   # _hlas: len interne z hlas_odpoved (K3)
                         "desc": "Odpoveď prípadu kanálom Telegram: fronta tg_outbox (doručí most alebo kanál osobného bota vo v6) + záznam v Správach; počíta sa do auto limitu. "
                                 "media = súbor z data/tg_media | data/attachments: obrázok do 5 MB vždy; pri zapnutom kanáli vo v6 aj dokument, video, zvuk (do 50 MB) podľa karty osoby."},
    "tg_outbox_pull":   {"kind": "read", "handler": _read_tg_outbox, "schema": {"limit": {"type": "int", "min": 1, "max": 50}},
                         "desc": "Most: nevybavené Telegram odpovede {items: [{id, case_id, chat_id, text, created_at}]}."},
    "tg_outbox_ack":    {"kind": "write", "destructive": False, "label": Tx_("Potvrdiť doručenie Telegram odpovede"), "actor_arg": True,
                         "schema": {"id": {"type": "int", "required": True, "min": 1}, "message_id": {"type": "int", "min": 1}, "error": {"type": "str", "max": 300}},
                         "exec": _exec_tg(lambda m, conn, uid, a, actor: m.outbox_ack(conn, uid, a["id"], message_id=a.get("message_id"), error=a.get("error"))),
                         "desc": "Most po sendMessage: message_id = doručené; error = ostáva vo fronte, chyba zapísaná."},
    "case_model_set":   {"kind": "write", "destructive": False, "label": Tx_("Nastaviť model Claude pre odpovede prípadu (len admin)"), "actor_arg": True,
                         "schema": {**_CASE, "model": {"type": "str", "max": 10, "desc": "fable | opus | sonnet | haiku | prázdne = model centrály"}},
                         "validate": _v_admin_case,
                         "exec": _exec_tg(lambda m, conn, uid, a, actor: m.set_model(conn, uid, a["case_id"], a.get("model") or "", actor=actor)),
                         "desc": "Model podľa osoby; centrála deleguje písanie odpovede agentovi s týmto modelom."},
    "comm_ticket_set":  {"kind": "write", "destructive": False, "label": Tx_("Povoliť adresáta na 24 h (ticket komunikačného firewallu, len admin)"), "actor_arg": True,   # F1 firewall 11. 11. 2026
                         "schema": {"adresa": {"type": "str", "required": True, "max": 200, "desc": "e-mail alebo Telegram chat_id"},
                                    "dovod": {"type": "str", "max": 200}, "hodiny": {"type": "int", "min": 1, "max": 168, "desc": "platnosť (default 24)"}},
                         "validate": _v_admin_case, "exec": _exec_ticket,
                         "desc": "Komunikačný firewall: jednorazové povolenie adresáta mimo skupín (JEDNORAZOVO, limit 5/deň) — len po ok správcu."},
    # ── F12 (12. 10. 2026): režim „lokálne mostom" (plán telegram-business-most/docs/plan-ziak-damius-v1) ──
    "tg_record_sent":   {"kind": "write", "destructive": False, "label": Tx_("Zapísať správu odoslanú mostom (režim local) do vlákna prípadu"), "actor_arg": True,
                         "schema": {"chat_id": {"type": "int", "required": True, "min": 1}, "message_id": {"type": "int", "min": 1},
                                    "text": {"type": "str", "required": True, "max": 8000}, "label": {"type": "str", "max": 80, "desc": "napr. rola/model alebo 'súhrn'"},
                                    "ts": {"type": "str", "max": 40, "desc": "ISO čas odoslania"}},
                         "exec": _exec_tg(lambda m, conn, uid, a, actor: m.record_sent_result(conn, uid, a["chat_id"], a["text"], message_id=a.get("message_id"), label=a.get("label") or "", actor=actor, ts=a.get("ts"))),
                         "desc": "Most po vlastnej odpovedi (tg_mode local): archív odpovede v Správach (📱 out); idempotentné podľa message_id; chat bez prípadu → case_id null."},
    "case_tg_mode_set": {"kind": "write", "destructive": False, "label": Tx_("Nastaviť režim Telegram kanála prípadu (len admin)"), "actor_arg": True,
                         "schema": {**_CASE, "mode": {"type": "str", "max": 10, "desc": "service (odpovedá centrála) | local (odpovedá most, služba archivuje)"}},
                         "validate": _v_admin_case,
                         "exec": _exec_tg(lambda m, conn, uid, a, actor: m.set_tg_mode(conn, uid, a["case_id"], a.get("mode") or "service", actor=actor)),
                         "desc": "local = tg_in bez upozornenia/Auto, odpoveď píše most (rola + model per chat), história v Správach; service = pôvodné správanie."},
    "mailbox_cleanup":  {"kind": "write", "destructive": True, "label": Tx_("NATRVALO vyčistiť schránku (šum/blok, staršie ako N d)"),
                         "actor_arg": True, "label_fn": _label_cleanup,
                         "schema": {**_ACCOUNT, "max_age_days": {"type": "int", "min": 1, "max": 3650, "desc": "default z mailbox_maintenance (30)"}},
                         "validate": _v_account, "exec": _exec_cleanup,
                         "desc": "Návrh obsahuje dry-run (počty per odosielateľ, MB); vykonanie = mbox záloha + zmazanie UNFLAGGED."},
}

from src.ai import actions_osoby   # menu Komunikácia v1 (16. 11. 2026): osoba_set, osoba_opravnenie_set, osoba_kanal_add/del (samostatný súbor kvôli limitu 800 riadkov)
ACTIONS.update(actions_osoby.ACTIONS)
from src.ai import actions_auto   # Komunikácia v2 krok 1 (16. 11. 2026): auto_draft (AI motor bez nástrojov), auto_send (odoslanie uloženého návrhu)
ACTIONS.update(actions_auto.ACTIONS)
from src.ai import actions_kanaly   # Komunikácia v2 krok 8 + 8b (16. 11. 2026): skupina_set, skupina_priloha_set, skupina_clen_add/del, kontext_get
ACTIONS.update(actions_kanaly.ACTIONS)
from src.ai import actions_tg_kanal   # Komunikácia v2 krok 7 (16. 11. 2026): tg_kanal_set, tg_kanal_stav — kanál osobného bota (Telegram Business) vo v6
ACTIONS.update(actions_tg_kanal.ACTIONS)
from src.ai import actions_comm   # Komunikácia v2 krok 10a (16. 11. 2026): comm_system_rezim_set — režim poistky systémového odosielania
ACTIONS.update(actions_comm.ACTIONS)
from src.ai import actions_ulohy   # krok C.1 (23. 11. 2026): tasks_open, create_task_manual, update_task, set_task_status — úlohy bez priameho prístupu do databázy
ACTIONS.update(actions_ulohy.ACTIONS)
from src.ai import actions_udalosti   # 24. 11. 2026: events_open, create_event_manual, update_event_manual, delete_event_manual — kalendár bez väzby na e-mail
ACTIONS.update(actions_udalosti.ACTIONS)
from src.ai import actions_kos   # 25. 11. 2026: trash_open, restore_mail — Kôš/Archív pre centrálu (obnova omylom zmazaných správ)
ACTIONS.update(actions_kos.ACTIONS)

# O6 (30. 11. 2026): akcie, ktoré menia hranice komunikačnej poistky (komu smie AI a služba písať, čím a v akom režime). Navrhnúť ich smie
# každý aktér ako doteraz; VYKONAJÚ sa len pri overenom ľudskom pôvode potvrdenia (src/modules/povod.py – relácia prehliadača, príkaz
# Telegramu správcu). Jeden príznak v registri (`len_clovek`), jedna kontrola pri vykonaní (orchestrator.confirm_action). Nová akcia
# osoba_* / skupina_* / comm_* / tg_kanal_* sem patrí tiež (stráži tests/test_bezp_poistka_povod.py).
HRANICE_POISTKY = (
    "comm_ticket_set", "case_auto_set",
    "osoba_set", "osoba_nova", "osoba_opravnenie_set", "osoba_kanal_add", "osoba_kanal_del", "osoba_nastroj_set", "osoba_priloha_set", "osoba_sablona_pouzi",
    "skupina_set", "skupina_priloha_set", "skupina_clen_add", "skupina_clen_del",
    "tg_kanal_set", "comm_povod_rezim_set", "comm_system_rezim_set",
    # A9 (1. 12. 2026): rola (správca patrí do skupiny INTERNE), adresy účastníka prípadu (adresát skupiny AUTO, číslo rozhovoru Telegramu)
    # a odovzdanie rozhovoru mostu. Bežná práca centrály ostáva: orchestrator._zuzuje_hranice (účastník bez adries, režim späť na service).
    "set_role", "case_party_set", "case_tg_mode_set",
)
for _meno in HRANICE_POISTKY:
    ACTIONS[_meno]["len_clovek"] = True

# Schémy pôvodných V5 akcií (len pre MCP tools/list — orchestrator.py ich validuje po svojom)
LEGACY_SCHEMAS = {
    "list_mails": {"folder": {"type": "str", "enum": ("archived", "trash")}, "state": {"type": "str", "enum": ("unread", "read")},
                   "limit": {"type": "int", "min": 1, "max": 50}},
    "search_mails": {"query": {"type": "str", "required": True, "max": 200, "desc": "výrazy oddelené medzerou"},
                     "limit": {"type": "int", "min": 1, "max": 25}},
    "mail_detail": {"rowid": _ROWID["rowid"]}, "list_attachments": {"rowid": _ROWID["rowid"]},
    "list_tasks": {}, "list_events": {}, "list_cases": {}, "ekonomika_qa": {"question": {"type": "str", "required": True, "max": 500}},
    "mark_read": dict(_ROWID), "mark_unread": dict(_ROWID), "archive": dict(_ROWID), "delete": dict(_ROWID),
    "create_task": {**_ROWID, "title": {"type": "str", "max": 200}},
    "create_event": {**_ROWID, "summary": {"type": "str", "required": True, "max": 200}, "date": {"type": "str", "max": 10},
                     "time": {"type": "str", "max": 5}, "duration_min": {"type": "int", "min": 5, "max": 1440}, "location": {"type": "str", "max": 200}},
    "save_draft": {**_ROWID, "body": {"type": "str", "required": True, "max": 20000}, "subject": {"type": "str", "max": 200},
                   "to_addr": {"type": "str", "max": 200}, "reason": {"type": "str", "max": 200}},
    "send_reply": {**_ROWID, "body": {"type": "str", "required": True, "max": 20000}, "subject": {"type": "str", "max": 200},
                   "to_addr": {"type": "str", "max": 200}},
    "forward": {**_ROWID, "to_addr": {"type": "str", "required": True, "max": 200}, "note": {"type": "str", "max": 2000}},
    "mark_all_read": {}, "batch_approve": {}, "batch_delete": {"group": {"type": "str", "required": True, "enum": ("spam", "noise")}},
    "empty_trash": {},
}

TOOL_CATALOG_ADDENDUM = """
V6 — ďalšie nástroje (rovnaké pravidlá: READ hneď, WRITE len návrh):
READ:
- mailbox_report {account_id} — stav schránky účtu: priečinky, počty, MB, top odosielatelia INBOXu, kvóta.
- list_policies {} — sender policy usera (kľúč email:/domain:, verdikt case|watch|normal|noise|block, zdroj, hits) + režimy.
- policy_simulate {limit?} — čo by policy urobila s poslednými N mailmi (bez zápisu).
- list_groups {} — F3 skupiny mailov (id, názov, auto/user, pravidlá senders/domains/prefixes/regex, počty celkom/nepreč./otvorené).
- case_detail {case_id} — detail prípadu (stav, úroveň, owner rola, sledovatelia, akcie #id, posledné maily bez tiel).
- osoba_karta {kanal, hodnota} — K0: karta osoby podľa kanála (email adresa | tg chat_id): stav registrovany/neregistrovany, rola, profil
  odpovedí (text), oprávnenia (odoslanie…), moduly s prístupom, limit/dnes, kanály, prípady; {stav: neznamy} = neznámy kontakt. Čítaj PRED odpoveďou v AUTO.
- kontext_get {bot, chat_id, tg_user_id?} — len admin: čie pravidlá platia pre správu z Telegram chatu (osoba | skupina | spravca) + pravidlá skupiny.
- tg_kanal_stav {} — len admin: stav kanála osobného bota (Telegram Business vo v6): beží / stojí s dôvodom / pozastavený (iný klient), fronta.
- osoba_sablony_list {} / osoba_sablona_nahlad {osoba_id, sablona} — len admin: šablóny oprávnení a čo by šablóna osobe zmenila (nič nezapisuje).
- auto_draft {case_id} — LEN pre centrálu v režime AUTO: návrh automatickej odpovede napíše AI motor služby bez nástrojov; vráti typ
  (odpoved | eskalacia | system | podklad | zapis | prieskum | ticho | nepovolene), text, dotaz, dovod, podvrh, stupen a token_navrhu. V chate ho nevolaj.
- tasks_open {prefix?, due_do?, limit?} — otvorené úlohy s id podľa začiatku názvu a termínu (due_do = najneskôr v tento deň, RRRR-MM-DD).
- events_open {od?, do?, limit?} — udalosti kalendára s id, ktoré zasahujú do rozsahu dátumov (bez od = od dnes; RRRR-MM-DD).
- trash_open {odosielatel?, priecinok?: "trash"|"archived", limit?} — správy v Koši (alebo v Archíve): id (rowid), od, predmet, dátum, kategória, hviezdička.
- case_context {case_id} — kontext prípadu po vrstvách (globálny profil '*' → doména → tá istá osoba → prípad): inštrukcie, tón,
  ciele, stratégia, taktika, fakty, poznámky + účastníci s cieľmi (identified/assumed) + vzťahy. Čítaj PRED prácou s prípadom.
WRITE (návrhy):
- case_context_set {case_id, section, content, mode?, reason?, lida_session?, lida_imprint?} — zapíše/pripojí sekciu kontextu
  (notes = denník, mode append). Inštrukcie/tón/ciele/stratégiu/taktiku meň len na výslovný pokyn užívateľa.
- case_link_set {case_id, related_case_id, relation} — same_person | child_of.
- case_party_set {case_id, name, addresses?, role?, style?, goals?, notes?} — účastník prípadu a jeho ciele.
- set_sender_policy {key, verdict, force?, reason?} — „šum"/„blok"/„normal"/„watch" pre adresu alebo doménu (key = email:… | domain:…).
- group_set {op, group_id?, name?, senders?, domains?, subject_prefixes?, subject_regex?, triage_hint?, default_action?, merge_into?} — skupina mailov (pohľad).
- watch_sender {key, title?} / unwatch_sender {key} — sledovať / prestať sledovať odosielateľa (policy watch + prípad);
  title = názov prípadu (najviac 120 znakov), dá sa zadať aj pre existujúci prípad.
- case_done {action_id} / case_reject {action_id} — rozhodnutie o vyžadovanej akcii prípadu (id z case_detail/list_cases).
- mute_event {role_id, event} — stíšiť notifikáciu (kanál none) pre rolu × udalosť.
- set_role {user_id?, role_id, on} — len admin.
- flag_mail {rowid} / unflag_mail {rowid} — hviezdička (\\Flagged) na maile.
- restore_mail {ids? ("12,13" – rowid z trash_open) | odosielatel? (adresa alebo doména), limit?} — obnoví správy z Koša/Archívu do Doručených
  (IMAP-first, nič neposiela); navrhni, keď používateľ hľadá správu, ktorá sa omylom dostala do Koša.
- create_task_manual {title, due?, notes?} / update_task {task_id, title?, due?, notes?} / set_task_status {task_id, status: open|done}
  — úloha bez väzby na e-mail, jej úprava a dokončenie (id úlohy z tasks_open; due = RRRR-MM-DD, prázdne = bez termínu).
- create_event_manual {summary, date, time?, date_end?, time_end?, location?, notes?} / update_event_manual {event_id, summary?, date?, time?,
  date_end?, time_end?, location?, notes?} / delete_event_manual {event_id} (DEŠTRUKTÍVNE) — udalosť kalendára bez väzby na e-mail, aj viacdňová
  (date_end); dátum RRRR-MM-DD, čas HH:MM; bez time začiatok 09:00, bez time_end koniec = začiatok + 60 min v deň date_end; zmena času = nové date.
- comm_ticket_set {adresa, dovod?, hodiny?} — len admin: povoliť adresáta mimo skupín firewallu na 24 h (JEDNORAZOVO).
- osoba_set {osoba_id, auto?, charakter?, dalsie_profily? ("id,id" – najviac 2 ďalšie profily popri hlavnom; "" = žiadny), model?, limit_den?, aktivny?, meno?, poznamka?, stupen? (1|2|3), ciel?, oneskorenie_s?, kontext_n?,
  limit_hod?, praca_centraly? (true = posunuté veci osoby vybaví centrála)} / osoba_nova {meno, kanal, hodnota, charakter, model?, limit_den?, poznamka?} (osoba bez účtu) / osoba_opravnenie_set {osoba_id, kluc, hodnota}
  / osoba_kanal_add {osoba_id, kanal, hodnota} / osoba_kanal_del {…} — len admin, LEN na výslovný pokyn správcu (id osoby z osoba_karta).
- osoba_nastroj_set {osoba_id, nastroj: read|grep|glob|websearch|webfetch, on} — len admin, LEN na výslovný pokyn správcu: strop nástrojov
  AI chatu nad správou pre účet osoby (používateľ si smie zapnúť len povolené).
- osoba_priloha_set {osoba_id, typ: obrazok|dokument|video|zvuk|ostatne, smer: von|dnu, povolene, max_mb?} — len admin, LEN na výslovný pokyn
  Bohuslava: ktorý typ prílohy smie AI osobe poslať (von, s najväčšou veľkosťou v MB) a ktorý smie osoba poslať nám (dnu).
- osoba_sablona_pouzi {osoba_id, sablona: ziak|uctovnik|ucastnik_skolenia|zakaznik} — len admin, LEN na výslovný pokyn správcu; návrh vypíše rozdiely.
- skupina_set {chat_id, povolene?, poznamka?, profil?, model?, stupen?, limit_den?, limit_hod?, oneskorenie_s?, kontext_n?, ciel?, sukromne?, prijem?,
  odoslanie?, media_prijem?, media_odoslanie?, prilohy_von?} / skupina_priloha_set {chat_id, typ, smer, povolene, max_mb?} / skupina_clen_add {chat_id,
  osoba_id, rola?, poznamka?} / skupina_clen_del {chat_id, osoba_id} — len admin, LEN na výslovný pokyn správcu: pravidlá Telegram skupiny (platia
  pre všetkých jej členov rovnako, bez ohľadu na účet a rolu osoby) a osoby priradené k skupine.
- tg_kanal_set {enabled?, bot_username?, bc?, token_file?} — len admin, LEN na výslovný pokyn správcu: zapnúť / vypnúť kanál osobného bota vo v6.
- comm_system_rezim_set {rezim: zapisuj|vynucuj} — len admin, LEN na výslovný pokyn správcu: režim poistky systémových správ a modulov.
- comm_povod_rezim_set {rezim: zapisuj|vynucuj} — len admin, LEN na výslovný pokyn správcu: režim overeného pôvodu aktéra (vynucuj len z obrazovky).
- auto_send {navrh, text?} — LEN pre centrálu: odošle uložený návrh z auto_draft kanálom prípadu (rovnaká poistka ako send_reply / tg_send /
  msg_send); `text` (oprava) smie len actor claude po „ok“ správcu, režim AUTO text meniť nesmie.
- mailbox_cleanup {account_id, max_age_days?} — DEŠTRUKTÍVNE: natrvalo zmaže z INBOXu staré maily od odosielateľov so šum/blok policy;
  návrh obsahuje dry-run (počty, MB), pred mazaním sa robí mbox záloha. Navrhni len na výslovnú žiadosť."""


# ── priame vykonanie (Telegram / MCP / POST /api/chat/action) ────────────────
def run_action(conn, user_id, name, args, actor="chat"):
    """Jedna akcia mimo AI slučky. READ → {ok, kind:'read', name, result}; WRITE → {ok, kind:'write', name, proposal}
    (vykoná sa až confirm_action). Whitelist + schéma + ownership rovnako ako v chat_turn."""
    from src.ai import orchestrator as orch
    if str(actor or "").strip().lower() in orch.VYHRADENI_AKTERI:   # krok 3 (18. 11. 2026): aktér služby sa zvonka (skript, HTTP, MCP) použiť nedá
        return {"ok": False, "error": Tx("aktér {actor} je vyhradený pre službu", actor=actor)}
    spec = orch.ALLOWED_ACTIONS.get(name)
    if not spec:
        return {"ok": False, "error": Tx("neznámy nástroj: {name}", name=name)}
    if not isinstance(args, dict):
        return {"ok": False, "error": Tx("args musí byť objekt")}
    args = dict(args)
    if spec.get("schema") is not None:
        ok, err = check_args(spec, args)
        if not ok:
            return {"ok": False, "error": err}
    if spec["kind"] == "read":
        try:
            res = spec["handler"](conn, user_id, **args)
        except Exception as e:
            res = {"error": f"{type(e).__name__}: {str(e)[:160]}"}
        bad = isinstance(res, dict) and (res.get("error") or res.get("ok") is False)
        return {"ok": not bad, "kind": "read", "name": name, "result": res, **({"error": res.get("error")} if bad else {})}
    ok, err = orch._validate_write_args(name, args, conn, user_id, actor=actor, stage="navrh")   # F1 firewall: actor rozhoduje o skupine
    if not ok:
        return {"ok": False, "error": err}
    return {"ok": True, "kind": "write", "name": name, "proposal": orch._mint_proposal(conn, user_id, name, args, spec, actor=actor),
            "hint": Tx("vykoná sa až po potvrdení (confirm token)")}


def reject_proposal(conn, user_id, token):
    n = conn.execute("DELETE FROM chat_proposals WHERE token=? AND user_id=?", (token or "", int(user_id))).rowcount
    conn.commit()
    return {"ok": n > 0, **({} if n else {"error": Tx("návrh nenájdený alebo cudzí")})}


def registry():
    """Zoznam nástrojov pre MCP tools/list a GET /api/chat/actions (name, kind, destructive, description, inputSchema)."""
    from src.ai import orchestrator as orch
    out = []
    for name, spec in orch.ALLOWED_ACTIONS.items():
        sch = spec if spec.get("schema") is not None else {"schema": LEGACY_SCHEMAS.get(name)}
        desc = spec.get("desc") or spec.get("label") or name
        if spec["kind"] == "write":
            desc += " [WRITE → návrh, potvrď nástrojom confirm]" + (" [DEŠTRUKTÍVNE]" if spec.get("destructive") else "")
        out.append({"name": name, "kind": spec["kind"], "destructive": bool(spec.get("destructive")),
                    "description": desc, "inputSchema": json_schema(sch)})
    return out
