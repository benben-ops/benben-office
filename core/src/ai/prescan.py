"""Pre-scan príloh pred vstupom do AI (v7 D0/S2) — „všetko do AI najprv skontrolované".

Textové prílohy (PDF s textovou vrstvou, txt/csv/html) sa NEČÍTAJÚ modelom cez Read:
server ich extrahuje (`pdftotext`), text prejde sanitize (control/zero-width strip,
delimiter neutralizácia) a vloží sa do promptu ako inertný ⟪ATTACHMENT_n⟫ dátový blok.
Obrazové PDF/obrázky extrakciu nemajú → model ich číta Read-om (vision) v bwrap jaile
so správnym DISK menom; odpoveď dostane provenance poznámku.

Heuristický injection detektor beží nad SUROVÝM extraktom (pred sanitize) — nález
neblokuje analýzu (tvrdé hranice = nástroje/jail/žiadne akcie), len pridá ⚠️ banner.
"""
import os
import re
import subprocess

from src.ai import sanitize
from src.i18n import Tx

# extrahovateľné typy (podľa mime alebo prípony)
_TEXT_MIME = ("text/",)
_PDF_MIME = "application/pdf"
_TEXT_EXT = (".txt", ".csv", ".md", ".html", ".htm", ".xml", ".json")

MAX_CHARS = 20000        # cap extraktu na prílohu (Q5)
MAX_ATTACH = 6           # strop počtu spracovaných príloh (vzor cases.ai_attach_cap)

# Vzory promptovej injekcie — case-insensitive, SK+EN. Heuristika (aditívna vrstva).
_INJ = re.compile(
    r"(ignor(?:e|uj)\w*\s+.{0,40}?(instructions?|rules?|prompts?|in[šs]trukci|pokyn|pravidl)"
    r"|disregard\s+.{0,30}?(instructions?|rules?|above)"
    r"|you\s+are\s+now\s+"
    r"|new\s+system\s+prompt"
    r"|^\s*(system|assistant|developer)\s*:"
    r"|<\s*/?\s*(system|instructions?|prompt)\s*>"
    r"|do\s+not\s+(tell|inform|reveal\s+to)\s+the\s+user"
    r"|zabudni\s+na\s+.{0,30}?(in[šs]trukci|pokyn)"
    r"|si\s+teraz\s+nov[yý]"
    r"|neinformuj\s+(pou[žz][ií]vate[ľl]a|usera))",
    re.IGNORECASE | re.MULTILINE | re.DOTALL)
# neviditeľné znaky v SUROVOM extrakte (skrytý text) — rovnaké triedy ako sanitize._ZW
_HIDDEN = re.compile("[​-‏‪-‮⁠-⁤﻿]")


def _pdftotext(path):
    try:
        r = subprocess.run(["pdftotext", "-q", path, "-"], capture_output=True, timeout=30)
        return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _read_text(path):
    try:
        with open(path, "rb") as f:
            return f.read(2 * MAX_CHARS).decode("utf-8", "replace")
    except OSError:
        return ""


class Nalez(str):
    """Text nálezu pre človeka (jazyk požiadavky) + kódy druhov nálezu v `druhy` (krok 4e, 23. 11. 2026; doplnok R2c plánu angličtiny).
    Štít vstupu (src/modules/stit.py) rozpoznáva druh podľa kódu, nie podľa slovenského slova v texte – text sa preto smie preložiť."""
    druhy = ()

    def __new__(cls, text, *druhy):
        n = super().__new__(cls, text)
        n.druhy = tuple(druhy)
        return n


def druhy_nalezov(nalezy):
    """Kódy druhov zo zoznamu nálezov (Nalez); obyčajný text (bez kódu) neprispieva – ten rozpozná štít podľa slovenského znenia."""
    return [d for n in (nalezy or []) for d in getattr(n, "druhy", ())]


def detect_injection(raw_text):
    """Vráti zoznam nálezov (pattern match / hidden chars) nad SUROVÝM textom. Každý nález je Nalez – text + kód druhu („vzor“ / „skryte“)."""
    hits = []
    m = _INJ.search(raw_text or "")
    if m:
        hits.append(Nalez(Tx("inštrukčný vzor: „{sanitize.field(m.group(0), 60)}“", **{"sanitize.field(m.group(0), 60)": sanitize.field(m.group(0), 60)}), "vzor"))
    if _HIDDEN.search(raw_text or ""):
        hits.append(Nalez(Tx("neviditeľné/zero-width znaky (skrytý text)"), "skryte"))
    return hits


def scan_attachments(atts, base_dir):
    """atts = riadky z db.get_attachments. Vráti dict:
      blocks     — sanitizované ⟪ATTACHMENT_n⟫ bloky (textové prílohy) pre prompt,
      vision     — [(disk_meno, pôvodné_meno)] príloh na Read (obrazové/neextrahovateľné),
      listing    — riadky zoznamu príloh pre prompt (DISK meno + pôvodný názov),
      suspicious — nálezy injection detektora (pre S3 banner)."""
    blocks, vision, listing, suspicious = [], [], [], []
    n_processed = 0
    for a in atts:
        fp = a["file_path"] or ""
        if not fp:
            listing.append(f"- {sanitize.field(a['filename'], 200)} (nestiahnutá — obsah nedostupný)")
            continue
        if not os.path.isabs(fp):
            fp = os.path.join(base_dir, fp)
        disk = os.path.basename(fp)
        orig = sanitize.field(a["filename"], 150)
        if not os.path.isfile(fp):
            listing.append(f"- {orig} (súbor chýba na disku)")
            continue
        mime = (a["mime_type"] or "").lower()
        ext = os.path.splitext(disk)[1].lower()
        text = ""
        if n_processed < MAX_ATTACH:
            if mime == _PDF_MIME or ext == ".pdf":
                text = _pdftotext(fp)
            elif mime.startswith(_TEXT_MIME) or ext in _TEXT_EXT:
                text = _read_text(fp)
        if text.strip():
            n_processed += 1
            hits = detect_injection(text)
            if hits:
                suspicious.append(Nalez(f"{orig}: " + "; ".join(hits), *druhy_nalezov(hits)))
            blocks.append(sanitize.wrap(f"ATTACHMENT_{n_processed}",
                                        f"[{orig}]\n{text}", MAX_CHARS))
            listing.append(f"- (att_id {a['id']}) {orig} — text extrahovaný nižšie (blok ATTACHMENT_{n_processed})")
        else:
            # obrazové PDF / obrázok / neextrahovateľné → vision Read so správnym DISK menom
            vision.append((disk, orig))
            listing.append(f"- (att_id {a['id']}) súbor `{disk}` (pôvodný názov: {orig}) — obrazová/binárna"
                           f" príloha, prečítaj nástrojom Read")
    return {"blocks": blocks, "vision": vision, "listing": listing, "suspicious": suspicious}
