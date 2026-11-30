"""Komunikácia v2 – krok 7 (16. 11. 2026): kanál osobného bota (Telegram Business) priamo vo v6 – vlákno PRÍJMU.
Plány: plans/plan-komunikacia-v2-krok07-NAVRH-2026-11-16.md (variant A), …-krok07-2026-11-16.md (schválené), …-krok07-doplnok-most-deprecated-….md.

Nahrádza most na druhom stroji: dlhé spojenie `getUpdates` (len typy Telegram Business) → src/modules/tg_kanal_prijem.sprava →
messages_tg.record_in. Odosielanie robí samostatné vlákno src/modules/tg_kanal_von.py (fronta tg_outbox). AI sa tu nevolá.
Nastavenia (settings správcu, user 1; predvolené v db.APP_DEFAULTS):
  tg_kanal.enabled       "1" = kanál beží; PREDVOLENE "0". Zapína / vypína LEN akcia správcu tg_kanal_set (src/ai/actions_tg_kanal.py).
                         Hodnota ostáva v nastaveniach → po reštarte služby kanál nabehne sám len vtedy, ak bol zapnutý.
  tg_kanal.token_file    cesta k súboru tokenu (číta LEN tg_kanal_api.nacitaj_token a len pri zapnutom kanáli)
  tg_kanal.bot_username  očakávané meno bota – musí súhlasiť s odpoveďou getMe, inak kanál stojí (ochrana pred cudzím tokenom)
  tg_kanal.bc            identifikátor spojenia Telegram Business (zistí sa zo správy / udalosti spojenia alebo ho zadá správca)
  tg_kanal.offset        pozícia getUpdates (prežije reštart)
  tg_kanal.stav          stav vlákna služby (JSON; zapisuje služba pri zmene a raz za minútu) – vidí ho aj iný proces (scripts/claude_case.py)
                         krok 12a (16. 11. 2026): obsahuje aj kľúč `odosielanie` = stav vlákna odosielania (tg_kanal_von.status())
KÝM JE KANÁL VYPNUTÝ: vlákno len každých KONTROLA_S sekúnd prečíta nastavenie z DB – k Telegramu sa nepripája a súbor tokenu neotvára.

„409 Conflict" (správy toho istého bota číta iný klient – napr. sa zapol deprecated most): OKAMŽITÉ upozornenie správcovi (najviac raz
za hodinu), zásah v Štíte vstupu, kanál sa POZASTAVÍ a skúša sa pripojiť znova každých 5 minút. Trvalo sa neukončí.
Chyba siete: čakanie 2–60 s. Chyba vlákna nikdy nezhodí službu. Token sa nikde nevypisuje (tg_kanal_api._maska)."""
import json
import threading
import time
from datetime import datetime, timezone

from src.store import db
from src.modules import audit, spravca, stit
from src.modules import tg_kanal_api as api
from src.modules import tg_kanal_prijem as prijem
from src import i18n
from src.i18n import Tx_


def Txi(text, /, **hodnoty):
    """Text stavu kanála v jazyku inštalácie, ktorý si pamätá svoj zdroj (krok 7 angličtiny, 23. 11. 2026): stav sa zapisuje do nastavenia
    a číta ho aj iný proces; čitateľ s iným jazykom si dôvod a spojenie preloží zo zdroja (i18n.pre_citatela). Navonok obyčajný text."""
    return i18n.so_zdrojom(i18n.Txi(text, **hodnoty), text, hodnoty)

U = prijem.U
ACTOR = prijem.ACTOR
ENABLED_KEY, BOT_KEY, BC_KEY, OFFSET_KEY = "tg_kanal.enabled", "tg_kanal.bot_username", "tg_kanal.bc", "tg_kanal.offset"
STAV_KEY = "tg_kanal.stav"
STAV_ZAPIS_S = 60               # ako často služba obnoví čas v tg_kanal.stav (dôkaz, že vlákno žije)
TYPY = ["business_connection", "business_message", "edited_business_message", "deleted_business_messages"]
POLL_TIMEOUT = 20
KONTROLA_S = 10                 # ako často sa pri vypnutom / stojacom kanáli číta nastavenie (zapnutie bez reštartu služby)
BACKOFF_MIN, BACKOFF_MAX = 2, 60
PAUZA_KONFLIKT_S = 300          # doplnok: po 409 ďalší pokus o 5 minút
UPOZORNENIE_KONFLIKT_S = 3600   # doplnok: najviac jedno upozornenie za hodinu
POKUSY_SPRAVY = 3               # koľkokrát sa skúsi spracovať tá istá správa, kým sa preskočí
VYPNUTY = "tg_kanal.enabled ≠ 1"
# nález R4 opakovanej skúšky 0.18.7: riadok do server.log pri štarte v jazyku inštalácie (i18n.Txi pri výpise; text v print register neberie)
RIADKY = {"zapnuty": Tx_("▸ Telegram kanál osobného bota zapnutý – pripájam"), "vypnuty": Tx_("▸ Telegram kanál osobného bota vypnutý: {dovod}")}
TEXT_KONFLIKT_TVAR = Tx_("⚠️ Osobného bota používa iný klient – pravdepodobne sa zapol most na druhom stroji. "
                         "Kanál v {spravca.NAZOV} je pozastavený (ďalší pokus o pripojenie každých 5 minút).")
TEXT_KONFLIKT = TEXT_KONFLIKT_TVAR.replace("{spravca.NAZOV}", spravca.NAZOV)   # slovenské znenie; správcovi odchádza v jazyku inštalácie (_konflikt)

_thread = None
_stop = threading.Event()
_wake = threading.Event()
_token = None                   # len v pamäti procesu, len pri bežiacom kanáli
_vlastnik_id = None
_pauza_do = 0.0
_konflikt_upozornenie = 0.0
_pokusy = {}
_stoji = (None, 0.0)            # (nastavenia, s ktorými kanál nenabehol; dokedy sa s rovnakými neskúša znova)
_zapisane = (None, 0.0)         # (naposledy zapísaný stav, kedy)
_state = {"stav": "vypnuty", "dovod": VYPNUTY, "bot": None, "spojenie": None, "posledny_prijem": None, "konflikt_od": None,
          "posledna_chyba": None, "prijate": 0, "vlastnik": 0, "nezname": 0, "duplikat": 0, "ine": 0}


def zapnuty(conn):
    return (db.get_setting(conn, ENABLED_KEY, U) or "0").strip() == "1"


def aktivny_token():
    """Token pre vlákno odosielania – len keď kanál naozaj beží (overené meno bota, žiadny konflikt)."""
    return _token if _state["stav"] == "bezi" else None


def status():
    return {"vlakno": bool(_thread and _thread.is_alive()), **_state}


def stav_sluzby(conn, teraz=None):
    """Stav vlákna SLUŽBY z nastavenia tg_kanal.stav (pre iný proces) → dict + `zije` (zápis mladší než 3 minúty) alebo None."""
    try:
        d = json.loads(db.get_setting(conn, STAV_KEY, U) or "")
    except (TypeError, ValueError):
        return None
    if isinstance(d, dict):
        for k, z in (d.pop("zdroje", None) or {}).items():     # krok 7: text stavu si aj po načítaní pamätá, z čoho vznikol
            if isinstance(d.get(k), str) and isinstance(z, list) and len(z) == 2 and isinstance(z[1], dict):
                d[k] = i18n.so_zdrojom(d[k], z[0], z[1])
        d["zije"] = (teraz or time.time()) - float(d.get("zapis") or 0) < 3 * STAV_ZAPIS_S
    return d if isinstance(d, dict) else None


def _zapis_stav(conn, teraz=None):
    """Služba: stav do nastavenia pri zmene; pri zapnutom kanáli navyše raz za STAV_ZAPIS_S (čas zápisu = vlákno žije)."""
    global _zapisane
    from src.modules import tg_kanal_von   # krok 12a (O1): stav vlákna odosielania vidí aj iný proces (tg_kanal_stav cez claude_case.py)
    teraz = teraz or time.time()
    data = {**_state, "odosielanie": tg_kanal_von.status()}
    zdroje = {k: i18n.zdroj(_state[k]) for k in ("dovod", "spojenie") if i18n.zdroj(_state[k])}
    if zdroje:      # krok 7: vedľa textu v jazyku inštalácie aj jeho zdroj – čitateľ s iným jazykom si ho preloží
        data["zdroje"] = zdroje
    obsah = json.dumps(data, ensure_ascii=False, sort_keys=True)
    if obsah == _zapisane[0] and (_state["stav"] == "vypnuty" or teraz - _zapisane[1] < STAV_ZAPIS_S):
        return False
    db.set_settings(conn, {STAV_KEY: json.dumps({**data, "zapis": int(teraz)}, ensure_ascii=False)}, U)
    _zapisane = (obsah, teraz)
    return True


def prebud():
    """Po zmene nastavení v TOM ISTOM procese – vlákno ich prečíta hneď. Z iného procesu (claude_case.py) ich prečíta do KONTROLA_S."""
    global _pauza_do, _stoji
    _pauza_do, _stoji = 0.0, (None, 0.0); _wake.set()


def _stav(stav, dovod=None):
    if (_state["stav"], _state["dovod"]) != (stav, dovod):
        print(f"▸ Telegram kanál osobného bota: {stav}" + (f" – {dovod}" if dovod else ""), flush=True)
    _state.update(stav=stav, dovod=dovod)


def _odpoj(stav, dovod):
    global _token, _vlastnik_id
    _token = _vlastnik_id = None
    _stav(stav, dovod)


def _spojenie(conn, token, bc):
    """getBusinessConnection → vlastník účtu + stav spojenia do `status()`. Neúspech príjem neblokuje (správy spojenie nesú samy)."""
    if not bc:
        _state["spojenie"] = Txi("zatiaľ neznáme – zistí sa z prvej správy")
        return
    try:
        s = api.call(token, "getBusinessConnection", {"business_connection_id": bc}) or {}
    except api.ApiChyba as e:
        _state["spojenie"] = Txi("nepodarilo sa overiť ({e})", e=e)
        return
    _nastav_spojenie(s)


def _nastav_spojenie(s):
    global _vlastnik_id
    _vlastnik_id = (s.get("user") or {}).get("id") or _vlastnik_id
    prava = s.get("rights") if isinstance(s.get("rights"), dict) else {}     # novšie Bot API: rights.can_reply; staršie: can_reply
    odpovedat = bool(prava.get("can_reply") or s.get("can_reply"))
    _state["spojenie"] = (Txi("vypnuté v Telegrame") if not s.get("is_enabled", True) else
                          Txi("zapnuté, s právom odpovedať") if odpovedat else Txi("zapnuté, BEZ práva odpovedať"))


def _uloz_bc(conn, bc):
    """Identifikátor spojenia z Telegramu → nastavenie (nie je tajomstvo; do auditu a logu len skrátene)."""
    bc = str(bc or "").strip()
    if not bc or bc == (db.get_setting(conn, BC_KEY, U) or "").strip():
        return
    audit.log(conn, U, ACTOR, "tg_kanal_bc", "…" + bc[-4:], None, ok=True, detail=Txi("spojenie Telegram Business zistené z Telegramu"))
    db.set_settings(conn, {BC_KEY: bc}, U)


def _pripoj(conn):
    """Token → getMe → kontrola mena bota → spojenie. KanalChyba = kanál stojí s dôvodom."""
    global _token
    ocak = (db.get_setting(conn, BOT_KEY, U) or "").strip().lstrip("@").lower()
    if not ocak:
        raise api.KanalChyba(Txi("nastavenie {BOT_KEY} je prázdne – meno bota musí byť zadané pred pripojením", BOT_KEY=BOT_KEY))
    token = api.nacitaj_token(conn)
    try:
        me = api.call(token, "getMe") or {}
    except api.ApiChyba as e:
        if e.kod in (401, 404):
            raise api.KanalChyba(Txi("Telegram token odmietol (neplatný token v súbore)")) from None
        raise
    meno = str(me.get("username") or "")
    if meno.lower() != ocak:
        raise api.KanalChyba(Txi("token patrí botovi @{1}, očakávaný je @{ocak}", ocak=ocak, **{"1": meno or '?'}))
    _spojenie(conn, token, (db.get_setting(conn, BC_KEY, U) or "").strip())
    _token = token
    _state.update(bot="@" + meno, konflikt_od=None, posledna_chyba=None)
    _stav("bezi", None)
    print(f"▸ Telegram kanál osobného bota beží: bot @{meno}, spojenie: {_state['spojenie']}", flush=True)


def _spracuj(conn, token, u):
    if isinstance(u.get("business_connection"), dict):
        s = u["business_connection"]
        _nastav_spojenie(s)
        if s.get("is_enabled", True):
            _uloz_bc(conn, s.get("id"))
        return
    m = u.get("business_message")
    if not isinstance(m, dict):
        _state["ine"] += 1          # upravené a zmazané správy sa nespracúvajú
        return
    if m.get("business_connection_id"):
        _uloz_bc(conn, m["business_connection_id"])
    vysledok = prijem.sprava(conn, token, m, _vlastnik_id)
    _state[vysledok] += 1
    if vysledok == "prijate":
        _state["posledny_prijem"] = datetime.now(timezone.utc).isoformat()


def krok(conn, token):
    """Jeden cyklus getUpdates: spracuj správy, po každej ulož pozíciu. → počet správ z Telegramu."""
    offset = int(db.get_setting(conn, OFFSET_KEY, U) or 0)
    ups = api.call(token, "getUpdates", {"offset": offset, "timeout": POLL_TIMEOUT, "allowed_updates": json.dumps(TYPY)},
                   timeout=POLL_TIMEOUT + api.HTTP_TIMEOUT) or []
    for u in ups:
        uid = int(u["update_id"])
        try:
            _spracuj(conn, token, u)
            conn.commit()
        except api.Konflikt:
            conn.rollback()
            raise
        except Exception as e:   # noqa: BLE001 — jedna chybná správa nesmie zastaviť príjem navždy
            conn.rollback()
            _pokusy[uid] = _pokusy.get(uid, 0) + 1
            if _pokusy[uid] < POKUSY_SPRAVY:
                raise
            print(f"⚠️ tg_kanal: správa {uid} preskočená po {POKUSY_SPRAVY} pokusoch ({type(e).__name__}: {api._maska(e)})", flush=True)
            audit.log(conn, U, ACTOR, "tg_kanal_preskocene", str(uid), None, ok=False, detail=f"{type(e).__name__}: {api._maska(e)}")
        _pokusy.pop(uid, None)
        db.set_settings(conn, {OFFSET_KEY: str(uid + 1)}, U)     # commit
    return len(ups)


def _konflikt(conn, teraz=None):
    """409: pozastavenie + zásah v štíte + upozornenie správcovi (najviac raz za hodinu). Ďalší pokus o PAUZA_KONFLIKT_S."""
    global _pauza_do, _konflikt_upozornenie
    teraz = teraz or time.time()
    od = _state["konflikt_od"] or datetime.now(timezone.utc).isoformat()
    _odpoj("pozastaveny", Txi("osobného bota používa iný klient (409 Conflict) – ďalší pokus o pripojenie o 5 minút"))
    _state["konflikt_od"] = od
    _pauza_do = teraz + PAUZA_KONFLIKT_S
    if teraz - _konflikt_upozornenie < UPOZORNENIE_KONFLIKT_S:
        return False
    _konflikt_upozornenie = teraz
    try:
        stit.zaznamenaj(conn, U, "tg", None, [stit.DRUHY["iny-klient"][0]], "kanal:" + time.strftime("%Y%m%d%H%M%S", time.localtime(teraz)))
        conn.commit()
    except Exception as e:   # noqa: BLE001 — upozornenie musí odísť aj bez zápisu
        print(f"⚠️ tg_kanal štít: {type(e).__name__}: {e}", flush=True)
    prijem.upozorni(Txi(TEXT_KONFLIKT_TVAR, **{"spravca.NAZOV": spravca.NAZOV}))
    return True


def cyklus(conn):
    """Jedna otočka vlákna → koľko sekúnd čakať (0 = hneď pokračovať). Testy volajú priamo."""
    if not zapnuty(conn):
        _odpoj("vypnuty", VYPNUTY)
        return KONTROLA_S
    if _pauza_do > time.time():
        return min(KONTROLA_S, max(1, _pauza_do - time.time()))
    global _stoji
    podpis = tuple((db.get_setting(conn, k, U) or "").strip() for k in (api.TOKEN_KEY, BOT_KEY))
    if _state["stav"] == "stoji" and _stoji[0] == podpis and time.time() < _stoji[1]:
        return KONTROLA_S           # s tými istými nastaveniami sa znova skúša až o minútu (zmena nastavení = hneď)
    try:
        if _token is None:
            _pripoj(conn)
        krok(conn, _token)
        return 0
    except api.Konflikt:
        _konflikt(conn)
        return KONTROLA_S
    except api.KanalChyba as e:
        _odpoj("stoji", e.args[0] if e.args and isinstance(e.args[0], str) else str(e))   # text aj so zdrojom (str(e) by ho zahodilo)
        _stoji = (podpis, time.time() + 6 * KONTROLA_S)
        return KONTROLA_S


def _loop():
    backoff = BACKOFF_MIN
    while not _stop.is_set():
        cakaj = backoff
        try:
            conn = db.get_conn()
            try:
                try:
                    cakaj = cyklus(conn)
                    backoff = BACKOFF_MIN
                except Exception as e:   # noqa: BLE001 — sieť, DB…: čakanie 2–60 s, vlákno nikdy nepadne
                    _state["posledna_chyba"] = f"{type(e).__name__}: {api._maska(e)}"
                    print(f"⚠️ tg_kanal: {_state['posledna_chyba']} — čakám {backoff} s", flush=True)
                    backoff = min(backoff * 2, BACKOFF_MAX)
                _zapis_stav(conn)
            finally:
                conn.close()
        except Exception as e:   # noqa: BLE001 — ani chyba DB vlákno nezhodí
            print(f"⚠️ tg_kanal: {type(e).__name__}: {api._maska(e)}", flush=True)
        if cakaj:
            _wake.wait(cakaj)
            _wake.clear()


def start_from_settings():
    """Volané z app.py main(). Vlákna (príjem + odosielanie) bežia vždy; kým kanál nie je zapnutý, len čítajú nastavenie z DB."""
    global _thread
    from src.modules import tg_kanal_von
    conn = db.get_conn()
    try:
        on = zapnuty(conn)
    finally:
        conn.close()
    print(i18n.Txi(RIADKY["zapnuty"]) if on else i18n.Txi(RIADKY["vypnuty"], dovod=VYPNUTY), flush=True)
    if not (_thread and _thread.is_alive()):
        _stop.clear()
        _thread = threading.Thread(target=_loop, name="tg-kanal-prijem", daemon=True)
        _thread.start()
    tg_kanal_von.start()
    return _thread


def stop():
    _stop.set(); _wake.set()
