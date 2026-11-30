"""Hlásenia nad skenom (19. 11. 2026, krok 2 plánu Hlásení = krok 4 plánu modulu „Hardvér a systém“).

Všeobecné kontroly sekcií „Zálohy“ a „Stav počítača“ ranného súhrnu. Samy nič nemerajú: čítajú posledný sken modulu
„Hardvér a systém“ (posledny.json v priečinku z nastavenia inštalácie "stroj.priecinok") a vyhodnotia ho prahmi skenu k času správy.

  vysledok(kluc, now)   → {"status", "lines", "meta"} | None (sken nie je nastavený – sekcia sa nekontroluje)
  produce(kluc, now)    zapíše stav sekcie (reports.write_status); bez nastaveného skenu → None (volajúci zapíše „nekontroluje sa“)
  popri(kluc, now)      inštalácia s vlastnými kontrolami: tá istá všeobecná kontrola sa vykoná POPRI nich a jej výsledok sa zapíše
                        do <priečinok stavov>/nad-skenom/<kluc>.json – do textu správy ani na obrazovku Hlásenia nejde;
                        vidno ho v evidencii Automatizácia (riadok „hlásenie modulu <kluc> nad skenom“). Nikdy nevyhodí výnimku.
  list_popri()          {kluc: zapísaný výsledok} pre evidenciu Automatizácia

Čerstvosť: sken starší než HRANICA_S → vyžiada sa čerstvý (ten istý program ako tlačidlo „Skenovať teraz“, samostatný proces
s limitom). Keď sa nepodarí, použije sa posledný sken, riadok povie jeho vek a dôvod a stav sekcie nie je zelený. Po neúspechu sa
ďalší pokus robí najskôr o ODSTUP_PO_CHYBE_S (druhá sekcia tej istej správy nečaká znova).
Údaj, ktorý sa nedá zistiť, nikdy nedáva zelený stav sekcie."""
import json
import os
import subprocess
import sys
import time

from src.store import db
from src.modules import stroj_jazyk, stroj_stav
from src.i18n import Txi, Tx_

HRANICA_S = 2 * 3600            # HARDCODED (plán, časť G): starší sken si pred správou vyžiada čerstvý
LIMIT_PROCES = 45               # HARDCODED: sekúnd na celý proces skenu (rovnako ako tlačidlo „Skenovať teraz“)
ODSTUP_PO_CHYBE_S = 600         # HARDCODED: po neúspešnom vyžiadaní skenu ďalší pokus najskôr o toľkoto sekúnd
PRIECINOK_POPRI = "nad-skenom"  # podpriečinok priečinka stavov; nie je to *.json súbor → do zoznamu sekcií sa nedostane
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SKRIPT = os.path.join(BASE_DIR, "scripts", "stroj_sken.py")
ZNAK = {"pozor": "🟠 ", "zle": "🔴 ", "neviem": "⚪ "}
STATUS = {"zle": "alarm", "pozor": "warn", "neviem": "warn", "ok": "ok", "info": "ok"}
SEKCIE = ("zalohy", "infra")
# Riadky skenu, ktoré sekcia ukáže vždy: (skupina, začiatok názvu, povinný). Povinný riadok, ktorý sa nedá zistiť alebo v skene chýba,
# znamená, že sekcia nie je v poriadku; nepovinný (počet záloh, ďalšie časovače) v skene byť nemusí.
VZDY = {
    "zalohy": ((Tx_("Zálohy"), Tx_("Posledná záloha databázy"), True), (Tx_("Zálohy"), Tx_("Počet uložených záloh"), False), (Tx_("Zálohy"), Tx_("Časovač zálohy"), True)),
    "infra": ((Tx_("Úložisko"), "Disk: ", True), (Tx_("Pamäť a zaťaženie"), Tx_("Dostupná pamäť"), True), (Tx_("Služby a časovače"), Tx_("Služba jadra"), True),
              (Tx_("Služby a časovače"), Tx_("Časovač "), False), (Tx_("Služby a časovače"), Tx_("Ostatné zlyhané jednotky účtu"), True)),
}
# Riadky skenu, ktoré sekcia ukáže len vtedy, keď sú oranžové alebo červené (napr. zaťaženie, miesta na súbory, port služby, zotrvanie účtu).
NAVYSE = {"zalohy": ((Tx_("Zálohy"), ""),),
          "infra": ((Tx_("Úložisko"), ""), (Tx_("Pamäť a zaťaženie"), ""), (Tx_("Služby a časovače"), ""), (Tx_("Stroj"), Tx_("Zotrvanie účtu")), (Tx_("Stroj"), Tx_("Služby účtu")))}
_stav = {"chyba_ts": 0.0, "dovod": ""}
_cas = time.time


def _spusti_sken():
    """Čerstvý sken v samostatnom procese: pevné parametre, bez shellu, s limitom. → návratový kód | None pri vypršaní limitu."""
    try:
        p = subprocess.run([sys.executable, SKRIPT, "--zdroj", "hlasenia", "--ticho"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=LIMIT_PROCES, cwd=BASE_DIR, shell=False, check=False)
        return p.returncode
    except subprocess.TimeoutExpired:
        return None


def _nacitaj(priecinok):
    sken = stroj_stav._json(os.path.join(priecinok, "posledny.json"))
    return sken if isinstance(sken, dict) and isinstance(sken.get("cas_ts"), (int, float)) and not isinstance(sken.get("cas_ts"), bool) else None


def _cerstvy(sken, now):
    return sken is not None and now - sken["cas_ts"] <= HRANICA_S


def _vyziadaj():
    """Vyžiada čerstvý sken. → "" (prebehol) | dôvod neúspechu. Nikdy nevyhodí výnimku."""
    if _cas() - _stav["chyba_ts"] < ODSTUP_PO_CHYBE_S:
        return _stav["dovod"]
    try:
        kod = _spusti_sken()
        dovod = "" if kod == 0 else (Txi("neskončil do %d s") % LIMIT_PROCES if kod is None else Txi("kód %s, podrobnosti v súbore sken.log") % kod)
    except Exception as e:   # noqa: BLE001 – sken nesmie zhodiť rannú správu
        dovod = "%s: %s" % (type(e).__name__, str(e)[:80])
    _stav["chyba_ts"], _stav["dovod"] = (_cas(), dovod) if dovod else (0.0, "")
    return dovod


def sken_pre_spravu(now=None):
    """Posledný sken pre správu. → {"nastavene": False} | {"nastavene": True, "sken": dict|None, "vek_s", "dovod": dôvod, prečo nie je čerstvý, "prahy"}."""
    now = time.time() if now is None else now
    nast = stroj_stav.nastavenia(db.LOCAL_DEFAULTS)
    if not nast["priecinok"]:
        return {"nastavene": False}
    sken, dovod = _nacitaj(nast["priecinok"]), ""
    if not _cerstvy(sken, now):
        dovod = _vyziadaj()
        novy = _nacitaj(nast["priecinok"])
        if novy is not None:
            sken = novy
        if _cerstvy(sken, now):
            dovod = ""
        elif not dovod:
            dovod = Txi("sken prebehol, ale jeho výsledok sa nedá prečítať") if sken is None else Txi("sken prebehol, ale výsledok je stále starý")
    return {"nastavene": True, "sken": sken, "vek_s": None if sken is None else max(0, now - sken["cas_ts"]), "dovod": dovod, "prahy": nast["prahy"]}


def _plati(riadok, pary):
    i = stroj_jazyk.ident(riadok)           # vyberá sa podľa slovenského názvu riadku (identita), nie podľa znenia v jazyku správy
    return any(i["skupina"] == p[0] and i["nazov"].startswith(p[1]) for p in pary)


def _vyber(kluc, riadky, zaloha):
    """Riadky skenu pre sekciu: vždy ukázané + oranžové a červené z NAVYSE. Časovač zálohy patrí len do sekcie Zálohy."""
    out = []
    for r in riadky:
        if kluc == "infra" and zaloha and r["skupina"] == "Služby a časovače" and stroj_jazyk.ident(r)["nazov"] == "Časovač " + zaloha:
            continue
        vzdy = _plati(r, VZDY[kluc])
        if vzdy or (r["stav"] in ("pozor", "zle") and _plati(r, NAVYSE[kluc])):
            out.append((r, vzdy))
    return out


def vysledok(kluc, now=None):
    """Všeobecná kontrola sekcie nad skenom. → {"status", "lines", "meta"} | None, keď sken nie je nastavený.
    Riadky sa ukladajú do stavu sekcie a odchádzajú v rannej správe – píšu sa v jazyku inštalácie."""
    with stroj_jazyk.instalacne():
        return _vysledok(kluc, now)


def _vysledok(kluc, now):
    now = time.time() if now is None else now
    s = sken_pre_spravu(now)
    if not s["nastavene"]:
        return None
    sken = s["sken"]
    if sken is None:
        return {"status": "warn", "meta": {"nad_skenom": True, "sken_vek_h": None, "sken_dovod": s["dovod"]},
                "lines": [Txi("🟠 Sken tohto počítača sa nepodaril (%s) – stav sa nedá zistiť.") % s["dovod"]]}
    if sken.get("iny_system"):
        return {"status": "warn", "meta": {"nad_skenom": True, "sken_vek_h": round(s["vek_s"] / 3600.0, 1), "sken_dovod": s["dovod"]},
                "lines": [Txi("⚪ Na tomto systéme sa sken nerobí – stav sa nedá zistiť.")]}
    riadky = stroj_stav.vyhodnot(sken, s["prahy"], now)["riadky"]
    zaloha = ((sken.get("jednotky") or {}).get("zaloha") or "")
    vybrane, stavy, lines = _vyber(kluc, riadky, zaloha), [], []
    for r, vzdy in vybrane:
        stav = r["stav"]
        if stav == "neviem" and not vzdy:
            continue
        stavy.append(stav)
        text = "%s%s: %s" % (ZNAK.get(stav, ""), r["nazov"], r["hodnota"])
        lines.append(text + (" – " + r["veta"] if stav in ("pozor", "zle", "neviem") and r.get("veta") else ""))
    chyba = [z for sk, z, povinny in VZDY[kluc] if povinny and not any(_plati(r, ((sk, z),)) for r, _v in vybrane)]
    for z in chyba:                      # riadok, ktorý sken vôbec nedodal (napr. starší tvar skenu), nie je „v poriadku“
        stavy.append("neviem")
        lines.append(Txi("⚪ %s: nedá sa zistiť – sken tento údaj neobsahuje.") % stroj_jazyk.ulozeny(z.strip().rstrip(":")))
    status = "alarm" if "zle" in stavy else "warn" if ("pozor" in stavy or "neviem" in stavy) else "ok"
    if s["dovod"]:                       # starý sken sa nikdy nevydáva za dnešný
        lines.append(Txi("🟠 Čerstvý sken sa nepodaril (%s) – údaje sú zo skenu %s.") % (s["dovod"], stroj_stav.pred(s["vek_s"])))
        status = "warn" if status == "ok" else status
    return {"status": status, "lines": lines[:40], "meta": {"nad_skenom": True, "sken_vek_h": round(s["vek_s"] / 3600.0, 1), "sken_dovod": s["dovod"]}}


def produce(kluc, now=None):
    """Zapíše stav sekcie zo skenu. → cesta stavového súboru | None, keď sken nie je nastavený."""
    from src.modules import reports
    now = time.time() if now is None else now
    v = vysledok(kluc, now)
    if v is None:
        return None
    return reports.write_status(kluc, v["status"], reports._nazov(kluc), v["lines"], ts=reports.now_iso(now), meta=v["meta"])


def popri(kluc, now=None):
    """Všeobecná kontrola popri vlastných kontrolách inštalácie: výsledok len do <priečinok stavov>/nad-skenom/<kluc>.json
    (text správy sa nemení). → cesta | None (sken nie je nastavený alebo chyba – zapíše sa do logu služby)."""
    try:
        from src.modules import reports
        now = time.time() if now is None else now
        v = vysledok(kluc, now)
        if v is None:
            return None
        vlastna = reports.read_status(kluc) or {}
        vlastna_ts = reports.parse_ts(vlastna.get("ts"))
        vlastny = vlastna.get("status") if vlastna_ts is not None and abs(now - vlastna_ts) <= HRANICA_S else None
        obj = {"modul": kluc, "ts": reports.now_iso(now), "status": v["status"], "title": Txi("%s nad skenom") % reports._nazov(kluc), "lines": v["lines"],
               "meta": dict(v["meta"], stav_vlastnych_kontrol=vlastny, zhoda_stavu=(None if vlastny is None else vlastny == v["status"]))}
        d = os.path.join(reports.base_dir(), PRIECINOK_POPRI)
        os.makedirs(d, exist_ok=True)
        cesta = os.path.join(d, kluc + ".json")
        with open(cesta + ".tmp", "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(cesta + ".tmp", cesta)
        return cesta
    except Exception as e:   # noqa: BLE001 – kontrola popri nesmie ovplyvniť rannú správu
        print(f"⚠️ hlásenia nad skenom ({kluc}): {type(e).__name__}: {str(e)[:120]}")
        return None


def list_popri():
    """{kluc: výsledok všeobecnej kontroly zapísaný popri vlastných kontrolách} – pre evidenciu Automatizácia. Nikdy nevyhodí výnimku."""
    out = {}
    try:
        from src.modules import reports
        d = os.path.join(reports.base_dir(), PRIECINOK_POPRI)
        for kluc in SEKCIE:
            obj = stroj_stav._json(os.path.join(d, kluc + ".json"))
            if isinstance(obj, dict) and obj.get("status") in reports.STATUSES and isinstance(obj.get("lines"), list) and obj.get("ts"):
                out[kluc] = obj
    except Exception:   # noqa: BLE001
        pass
    return out
