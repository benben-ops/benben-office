#!/usr/bin/env python3
"""Týždenné overenie zálohy databázy – modul „Hardvér a systém“ (20. 11. 2026, krok 12 plánu v2, časť D doplnok 5).

Poslednú zálohu databázy otvorí LEN NA ČÍTANIE a spustí kontrolu celistvosti databázy (src/modules/stroj_zaloha.py). Zálohu nemení,
nepresúva ani nemaže a do priečinka záloh nič nezapisuje. Výsledok zapíše do súboru overenie-zalohy.json v priečinku skenov (obrazovka
ho ukáže po najbližšom skene) a jeden beh do evidencie Automatizácia. NIE JE TO SKÚŠKA OBNOVY. Spúšťa ho týždenný časovač.

  python3 scripts/zaloha_overenie.py [--zalohy PRIEČINOK] [--dir PRIEČINOK] [--ticho]

  --zalohy  priečinok záloh; bez neho priečinok záloh tejto inštalácie (data/backups/db vedľa databázy)
  --dir     priečinok skenov; bez neho nastavenie inštalácie "stroj.priecinok". Prázdne oboje = výsledok sa len vypíše.
  Do evidencie Automatizácia sa zapisuje len beh nad zálohami a priečinkom skenov TEJTO inštalácie (bez --zalohy a --dir).
  Návratový kód: 0 záloha je v poriadku · 1 kontrola zlyhala · 2 nie je čo overiť alebo sa overenie nedalo vykonať.
"""
import argparse
import importlib.util
import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from src.modules import stroj_stav, stroj_ukony, stroj_zaloha   # noqa: E402 – len štandardná knižnica, databázu nenačítajú
from src.i18n import Tx, Txi, Tx_

KLUC = "overenie-zalohy-db"                      # kľúč v evidencii Automatizácia
NAZOV = Tx_("Týždenné overenie zálohy databázy")


def _nastavenia(base, env):
    """Nastavenia inštalácie tým istým spôsobom ako sken (scripts/stroj_sken.py – bez databázy)."""
    spec = importlib.util.spec_from_file_location("stroj_sken_skript", os.path.join(BASE_DIR, "scripts", "stroj_sken.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.nacitaj_nastavenia(base, env)


def veta(v):
    if v["ok"] is None:
        return Tx("Overenie zálohy: ") + v["sprava"] + "."
    z = Tx("Záloha %s%s") % (v["zaloha"], Tx(" z %s") % stroj_ukony.datum(v["zaloha_ts"], True) if v.get("zaloha_ts") else "")
    return "%s: %s%s." % (z, Tx("v poriadku – ") if v["ok"] else Tx("CHYBA – "), v["sprava"])


def evidencia(v):
    """Jeden beh do evidencie Automatizácia (databáza služby). Záznam si pri prvom behu založí sám; nikdy neprepíše existujúci."""
    from src.store import db
    from src.modules import automatizacia as A
    if not os.path.isfile(db.db_path()):
        return Tx("databáza služby ešte neexistuje")
    conn = db.get_conn()
    try:
        A.ensure(conn)
        A._ensure_key(conn, KLUC, Txi(NAZOV), "cas", kde="scripts/zaloha_overenie.py")
        A.beh_jednorazovo(conn, KLUC, {True: "ok", False: "error", None: "warn"}[v["ok"]], vysledok=veta(v) if v["ok"] is not False else None,
                          chyba=veta(v) if v["ok"] is False else None, actor="timer", ms=int((v.get("trvanie_s") or 0) * 1000))
        conn.commit()
    finally:
        conn.close()
    return ""


def main(argv=None, base=BASE_DIR, env=None, zapis_beh=None):
    ap = argparse.ArgumentParser(description=Tx("Overenie poslednej zálohy databázy – len čítanie, zálohu nemení. Nie je to skúška obnovy."))
    ap.add_argument("--zalohy", default="", help=Tx("priečinok záloh (inak priečinok záloh tejto inštalácie)"))
    ap.add_argument("--dir", default="", help=Tx("priečinok skenov pre súbor s výsledkom (inak nastavenie inštalácie stroj.priecinok)"))
    ap.add_argument("--ticho", action="store_true", help=Tx("nič nevypisovať (len návratový kód)"))
    a = ap.parse_args(argv)
    povedz = (lambda *x: None) if a.ticho else print
    local, server, db = _nastavenia(base, env)
    if a.dir:
        local = dict(local, **{"stroj.priecinok": os.path.abspath(a.dir)})
    nast = stroj_stav.nastavenia(local)
    zalohy = os.path.abspath(a.zalohy) if a.zalohy else stroj_stav.sken_cfg(base, nast, server, db)["zalohy"]
    v = stroj_zaloha.over(zalohy, nast["priecinok"])
    povedz(veta(v))
    povedz(Tx("Výsledok zapísaný do %s (obrazovka ho ukáže po najbližšom skene).") % os.path.join(nast["priecinok"], stroj_zaloha.SUBOR) if nast["priecinok"] and v.get("cas")
           else Tx("Výsledok sa nezapísal do súboru – priečinok skenov nie je nastavený (stroj.priecinok) alebo sa doň nedá zapísať."))
    # Evidencia Automatizácia – len beh nad zálohami a priečinkom skenov TEJTO inštalácie; inde (skúšky, --zalohy, --dir) len s náhradou `zapis_beh`.
    if zapis_beh is not None or (os.path.abspath(base) == BASE_DIR and not a.zalohy and not a.dir):
        try:
            dovod = (zapis_beh or evidencia)(v)
            if dovod:
                povedz(Tx("Do evidencie Automatizácia sa beh nezapísal: %s.") % dovod)
        except Exception as e:   # noqa: BLE001 – zlyhanie zápisu do evidencie nesmie zakryť výsledok overenia
            povedz(Tx("Do evidencie Automatizácia sa beh nezapísal: %s: %s") % (e.__class__.__name__, str(e)[:160]))
    return 0 if v["ok"] is True else 1 if v["ok"] is False else 2


if __name__ == "__main__":
    sys.exit(main())
