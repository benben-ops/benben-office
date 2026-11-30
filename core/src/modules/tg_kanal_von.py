"""Komunikácia v2 – krok 7 (16. 11. 2026, plans/plan-komunikacia-v2-krok07-NAVRH-2026-11-16.md H3, §4): kanál osobného bota vo v6 –
vlákno ODOSIELANIA. Doručuje položky fronty tg_outbox (plní ju LEN messages_tg.send: akcia tg_send s poistkou pri návrhu aj vykonaní,
alebo človek z obrazovky Správ) priamo cez Bot API v mene účtu (business_connection_id).

Odosiela sa LEN keď kanál beží (tg_kanal.aktivny_token: zapnutý, overené meno bota, žiadny konflikt). Kým je kanál vypnutý, vlákno
nesiaha na DB ani na Telegram a frontu vyberá most ako doteraz (akcie tg_outbox_pull / tg_outbox_ack sa nemenia).
Každá položka pred odoslaním:
  1. vek – položka staršia než MAX_VEK_H sa NEODOŠLE (ochrana pred doručením dávno zabudnutej správy po zapnutí kanála);
  2. príloha – cesta len z povolených priečinkov (messages_tg._media_subor), typ podľa OBSAHU súboru, najviac 50 MB;
  3. posledná kontrola poistky comm_firewall.over_dorucenie (osoba / správca, vypnuté odoslanie, typ a veľkosť prílohy);
  4. spojenie Telegram Business – bez neho položka čaká („čaká na spojenie").
Úspech → messages_tg.outbox_ack(message_id); chyba → text chyby v položke (bez tokenu) a ďalší pokus o 1–10 min; odmietnutie Telegramom,
ktoré opakovanie nezmení (tg_cesty.TRVALE – napr. kontakt 24 h nepísal) → položka sa hneď uzavrie ako „nedoručené"; zamietnutie poistkou
a príliš stará položka sa znova neskúšajú (do reštartu služby). Metóda podľa typu: sendMessage | sendPhoto (obrázok do 10 MB) |
sendVideo | sendVoice (ogg) | sendAudio | sendDocument. Vlákno raz za minútu volá aj denný súhrn (src/modules/tg_suhrn.py)."""
import base64
import json
import os
import tempfile
import threading
import time
from datetime import datetime, timezone

from src.store import db
from src.modules import comm_firewall, messages_tg, prilohy_typy, tg_cesty, tg_kanal, tg_suhrn
from src.modules import tg_kanal_api as api
from src.i18n import Txi, Tx_

U = tg_kanal.U
CYKLUS_S = 2
MAX_VEK_H = 24
FOTO_MAX = 10 * 1024 * 1024         # hranica Bot API pre sendPhoto; väčší obrázok ide ako dokument
POPIS_MAX = 1024
CAKA_SPOJENIE = Tx_("čaká na spojenie Telegram Business (tg_kanal.bc)")
STARA_TVAR = Tx_("položka je staršia než {MAX_VEK_H} h – kanál ju neodoslal (pošli správu znova)")
STARA = STARA_TVAR.replace("{MAX_VEK_H}", str(MAX_VEK_H))   # slovenské znenie; do položky fronty sa zapisuje v jazyku inštalácie (krok)
NIKDY = float("inf")

_thread = None
_stop = threading.Event()
_dalsi = {}          # id položky → čas ďalšieho pokusu (NIKDY = neskúšať)
_pokusy = {}
_state = {"odoslane": 0, "zamietnute": 0, "chyby": 0, "posledne_odoslanie": None, "posledna_chyba": None}


def status():
    return {"vlakno": bool(_thread and _thread.is_alive()), **_state}


def _actor(conn, outbox_id):
    """Kto položku zaradil (meta.actor záznamu v Správach); nezistiteľné = '?' (posudzuje sa ako AI)."""
    r = conn.execute("SELECT m.meta FROM tg_outbox o JOIN msg_messages m ON m.id = o.msg_id WHERE o.id=?", (int(outbox_id),)).fetchone()
    try:
        return str((json.loads(r["meta"] or "{}") or {}).get("actor") or "?") if r else "?"
    except (TypeError, ValueError):
        return "?"


def _chyba(conn, it, text):
    """Chyba do položky fronty (len pri zmene textu – bez opakovaných záznamov v audite)."""
    text = api._maska(text)
    if (it.get("error") or "") != text:
        messages_tg.outbox_ack(conn, U, it["id"], error=text)
        conn.commit()
    _state["posledna_chyba"] = text


def _stara(it, teraz):
    try:
        d = datetime.fromisoformat(it["created_at"])
        d = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        return teraz - d.timestamp() > MAX_VEK_H * 3600
    except (KeyError, TypeError, ValueError):
        return True     # nečitateľný čas vzniku = neodoslať


def _metoda(typ, cesta, size):
    ext = os.path.splitext(cesta)[1].lower()
    if typ == "obrazok" and size <= FOTO_MAX and ext != ".gif":
        return "sendPhoto", "photo"
    if typ == "video":
        return "sendVideo", "video"
    if typ == "zvuk":
        return ("sendVoice", "voice") if ext in (".ogg", ".oga", ".opus") else ("sendAudio", "audio")
    return "sendDocument", "document"


def _povod(conn, outbox_id):
    """Značka pôvodu uložená pri zaradení položky človekom (meta.povod záznamu v Správach) alebo None."""
    r = conn.execute("SELECT m.meta FROM tg_outbox o JOIN msg_messages m ON m.id = o.msg_id WHERE o.id=?", (int(outbox_id),)).fetchone()
    try:
        return str((json.loads(r["meta"] or "{}") or {}).get("povod") or "") or None if r else None
    except (TypeError, ValueError):
        return None


def _odosli(conn, token, bc, it, actor):
    """Jedna položka → message_id z Telegramu. ValueError = zamietnuté (poistka / príloha); api.ApiChyba = chyba Telegramu."""
    docasny = None
    try:
        cesta = typ = None
        if it.get("media_path"):
            _nazov, cesta, typ = messages_tg._media_subor(it["media_path"])
        elif it.get("media_b64"):       # obrázok zaradený pôvodnou cestou (base64 v položke) – do dočasného súboru
            pripona = os.path.splitext(it.get("media_name") or "")[1].lower()
            fd, docasny = tempfile.mkstemp(prefix="tgvon-", suffix=pripona)
            with os.fdopen(fd, "wb") as f:
                f.write(base64.b64decode(it["media_b64"]))
            cesta, typ = docasny, prilohy_typy.typ_suboru(docasny)
        prilohy = [{"typ": typ, "size_bytes": os.path.getsize(cesta)}] if cesta else None
        if cesta and prilohy[0]["size_bytes"] > messages_tg.SUBOR_MAX:
            raise ValueError(Txi("príloha je väčšia ako 50 MB (limit Telegramu)"))
        ok, dovod = comm_firewall.over_dorucenie(conn, U, it["chat_id"], actor, prilohy, povod_polozky=_povod(conn, it["id"]))
        conn.commit()
        if not ok:
            raise ValueError(Txi("poistka pri doručení: ") + dovod)
        if not bc:
            raise LookupError(Txi(CAKA_SPOJENIE))
        zaklad = {"business_connection_id": bc, "chat_id": it["chat_id"]}
        if not cesta:
            res = api.call(token, "sendMessage", {**zaklad, "text": it["text"], "disable_web_page_preview": "true"})
        else:
            metoda, pole = _metoda(typ, it.get("media_name") or cesta, prilohy[0]["size_bytes"])
            res = api.posli_subor(token, metoda, pole, cesta, {**zaklad, "caption": (it.get("text") or "")[:POPIS_MAX] or None},
                                  nazov=it.get("media_name"))
        return (res or {}).get("message_id")
    finally:
        if docasny:
            try:
                os.unlink(docasny)
            except OSError:
                pass


def krok(conn, token, teraz=None):
    """Jeden prechod frontou → počet odoslaných položiek. Testy volajú priamo."""
    teraz = teraz or time.time()
    bc = (db.get_setting(conn, tg_kanal.BC_KEY, U) or "").strip()
    n = 0
    for it in messages_tg.outbox_pull(conn, U, 20, kanal=True)["items"]:
        oid = it["id"]
        if _dalsi.get(oid, 0) > teraz:
            continue
        if _stara(it, teraz):
            _chyba(conn, it, Txi(STARA_TVAR, MAX_VEK_H=MAX_VEK_H))
            _dalsi[oid] = NIKDY
            _state["zamietnute"] += 1
            continue
        try:
            mid = _odosli(conn, token, bc, it, _actor(conn, oid))
        except LookupError as e:        # bez spojenia: čaká, skúša sa každý cyklus (bez volania Telegramu)
            _chyba(conn, it, str(e))
            continue
        except ValueError as e:         # poistka / príloha: znova sa neskúša
            _chyba(conn, it, str(e))
            _dalsi[oid] = NIKDY
            _state["zamietnute"] += 1
            continue
        except api.ApiChyba as e:       # Telegram / sieť: ďalší pokus o 1, 2, 4 … 10 min
            trvale = tg_cesty.trvaly_dovod(str(e))
            if trvale:                  # 18. 11. 2026: odmietnutie, ktoré opakovanie nezmení → hneď „nedoručené" vo vlákne, už sa neskúša
                tg_cesty.uzavri(conn, U, oid, "nedorucene", trvale)
                conn.commit()
                _dalsi.pop(oid, None); _pokusy.pop(oid, None)
                _state["zamietnute"] += 1
                _state["posledna_chyba"] = api._maska(e)
                continue
            _chyba(conn, it, str(e))
            _pokusy[oid] = _pokusy.get(oid, 0) + 1
            _dalsi[oid] = teraz + min(60 * 2 ** (_pokusy[oid] - 1), 600)
            _state["chyby"] += 1
            continue
        messages_tg.outbox_ack(conn, U, oid, message_id=mid)
        conn.commit()
        _dalsi.pop(oid, None)
        _pokusy.pop(oid, None)
        _state["odoslane"] += 1
        _state["posledne_odoslanie"] = datetime.now(timezone.utc).isoformat()
        n += 1
    return n


def _loop():
    posledny_suhrn = 0.0
    while not _stop.is_set():
        try:
            token = tg_kanal.aktivny_token()
            if token:
                conn = db.get_conn()
                try:
                    krok(conn, token)
                    if time.time() - posledny_suhrn >= 60:
                        posledny_suhrn = time.time()
                        tg_suhrn.tick(conn)
                finally:
                    conn.close()
        except Exception as e:   # noqa: BLE001 — vlákno nikdy nepadne
            _state["posledna_chyba"] = f"{type(e).__name__}: {api._maska(e)}"
            print(f"⚠️ tg_kanal_von: {_state['posledna_chyba']}", flush=True)
        _stop.wait(CYKLUS_S)


def start():
    global _thread
    if not (_thread and _thread.is_alive()):
        _stop.clear()
        _thread = threading.Thread(target=_loop, name="tg-kanal-von", daemon=True)
        _thread.start()
    return _thread


def stop():
    _stop.set()
