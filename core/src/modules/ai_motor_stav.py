"""AI motor – bezpečný režim (18. 11. 2026, krok 4 plánu Centrala/docs/plan-implementacie-v1): čo sa dá zistiť BEZ spustenia programu claude.

Prečo: na počítači, kde beží centrála (Claude Code v okne tmux s Telegramom), môže spustenie programu claude bez prepínačov prázdnej
konfigurácie MCP centrálu odpojiť. Preto sa pred každým čítaním stavu aj pred každou akciou najprv zistí, či centrála beží:
  beží alebo sa to nedá zistiť → režim „len stav“ (žiadny príkaz claude; prihlásenie a odhlásenie server odmietne kódom 409),
  nebeží alebo ju inštalácia nemá (prázdne nastavenie centrala.tmux_session) → plný režim.
Tento modul program claude nikdy nespúšťa a nečíta súbory s prihlasovacími údajmi.
Platnosť prihlásenia (19. 11. 2026, krok 8 plánu modulu „Hardvér a systém“ v2): dátum konca prihlásenia vie povedať len program sám, a ten
sa smie spustiť len v plnom režime. Pri každom takom čítaní stavu si ho služba zapíše do malého súboru v priečinku skenov
(zapamataj_platnost) – len dátum a spôsob prihlásenia, žiadne tajomstvo; sken ho odtiaľ číta aj vtedy, keď centrála beží.
"""
import datetime
import json
import os
import re
import time

from src.store import db
from src.modules import centrala
from src.i18n import Tx, Tx_

LEN_STAV, PLNY = "len_stav", "plny"
ODMIETNUTE = (Tx_("na tomto počítači beží centrála; prihlásenie a odhlásenie programu by ju odpojilo – "
              "dostupné, keď centrála nebeží"))
UCET_CENTRALA = Tx_("prihlásenie spravuje centrála – stav účtu sa na tomto počítači nezisťuje spustením programu")
AUDIT_BEHY = ("ai_motor_test", "auto_draft")      # záznamy auditu, ktoré vznikajú len po behu motora (skúška; návrh automatickej odpovede)
ZDROJ = {"ai_motor_test": Tx_("skúška motora"), "auto_draft": Tx_("návrh automatickej odpovede")}
_VERZIA = re.compile(r"^\d+(?:\.\d+){1,3}$")


def rezim():
    """→ {rezim: len_stav | plny, centrala: bezi | nebezi | nema | nezname, dovod}. Nikdy výnimka; nejasný stav = len stav."""
    try:
        if not centrala._cfg("centrala.tmux_session"):
            return {"rezim": PLNY, "centrala": "nema", "dovod": Tx("táto inštalácia centrálu nemá (nastavenie centrala.tmux_session je prázdne)")}
        o = centrala.okno()
    except Exception as e:
        return {"rezim": LEN_STAV, "centrala": "nezname", "dovod": Tx("kontrola centrály zlyhala: ") + type(e).__name__}
    if o.get("stav") == "nebezi":
        return {"rezim": PLNY, "centrala": "nebezi", "dovod": Tx("okno centrály „") + str(o.get("okno") or "") + Tx("“ nebeží")}
    if o.get("stav") == "bezi":
        return {"rezim": LEN_STAV, "centrala": "bezi", "dovod": Tx("beží okno centrály „") + str(o.get("okno") or "") + "“"}
    return {"rezim": LEN_STAV, "centrala": "nezname", "dovod": Tx("stav centrály sa nedá zistiť: ") + str(o.get("dovod") or Tx("bez dôvodu"))}


def verzia_bez_spustenia(cesta):
    """Verzia z cieľa symbolického odkazu (…/versions/<verzia>); inak "" = nezistená bez spustenia. Súbor sa neotvára ani nespúšťa."""
    try:
        ciel = os.path.realpath(cesta or "")
    except OSError:
        return ""
    meno = os.path.basename(ciel)
    return meno if os.path.basename(os.path.dirname(ciel)) == "versions" and _VERZIA.match(meno) else ""


def cas_na_ts(v):
    """Dátum konca prihlásenia, ako ho vracia program (číslo v sekundách alebo tisícinách, alebo text ISO) → sekundy | None."""
    if isinstance(v, bool) or v in (None, ""):
        return None
    try:
        x = float(v)
        x = x / 1000.0 if x > 10 ** 11 else x          # tisíciny sekundy
    except (TypeError, ValueError):
        try:
            x = datetime.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00")).timestamp()
        except (TypeError, ValueError, OverflowError):
            return None
    return int(x) if 0 < x < 10 ** 11 else None


def _priecinok_skenu():
    from src.modules import stroj_stav
    return stroj_stav.nastavenia(db.LOCAL_DEFAULTS)["priecinok"]


def zapamataj_platnost(prihlaseny, sposob, plati_do, teraz=None):
    """Zapíše dátum konca prihlásenia AI motora do priečinka skenov (súbor s právami 600; len keď priečinok už existuje).
    → True zapísané | False (sken nie je nastavený, priečinok ešte nevznikol alebo zápis zlyhal). Nikdy nevyhodí výnimku."""
    try:
        from src.modules import stroj_stav, stroj_sken_dopln
        priecinok = _priecinok_skenu()
        if not priecinok or not os.path.isdir(priecinok):
            return False
        stroj_stav._zapis(os.path.join(priecinok, stroj_sken_dopln.SUBOR_MOTOR), json.dumps(
            {"zapisane_ts": int(time.time() if teraz is None else teraz), "prihlaseny": bool(prihlaseny), "sposob": str(sposob or "")[:40],
             "plati_do_ts": cas_na_ts(plati_do) if prihlaseny else None}, ensure_ascii=False))
        return True
    except Exception:   # noqa: BLE001 – zápis pomocného údaja nesmie pokaziť čítanie stavu motora
        return False


def posledny_beh():
    """Posledný beh motora zapísaný v audite služby → {ts, ok, zdroj} alebo None (žiadny záznam / audit sa nedá čítať).
    Pozn.: triedenie pošty beh motora s časom nezapisuje, preto tu nie je; neúspech sa zapisuje len pri skúške motora."""
    try:
        conn = db.get_conn()
        try:
            r = conn.execute("SELECT ts, ok, action FROM audit_log WHERE action IN (%s) ORDER BY id DESC LIMIT 1" % ",".join("?" * len(AUDIT_BEHY)),
                             AUDIT_BEHY).fetchone()
        finally:
            conn.close()
    except Exception:
        return None
    return {"ts": int(r["ts"] or 0), "ok": bool(r["ok"]), "zdroj": Tx(ZDROJ[r["action"]])} if r else None
