"""Modul Projekty (19. 11. 2026, plán „modul Projekty v jadre“ v1, krok 2) — zápisy do VLASTNEJ evidencie projektov (tabuľka
`projekty` v databáze jadra, zakladá ju projekty.ensure). Čítanie: projekty.py.

Zapisovať smie len správca; pridelenie modulu overuje volajúci (cesta /api/projekty aj spoločná cesta modulov). Nič sa nemaže –
projekt sa dá len presunúť do archívu a vrátiť späť. Projekt z registra zo súboru sa tu upraviť nedá (register je len na čítanie)
a do súboru registra sa nikdy nezapisuje. Kľúč projektu je jedinečný naprieč vlastnou evidenciou aj registrom a po založení sa
nemení. Každý zápis → audit (prj_pridaj, prj_uprav, prj_archivuj, prj_obnov); commit robí volajúci.

  akcia(conn, uid, action, p)   pridaj {kluc, nazov, [popis, stav, ucel, schopnosti, odkaz, poznamka]} · uprav {kluc, …polia} ·
                                archivuj {kluc} · obnov {kluc}  → {"ok": True, "projekt": …}
                                ValueError = chybný vstup (veta pre obrazovku), BezOpravnenia = prihlásený nie je správca
"""
import re
import sqlite3
from datetime import datetime

from src.modules import audit, projekty as pj
from src.i18n import Tx, Txi, Tx_

ACTOR = "ui"
KLUC_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_KLUC = 40
MAX = {"nazov": 120, "popis": pj.MAX_POPIS, "ucel": 2000, "odkaz": 500, "poznamka": 2000}
MAX_SCHOPNOSTI, MAX_SCHOPNOST = 20, 200
MENA = {"kluc": Tx_("kľúč"), "nazov": Tx_("názov"), "popis": Tx_("popis"), "stav": Tx_("stav"), "ucel": Tx_("účel"), "schopnosti": Tx_("schopnosti"), "odkaz": Tx_("odkaz"), "poznamka": Tx_("poznámka")}
POLIA = ("nazov", "popis", "stav", "ucel", "schopnosti", "odkaz", "poznamka")
STAVY_ZAPIS = tuple(s[0] for s in pj.STAVY if s[0] != pj.ARCHIV)     # archív má vlastné akcie (archivuj, obnov)
KLUC_VETA_TVAR = Tx_("kľúč: len malé písmená bez diakritiky, číslice a pomlčky medzi nimi, najviac {MAX_KLUC} znakov (napríklad novy-web)")   # krok 4c: preklad pri použití
KLUC_VETA = KLUC_VETA_TVAR.replace("{MAX_KLUC}", str(MAX_KLUC))                                                                                # slovenské znenie ako doteraz
LEN_SPRAVCA = Tx_("projekty smie zakladať a upravovať len správca")
Z_REGISTRA = Tx_("projekt je z registra projektov – ten je tu len na čítanie, na tejto obrazovke sa upraviť nedá")


class BezOpravnenia(Exception):
    """Prihlásený nie je správca."""


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _cisty(v, pole, riadky=False):
    """Text poľa: orezaný, bez riadiacich znakov; `riadky` = smie mať viac riadkov. Dĺžku kontroluje volajúci."""
    if v is None:
        return ""
    if not isinstance(v, str):
        raise ValueError(Tx("{MENA[pole]}: očakávam text", **{"MENA[pole]": Tx(MENA[pole])}))
    t = v.replace("\r\n", "\n").replace("\r", "\n")
    if riadky:
        t = t.replace("\t", " ")
    t = t.strip()
    for ch in t:
        if ch == "\n":
            if riadky:
                continue
            raise ValueError(Tx("{MENA[pole]}: musí byť na jednom riadku", **{"MENA[pole]": Tx(MENA[pole])}))
        if pj.riadiaci(ch):
            raise ValueError(Tx("{MENA[pole]}: obsahuje riadiaci znak, ktorý sa nedá uložiť", **{"MENA[pole]": Tx(MENA[pole])}))
    return t


def _dlzka(t, pole, n):
    if len(t) > n:
        raise ValueError(Tx("{MENA[pole]}: najviac {n} znakov (teraz {len(t)})", n=n, **{"MENA[pole]": Tx(MENA[pole]), "len(t)": len(t)}))
    return t


def _kluc(v):
    if not isinstance(v, str) or not v or len(v) > MAX_KLUC or not KLUC_RE.fullmatch(v):
        raise ValueError(Tx(KLUC_VETA_TVAR, MAX_KLUC=MAX_KLUC))
    return v


def _schopnosti(v):
    """Text (jedna schopnosť na riadok) alebo zoznam textov → riadky bez prázdnych."""
    if isinstance(v, list):
        if not all(isinstance(x, str) for x in v):
            raise ValueError(Tx("schopnosti: očakávam text"))
        if any("\n" in x or "\r" in x for x in v):
            raise ValueError(Tx("schopnosti: každá schopnosť musí byť na jednom riadku"))
        v = "\n".join(v)
    riadky = [r.strip() for r in _cisty(v, "schopnosti", riadky=True).split("\n") if r.strip()]
    if len(riadky) > MAX_SCHOPNOSTI:
        raise ValueError(Tx("schopnosti: najviac {MAX_SCHOPNOSTI} riadkov (teraz {len(riadky)})", MAX_SCHOPNOSTI=MAX_SCHOPNOSTI, **{"len(riadky)": len(riadky)}))
    for r in riadky:
        if len(r) > MAX_SCHOPNOST:
            raise ValueError(Tx("schopnosti: jeden riadok najviac {MAX_SCHOPNOST} znakov (teraz {len(r)})", MAX_SCHOPNOST=MAX_SCHOPNOST, **{"len(r)": len(r)}))
    return "\n".join(riadky)


def _pole(pole, v):
    """Skontrolovaná hodnota jedného poľa (okrem kľúča)."""
    if pole == "nazov":
        t = _dlzka(_cisty(v, pole), pole, MAX[pole])
        if not t:
            raise ValueError(Tx("chýba názov projektu"))
        return t
    if pole == "stav":
        if v not in STAVY_ZAPIS:
            raise ValueError(Tx("stav: vyberte jeden z ponúknutých stavov (do archívu sa projekt presúva tlačidlom Archivovať)"))
        return v
    if pole == "schopnosti":
        return _schopnosti(v)
    if pole == "popis":                                             # jedna veta na jednom riadku; nepovinné
        return _dlzka(_cisty(v, pole), pole, MAX[pole])
    if pole == "odkaz":
        t = _dlzka(_cisty(v, pole), pole, MAX[pole])
        if t and (not re.fullmatch(r"https?://\S+", t)):
            raise ValueError(Tx("odkaz: celá adresa začínajúca https:// alebo http://, bez medzier"))
        return t
    return _dlzka(_cisty(v, pole, riadky=True), pole, MAX[pole])


def _kto(conn, uid):
    """Prihlásený správca → jeho označenie do evidencie; inak BezOpravnenia."""
    r = conn.execute("SELECT id, email, role FROM users WHERE id=?", (int(uid or 0),)).fetchone()
    if not r or r["role"] != "admin":
        raise BezOpravnenia(Tx(LEN_SPRAVCA))
    return (r["email"] or "").strip() or f"user:{r['id']}"


def _riadok(conn, kluc):
    """Riadok vlastnej evidencie; projekt, ktorý je len v registri → veta, že sa upraviť nedá."""
    r = conn.execute(f"SELECT * FROM {pj.TABULKA} WHERE kluc=?", (kluc,)).fetchone() if isinstance(kluc, str) else None
    if r:
        return r
    if isinstance(kluc, str) and any(p["kluc"] == kluc for p in pj.nacitaj()[0]):
        raise ValueError(Tx(Z_REGISTRA))
    raise ValueError(Tx("projekt neexistuje"))


def _volny_kluc(conn, kluc):
    reg, zdroj = pj.nacitaj()
    if zdroj["stav"] not in ("ok", "nenastaveny"):
        raise ValueError(Tx("Súbor so zoznamom projektov sa teraz nedá prečítať, preto sa nedá overiť, či kľúč už nie je obsadený. "
                         "Projekt sa dá založiť po oprave súboru."))
    if kluc in {p["kluc"].lower() for p in reg}:
        raise ValueError(Tx("kľúč „{kluc}“ už má projekt z registra projektov – zvoľte iný kľúč", kluc=kluc))
    if conn.execute(f"SELECT 1 FROM {pj.TABULKA} WHERE kluc=?", (kluc,)).fetchone():
        raise ValueError(Tx("kľúč „{kluc}“ už má iný projekt (aj archivovaný projekt si kľúč drží) – zvoľte iný kľúč", kluc=kluc))


def _von(conn, uid, kluc):
    return {"ok": True, "projekt": pj.detail(conn, uid, kluc, pj.VLASTNY)}


def akcia(conn, uid, action, p):
    p = p if isinstance(p, dict) else {}
    kto = _kto(conn, uid)
    if action not in ("pridaj", "uprav", "archivuj", "obnov"):
        raise ValueError(Tx("neznáma akcia '{action}' (pridaj | uprav | archivuj | obnov)", action=action))
    pj.ensure(conn)
    kluc, teraz = p.get("kluc"), _now()
    if action == "pridaj":
        kluc = _kluc(kluc)
        h = {pole: _pole(pole, p.get(pole) if pole != "stav" else (p.get("stav") or "novy")) for pole in POLIA}
        _volny_kluc(conn, kluc)
        try:
            conn.execute(f"INSERT INTO {pj.TABULKA} (kluc, {', '.join(POLIA)}, zalozil, zalozene, zmenil, zmenene) "
                         f"VALUES ({','.join('?' * (len(POLIA) + 5))})", (kluc, *(h[x] for x in POLIA), kto, teraz, kto, teraz))
        except sqlite3.IntegrityError:
            raise ValueError(Tx("kľúč „{kluc}“ už má iný projekt – zvoľte iný kľúč", kluc=kluc)) from None
        audit.log(conn, uid, ACTOR, "prj_pridaj", kluc, ok=True, detail=Txi("stav {1}", **{"1": h['stav']}))
        return _von(conn, uid, kluc)
    r = _riadok(conn, kluc)
    if action == "uprav":
        if r["stav"] == pj.ARCHIV:
            raise ValueError(Tx("projekt je v archíve – najprv ho obnovte, potom sa dá upraviť"))
        h = {pole: _pole(pole, p[pole]) for pole in POLIA if p.get(pole) is not None}
        if not h:
            raise ValueError(Tx("nič na uloženie"))
        zmeny = {pole: v for pole, v in h.items() if v != r[pole]}
        if zmeny:
            conn.execute(f"UPDATE {pj.TABULKA} SET " + ", ".join(f"{pole}=?" for pole in zmeny) + ", zmenil=?, zmenene=? WHERE kluc=?",
                         (*zmeny.values(), kto, teraz, kluc))
            audit.log(conn, uid, ACTOR, "prj_uprav", kluc, ok=True, detail=" ".join(sorted(zmeny)))
        return _von(conn, uid, kluc) | {"bez_zmeny": not zmeny}
    if action == "archivuj":
        if r["stav"] == pj.ARCHIV:
            raise ValueError(Tx("projekt už je v archíve"))
        conn.execute(f"UPDATE {pj.TABULKA} SET stav=?, stav_pred=?, zmenil=?, zmenene=? WHERE kluc=?", (pj.ARCHIV, r["stav"], kto, teraz, kluc))
        audit.log(conn, uid, ACTOR, "prj_archivuj", kluc, ok=True, detail=Txi("zo stavu {1}", **{"1": r['stav']}))
        return _von(conn, uid, kluc)
    if r["stav"] != pj.ARCHIV:                                      # obnov
        raise ValueError(Tx("projekt nie je v archíve"))
    stav = r["stav_pred"] if r["stav_pred"] in STAVY_ZAPIS else "novy"
    conn.execute(f"UPDATE {pj.TABULKA} SET stav=?, stav_pred='', zmenil=?, zmenene=? WHERE kluc=?", (stav, kto, teraz, kluc))
    audit.log(conn, uid, ACTOR, "prj_obnov", kluc, ok=True, detail=Txi("do stavu {stav}", stav=stav))
    return _von(conn, uid, kluc)
