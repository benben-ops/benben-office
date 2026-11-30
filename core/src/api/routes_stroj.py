"""Hardvér a systém (19. 11. 2026, krok 2 plánu) – HTTP cesty obrazovky; len správca, len prihlásená session (nie prístupový kľúč rozhrania).

  GET  /api/stroj                     posledný sken s vyhodnotením, profil stroja, história, platné prahy (src/modules/stroj_stav.prehlad);
                                      od 19. 11. 2026 aj "ukony" (zoznam „Čo treba spraviť“ – len text úkonov a príkazov, nič sa nespúšťa)
                                      a "zmeny" (posledné zmeny profilu stroja); od 20. 11. 2026 aj "ulohy" – súhrn pravidelných úloh
                                      z evidencie Automatizácia (tri počty a veta, žiadny zoznam; sken sám databázu nečíta);
                                      bez nastaveného priečinka alebo bez prvého skenu pravdivá veta a ako sken zapnúť.
  POST /api/stroj {"action": "sken"}  „Skenovať teraz“: spustí scripts/stroj_sken.py ako SAMOSTATNÝ proces s pevnými parametrami a časovým
                                      limitom; najviac raz za MIN_ODSTUP s (inak 429 s vetou), dva skeny naraz nebežia; zápis do záznamu
                                      (audit `stroj_sken`: kto, kedy, výsledný stav – bez údajov stroja). Vráti nový prehľad + "sken_vysledok".
                                      Sken nie je nastavený → 409; neznáma akcia → 400.
  POST /api/stroj {"action": "analyza"}     „Analyzuj aktualizácie“ (20. 11. 2026, src/modules/stroj_aktualizacie.py): zistí čakajúce
                                      aktualizácie systému, skúsi ich LEN NASUCHO, roztriedi pevnými pravidlami a zhrnutie dá napísať
                                      AI motoru (dostane len názvy a verzie balíkov a triedenie). Nič neinštaluje. Najviac raz za
                                      MIN_ODSTUP s; zápis do záznamu `stroj_analyza` len s počtami. Vráti prehľad + "analyza_vysledok".
  POST /api/stroj {"action": "analyza_tg"}  poslednú analýzu pošle správcovi na Telegram systémovou cestou služby (poistka komunikácie);
                                      tiež najviac raz za MIN_ODSTUP s; zápis do záznamu `stroj_analyza_tg`.
Nesprávca aj prístupový kľúč rozhrania → 403. Sken na počítači nič nemení; iná zmena sa z obrazovky nerobí."""
import json
import os
import subprocess
import sys
import threading
import time

from src.store import db
from src.modules import audit, automatizacia, stroj_aktualizacie, stroj_stav, users_admin
from src.i18n import Tx, Txi, Txn

PATH = "/api/stroj"
MIN_ODSTUP = 60      # HARDCODED (plán, časť F): najviac jeden sken z tlačidla za toľkoto sekúnd
LIMIT_PROCES = 45    # HARDCODED: sekúnd na celý proces skenu (sken sám má limit 30 s + zápis)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SKRIPT = os.path.join(BASE_DIR, "scripts", "stroj_sken.py")
_zamok = threading.Lock()
_zamok_analyza = threading.Lock()
_stav = {"posledny": 0.0, "analyza": 0.0, "analyza_tg": 0.0}
_cas = time.time


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def _smie(actor):
    return users_admin._is_admin(actor) and (actor or {}).get("via") != "token"


def _spusti_sken():
    """Sken v samostatnom procese: pevné parametre (nič z požiadavky), bez shellu, s limitom. → návratový kód | None pri vypršaní limitu."""
    try:
        p = subprocess.run([sys.executable, SKRIPT, "--zdroj", "tlacidlo", "--ticho"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=LIMIT_PROCES, cwd=BASE_DIR, shell=False, check=False)
        return p.returncode
    except subprocess.TimeoutExpired:
        return None


def _zapis_audit(actor, ok, detail, akcia="stroj_sken"):
    try:
        conn = db.get_conn()
        try:
            audit.log(conn, actor["id"], "ui", akcia, None, None, ok=ok, detail=detail, commit=True)
        finally:
            conn.close()
    except Exception:   # noqa: BLE001 – zlyhanie zápisu do záznamu nesmie zakryť výsledok skenu
        pass


def _tvar(n, jeden, dva, vela):
    return "%d %s" % (n, jeden if n == 1 else dva if 2 <= n <= 4 else vela)


def suhrn_uloh(conn):
    """Súhrn pravidelných úloh z evidencie Automatizácia (krok 12 plánu v2, časť D doplnok 7): koľko je zapísaných, koľko behov
    za 24 h a koľko z nich s chybou. Len počty – zoznam ukazuje Automatizácia. → {zapisanych, behov, chyb, veta}."""
    p = automatizacia.prehlad(conn, dni=1)
    n, behov, chyb = p["pocet"], sum(x["behy_7d"] for x in p["polozky"]), sum(x["chyby_7d"] for x in p["polozky"])   # pri dni=1 sú to počty za 24 h
    return {"zapisanych": n, "behov": behov, "chyb": chyb,
            "veta": Tx("Pravidelné úlohy: %s, za 24 h %s, %d s chybou.") % ("%d %s" % (n, Txn(n, ("zapísaná", "zapísané", "zapísaných"))), "%d %s" % (behov, Txn(behov, ("beh", "behy", "behov"))), chyb)}


def _s_ulohami(d):
    """K prehľadu pridá súhrn pravidelných úloh; evidencia sa nedá prečítať = None (riadok sa neukáže, obrazovka ostáva)."""
    try:
        conn = db.get_conn()
        try:
            d["ulohy"] = suhrn_uloh(conn)
        finally:
            conn.close()
    except Exception:   # noqa: BLE001 – súhrn je doplnok obrazovky
        d["ulohy"] = None
    return d


def _analyza(h, actor, akcia):
    """„Analyzuj aktualizácie“ a „Pošli mi na Telegram“: jeden beh naraz, každé najviac raz za MIN_ODSTUP s. Do záznamu idú len počty."""
    priecinok = stroj_stav.nastavenia(db.LOCAL_DEFAULTS)["priecinok"]
    if not _zamok_analyza.acquire(blocking=False):
        return _json(h, {"ok": False, "error": Tx("Analýza práve beží – počkaj, kým skončí.")}, 429)
    try:
        teraz = _cas()
        posledna = stroj_aktualizacie.stav(priecinok)["posledna"] or {}
        naposledy = max(_stav[akcia], (posledna.get("cas_ts") or 0) if akcia == "analyza" else ((posledna.get("odoslane") or {}).get("cas_ts") or 0))
        if 0 <= teraz - naposledy < MIN_ODSTUP:
            return _json(h, {"ok": False, "error": Tx("%s najviac raz za minútu – skús to o %d s.") % (
                Tx("Analýza sa dá spustiť") if akcia == "analyza" else Tx("Správa sa dá poslať"), max(1, int(MIN_ODSTUP - (teraz - naposledy) + 0.999)))}, 429)
        _stav[akcia] = teraz
        if akcia == "analyza":
            a = stroj_aktualizacie.analyzuj(priecinok, motor=stroj_aktualizacie.motor_sluzby(actor["id"]), teraz=teraz)
            ok, veta = bool(a.get("ok")), Tx("Analýza prebehla. Na počítači sa nič nezmenilo.") if a.get("ok") else a.get("error") or Tx("Analýza sa nepodarila.")
            _zapis_audit(actor, ok, Txi("verdikt: %s; %s; zhrnutie AI: %s") % (a["verdikt"]["text"], stroj_aktualizacie.pocty(a), Txi("áno") if a["ai"]["ok"] else Txi("nie"))
                         if ok else Txi("analýza sa nepodarila"), "stroj_analyza")
        else:
            ok, veta = stroj_aktualizacie.posli(priecinok, teraz)
            _zapis_audit(actor, ok, Txi("analýza odoslaná správcovi") if ok else veta[:200], "stroj_analyza_tg")
    finally:
        _zamok_analyza.release()
    d = _s_ulohami(stroj_stav.prehlad(db.LOCAL_DEFAULTS, _cas()))
    d["analyza_vysledok"] = {"ok": ok, "veta": veta}
    return _json(h, d)


def handle_get(h, path):
    if path != PATH:
        return False
    if not _smie(h._auth_user()):
        return _json(h, {"ok": False, "error": "forbidden"}, 403)
    return _json(h, _s_ulohami(stroj_stav.prehlad(db.LOCAL_DEFAULTS)))


def handle_post(h, path, payload):
    if path != PATH:
        return False
    actor = h._auth_user()
    if not _smie(actor):
        return _json(h, {"ok": False, "error": "forbidden"}, 403)
    akcia = (payload if isinstance(payload, dict) else {}).get("action")
    if akcia not in ("sken", "analyza", "analyza_tg"):
        return _json(h, {"ok": False, "error": Tx("neznáma akcia")}, 400)
    if not stroj_stav.nastavenia(db.LOCAL_DEFAULTS)["priecinok"]:
        return _json(h, {"ok": False, "error": Tx("Sken nie je nastavený. ") + Tx(stroj_stav.AKO_ZAPNUT)}, 409)
    if akcia != "sken":
        return _analyza(h, actor, akcia)
    if not _zamok.acquire(blocking=False):
        return _json(h, {"ok": False, "error": Tx("Sken práve beží – počkaj, kým skončí.")}, 429)
    try:
        teraz = _cas()
        posledny = max(_stav["posledny"], ((stroj_stav.prehlad(db.LOCAL_DEFAULTS, teraz).get("sken") or {}).get("cas_ts") or 0))
        if 0 <= teraz - posledny < MIN_ODSTUP:
            return _json(h, {"ok": False, "error": Tx("Sken sa dá spustiť najviac raz za minútu – skús to o %d s.") % max(1, int(MIN_ODSTUP - (teraz - posledny) + 0.999))}, 429)
        _stav["posledny"] = teraz
        kod = _spusti_sken()
    finally:
        _zamok.release()
    d = _s_ulohami(stroj_stav.prehlad(db.LOCAL_DEFAULTS, _cas()))
    if kod == 0:
        stav = (d.get("celkovo") or {}).get("stav") or "neviem"
        _zapis_audit(actor, True, Txi("výsledný stav: ") + (Txi(stroj_stav.STAV_TEXT[stav]) if stav in stroj_stav.STAV_TEXT else stav))
        d["sken_vysledok"] = {"ok": True, "veta": Tx("Sken prebehol.")}
    else:
        veta = Tx("Sken neskončil do %d s a bol zastavený.") % LIMIT_PROCES if kod is None else Tx("Sken sa nepodaril (kód %s). Podrobnosti sú v súbore sken.log v priečinku skenov.") % kod
        _zapis_audit(actor, False, Txi("sken sa nepodaril: ") + (Txi("vypršal limit") if kod is None else Txi("kód %s") % kod))
        d["sken_vysledok"] = {"ok": False, "veta": veta}
    return _json(h, d)
