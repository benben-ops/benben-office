"""Krok 3 centrály (18. 11. 2026, Centrala/docs/navrh-krok3-sluzba-odosiela-sama-2026-11-18.md) – nastavenie `auto.odosiela`:
kto odosiela automatickú odpoveď osobe. Jedna hodnota pre všetky osoby, uložená v nastaveniach správcu v databáze (user 1);
predvolená hodnota závisí od inštalácie (krok S1, src/modules/centrala_instalacia.py): inštalácia s centrálou → `centrala` (ako pred krokom 3),
inštalácia bez centrály → `sluzba`; voľba `centrala` sa tam nedá zvoliť a uložená sa správa ako `sluzba` (karta to povie).

  centrala   návrh pripraví služba, odoslanie spúšťa centrála (postup centrály pre signály)
  sluzba     návrh pripraví aj odošle služba sama (src/modules/auto_sluzba.py)
  nasucho    služba nič neodošle, len zapíše, čo by odoslala; odosiela ďalej centrála

  rezim(conn)                 → (platná hodnota, None) | (predvolená podľa inštalácie, text chyby) – neznámu hodnotu a chybu ukáže karta
  nastav(admin_id, hodnota)   zmena z karty Nastavenia › Centrála (oprávnenie overuje volajúci); audit `auto_odosiela_zmena` stará → nová
  prehlad(conn)               údaje sekcie „Automatické odpovede“: režim, chyba, posledných N odoslaní služby a zamietnutí – bez adries a textov
"""
import re

from src.store import db
from src.modules import centrala_instalacia
from src.i18n import Tx, Tx_

KEY = "auto.odosiela"
CENTRALA, SLUZBA, NASUCHO = "centrala", "sluzba", "nasucho"
REZIMY = (CENTRALA, SLUZBA, NASUCHO)
AUDIT_ZMENA = "auto_odosiela_zmena"
AUDIT_ODOSLANE, AUDIT_ZAMIETNUTE, AUDIT_CHYBA, AUDIT_NASUCHO = "auto_sluzba_odoslane", "auto_sluzba_zamietnute", "auto_sluzba_chyba", "auto_sluzba_nasucho"
AUDIT_SLUZBA = (AUDIT_ODOSLANE, AUDIT_ZAMIETNUTE, AUDIT_CHYBA, AUDIT_NASUCHO)
VYSLEDOK = {AUDIT_ODOSLANE: Tx_("odoslané"), AUDIT_ZAMIETNUTE: Tx_("zamietnuté"), AUDIT_CHYBA: Tx_("chyba"), AUDIT_NASUCHO: Tx_("nasucho")}
N_POSLEDNYCH = 10
POPIS = {CENTRALA: Tx_("Návrh odpovede pripraví služba, odoslanie spúšťa centrála (stav pred krokom 3)."),
         SLUZBA: Tx_("Návrh pripraví aj odošle služba sama, s tou istou poistkou a limitmi. Centrála dostane znamenie len pri podklade a zápise "
                 "alebo keď služba odpoveď neodoslala."),
         NASUCHO: Tx_("Služba nič neodošle – len zapíše, čo by odoslala a ako by rozhodla poistka. Odosiela ďalej centrála.")}
POPIS_BEZ = {CENTRALA: POPIS[CENTRALA],     # krok S1: texty polôh na inštalácii bez centrály
             SLUZBA: Tx_("Návrh pripraví aj odošle služba sama, s poistkou komunikácie a limitmi. Čo služba neodoslala, čaká na správcu."),
             NASUCHO: Tx_("Služba nič neodošle – len zapíše, čo by odoslala a ako by rozhodla poistka. Osobám musí odpovedať správca ručne.")}


def rezim(conn):
    """(hodnota, chyba). Prázdna hodnota = predvolená podľa inštalácie; neznáma alebo nedostupná hodnota → predvolená + text chyby (nie tichá náhrada)."""
    return centrala_instalacia.volba(conn, KEY, REZIMY)


def nastav(admin_id, hodnota):
    """→ {ok, stara, nova} | {ok: False, error}. Zapisuje do nastavení správcu (user 1) a do auditu."""
    return centrala_instalacia.nastav(admin_id, KEY, REZIMY, hodnota, AUDIT_ZMENA)


def _pole(detail, kluc):
    m = re.search(r"(?:^| )" + kluc + r"=(\S+)", str(detail or ""))
    return m.group(1)[:20] if m else ""


def prehlad(conn):
    """Sekcia karty: {rezim, chyba, rezimy: [{id, popis}], posledne: [{ts, typ, kanal, osoba, vysledok, vysledok_ok, dovod}]}.
    vysledok_ok (22. 11. 2026) = riadok je dobrý výsledok (odoslané / nasucho) – obrazovka podľa neho farbí riadok a nečíta zobrazený text."""
    from src.modules import case_auto, centrala_znamenia
    hodnota, chyba = rezim(conn)
    rows = conn.execute("SELECT ts, action, target, detail FROM audit_log WHERE action IN (%s) ORDER BY id DESC LIMIT ?" % ",".join("?" * len(AUDIT_SLUZBA)),
                        (*AUDIT_SLUZBA, N_POSLEDNYCH)).fetchall()
    return {"rezim": hodnota, "chyba": chyba, "rezimy": centrala_instalacia.rezimy(REZIMY, {k: Tx(v) for k, v in (POPIS if centrala_instalacia.ma() else POPIS_BEZ).items()}),
            "posledne": [{"ts": r["ts"], "typ": _pole(r["detail"], "typ"), "kanal": _pole(r["detail"], "kanal"), "osoba": case_auto.short(r["target"]),
                          "vysledok": Tx(VYSLEDOK[r["action"]]), "vysledok_ok": r["action"] in (AUDIT_ODOSLANE, AUDIT_NASUCHO),
                          "dovod": centrala_znamenia.cisty(str(r["detail"] or "").partition(" dovod=")[2], 100)}
                         for r in rows]}
