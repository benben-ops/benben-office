"""Modul Dokumenty (18. 11. 2026) — zápisy do archívu dokladov: nový doklad, poznámka, úprava údajov, súbor. Čítanie: dokumenty.py.

Do registra súbežne zapisuje aj iný program → každý zápis je JEDNA krátka transakcia (`BEGIN IMMEDIATE`, čakanie na zámok
`dokumenty.TIMEOUT`). Nič sa nemaže — doklad sa dá len označiť ako archivovaný (stav) a vrátiť späť.
Práva (`akcia`, `nahraj`): modul musí mať používateľ pridelený (overuje volajúci); nový doklad smie založiť každý s modulom,
meniť existujúci (poznámka, úprava, súbor) len správca alebo autor záznamu (pole `vytvoril` = e-mail používateľa).
Každý zápis → audit (akcie dok_pridaj, dok_poznamka, dok_uprav, dok_subor).
"""
import contextlib
import mimetypes
import os
import re
import secrets
import sqlite3
import unicodedata
from datetime import datetime

from src.modules import audit, dokumenty as dk
from src.i18n import Tx, Txi

UPLOAD_MAX = 25 * 1024 * 1024
EDITABLE = ("firma", "typ", "nazov", "popis", "obdobie_od", "obdobie_do", "obdobie_text", "vyziadal", "vytvoril", "zdroj", "metoda", "mail_ref", "tagy", "stav")
ACTOR = "ui"


class BezOpravnenia(Exception):
    """Prihlásený nesmie meniť tento záznam (nie je správca ani autor)."""


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@contextlib.contextmanager
def zapis(k):
    """Krátke spojenie na register s jednou transakciou: pri chybe sa nič nezapíše."""
    c = sqlite3.connect(dk.db_path(k), timeout=dk.TIMEOUT, isolation_level=None)
    c.row_factory = sqlite3.Row
    try:
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        c.execute("COMMIT")
    finally:
        c.close()


def slug(s, n=48):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:n].rstrip("-") or "dokument"


def _year(meta):
    for key in ("obdobie_do", "obdobie_od"):
        v = (meta.get(key) or "")[:4]
        if v.isdigit():
            return int(v)
    m = re.findall(r"(20\d\d)", meta.get("obdobie_text") or "")
    return int(m[-1]) if m else datetime.now().year


def _norm_meta(meta, povodne=None):
    """Kontrola údajov dokladu. `povodne` (pri úprave) = doterajší záznam: jeho firma a typ ostávajú platné,
    aj keď už nie sú v zozname inštalácie (doklad s firmou mimo zoznamu sa dá ďalej upravovať)."""
    m = {key: (meta.get(key) or "").strip() if isinstance(meta.get(key), str) else meta.get(key) for key in meta}
    firmy, typy = dk.firmy(), dk.typy()
    firma = (m.get("firma") or "").lower()
    if not (povodne and firma == povodne["firma"]):
        if not firmy:
            raise ValueError(Tx(dk.BEZ_FIRIEM))
        if firma not in firmy:
            raise ValueError(Tx("neznáma firma '{firma}' (povolené: {1})", firma=firma, **{"1": ', '.join(firmy)}) if firma else Tx("chýba firma"))
    typ = (m.get("typ") or "ine").lower()
    if typ not in typy and not (povodne and typ == povodne["typ"]):
        raise ValueError(Tx("neznámy typ '{typ}' (povolené: {1})", typ=typ, **{"1": ', '.join(typy)}))
    if not m.get("nazov"):
        raise ValueError(Tx("chýba názov"))
    for key in ("obdobie_od", "obdobie_do"):
        v = m.get(key) or ""
        if v and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            raise ValueError(Tx("{key}: očakávam YYYY-MM-DD, dostal som '{v}'", key=key, v=v))
    m["firma"], m["typ"] = firma, typ
    m["rok"] = int(m.get("rok") or _year(m))
    return m


def _fts_refresh(c, dok_id):
    d = c.execute("SELECT * FROM dokumenty WHERE id=?", (dok_id,)).fetchone()
    if not d:
        return
    notes = " ".join(r[0] for r in c.execute("SELECT text FROM dokumenty_poznamky WHERE dok_id=?", (dok_id,)))
    c.execute("DELETE FROM dokumenty_fts WHERE id=?", (dok_id,))
    c.execute("INSERT INTO dokumenty_fts (id, nazov, popis, tagy, obdobie_text, zdroj, metoda, vyziadal, poznamky) VALUES (?,?,?,?,?,?,?,?,?)",
              (dok_id, d["nazov"], d["popis"], d["tagy"], d["obdobie_text"], d["zdroj"], d["metoda"], d["vyziadal"], notes))


def add(k, meta, who):
    """Založí doklad (bez súborov — tie sa pridávajú po jednom cez add_file). Vráti záznam."""
    m = _norm_meta(meta)
    dok_id = secrets.token_hex(4)
    day = (m.get("datum") or datetime.now().strftime("%Y-%m-%d"))[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError(Tx("datum: očakávam YYYY-MM-DD, dostal som '{day}'", day=day))
    folder = os.path.join(m["firma"], str(m["rok"]), m["typ"], f"{day}_{dok_id}_{slug(m['nazov'])}")
    with zapis(k) as c:
        c.execute("""INSERT INTO dokumenty (id, firma, typ, nazov, popis, obdobie_od, obdobie_do, obdobie_text, rok, vyziadal, vytvoril,
                     zdroj, metoda, mail_ref, tagy, stav, priecinok, vytvorene, zmenene, autor_zmeny) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (dok_id, m["firma"], m["typ"], m["nazov"], m.get("popis") or "", m.get("obdobie_od") or None, m.get("obdobie_do") or None,
                   m.get("obdobie_text") or "", m["rok"], m.get("vyziadal") or "", m.get("vytvoril") or who, m.get("zdroj") or "",
                   m.get("metoda") or "", m.get("mail_ref") or "", m.get("tagy") or "", "aktivny", folder, _now(), _now(), who))
        if m.get("poznamka"):
            c.execute("INSERT INTO dokumenty_poznamky (dok_id, kedy, kto, text) VALUES (?,?,?,?)", (dok_id, _now(), who, m["poznamka"]))
        _fts_refresh(c, dok_id)
    return dk.get(k, dok_id)


def add_note(k, dok_id, text, who):
    text = (text or "").strip() if isinstance(text, str) else ""
    if not text:
        raise ValueError(Tx("prázdna poznámka"))
    with zapis(k) as c:
        if not c.execute("SELECT 1 FROM dokumenty WHERE id=?", (dok_id,)).fetchone():
            raise ValueError(Tx("dokument neexistuje"))
        c.execute("INSERT INTO dokumenty_poznamky (dok_id, kedy, kto, text) VALUES (?,?,?,?)", (dok_id, _now(), who, text))
        c.execute("UPDATE dokumenty SET zmenene=?, autor_zmeny=? WHERE id=?", (_now(), who, dok_id))
        _fts_refresh(c, dok_id)
    return dk.get(k, dok_id)


def update(k, dok_id, fields, who):
    """Úprava údajov (len polia EDITABLE vrátane stavu aktivny / archivovany). Priečinok súborov sa nemení."""
    with zapis(k) as c:
        cur = c.execute("SELECT * FROM dokumenty WHERE id=?", (dok_id,)).fetchone()
        if not cur:
            raise ValueError(Tx("dokument neexistuje"))
        m = dict(cur)
        for key in EDITABLE:
            if key in fields and fields[key] is not None:
                m[key] = fields[key]
        if m.get("stav") not in dk.STAVY:
            raise ValueError(Tx("neplatný stav"))
        m = _norm_meta(m, povodne=dict(cur))
        c.execute("""UPDATE dokumenty SET firma=?, typ=?, nazov=?, popis=?, obdobie_od=?, obdobie_do=?, obdobie_text=?, rok=?, vyziadal=?, vytvoril=?,
                     zdroj=?, metoda=?, mail_ref=?, tagy=?, stav=?, zmenene=?, autor_zmeny=? WHERE id=?""",
                  (m["firma"], m["typ"], m["nazov"], m.get("popis") or "", m.get("obdobie_od") or None, m.get("obdobie_do") or None,
                   m.get("obdobie_text") or "", m["rok"], m.get("vyziadal") or "", m.get("vytvoril") or "", m.get("zdroj") or "",
                   m.get("metoda") or "", m.get("mail_ref") or "", m.get("tagy") or "", m["stav"], _now(), who, dok_id))
        _fts_refresh(c, dok_id)
    return dk.get(k, dok_id)


def bezpecny_nazov(name):
    safe = re.sub(r"[^\w.\- ()]", "_", os.path.basename((name or "").replace("\\", "/")), flags=re.UNICODE).strip(" .")
    return safe[:150] or "subor"


def add_file(k, dok_id, filename, data, who):
    """Pridá súbor (obsah `data`) k dokladu do jeho priečinka; rovnaký názov dostane poradové číslo. Vráti záznam."""
    if not data:
        raise ValueError(Tx("prázdny súbor"))
    if len(data) > UPLOAD_MAX:
        raise ValueError(Tx("súbor presahuje {UPLOAD_MAX // 1048576} MB", **{"UPLOAD_MAX // 1048576": UPLOAD_MAX // 1048576}))
    name = bezpecny_nazov(filename)
    base = os.path.realpath(dk.archiv_dir(k))
    dst = None
    try:
        with zapis(k) as c:
            d = c.execute("SELECT priecinok FROM dokumenty WHERE id=?", (dok_id,)).fetchone()
            if not d:
                raise ValueError(Tx("dokument neexistuje"))
            dok_dir = os.path.realpath(os.path.join(base, d["priecinok"] or ""))
            if not dok_dir.startswith(base + os.sep):
                raise ValueError(Tx("priečinok dokladu je mimo archívu"))
            os.makedirs(dok_dir, exist_ok=True)
            cesta = os.path.join(dok_dir, name)
            stem, ext = os.path.splitext(name)
            i = 1
            while os.path.exists(cesta):
                i += 1
                cesta = os.path.join(dok_dir, f"{stem} ({i}){ext}")
            with open(cesta, "xb") as f:
                f.write(data)
            dst = cesta
            n = c.execute("SELECT COALESCE(MAX(poradie),0) FROM dokumenty_subory WHERE dok_id=?", (dok_id,)).fetchone()[0] + 1
            c.execute("INSERT INTO dokumenty_subory (dok_id, poradie, nazov, cesta, mime, velkost) VALUES (?,?,?,?,?,?)",
                      (dok_id, n, os.path.basename(dst), os.path.relpath(dst, base), mimetypes.guess_type(dst)[0] or "application/octet-stream", len(data)))
            c.execute("UPDATE dokumenty SET zmenene=?, autor_zmeny=? WHERE id=?", (_now(), who, dok_id))
    except BaseException:
        if dst and os.path.isfile(dst):         # zápis do registra zlyhal → súbor bez záznamu nenechávame (práve sme ho vytvorili)
            os.remove(dst)
        raise
    return dk.get(k, dok_id)


# ── práva a akcie obrazovky ──
def pouzivatel(conn, uid):
    r = conn.execute("SELECT id, email, name, role FROM users WHERE id=?", (int(uid),)).fetchone()
    if not r:
        raise ValueError(Tx("neznámy používateľ"))
    return dict(r)


def kto(user):
    return (user.get("email") or "").strip() or f"user:{user.get('id')}"


def je_spravca(user):
    return (user.get("role") or "") == "admin"


def smie_zapisovat(user, dok):
    """Správca alebo autor záznamu."""
    return bool(user and dok) and (je_spravca(user) or (dok.get("vytvoril") or "").strip().lower() == kto(user).lower())


def _moj(k, user, dok_id):
    did = str(dok_id or "").strip()
    d = dk.get(k, did) if dk.ID_RE.fullmatch(did) else None
    if not d:
        raise ValueError(Tx("dokument neexistuje"))
    if not smie_zapisovat(user, d):
        raise BezOpravnenia(Tx("údaje dokladu smie meniť len správca alebo ten, kto doklad založil"))
    return did


def _texty(p, kluce):
    polia = {key: p[key] for key in kluce if p.get(key) is not None}
    for key, v in polia.items():
        if not isinstance(v, str):
            raise ValueError(Tx("{key}: očakávam text", key=key))
    return polia


def akcia(conn, uid, action, p):
    """Zápisová akcia obrazovky: pridaj | poznamka | uprav → {"ok": True, "dokument": …}. ValueError = chybný vstup,
    BezOpravnenia = prihlásený nie je správca ani autor. Audit sa zapisuje do `conn` (commit robí volajúci)."""
    p = p if isinstance(p, dict) else {}
    user = pouzivatel(conn, uid)
    who, k = kto(user), dk.koren(conn)
    if action == "pridaj":
        meta = _texty(p, EDITABLE[:-1] + ("poznamka", "datum"))
        if not je_spravca(user) or not (meta.get("vytvoril") or "").strip():
            meta["vytvoril"] = who                         # autorom je ten, kto doklad zakladá (správca smie uviesť iného)
        d = add(k, meta, who)
        audit.log(conn, uid, ACTOR, "dok_pridaj", d["id"], ok=True, detail=f"{d['firma']}/{d['rok']}/{d['typ']}")
        return {"ok": True, "dokument": d | {"smie_zapisovat": True}}
    if action == "poznamka":
        did = _moj(k, user, p.get("id"))
        d = add_note(k, did, p.get("text"), who)
        audit.log(conn, uid, ACTOR, "dok_poznamka", did, ok=True)
        return {"ok": True, "dokument": d | {"smie_zapisovat": smie_zapisovat(user, d)}}
    if action == "uprav":
        did = _moj(k, user, p.get("id"))
        polia = _texty(p, EDITABLE)
        if not je_spravca(user):
            polia.pop("vytvoril", None)                    # autora mení len správca
        if not polia:
            raise ValueError(Tx("nič na uloženie"))
        d = update(k, did, polia, who)
        audit.log(conn, uid, ACTOR, "dok_uprav", did, ok=True, detail=" ".join(sorted(polia)))
        return {"ok": True, "dokument": d | {"smie_zapisovat": smie_zapisovat(user, d)}}
    raise ValueError(Tx("neznáma akcia '{action}' (pridaj | poznamka | uprav)", action=action))


def nahraj(conn, uid, dok_id, filename, data):
    """Súbor z počítača k dokladu (správca alebo autor) → {"ok": True, "dokument": …} + audit dok_subor."""
    user = pouzivatel(conn, uid)
    k = dk.koren(conn)
    did = _moj(k, user, dok_id)
    d = add_file(k, did, filename, data, kto(user))
    s = d["subory"][-1]
    audit.log(conn, uid, ACTOR, "dok_subor", did, ok=True, detail=Txi("č. {1} {2} {3} B", **{"1": s['poradie'], "2": s['nazov'], "3": s['velkost']}))
    return {"ok": True, "dokument": d | {"smie_zapisovat": smie_zapisovat(user, d)}}
