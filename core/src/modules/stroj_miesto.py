"""Hardvér a systém – odhad, kedy sa zaplní disk, a čo v inštalácii zaberá najviac (20. 11. 2026, krok 12 plánu v2, časť D doplnok 4).

Len štandardná knižnica, bez databázy, bez siete a bez práv správcu systému. Volá ho zber skenu (src/modules/stroj_sken.zber)
a vyhodnotenie (src/modules/stroj_stav.vyhodnot). Na počítači nič nemení; číta len denné súbory skenu a veľkosti priečinkov.

Odhad zaplnenia: trend VOĽNÉHO miesta z denných súborov skenu (skeny/sken-RRRR-MM-DD.json) za posledných OKNO_DNI dní + práve
bežiaci sken. Počíta sa z najstaršieho a z dnešného merania toho istého disku (rovnaká cesta aj veľkosť disku):
    úbytok za deň = (voľné vtedy − voľné dnes) / počet dní medzi nimi        dní do zaplnenia = voľné dnes / úbytok za deň
Menej než MIN_SKENOV meraní = „zatiaľ málo údajov“ (sivo – nikdy zelená). Prah [oranžová, červená] = `disk_zaplnenie_dni` v PRAHY
(src/modules/stroj_stav.py), prepísateľný nastavením inštalácie "stroj.prahy".

Čo zaberá najviac: veľkosti priečinkov PRVEJ úrovne v priečinku inštalácie, spolu najviac LIMIT_PRIECINKY sekúnd. Do skenu idú LEN
názvy týchto priečinkov a ich veľkosti – žiadne názvy súborov, žiadny obsah, nič hlbšie než prvá úroveň.

  zber(z, cfg, ulozisko, teraz)             doplní do skenu trend (k bodom úložiska) a najväčšie priečinky; NIKDY nevyhodí výnimku
  riadky(sken, prahy, teraz, r, neviem)     riadky skupiny „Úložisko“; starší sken bez týchto údajov riadky nemá"""
import os
import re
import time

from src.modules import stroj_jazyk
from src.i18n import Tx, Tx_

MIN_SKENOV = 7           # HARDCODED (plán v2, časť D): najmenej toľko denných meraní na odhad
OKNO_DNI = 30            # HARDCODED (plán v2, časť D): odhad sa počíta z najviac toľkých posledných dní
LIMIT_PRIECINKY = 5      # HARDCODED (plán v2, časť D): sekúnd spolu na zmeranie priečinkov inštalácie
PRIECINKOV_MAX = 5       # HARDCODED: najviac toľko najväčších priečinkov v riadku obrazovky
PRIECINKOV_CITAT = 200   # HARDCODED: najviac toľko priečinkov prvej úrovne sa meria
SUBOR_MAX = 2 * 1024 * 1024   # HARDCODED: väčší denný súbor skenu sa nečíta
ROKY_MAX = 10            # HARDCODED: dlhší odhad sa píše ako „viac než 10 rokov“
PRAH = "disk_zaplnenie_dni"
DEN_RE = re.compile(r"^sken-(\d{4}-\d{2}-\d{2})\.json$")
DEN = 86400


def _cislo(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None


def _ss():
    from src.modules import stroj_stav   # až pri volaní – stroj_stav tento modul sám dováža
    return stroj_stav


def _merania(priecinok, teraz):
    """Denné súbory skenu z okna OKNO_DNI dní (bez dnešného – ten nahradí práve bežiaci sken). → [(čas skenu, body úložiska), …]"""
    skeny, out = os.path.join(priecinok or "", "skeny"), []
    if not priecinok or not os.path.isdir(skeny):
        return out
    dnes, od = time.strftime("%Y-%m-%d", time.localtime(teraz)), time.strftime("%Y-%m-%d", time.localtime(teraz - OKNO_DNI * DEN))
    for meno in sorted(os.listdir(skeny)):
        m = DEN_RE.match(meno)
        if not m or not od <= m.group(1) < dnes:
            continue
        cesta = os.path.join(skeny, meno)
        d = _ss()._json(cesta) if os.path.getsize(cesta) <= SUBOR_MAX else None
        ts = _cislo(d.get("cas_ts")) if isinstance(d, dict) else None
        body = (d.get("ulozisko") or {}).get("body") if ts and isinstance(d.get("ulozisko"), dict) else None
        if isinstance(body, list) and ts < teraz:
            out.append((ts, [b for b in body if isinstance(b, dict)]))
    return out


def trend(priecinok, body, teraz):
    """Ku každému meranému bodu úložiska pridá „trend“: {skenov, od_ts, volne_od} – počet meraní toho istého disku v okne (vrátane
    dnešného) a najstaršie z nich. Vyhodnotenie z toho počíta odhad; tu sa nič neodhaduje."""
    merania = _merania(priecinok, teraz)
    for b in body or []:
        if _cislo(b.get("volne")) is None or not b.get("cesta"):
            continue
        stare = []
        for ts, bs in merania:
            x = next((x for x in bs if x.get("cesta") == b["cesta"] and x.get("velkost") == b.get("velkost") and _cislo(x.get("volne")) is not None), None)
            if x:
                stare.append((ts, x["volne"]))
        b["trend"] = {"skenov": len(stare) + 1, "od_ts": int(stare[0][0]) if stare else None, "volne_od": stare[0][1] if stare else None}


def priecinky(instalacia, limit=LIMIT_PRIECINKY, hodiny=None):
    """Veľkosti priečinkov prvej úrovne v priečinku inštalácie; spolu najviac `limit` sekúnd. → {polozky: [{nazov, velkost}] od najväčšieho,
    spolu: počet priečinkov, nezmerane: koľko sa do limitu nestihlo} | None, keď sa priečinok inštalácie nedá čítať."""
    from src.modules import stroj_sken
    hodiny = hodiny or time.monotonic
    try:
        mena = sorted(e.name for e in os.scandir(instalacia) if e.is_dir(follow_symlinks=False))[:PRIECINKOV_CITAT]
    except (OSError, TypeError):
        return None
    koniec, polozky, nezmerane = hodiny() + limit, [], 0
    for meno in mena:
        zvysok = koniec - hodiny()
        v = stroj_sken.velkost_priecinka(os.path.join(instalacia, meno), zvysok, hodiny) if zvysok > 0 else None
        if v is None:
            nezmerane += 1
        else:
            polozky.append({"nazov": meno[:80], "velkost": v})
    polozky.sort(key=lambda x: (-x["velkost"], x["nazov"]))
    return {"polozky": polozky[:PRIECINKOV_MAX], "spolu": len(mena), "nezmerane": nezmerane}


def zber(z, cfg, ulozisko, teraz):
    """Doplní do časti „ulozisko“ skenu trend voľného miesta a najväčšie priečinky inštalácie. Nikdy nevyhodí výnimku."""
    try:
        trend(cfg.get("priecinok"), ulozisko.get("body"), teraz)
    except Exception as e:   # noqa: BLE001 – doplnok skenu; sken ostáva platný
        z.neviem("ulozisko.trend", Tx_("denné súbory skenu sa nedali prečítať (%s)") % e.__class__.__name__)
    try:
        ulozisko["priecinky"] = priecinky(cfg.get("instalacia"), LIMIT_PRIECINKY, z.hodiny) if cfg.get("instalacia") else None
    except Exception as e:   # noqa: BLE001
        ulozisko["priecinky"] = None
        z.neviem("ulozisko.priecinky", Tx_("priečinky inštalácie sa nedali zmerať (%s)") % e.__class__.__name__)


def odhad_dni(volne, volne_od, od_ts, teraz):
    """Dní do zaplnenia pri tempe medzi dvoma meraniami. → (dní | None keď miesta neubúda, počet dní medzi meraniami, úbytok v bajtoch)."""
    dni = (teraz - od_ts) / float(DEN)
    ubytok = volne_od - volne
    if dni <= 0 or ubytok <= 0:
        return None, max(dni, 0.0), ubytok
    return volne / (ubytok / dni), dni, ubytok


def _o_kolko(dni):
    from src.modules import stroj_ukony
    if dni > ROKY_MAX * 365:
        return Tx("o viac než %d rokov") % ROKY_MAX
    n = max(1, int(round(dni)))
    return Tx("asi o %d %s") % (n, stroj_ukony.dni_slovo(n))


def riadky(sken, prahy, teraz, r, neviem):
    """Riadky „Zaplnenie disku: …“ (odhad) a „Najväčšie priečinky inštalácie“. Sken bez týchto údajov (starší) riadky nemá."""
    ss, S, u = _ss(), Tx_("Úložisko"), sken.get("ulozisko") or {}
    prah = (prahy or {}).get(PRAH) or list(ss.PRAHY[PRAH][1])
    for b in u.get("body") or []:
        t = b.get("trend")
        if not isinstance(t, dict) or _cislo(b.get("volne")) is None:
            continue
        nazov, n = Tx("Zaplnenie disku: ") + ", ".join(stroj_jazyk.zoznam(b.get("ucely"))), t.get("skenov") or 0
        if n < MIN_SKENOV or _cislo(t.get("od_ts")) is None or _cislo(t.get("volne_od")) is None:
            r(S, nazov, Tx("zatiaľ málo údajov"), "neviem", Tx("Odhad, kedy sa disk zaplní, potrebuje aspoň %d denných skenov za posledných %d dní – zatiaľ ich je %d.")
              % (MIN_SKENOV, OKNO_DNI, n))
            continue
        dni, medzi, ubytok = odhad_dni(b["volne"], t["volne_od"], t["od_ts"], teraz)
        za = Tx("za posledných %d dní") % max(1, int(round(medzi)))
        if dni is None:
            r(S, nazov, Tx("disk sa nezapĺňa"), "ok", Tx("Voľného miesta %s neubudlo (počítané z %d denných skenov).") % (za, n))
            continue
        st, kedy = ss.stupen(dni, prah, "<"), _o_kolko(dni)
        r(S, nazov, kedy, st, Tx("Pri dnešnom tempe sa disk zaplní %s: %s ubudlo %s voľného miesta (počítané z %d denných skenov).%s")
          % (kedy, za, ss.velkost(ubytok), n, {"ok": "", "pozor": Tx(" Uvoľni miesto alebo pridaj disk včas."), "zle": Tx(" Uvoľni miesto alebo pridaj disk hneď.")}[st]))
    if "priecinky" not in u:
        return
    p = u["priecinky"]
    if not isinstance(p, dict) or not p.get("polozky"):
        dovod = Tx("priečinky sa do %d s nestihli zmerať") % LIMIT_PRIECINKY if isinstance(p, dict) and p.get("nezmerane") else Tx("v priečinku inštalácie nie je žiadny priečinok")
        return neviem(S, Tx("Najväčšie priečinky inštalácie"), "ulozisko.priecinky", dovod)
    r(S, Tx("Najväčšie priečinky inštalácie"), " · ".join("%s %s" % (x.get("nazov"), ss.velkost(x.get("velkost"))) for x in p["polozky"]), "info",
      Tx("Priečinky prvej úrovne v priečinku inštalácie od najväčšieho (len názvy priečinkov a veľkosti).")
      + (Tx(" Nezmeraných priečinkov: %d z %d – nestihli sa do %d s.") % (p["nezmerane"], p.get("spolu") or 0, LIMIT_PRIECINKY) if p.get("nezmerane") else ""))
