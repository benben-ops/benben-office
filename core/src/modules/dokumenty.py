"""Modul Dokumenty (18. 11. 2026, plans/plan-modul-dokumenty-implementacia-v1-2026-11-18.md) — archív dokladov v jadre: koreň, nastavenia, čítanie.

Každý doklad = záznam s údajmi (firma, typ, obdobie, kto vyžiadal, zdroj, metóda, poznámky s históriou, odkaz na mail) + súbory
v jednotnej štruktúre `<koreň>/archiv/<firma>/<rok>/<typ>/<YYYY-MM-DD>_<id>_<slug>/<súbor>`. Register `<koreň>/data/archiv.db`
(SQLite, fulltext FTS5). Nič sa nemaže — záznam sa dá len označiť ako archivovaný. Zápisy sú v src/modules/dokumenty_zapis.py.

TVAR TABULIEK JE ZÁVÄZNÝ: nad tým istým registrom môže pracovať aj iný program (aplikácia Ekonomika) — schéma nižšie je jeho
doslovná kópia; žiadne nové stĺpce, žiadna zmena schémy. Schéma sa zakladá LEN vtedy, keď register ešte neexistuje.
Spojenie na register sa otvára krátko (pri každej operácii), s `timeout`; čítanie v režime len na čítanie.

Koreň archívu (`koren`): nastavenie `archiv.root` (settings používateľa 1) → inak susedný projekt `archiv.projekt`, ak má register
→ inak vlastný priečinok jadra `<BASE_DIR>/data/dokumenty` (založí sa pri prvom použití). Tú istú logiku používa archiv_prilohy.
Firmy: nastavenie inštalácie `dokumenty.firmy` (slovník kľúč → názov; config/local-defaults.json); typy dokladov: predvolené
v kóde (všeobecné), prepísateľné nastavením `dokumenty.typy` (kľúč → názov alebo kľúč → [ikona, názov]).
"""
import contextlib
import os
import re
import sqlite3
from urllib.parse import quote

from src.store import db
from src.i18n import Tx, Tx_

ROOT_KEY = "archiv.root"
PROJEKT_KEY = "archiv.projekt"
FIRMY_KEY = "dokumenty.firmy"
TYPY_KEY = "dokumenty.typy"
VLASTNY = os.path.join(db.BASE_DIR, "data", "dokumenty")   # vlastný archív jadra (ak nie je nastavený ani nájdený iný)
TIMEOUT = 10                                               # s — čakanie na zámok registra (zapisuje doň aj iný program)
BEZ_FIRIEM = Tx_("firmy nie sú nastavené – config/local-defaults.json, kľúč dokumenty.firmy")

TYPY = {"hlavna-kniha": ("📘", Tx_("Hlavná kniha")), "zavierka": ("📗", Tx_("Účtovná závierka")), "zisk-po-kartach": ("📙", Tx_("Zisk po kartách")),
        "analyza": ("📈", Tx_("Analýza")), "podklad": ("📊", Tx_("Podklad")), "sklad": ("📦", Tx_("Sklad")), "likvidita": ("💧", Tx_("Likvidita")),
        "mail-priloha": ("📎", Tx_("Príloha z mailu")), "ine": ("📄", Tx_("Iné"))}
STAVY = ("aktivny", "archivovany")
ALIASY = {"asistent": "asistent", "import": "import"}      # stále označenia pôvodcu popri e-mailoch používateľov
NAHLAD_PRIPONY = (".csv", ".txt", ".md", ".sql", ".tsv", ".json")
ID_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
KLUC_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")          # kľúč firmy a typu je aj názov priečinka

SCHEMA = """
CREATE TABLE IF NOT EXISTS dokumenty (
    id TEXT PRIMARY KEY, firma TEXT NOT NULL, typ TEXT NOT NULL, nazov TEXT NOT NULL, popis TEXT DEFAULT '',
    obdobie_od TEXT, obdobie_do TEXT, obdobie_text TEXT DEFAULT '', rok INTEGER,
    vyziadal TEXT DEFAULT '', vytvoril TEXT DEFAULT '', zdroj TEXT DEFAULT '', metoda TEXT DEFAULT '', mail_ref TEXT DEFAULT '',
    tagy TEXT DEFAULT '', stav TEXT DEFAULT 'aktivny', priecinok TEXT, vytvorene TEXT, zmenene TEXT, autor_zmeny TEXT
);
CREATE TABLE IF NOT EXISTS dokumenty_subory (
    dok_id TEXT, poradie INTEGER, nazov TEXT, cesta TEXT, mime TEXT, velkost INTEGER, PRIMARY KEY (dok_id, poradie)
);
CREATE TABLE IF NOT EXISTS dokumenty_poznamky (
    id INTEGER PRIMARY KEY AUTOINCREMENT, dok_id TEXT, kedy TEXT, kto TEXT, text TEXT
);
CREATE VIRTUAL TABLE IF NOT EXISTS dokumenty_fts USING fts5(id UNINDEXED, nazov, popis, tagy, obdobie_text, zdroj, metoda, vyziadal, poznamky, tokenize='unicode61 remove_diacritics 2');
CREATE INDEX IF NOT EXISTS ix_dok_firma_rok ON dokumenty(firma, rok);
"""


# ── koreň archívu ──
def db_path(k):
    return os.path.join(k, "data", "archiv.db")


def archiv_dir(k):
    return os.path.join(k, "archiv")


def koren_info(conn):
    """→ (cesta, zdroj) bez zakladania čohokoľvek; zdroj = 'nastavenie' | 'projekt' | 'vlastny'."""
    raw = (db.get_setting(conn, ROOT_KEY, 1) or "").strip()
    if raw:
        return raw, "nastavenie"
    projekt = (db.APP_DEFAULTS.get(PROJEKT_KEY) or "").strip()
    if projekt:
        r = os.path.join(os.path.dirname(db.BASE_DIR), projekt)
        if os.path.isfile(db_path(r)):
            return r, "projekt"
    return VLASTNY, "vlastny"


def koren(conn):
    """Koreň archívu pripravený na použitie (register aj priečinok súborov existujú). Vlastný priečinok jadra sa založí sám;
    nastavený priečinok (`archiv.root`) musí existovať — chýbajúci je chyba nastavenia, nie dôvod založiť archív inde."""
    k, zdroj = koren_info(conn)
    if zdroj == "nastavenie" and not os.path.isdir(k):
        raise ValueError(Tx("archív dokladov nie je dostupný (nastavenie {ROOT_KEY} — priečinok neexistuje)", ROOT_KEY=ROOT_KEY))
    if not os.path.isfile(db_path(k)):
        os.makedirs(os.path.dirname(db_path(k)), exist_ok=True)
        c = sqlite3.connect(db_path(k), timeout=TIMEOUT)
        try:
            c.executescript(SCHEMA)
            c.commit()
        finally:
            c.close()
        os.makedirs(archiv_dir(k), exist_ok=True)
    return os.path.realpath(k)


@contextlib.contextmanager
def citanie(k):
    """Krátke spojenie na register len na čítanie."""
    c = sqlite3.connect("file:" + quote(db_path(k)) + "?mode=ro", uri=True, timeout=TIMEOUT)
    c.row_factory = sqlite3.Row
    try:
        yield c
    finally:
        c.close()


# ── nastavenia inštalácie ──
def firmy():
    """Firmy tejto inštalácie {kľúč: názov}; bez nastavenia prázdny slovník (modul to na obrazovke povie)."""
    f = db.LOCAL_DEFAULTS.get(FIRMY_KEY)
    return {str(k).lower(): str(v or k) for k, v in f.items() if KLUC_RE.fullmatch(str(k).lower())} if isinstance(f, dict) else {}


def _nazov_typu(nazov):
    """Názov predvoleného typu dokladu v jazyku požiadavky; názov z nastavenia inštalácie (dokumenty.typy) je údaj a neprekladá sa."""
    return Tx(nazov) if nazov in _NAZVY_PROGRAMU else nazov


_NAZVY_PROGRAMU = {v[1] for v in TYPY.values()}


def typy():
    """Typy dokladov {kľúč: (ikona, názov)}: predvolené, alebo nastavenie `dokumenty.typy`."""
    t = db.LOCAL_DEFAULTS.get(TYPY_KEY)
    if not isinstance(t, dict) or not t:
        return dict(TYPY)
    out = {}
    for k, v in t.items():
        k = str(k).lower()
        if not KLUC_RE.fullmatch(k):
            continue
        out[k] = (str(v[0]), str(v[1])) if isinstance(v, (list, tuple)) and len(v) == 2 else ("📄", str(v or k))
    return out or dict(TYPY)


def osoby(conn):
    """Označenie pôvodcu → meno: e-maily používateľov jadra + stále označenia."""
    m = dict(ALIASY)
    for r in conn.execute("SELECT email, name FROM users"):
        if r["email"]:
            m[r["email"]] = r["name"] or r["email"]
    return m


# ── čítanie ──
def _row(d, f, t):
    d = dict(d)
    d["firma_nazov"] = f.get(d["firma"], d["firma"])       # firma mimo zoznamu inštalácie: kľúč ako názov
    d["typ_ikona"], d["typ_nazov"] = t.get(d["typ"], ("📄", d["typ"]))
    d["typ_nazov"] = _nazov_typu(d["typ_nazov"])
    d["odkaz"] = f"/#dok/{d['id']}"
    return d


def get(k, dok_id):
    with citanie(k) as c:
        d = c.execute("SELECT * FROM dokumenty WHERE id=?", (dok_id,)).fetchone()
        if not d:
            return None
        out = _row(d, firmy(), typy())
        out["subory"] = [dict(r) | {"url": f"/api/dok/{dok_id}/{r['poradie']}",
                                    "nahlad": os.path.splitext(r["nazov"] or "")[1].lower() in NAHLAD_PRIPONY}
                         for r in c.execute("SELECT poradie, nazov, cesta, mime, velkost FROM dokumenty_subory WHERE dok_id=? ORDER BY poradie", (dok_id,))]
        out["poznamky"] = [dict(r) for r in c.execute("SELECT id, kedy, kto, text FROM dokumenty_poznamky WHERE dok_id=? ORDER BY id", (dok_id,))]
        return out


def _fts_query(q):
    words = [w for w in re.findall(r"[\w\-]+", q, re.UNICODE) if len(w) > 1]
    return " AND ".join(f'"{w}"*' for w in words) if words else ""


def list_docs(k, q="", firma="", rok="", typ="", vyziadal="", stav="aktivny", limit=500):
    where, args = [], []
    if stav and stav != "vsetky":
        where.append("d.stav=?"); args.append(stav)
    if firma:
        where.append("d.firma=?"); args.append(firma)
    if rok:
        if not str(rok).strip().lstrip("-").isdigit():
            raise ValueError(Tx("rok musí byť číslo"))
        where.append("d.rok=?"); args.append(int(rok))
    if typ:
        where.append("d.typ=?"); args.append(typ)
    if vyziadal:
        where.append("d.vyziadal=?"); args.append(vyziadal)
    fq = _fts_query(q or "")
    if fq:
        where.append("d.id IN (SELECT id FROM dokumenty_fts WHERE dokumenty_fts MATCH ?)"); args.append(fq)
    sql = "SELECT d.*, (SELECT COUNT(*) FROM dokumenty_subory s WHERE s.dok_id=d.id) AS n_suborov, " \
          "(SELECT MIN(poradie) FROM dokumenty_subory s WHERE s.dok_id=d.id) AS prvy_subor, " \
          "(SELECT text FROM dokumenty_poznamky p WHERE p.dok_id=d.id ORDER BY id DESC LIMIT 1) AS posledna_poznamka FROM dokumenty d"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY COALESCE(d.obdobie_do, d.vytvorene) DESC, d.vytvorene DESC LIMIT ?"
    args.append(int(limit))
    f, t, rows = firmy(), typy(), []
    with citanie(k) as c:
        for r in c.execute(sql, args):
            d = _row(r, f, t)
            d["prvy_subor_url"] = f"/api/dok/{d['id']}/{d['prvy_subor']}" if d.get("prvy_subor") else None
            rows.append(d)
    return rows


def facets(k, conn, stav="aktivny"):
    """Hodnoty pre filtre (firma, rok, typ, vyžiadal) s počtami + zoznamy firiem, typov a osôb pre obrazovku."""
    w = "" if stav == "vsetky" else "WHERE stav=?"
    a = () if stav == "vsetky" else (stav,)
    out = {}
    with citanie(k) as c:
        for col in ("firma", "rok", "typ", "vyziadal"):
            out[col] = [{"v": r[0], "n": r[1]} for r in c.execute(f"SELECT {col}, COUNT(*) FROM dokumenty {w} GROUP BY {col} ORDER BY {col} DESC", a) if r[0] not in (None, "")]
    f, t = firmy(), typy()
    out["firmy"], out["typy"] = f, {x: _nazov_typu(v[1]) for x, v in t.items()}
    out["typy_ikony"] = {x: v[0] for x, v in t.items()}
    out["firmy_nastavene"] = bool(f)
    out["firmy_chyba"] = "" if f else Tx(BEZ_FIRIEM)
    out["osoby"] = osoby(conn)
    return out


def file_path(k, dok_id, poradie):
    """→ {"path", "filename", "mime"} súboru dokladu, alebo None (neexistuje / cesta vedie mimo `<koreň>/archiv`)."""
    try:
        n = int(poradie)
    except (TypeError, ValueError):
        return None
    with citanie(k) as c:
        r = c.execute("SELECT cesta, nazov, mime FROM dokumenty_subory WHERE dok_id=? AND poradie=?", (dok_id, n)).fetchone()
    if not r:
        return None
    base = os.path.realpath(archiv_dir(k))
    real = os.path.realpath(os.path.join(base, r["cesta"] or ""))
    if not real.startswith(base + os.sep) or not os.path.isfile(real):
        return None
    return {"path": real, "filename": r["nazov"] or os.path.basename(real), "mime": r["mime"] or "application/octet-stream"}


def nahlad_suboru(info, max_rows=400, max_bytes=60000):
    """Textový náhľad súboru pre obrazovku: CSV (; alebo ,) → riadky; txt/md/sql/json → text. Ostatné → {"typ": "binarny"}."""
    ext = os.path.splitext(info["filename"])[1].lower()
    if ext not in NAHLAD_PRIPONY:
        return {"ok": True, "typ": "binarny"}
    with open(info["path"], "rb") as f:
        raw = f.read(max_bytes + 1)
    cut = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8-sig", "replace")
    if ext in (".csv", ".tsv"):
        import csv
        import io
        sample = text[:2000]
        delim = "\t" if ext == ".tsv" else (";" if sample.count(";") >= sample.count(",") else ",")
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
        return {"ok": True, "typ": "tabulka", "riadky": rows[:max_rows], "orezane": cut or len(rows) > max_rows, "oddelovac": delim}
    return {"ok": True, "typ": "text", "text": text, "orezane": cut}
