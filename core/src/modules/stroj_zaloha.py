"""Hardvér a systém – týždenné overenie zálohy databázy (20. 11. 2026, krok 12 plánu v2, časť D doplnok 5).

Poslednú zálohu databázy otvorí LEN NA ČÍTANIE (SQLite: mode=ro + immutable=1 – žiadny zámok, žiadny pomocný súbor vedľa zálohy)
a spustí kontrolu celistvosti databázy (PRAGMA integrity_check). Zálohu nemení, nepresúva ani nemaže; do priečinka záloh nezapíše nič.
Výsledok zapíše do súboru overenie-zalohy.json v priečinku skenov; denný sken ho odtiaľ číta a obrazovka ukáže riadok „Overenie zálohy“.
NIE JE TO SKÚŠKA OBNOVY: overuje sa, že súbor zálohy je čitateľná a vnútorne celistvá databáza – nie, že sa z nej dá služba obnoviť.

Spúšťa ho týždenný časovač cez scripts/zaloha_overenie.py (ten navyše zapíše beh do evidencie Automatizácia). Len štandardná
knižnica, bez databázy služby, bez siete.

  posledna(priecinok_zaloh)            → cesta k najnovšej zálohe (*.db podľa času súboru) | None
  skontroluj(cesta)                    → {ok: bool, sprava} – kontrola celistvosti nad súborom otvoreným len na čítanie
  over(priecinok_zaloh, priecinok, …)  overí poslednú zálohu a zapíše výsledok; NIKDY nevyhodí výnimku
  citaj(priecinok)                     posledný výsledok pre sken | None, keď overenie ešte neprebehlo alebo sa súbor nedá čítať
  riadok(sken, teraz, r, neviem)       riadok skupiny „Zálohy“; starší sken bez tohto údaja riadok nemá"""
import json
import os
import sqlite3
import time
import urllib.parse

from src.modules import stroj_jazyk
from src.i18n import Tx, Tx_

SUBOR = "overenie-zalohy.json"
VEK_DNI_POZOR = 8        # HARDCODED (plán v2, časť D): overenie staršie než toľko dní = oranžová
PROBLEMOV_MAX = 3        # HARDCODED: najviac toľko riadkov nálezu kontroly sa uchová
SPRAVA_MAX = 300         # HARDCODED: najviac znakov nálezu kontroly
SUBOR_MAX = 8000         # HARDCODED: znakov súboru s výsledkom
NIE_JE_OBNOVA = Tx_("Nie je to skúška obnovy: overuje sa len, že súbor zálohy je čitateľná a celistvá databáza.")
DEN = 86400


def _ss():
    from src.modules import stroj_stav   # až pri volaní – stroj_stav tento modul sám dováža
    return stroj_stav


def posledna(priecinok_zaloh):
    """Najnovšia záloha (*.db podľa času súboru – rovnaké pravidlo ako sken). → cesta | None."""
    try:
        subory = [(os.stat(os.path.join(priecinok_zaloh, m)).st_mtime, m) for m in os.listdir(priecinok_zaloh) if m.endswith(".db")]
    except (OSError, TypeError):
        return None
    return os.path.join(priecinok_zaloh, max(subory)[1]) if subory else None


def skontroluj(cesta):
    """Kontrola celistvosti databázy v súbore otvorenom LEN NA ČÍTANIE. → {ok, sprava}. Súbor sa nemení a vedľa neho nič nevznikne."""
    try:
        conn = sqlite3.connect("file:%s?mode=ro&immutable=1" % urllib.parse.quote(os.path.abspath(cesta)), uri=True)
        try:
            riadky = [str(x[0]) for x in conn.execute("PRAGMA integrity_check(%d)" % (PROBLEMOV_MAX + 1)).fetchall()]
        finally:
            conn.close()
    except sqlite3.Error as e:
        return {"ok": False, "sprava": (Tx_("súbor zálohy sa nedá čítať ako databáza: %s") % e)[:SPRAVA_MAX]}
    if riadky == ["ok"]:
        return {"ok": True, "sprava": Tx_("kontrola celistvosti prešla")}
    return {"ok": False, "sprava": (Tx_("kontrola celistvosti našla chyby: ") + "; ".join(riadky[:PROBLEMOV_MAX]) + (" …" if len(riadky) > PROBLEMOV_MAX else ""))[:SPRAVA_MAX]}


def _over(priecinok_zaloh, priecinok, teraz):
    zac, teraz = time.monotonic(), time.time() if teraz is None else teraz
    cesta = posledna(priecinok_zaloh)
    v = {"cas": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(teraz)), "cas_ts": int(teraz), "zaloha": None, "zaloha_ts": None, "velkost": None}
    if not cesta:
        v.update(ok=None, sprava=Tx_("v priečinku záloh nie je žiadna záloha – nie je čo overiť"))
    else:
        st = os.stat(cesta)
        v.update(zaloha=os.path.basename(cesta)[:120], zaloha_ts=int(st.st_mtime), velkost=st.st_size, **skontroluj(cesta))
    v["trvanie_s"] = round(time.monotonic() - zac, 2)
    if priecinok:
        ss = _ss()
        os.makedirs(priecinok, mode=0o700, exist_ok=True)
        ss._zapis(os.path.join(priecinok, SUBOR), json.dumps(v, ensure_ascii=False, indent=1))
        ss._log(priecinok, "%s overenie-zalohy zaloha=%s vysledok=%s trvanie=%ss" % (v["cas"], v["zaloha"] or "-", {True: "ok", False: "CHYBA", None: "nic"}[v["ok"]], v["trvanie_s"]))
    return v


def over(priecinok_zaloh, priecinok, teraz=None):
    """Overí poslednú zálohu a výsledok zapíše do priečinka skenov (keď je nastavený). → {cas, cas_ts, zaloha, zaloha_ts, velkost,
    ok: True | False | None (nie je čo overiť), sprava, trvanie_s}. Nikdy nevyhodí výnimku; do priečinka záloh nezapisuje."""
    try:
        return _over(priecinok_zaloh, priecinok, teraz)
    except Exception as e:   # noqa: BLE001 – časovač potrebuje výsledok a vetu, nie výpis chyby programu
        return {"cas_ts": int(time.time() if teraz is None else teraz), "zaloha": None, "zaloha_ts": None, "velkost": None, "ok": None,
                "sprava": Tx_("overenie sa nepodarilo vykonať (%s: %s)") % (e.__class__.__name__, str(e)[:120]), "trvanie_s": None}


def _ts(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


def citaj(priecinok):
    """Posledný výsledok overenia pre sken (len očakávané polia v očakávanom tvare). → slovník | None."""
    try:
        with open(os.path.join(priecinok, SUBOR), encoding="utf-8") as f:
            d = json.loads(f.read(SUBOR_MAX))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(d, dict) or _ts(d.get("cas_ts")) is None or d.get("ok") not in (True, False, None):
        return None
    return {"cas_ts": int(d["cas_ts"]), "ok": d["ok"], "zaloha": str(d.get("zaloha") or "")[:120] or None, "zaloha_ts": _ts(d.get("zaloha_ts")),
            "sprava": str(d.get("sprava") or "")[:SPRAVA_MAX]}


def riadok(sken, teraz, r, neviem):
    """Riadok „Overenie zálohy“ v skupine Zálohy. Sken bez údaja (starší) riadok nemá; neoverené = sivé, nikdy zelené."""
    zl = sken.get("zalohy")
    if not isinstance(zl, dict) or "overenie" not in zl:
        return
    from src.modules import stroj_ukony
    S, N, o = Tx_("Zálohy"), Tx("Overenie zálohy"), zl["overenie"]
    if not isinstance(o, dict) or _ts(o.get("cas_ts")) is None:
        return r(S, N, Tx("zatiaľ neprebehlo"), "neviem", Tx("Záloha databázy zatiaľ nebola overená – overenie spúšťa týždenný časovač (skript scripts/zaloha_overenie.py). ") + Tx(NIE_JE_OBNOVA))
    kedy = stroj_ukony.datum(o["cas_ts"])
    if o.get("ok") is None:
        sprava = stroj_jazyk.ulozeny(o.get("sprava")) or Tx("Záloha sa nenašla")
        return r(S, N, Tx("%s nebolo čo overiť") % kedy, "neviem", sprava[:1].upper() + sprava[1:] + ".")
    hodnota = Tx("Záloha z %s overená %s") % (stroj_ukony.datum(o["zaloha_ts"]) if o.get("zaloha_ts") else Tx("neznámeho dňa"), kedy)
    if o["ok"] is False:
        return r(S, N, hodnota + Tx(" – CHYBA"), "zle", Tx("Posledná overená záloha nie je celistvá databáza (%s) – pri poruche by sa z nej nedalo obnoviť. Spusti novú zálohu a over ju.")
                 % (stroj_jazyk.ulozeny(o.get("sprava")) or Tx("dôvod nie je známy")))
    vek = max(0, teraz - o["cas_ts"]) / float(DEN)
    if vek > VEK_DNI_POZOR:
        return r(S, N, hodnota + Tx(" – v poriadku"), "pozor", Tx("Overenie je staršie než %d dní – týždenný časovač overenia zálohy zrejme nebeží. %s") % (VEK_DNI_POZOR, Tx(NIE_JE_OBNOVA)))
    r(S, N, hodnota + Tx(" – v poriadku"), "ok", Tx("Zálohu sa podarilo otvoriť len na čítanie a kontrola celistvosti databázy prešla. ") + Tx(NIE_JE_OBNOVA))
