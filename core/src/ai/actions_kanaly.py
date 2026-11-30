"""Komunikácia v2 – krok 8 (16. 11. 2026, plans/plan-komunikacia-v2-krok08-2026-11-16.md) — zápisové akcie záložky „Kanály" pre orchestrator_v6.

Registrácia: orchestrator_v6 na konci registra volá `ACTIONS.update(actions_kanaly.ACTIONS)` (vzor actions_osoby). Všetky akcie: len správca
(users.role = 'admin'), návrh → potvrdenie tokenom, audit v module kanaly. Režim AUTO (actor claude-auto) ich vykonať nesmie.
Skupina (`chat_id`) musí existovať v nastaveniach bota (configs/groups.json — číta sa len na čítanie). Nastavenia bota sa tu NEMENIA.
UI (ui/komunikacia_skupiny.js) volá tie isté akcie cez POST /api/chat/action + /api/chat/confirm.
Krok 8b (16. 11. 2026, plans/plan-komunikacia-v2-krok08b-2026-11-16.md): skupina má vlastné pravidlá (src/modules/skupiny.py) — `skupina_set`
rozšírené o profil, model, stupeň, limity, cieľ, súkromné chaty a oprávnenia; nové `skupina_priloha_set` (prílohy podľa typu a smeru) a čítacia
`kontext_get` (čie pravidlá platia pre správu z daného chatu; len správca).
"""
from src.store import db
from src.modules import kanaly, komunikacia as komunikacia_mod, skupiny
from src.store.db_schema_komunikacia import SMERY, TYPY_PRILOH
from src.i18n import Tx, Tx_

AI_AUTO_ACTOR = "claude-auto"
AI_AUTO_ACTORS = (AI_AUTO_ACTOR, "sluzba-auto")   # krok 3 (18. 11. 2026): aktér služby sa posudzuje rovnako ako claude-auto
_CHAT = {"type": "str", "required": True, "max": 24, "desc": "číslo chatu skupiny (z nastavení bota)"}
_OSOBA = {"type": "str", "required": True, "max": 40}


def _v_skupina(conn, uid, a):
    """Len správca; skupina musí byť v nastaveniach bota; neznámy typ prílohy sa odmietne už pri návrhu."""
    r = conn.execute("SELECT role FROM users WHERE id=?", (int(uid),)).fetchone()
    if not (r and r["role"] == "admin"):
        return False, Tx("len admin")
    try:
        kanaly.skupina_alebo_chyba(conn, a.get("chat_id"))
        if a.get("prilohy_von") is not None:
            kanaly._typy(a["prilohy_von"])
    except ValueError as e:
        return False, str(e)
    return True, None


def _v_clen(conn, uid, a):
    ok, err = _v_skupina(conn, uid, a)
    if not ok:
        return ok, err
    if not komunikacia_mod.osoba_get(conn, str(a.get("osoba_id") or "").strip()):
        return False, Tx("osoba neexistuje")
    return True, None


def _exec(fn):
    """Vlastné spojenie + commit (vzor actions_osoby._exec_osoba); režim AUTO zmeny kanálov vykonať nesmie."""
    def run(uid, a, actor):
        if actor in AI_AUTO_ACTORS:
            return {"ok": False, "error": Tx("zmeny kanálov nie sú v režime AUTO povolené (len správca)")}
        conn = db.get_conn()
        try:
            res = fn(conn, uid, a, actor); conn.commit()
            return {"ok": True, "result": res}
        except ValueError as e:
            conn.rollback(); return {"ok": False, "error": str(e)}
        finally:
            conn.close()
    return run


def _read_kontext(conn, uid, bot=None, chat_id=None, tg_user_id=None, **_):
    """Čítacia akcia kontext_get (krok 8b): len správca (centrála ju volá pod účtom správcu, actor claude)."""
    r = conn.execute("SELECT role FROM users WHERE id=?", (int(uid),)).fetchone()
    if not (r and r["role"] == "admin"):
        return {"error": Tx("len admin")}
    return skupiny.kontext(conn, bot, chat_id, tg_user_id)


_ANO_NIE = {"type": "bool"}
ACTIONS = {
    "skupina_set":      {"kind": "write", "destructive": False, "label": Tx_("Zmeniť pravidlá Telegram skupiny (len admin)"), "actor_arg": True,
                         "schema": {"chat_id": _CHAT, "povolene": _ANO_NIE,
                                    "prilohy_von": {"type": "str", "max": 60, "desc": "typy príloh, ktoré bot smie do skupiny poslať, oddelené čiarkou: "
                                                    "obrazok, dokument, video, zvuk, ostatne; prázdne = žiadny typ (podrobne: skupina_priloha_set)"},
                                    "poznamka": {"type": "str", "max": kanaly.TEXT_MAX["poznamka"]},
                                    # krok 8b: vlastné pravidlá skupiny — rovnaké hodnoty a kontroly ako pri osobe (osoba_set)
                                    "profil": {"type": "str", "max": 40, "desc": "id profilu odpovedí; prázdne = bez profilu"},
                                    "model": {"type": "str", "max": 10, "desc": "fable | opus | sonnet | haiku | prázdne = model bota"},
                                    "stupen": {"type": "int", "min": 1, "max": 3, "desc": "čo AI smie v skupine: 1 len rozhovor | 2 aj čítanie | 3 aj zápis"},
                                    "limit_den": {"type": "int", "min": 0, "max": komunikacia_mod.LIMIT_MAX, "desc": "0 = bez vlastného limitu"},
                                    "limit_hod": {"type": "int", "min": 0, "max": 100, "desc": "0 = bez hodinového limitu"},
                                    "oneskorenie_s": {"type": "int", "min": 0, "max": 3600}, "kontext_n": {"type": "int", "min": 1, "max": 50},
                                    "ciel": {"type": "str", "max": komunikacia_mod.CIEL_MAX, "desc": "cieľ rozhovoru (vnútorný); prázdne = zrušiť"},
                                    "sukromne": {"type": "bool", "desc": "pravidlá skupiny platia aj pre súkromný chat člena s botom skupiny"},
                                    "prijem": _ANO_NIE, "odoslanie": _ANO_NIE, "media_prijem": _ANO_NIE, "media_odoslanie": _ANO_NIE},
                         "validate": _v_skupina,
                         "exec": _exec(lambda conn, uid, a, actor: skupiny.skupina_nastav(conn, uid, a["chat_id"], actor,
                                                                                         **{k: a[k] for k in skupiny.POLIA if k in a})),
                         "desc": "Krok 8 + 8b: mení len uvedené polia. Pravidlá platia pre všetkých členov skupiny rovnako (bez ohľadu na účet a rolu "
                                 "osoby); bot ich začne dodržiavať po prepojení (krok 10). Nastavenia bota sa nemenia."},
    "skupina_priloha_set": {"kind": "write", "destructive": False, "label": Tx_("Povoliť alebo zakázať typ prílohy pre Telegram skupinu (len admin)"), "actor_arg": True,
                         "schema": {"chat_id": _CHAT, "typ": {"type": "str", "required": True, "max": 10, "enum": TYPY_PRILOH},
                                    "smer": {"type": "str", "required": True, "max": 4, "enum": SMERY, "desc": "von = AI → skupina, dnu = skupina → my"},
                                    "povolene": {"type": "bool", "required": True},
                                    "max_mb": {"type": "int", "min": 0, "max": 100, "desc": "najväčšia veľkosť jednej prílohy (len smer von); 0 = predvolená"}},
                         "validate": _v_skupina,
                         "exec": _exec(lambda conn, uid, a, actor: skupiny.skupina_priloha_nastav(conn, uid, a["chat_id"], a["typ"], a["smer"],
                                                                                                 a["povolene"], a.get("max_mb"), actor)),
                         "desc": "Krok 8b: prílohy skupiny podľa typu a smeru (rovnaké typy a predvolené hodnoty ako pri osobe); platí pod hlavnými "
                                 "prepínačmi skupiny media_odoslanie / media_prijem (skupina_set)."},
    "kontext_get":      {"kind": "read", "handler": _read_kontext,
                         "schema": {"bot": {"type": "str", "required": True, "max": 40, "desc": "kľúč bota (skupiny obsluhuje bat_bot)"},
                                    "chat_id": {"type": "str", "required": True, "max": 24, "desc": "číslo chatu, z ktorého správa prišla"},
                                    "tg_user_id": {"type": "str", "max": 24, "desc": "Telegram číslo odosielateľa (súkromný chat: rovnaké ako chat_id)"}},
                         "desc": "Krok 8b: čie pravidlá platia pre správu — {typ: osoba | skupina | spravca, skupina: úplné pravidlá skupiny vrátane textu "
                                 "pre AI | null, osoba_id}. Len správca."},
    "skupina_clen_add": {"kind": "write", "destructive": False, "label": Tx_("Priradiť osobu k Telegram skupine (len admin)"), "actor_arg": True,
                         "schema": {"chat_id": _CHAT, "osoba_id": _OSOBA, "rola": {"type": "str", "max": kanaly.TEXT_MAX["rola"], "desc": "rola v skupine, voľný text"},
                                    "poznamka": {"type": "str", "max": kanaly.TEXT_MAX["poznamka"]}},
                         "validate": _v_clen,
                         "exec": _exec(lambda conn, uid, a, actor: kanaly.clen_pridaj(conn, uid, a["chat_id"], a["osoba_id"], actor, a.get("rola"), a.get("poznamka"))),
                         "desc": "Krok 8: existujúca osoba; už priradenej osobe upraví rolu / poznámku. Evidencia správcu — členstvo v Telegrame sa nemení."},
    "skupina_clen_del": {"kind": "write", "destructive": False, "label": Tx_("Zrušiť priradenie osoby k Telegram skupine (len admin)"), "actor_arg": True,
                         "schema": {"chat_id": _CHAT, "osoba_id": _OSOBA},
                         "validate": _v_skupina,
                         "exec": _exec(lambda conn, uid, a, actor: kanaly.clen_odober(conn, uid, a["chat_id"], a["osoba_id"], actor)),
                         "desc": "Krok 8: len evidencia správcu — z Telegram skupiny sa nikto neodstraňuje."},
}
