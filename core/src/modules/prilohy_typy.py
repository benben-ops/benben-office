"""Komunikácia v2 – krok 4 (16. 11. 2026, plans/plan-komunikacia-v2-krok04-2026-11-16.md): prílohy podľa typu a smeru.

Pri každej osobe tabuľka typ × smer (tabuľka osoba_prilohy; vzniká pri štarte služby v db_schema_komunikacia.ensure):
  typy  obrazok | dokument | video | zvuk | ostatne;  smery  von (AI → osoba) | dnu (osoba → my).
Hlavné prepínače osoby `media_odoslanie` / `media_prijem` ostávajú NADRADENÉ (vypnuté = žiadna príloha daným smerom); táto tabuľka je
podrobnosť pod nimi. Chýbajúci riadok = predvolená hodnota (predvolene()): von obrázky a dokumenty áno, video / zvuk / ostatné nie;
dnu všetko áno — bez zásahu správcu sa nikomu nič nemení. Kým tabuľka neexistuje (služba ešte nebola reštartovaná), platia predvolené.

  typ_suboru(path, filename)                 → typ podľa OBSAHU súboru (známe podpisy); rozpor prípony a obsahu / neznámy obsah = ostatne
  opis(files)                                → [{typ, size_bytes, filename}] pre poistku zo súborov [{path, filename}] (len existujúce)
  predvolene() / povolenia(conn, osoba_id)   → {von: {typ: {povolene, max_mb}}, dnu: {typ: {povolene, max_mb: None}}}
  nastav(conn, admin_uid, osoba_id, typ, smer, povolene, max_mb, actor) → zápis + audit osoba_priloha_set (akcia správcu)
  posud(conn, osoba, smer, subory)           → (ok, dôvod) pre zoznam [{typ, size_bytes}] — volá poistka (comm_firewall) pri smere von
                                               (krok 8b: s parametrom `povolenia_skupiny` posudzuje podľa pravidiel skupiny, nie osoby)
  pre_ai(conn, user_id, mail, atts, osoba)   → (prílohy, ktoré smie dostať AI; poznámky) — smer dnu: nič sa nemaže, zásah ide do štítu
Bez vonkajších knižníc. Funkcie NEcommitujú (commit robí volajúci)."""
import os
import zipfile

from src.store import db
from src.store.db_schema_komunikacia import SMERY, TYPY_PRILOH
from src.modules import komunikacia
from src.i18n import Tx, Txi, Tx_

MAX_MB_VON = 20        # predvolená najväčšia veľkosť jednej prílohy smerom von (plán §3; Telegram obrázok ďalej obmedzuje služba na 5 MB)
MAX_MB_STROP = 100     # horná hranica, ktorú smie správca nastaviť v karte osoby
MB = 1024 * 1024
VON_PREDVOLENE = ("obrazok", "dokument")   # dnes sa von reálne posielajú len obrázky a PDF
NAZVY = {"obrazok": Tx_("obrázok"), "dokument": Tx_("dokument"), "video": "video", "zvuk": Tx_("zvuk"), "ostatne": Tx_("ostatné (iný alebo nerozpoznaný súbor)")}
AUDIT = "osoba_priloha_set"
NALEZ_TYP = "typ prílohy nie je pre osobu povolený"   # rozpoznávací text druhu `typ-prilohy` v stit.DRUHY

_OBR = {"png", "jpg", "jpeg", "gif", "webp"}
_TEXT = {"txt", "csv", "md", "html", "xml", "json"}
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # staré kancelárske súbory (doc, xls, ppt)


def _kancelarsky_zip(path):
    try:
        return "[Content_Types].xml" in zipfile.ZipFile(path).namelist()
    except (zipfile.BadZipFile, OSError, ValueError):
        return False


def _podpis(h, path):
    """Začiatok súboru → (typ, prípony, ktoré k obsahu patria) alebo None (neznámy obsah)."""
    if h.startswith(b"%PDF"):
        return "dokument", {"pdf"}
    if h.startswith(b"\x89PNG\r\n\x1a\n") or h.startswith(b"\xff\xd8\xff") or h[:6] in (b"GIF87a", b"GIF89a") or (h[:4] == b"RIFF" and h[8:12] == b"WEBP"):
        return "obrazok", _OBR
    if h[4:8] == b"ftyp":
        return "video", {"mp4", "m4v", "mov"}
    if h[:4] == b"\x1a\x45\xdf\xa3":
        return "video", {"webm", "mkv"}
    if h[:3] == b"ID3" or (len(h) > 1 and h[0] == 0xFF and h[1] in (0xFB, 0xFA, 0xF3, 0xF2)):
        return "zvuk", {"mp3"}
    if h[:4] == b"OggS":
        return "zvuk", {"ogg", "oga", "opus"}
    if h[:4] == b"RIFF" and h[8:12] == b"WAVE":
        return "zvuk", {"wav"}
    if h[:4] == b"PK\x03\x04":
        return ("dokument", {"docx", "xlsx", "pptx"}) if _kancelarsky_zip(path) else None
    if h[:8] == _OLE:
        return "dokument", {"doc", "xls", "ppt"}
    return None


def _je_text(h):
    """Obsah vyzerá ako text: UTF-16 so značkou, alebo bez nulových a riadiacich bajtov (okrem tabulátora a koncov riadkov)."""
    return h[:2] in (b"\xff\xfe", b"\xfe\xff") or not any(b < 9 or 13 < b < 32 and b != 27 for b in h)


def typ_suboru(path, filename=None):
    """Typ prílohy podľa obsahu súboru na disku; prípona (z pôvodného názvu) musí k obsahu patriť, inak `ostatne`."""
    try:
        with open(path, "rb") as f:
            h = f.read(4096)
    except (OSError, TypeError, ValueError):
        return "ostatne"
    ext = os.path.splitext(str(filename or path))[1].lower().lstrip(".")
    p = _podpis(h, path)
    if p:
        return p[0] if (not ext or ext in p[1]) else "ostatne"
    return "dokument" if ext in _TEXT and _je_text(h) else "ostatne"


def opis(files):
    """Súbory pripravené na odoslanie [{path, filename}] → [{typ, size_bytes, filename}] (súbor, ktorý na disku nie je, sa vynechá)."""
    out = []
    for f in files or []:
        p = f.get("path") or ""
        if os.path.isfile(p):
            out.append({"typ": typ_suboru(p, f.get("filename")), "size_bytes": os.path.getsize(p), "filename": f.get("filename") or os.path.basename(p)})
    return out


def predvolene():
    return {"von": {t: {"povolene": 1 if t in VON_PREDVOLENE else 0, "max_mb": MAX_MB_VON} for t in TYPY_PRILOH},
            "dnu": {t: {"povolene": 1, "max_mb": None} for t in TYPY_PRILOH}}


def _tabulka(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='osoba_prilohy'").fetchone() is not None


def povolenia(conn, osoba_id):
    """Čo platí pre osobu: riadky tabuľky + predvolené hodnoty tam, kde riadok chýba."""
    out = predvolene()
    if not _tabulka(conn):
        return out
    for r in conn.execute("SELECT typ, smer, povolene, max_mb FROM osoba_prilohy WHERE osoba_id=?", (str(osoba_id),)):
        if r["typ"] in TYPY_PRILOH and r["smer"] in SMERY:
            out[r["smer"]][r["typ"]]["povolene"] = 1 if int(r["povolene"] or 0) else 0
            if r["smer"] == "von" and r["max_mb"]:
                out["von"][r["typ"]]["max_mb"] = int(r["max_mb"])
    return out


def povolene_typy(conn, osoba_id, smer):
    return [t for t, v in povolenia(conn, osoba_id)[smer].items() if v["povolene"]]


def nastav(conn, admin_uid, osoba_id, typ, smer, povolene, max_mb, actor):
    """Akcia osoba_priloha_set: povolenie jedného typu v jednom smere (+ najväčšia veľkosť pri smere von; 0 = predvolená) + audit pod správcom
    (target = id osoby). Bez zmeny = bez auditu. → {id, typ, smer, povolene, max_mb, zmenene}."""
    from src.modules import audit
    o = komunikacia._osoba_or_error(conn, osoba_id)
    typ, smer = str(typ or "").strip().lower(), str(smer or "").strip().lower()
    if typ not in TYPY_PRILOH:
        raise ValueError(Tx("neznámy typ prílohy '{typ}' (povolené: {1})", typ=typ, **{"1": ', '.join(TYPY_PRILOH)}))
    if smer not in SMERY:
        raise ValueError(Tx("smer musí byť von (AI → osoba) alebo dnu (osoba → my)"))
    v = komunikacia._bool01(povolene, "povolene")
    if not _tabulka(conn):
        raise ValueError(Tx("tabuľka povolení príloh chýba — vznikne pri štarte služby (reštart služby)"))
    stare = povolenia(conn, o["id"])[smer][typ]
    r = conn.execute("SELECT max_mb FROM osoba_prilohy WHERE osoba_id=? AND typ=? AND smer=?", (o["id"], typ, smer)).fetchone()
    mb = r["max_mb"] if r else None          # uložená hodnota (None = predvolená)
    if max_mb is not None and str(max_mb).strip() != "":
        if smer != "von":
            raise ValueError(Tx("najväčšia veľkosť sa nastavuje len pre smer von"))
        try:
            mb = int(max_mb)
        except (TypeError, ValueError):
            raise ValueError(Tx("najväčšia veľkosť musí byť celé číslo v MB"))
        if mb < 0 or mb > MAX_MB_STROP:
            raise ValueError(Tx("najväčšia veľkosť musí byť 1 až {MAX_MB_STROP} MB (0 = predvolených {MAX_MB_VON} MB)", MAX_MB_STROP=MAX_MB_STROP, MAX_MB_VON=MAX_MB_VON))
        mb = mb or None
    nove_mb = (mb or MAX_MB_VON) if smer == "von" else None
    zm = ([f"priloha_{smer}_{typ}: {stare['povolene']} → {v}"] if stare["povolene"] != v else []) \
        + ([f"velkost_{typ}: {stare['max_mb']} → {nove_mb}"] if smer == "von" and stare["max_mb"] != nove_mb else [])
    if zm:
        conn.execute("INSERT INTO osoba_prilohy(osoba_id, typ, smer, povolene, max_mb) VALUES (?,?,?,?,?) "
                     "ON CONFLICT(osoba_id, typ, smer) DO UPDATE SET povolene=excluded.povolene, max_mb=excluded.max_mb", (o["id"], typ, smer, v, mb))
        audit.log(conn, admin_uid, actor, AUDIT, o["id"], None, ok=True, detail=f"{o['meno']}: " + ", ".join(zm))
    return {"id": o["id"], "typ": typ, "smer": smer, "povolene": v, "max_mb": nove_mb, "zmenene": bool(zm)}


def posud(conn, osoba, smer, subory, povolenia_skupiny=None):
    """Zoznam príloh [{typ, size_bytes}] voči tabuľke osoby → (ok, dôvod). Hlavný prepínač osoby posudzuje volajúci.
    Nečitateľná položka = typ `ostatne`; pri smere von sa kontroluje aj veľkosť (neznáma veľkosť = zamietnuté).
    Krok 8b: s `povolenia_skupiny` (tabuľka skupiny.povolenia) sa posudzuje podľa pravidiel skupiny — osoba sa vtedy nečíta."""
    sk = povolenia_skupiny is not None
    pov = (povolenia_skupiny if sk else povolenia(conn, osoba["id"]))[smer]
    kto, kde = (Txi("skupina"), Txi("karta skupiny")) if sk else (Txi("osoba"), Txi("karta osoby"))
    for s in subory or []:
        typ = s.get("typ") if isinstance(s, dict) and s.get("typ") in TYPY_PRILOH else "ostatne"
        if not pov[typ]["povolene"]:
            return False, Txi("{kto} nemá povolené prílohy typu {NAZVY[typ]} ({kde})", kto=kto, kde=kde, **{"NAZVY[typ]": NAZVY[typ] if typ == "video" else Txi(NAZVY[typ])})
        if smer == "von":
            try:
                size = int(s.get("size_bytes")) if isinstance(s, dict) else None
            except (TypeError, ValueError):
                size = None
            if size is None:
                return False, Txi("veľkosť prílohy sa nedá zistiť")
            if size > pov[typ]["max_mb"] * MB:
                return False, Txi("príloha je väčšia než povolených {1} MB ({kde})", kde=kde, **{"1": pov[typ]['max_mb']})
    return True, ""


def pre_ai(conn, user_id, mail, atts, osoba=None):
    """Smer dnu: prílohy prijatého e-mailu (riadky db.get_attachments), ktoré smie dostať AI → (povolené prílohy, poznámky pre AI).
    Osoba = `osoba` alebo odosielateľ mailu; odosielateľ bez osoby = bez obmedzenia (ako doteraz). Príloha nepovoleného typu (alebo
    každá, ak má osoba vypnutý príjem príloh) ostáva uložená, AI ju nedostane a do štítu sa zapíše zásah (bez názvu a obsahu súboru)."""
    atts = list(atts or [])
    o = osoba or komunikacia.osoba_by_kanal(conn, "email", mail["from_addr"])
    if not o or not atts:
        return atts, []
    hlavny = int(komunikacia.opravnenia(conn, o).get("media_prijem") or 0)
    pov = povolenia(conn, o["id"])["dnu"]
    ok, pozn = [], []
    for a in atts:
        fp = a["file_path"] or ""
        typ = typ_suboru(fp if os.path.isabs(fp) else os.path.join(db.BASE_DIR, fp), a["filename"]) if fp else "ostatne"
        if hlavny and pov[typ]["povolene"]:
            ok.append(a)
        else:
            pozn.append(f"príloha typu {NAZVY[typ]} nie je pre túto osobu povolená" if hlavny
                        else "príloha nie je pre túto osobu povolená (príjem príloh je vypnutý)")
    if pozn:
        from src.modules import stit
        stit.zaznam_prilohy(conn, user_id, {"from_addr": mail["from_addr"], "domain": None, "rowid": mail["rowid"]}, [NALEZ_TYP])
    return ok, pozn
