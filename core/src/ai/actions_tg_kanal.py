"""Komunikácia v2 – krok 7 (16. 11. 2026, plans/plan-komunikacia-v2-krok07-NAVRH-2026-11-16.md H5) — akcie kanála osobného bota
(Telegram Business vo v6) pre orchestrator_v6.

Registrácia: orchestrator_v6 na konci registra volá `ACTIONS.update(actions_tg_kanal.ACTIONS)` (vzor actions_kanaly).
  tg_kanal_set {enabled?, bot_username?, bc?, token_file?}  zápis: LEN správca, návrh → potvrdenie tokenom, audit tg_kanal_set;
                                                            režim AUTO (actor claude-auto) ju vykonať nesmie
  tg_kanal_stav {}                                          čítanie: len správca — stav vlákien, bot, spojenie, počítadlá, fronta
Zapnutie (enabled = true) vyžaduje zadané meno bota a existujúci súbor tokenu so správnymi právami — kontroluje sa len `stat`,
OBSAH SÚBORU TOKENU SA TU NEČÍTA (číta ho až vlákno kanála cez tg_kanal_api.nacitaj_token). Do auditu ide cesta k súboru (nie je
tajomstvo) a spojenie len skrátene; token nikdy. Zmena sa prejaví bez reštartu služby (tg_kanal.prebud)."""
import re

from src.store import db
from src.modules import audit, tg_kanal, tg_kanal_api, tg_kanal_von
from src import i18n
from src.i18n import Tx, Tx_

AI_AUTO_ACTOR = "claude-auto"
AI_AUTO_ACTORS = (AI_AUTO_ACTOR, "sluzba-auto")   # krok 3 (18. 11. 2026): aktér služby sa posudzuje rovnako ako claude-auto
AUDIT = "tg_kanal_set"
TOKEN_KEY = tg_kanal_api.TOKEN_KEY
_BOT = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")
_BC = re.compile(r"^[A-Za-z0-9_-]{4,128}$")


def _admin(conn, uid):
    r = conn.execute("SELECT role FROM users WHERE id=?", (int(uid),)).fetchone()
    return bool(r and r["role"] == "admin")


def _hodnoty(conn, a):
    """Skontrolované hodnoty z argumentov → {kľúč nastavenia: hodnota}; ValueError s dôvodom. Súbor tokenu sa neotvára."""
    zmeny = {}
    if a.get("bot_username") is not None:
        meno = str(a["bot_username"]).strip().lstrip("@")
        if not _BOT.match(meno):
            raise ValueError(Tx("meno bota má neplatný tvar (písmená, číslice, podčiarkovník; bez @)"))
        zmeny[tg_kanal.BOT_KEY] = meno
    if a.get("bc") is not None:
        bc = str(a["bc"]).strip()
        if bc and not _BC.match(bc):
            raise ValueError(Tx("identifikátor spojenia má neplatný tvar"))
        zmeny[tg_kanal.BC_KEY] = bc
    if a.get("token_file") is not None:
        cesta = str(a["token_file"]).strip()
        dovod = tg_kanal_api.over_subor(conn, cesta)
        if dovod:
            raise ValueError(dovod)
        zmeny[TOKEN_KEY] = cesta
    if a.get("enabled") is not None:
        zmeny[tg_kanal.ENABLED_KEY] = "1" if a["enabled"] else "0"
    if not zmeny:
        raise ValueError(Tx("nie je čo zmeniť (enabled, bot_username, bc alebo token_file)"))
    if zmeny.get(tg_kanal.ENABLED_KEY) == "1":
        if not (zmeny.get(tg_kanal.BOT_KEY) or (db.get_setting(conn, tg_kanal.BOT_KEY, 1) or "").strip()):
            raise ValueError(Tx("pred zapnutím kanála zadaj meno bota (bot_username) – kanál sa pripojí len k botovi s týmto menom"))
        dovod = tg_kanal_api.over_subor(conn, zmeny.get(TOKEN_KEY) or (db.get_setting(conn, TOKEN_KEY, 1) or "").strip())
        if dovod:
            raise ValueError(Tx("kanál sa nedá zapnúť: ") + dovod)
    return zmeny


def _v_set(conn, uid, a):
    if not _admin(conn, uid):
        return False, Tx("len admin")
    try:
        _hodnoty(conn, a)
    except ValueError as e:
        return False, str(e)
    return True, None


def _exec_set(uid, a, actor):
    if actor in AI_AUTO_ACTORS:
        return {"ok": False, "error": Tx("zmeny kanála osobného bota nie sú v režime AUTO povolené (len správca)")}
    conn = db.get_conn()
    try:
        if not _admin(conn, uid):
            return {"ok": False, "error": Tx("len admin")}
        zmeny = _hodnoty(conn, a)
        popis = ", ".join(f"{k.split('.', 1)[1]}={'…' + v[-4:] if k == tg_kanal.BC_KEY and v else v or '-'}" for k, v in sorted(zmeny.items()))
        audit.log(conn, uid, actor, AUDIT, "osobny-bot", None, ok=True, detail=popis)
        db.set_settings(conn, zmeny, 1)     # commit
        tg_kanal.prebud()
        return {"ok": True, "result": {"zmenene": sorted(k.split(".", 1)[1] for k in zmeny), "stav": stav(conn)}}
    except ValueError as e:
        conn.rollback()
        return {"ok": False, "error": str(e)}
    finally:
        conn.close()


def stav(conn):
    """Stav kanála pre akciu tg_kanal_stav, výsledok tg_kanal_set a kartu bota v záložke Kanály. Bez tokenu a bez celého identifikátora spojenia."""
    bc = (db.get_setting(conn, tg_kanal.BC_KEY, 1) or "").strip()
    fronta = conn.execute("SELECT COUNT(*), SUM(CASE WHEN error IS NOT NULL THEN 1 ELSE 0 END) FROM tg_outbox WHERE sent_at IS NULL").fetchone()
    miestne = tg_kanal.status()
    # akcia beží v procese služby (HTTP) → stav vlákna priamo; v inom procese (claude_case.py) → stav, ktorý služba zapisuje do nastavení
    sluzba = miestne if miestne["vlakno"] else (tg_kanal.stav_sluzby(conn) or {"stav": "neznamy", "dovod": Tx("služba stav kanála ešte nezapísala")})
    sluzba = dict(sluzba)
    for k in ("dovod", "spojenie"):                     # krok 7: uložené v jazyku inštalácie – čitateľovi s iným jazykom zo zdroja (slovensky bez zmeny)
        if k in sluzba:
            sluzba[k] = i18n.pre_citatela(sluzba[k])
    zapisane = sluzba.pop("odosielanie", None)          # krok 12a (O1): stav vlákna odosielania zapísaný službou (pre iný proces)
    return {"zapnuty": tg_kanal.zapnuty(conn), "prijem": sluzba,
            "odosielanie": _odosielanie(tg_kanal_von.status() if miestne["vlakno"] else zapisane, bool(miestne["vlakno"] or sluzba.get("zije")),
                                        int(fronta[0] or 0)),
            "bot_username": (db.get_setting(conn, tg_kanal.BOT_KEY, 1) or "").strip() or None,
            "token_file": (db.get_setting(conn, TOKEN_KEY, 1) or "").strip() or None,
            "spojenie_id": ("…" + bc[-4:]) if bc else None,
            "vo_fronte": int(fronta[0] or 0), "vo_fronte_s_chybou": int(fronta[1] or 0)}


def _odosielanie(st, zije, vo_fronte):
    """Krok 12a (O1): skutočný stav vlákna odosielania – beží / nebeží, veľkosť fronty, čas posledného odoslania a počítadlá.
    `st` = tg_kanal_von.status() (v procese služby priamo, v inom procese zo zápisu služby); None = služba ho ešte nezapísala."""
    if not isinstance(st, dict):
        return {"bezi": None, "dovod": Tx("služba stav odosielania ešte nezapísala"), "vo_fronte": vo_fronte, "posledne_odoslanie": None}
    bezi = bool(st.get("vlakno")) and zije
    return {"bezi": bezi, "dovod": None if bezi else (Tx("vlákno odosielania nebeží") if zije else Tx("služba stav dlhšie nezapísala")),
            "vo_fronte": vo_fronte, "posledne_odoslanie": st.get("posledne_odoslanie"),
            **{k: st.get(k) for k in ("odoslane", "zamietnute", "chyby", "posledna_chyba")}}


def _read_stav(conn, uid, **_):
    return stav(conn) if _admin(conn, uid) else {"error": Tx("len admin")}


ACTIONS = {
    "tg_kanal_set":  {"kind": "write", "destructive": False, "label": Tx_("Zapnúť / vypnúť alebo nastaviť kanál osobného bota (len admin)"), "actor_arg": True,
                      "schema": {"enabled": {"type": "bool", "desc": "true = kanál beží na tomto PC (aj po reštarte služby); false = stojí"},
                                 "bot_username": {"type": "str", "max": 40, "desc": "meno bota v Telegrame bez @ – musí súhlasiť s tokenom"},
                                 "bc": {"type": "str", "max": 128, "desc": "identifikátor spojenia Telegram Business; bežne sa zistí sám zo správy"},
                                 "token_file": {"type": "str", "max": 300, "desc": "úplná cesta k súboru tokenu (práva 600); obsah sa nečíta"}},
                      "validate": _v_set, "exec": _exec_set,
                      "desc": "Krok 7: kanál osobného bota (Telegram Business) priamo v službe – nahrádza most. LEN na výslovný pokyn správcu. "
                              "Most na druhom stroji musí byť pred zapnutím zastavený (dvaja klienti toho istého bota si berú správy)."},
    "tg_kanal_stav": {"kind": "read", "handler": _read_stav, "schema": {},
                      "desc": "Krok 7: stav kanála osobného bota – beží / stojí s dôvodom / pozastavený (iný klient), bot, spojenie, počítadlá, fronta. Len správca."},
}
