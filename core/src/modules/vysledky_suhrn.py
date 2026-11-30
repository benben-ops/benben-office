"""Výsledky, krok 2 (20. 11. 2026): denný súhrn – zápis uzavretých dní a ich čítanie. Len počty.

Tabuľky (src/store/db_schema_vysledky.py): vysledky_den (deň, používateľ, ukazovateľ, hodnota; 0 = vec bez vlastníka; nuly sa neukladajú)
a vysledky_dni (uzavreté dni). Deň zapísaný vo vysledky_dni sa už NIKDY neprepisuje – opakovaný beh ho preskočí a nič nezdvojí.
Deň, ktorý vo vysledky_dni nie je, znamená „bez údajov“ (nie nulu).

  uzavri(conn, den)                 spočíta a zapíše jeden skončený deň; → True zapísaný | False už bol uzavretý
  dopln(conn, od=None)              uzavrie všetky neuzavreté dni od prvého dňa záznamu udalostí (alebo od `od`) po včerajšok,
                                    každý deň vo vlastnej transakcii (služba pri tom beží ďalej); → {od, do, uzavrete, preskocene}
  prvy_den(conn)                    prvý deň záznamu udalostí | None (prázdny záznam = nie je čo dopĺňať)
  riadky(conn, kto, od_dna)         {deň: {kľúč: hodnota}} z uzavretých dní; kto = číslo používateľa | VSETCI (súčet za inštaláciu)
  celkom(conn, kto)                 {kľúč: súčet za všetky uzavreté dni}
  uzavrete(conn, od_dna)            množina uzavretých dní · posledne_uzavretie(conn) → sekundy | None
  zdroje_od(conn)                   {kľúč: prvý deň s hodnotou} za celú inštaláciu (odkedy sa zdroj zapisuje)
  aktivni(conn, od_dna)             {deň: množina čísel aktívnych používateľov} – volá len pohľad Systém, von ide iba počet

Staršie obdobie než prvý deň záznamu udalostí sa nedopĺňa: nie je z čoho. Odtlačok stavu zásob (kľúče stav_…) sa ukladá len pri
uzavretí včerajška – spätne sa stav zistiť nedá.
"""
import sqlite3
import time
from datetime import datetime, timedelta

from src.store import db_schema_vysledky
from src.modules import vysledky_ukazovatele as U
from src.i18n import Tx

VSETCI = "vsetci"          # výslovná voľba súčtu za celú inštaláciu (pohľad Systém); inak je používateľ povinný
FORMAT = "%Y-%m-%d"


def dnes(teraz=None):
    return datetime.fromtimestamp(teraz if teraz is not None else time.time()).strftime(FORMAT)


def posun(den, dni):
    return (datetime.strptime(den, FORMAT) + timedelta(days=dni)).strftime(FORMAT)


def prvy_den(conn):
    r = conn.execute("SELECT MIN(ts) FROM audit_log").fetchone()
    return U.den_z_ts(r[0]) if r and r[0] is not None else None


def uzavri(conn, den, teraz=None):
    """Spočíta a zapíše jeden deň v jednej transakcii. Dnešok ani budúci deň sa neuzatvára (ValueError)."""
    U.hranice(den)
    teraz = int(teraz if teraz is not None else time.time())
    if den >= dnes(teraz):
        raise ValueError(Tx("deň {den} ešte neskončil – uzatvárajú sa len skončené dni", den=den))
    db_schema_vysledky.ensure_suhrn(conn)
    if conn.execute("SELECT 1 FROM vysledky_dni WHERE den = ?", (den,)).fetchone():
        return False
    hodnoty = U.spocitaj(conn, den)
    if den == posun(dnes(teraz), -1):
        hodnoty.update(U.stav_vsetkych(conn))
    try:
        conn.execute("INSERT INTO vysledky_dni(den, uzavrete) VALUES (?, ?)", (den, teraz))   # prvý zápis: iný proces s tým istým dňom tu skončí
        conn.executemany("INSERT INTO vysledky_den(den, user_id, ukazovatel, hodnota) VALUES (?, ?, ?, ?)",
                         [(den, uid, kluc, n) for (uid, kluc), n in sorted(hodnoty.items())])
        conn.commit()
    except sqlite3.IntegrityError:      # deň medzitým uzavrel iný beh
        conn.rollback()
        return False
    except Exception:
        conn.rollback()
        raise
    return True


def dopln(conn, od=None, teraz=None, po_dni=None):
    """Uzavrie všetky neuzavreté dni po včerajšok. `od` (RRRR-MM-DD) posunie začiatok; skôr než prvý deň záznamu udalostí sa nezačne.
    po_dni(den, zapisany) = voliteľné hlásenie priebehu."""
    db_schema_vysledky.ensure_suhrn(conn)
    conn.commit()
    prvy, vcera = prvy_den(conn), posun(dnes(teraz), -1)
    out = {"od": None, "do": vcera, "uzavrete": 0, "preskocene": 0}
    if prvy is None:
        return out
    if od:
        U.hranice(od)
    den = out["od"] = max(prvy, od) if od else prvy
    while den <= vcera:
        zapisany = uzavri(conn, den, teraz)
        out["uzavrete" if zapisany else "preskocene"] += 1
        if po_dni:
            po_dni(den, zapisany)
        den = posun(den, 1)
    return out


# ── čítanie ──────────────────────────────────────────────────────────────────
def _kto(kto):
    """Povinný používateľ: kladné číslo → podmienka na jeho riadky; VSETCI → bez podmienky. Čokoľvek iné je chyba volajúceho."""
    if kto == VSETCI:
        return "", ()
    if isinstance(kto, bool) or not isinstance(kto, int) or kto <= 0:
        raise ValueError(Tx("výsledky: chýba používateľ (kladné číslo) alebo výslovná voľba súčtu za inštaláciu"))
    return " AND user_id = ?", (kto,)


def riadky(conn, kto, od_dna):
    podm, arg = _kto(kto)
    out = {}
    for den, kluc, n in conn.execute(f"SELECT den, ukazovatel, SUM(hodnota) FROM vysledky_den WHERE den >= ?{podm} AND ukazovatel != ? "
                                     f"GROUP BY den, ukazovatel", (od_dna, *arg, U.AKTIVNY)):
        out.setdefault(den, {})[kluc] = int(n)
    return out


def celkom(conn, kto):
    podm, arg = _kto(kto)
    return {k: int(n) for k, n in conn.execute(f"SELECT ukazovatel, SUM(hodnota) FROM vysledky_den WHERE ukazovatel != ?{podm} "
                                               f"GROUP BY ukazovatel", (U.AKTIVNY, *arg))}


def uzavrete(conn, od_dna=""):
    return {r[0] for r in conn.execute("SELECT den FROM vysledky_dni WHERE den >= ?", (od_dna,))}


def prvy_uzavrety(conn):
    return conn.execute("SELECT MIN(den) FROM vysledky_dni").fetchone()[0]


def posledne_uzavretie(conn):
    return conn.execute("SELECT MAX(uzavrete) FROM vysledky_dni").fetchone()[0]


def zdroje_od(conn):
    """Prvý deň, v ktorom má ukazovateľ v celej inštalácii hodnotu – dátum, nie počet (hovorí, odkedy sa zdroj zapisuje)."""
    return {k: d for k, d in conn.execute("SELECT ukazovatel, MIN(den) FROM vysledky_den GROUP BY ukazovatel")}


def aktivni(conn, od_dna):
    out = {}
    for den, uid in conn.execute("SELECT den, user_id FROM vysledky_den WHERE den >= ? AND ukazovatel = ? AND user_id > 0", (od_dna, U.AKTIVNY)):
        out.setdefault(den, set()).add(int(uid))
    return out
