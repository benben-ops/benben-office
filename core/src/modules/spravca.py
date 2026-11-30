"""spravca.py – meno správcu, názov a adresa inštalácie pre texty (P1b krok 3, 17. 11. 2026; názov a adresa 18. 11. 2026).

Texty pre osoby a zadania pre AI nemajú meno správcu zapísané v kóde: berú ho z nastavení inštalácie
(config/local-defaults.json → db.APP_DEFAULTS). Bez nastavenia platí všeobecné „správca“ v troch pádoch.
"""
import os

from src.store import db
from src.i18n import Tx_

PREDVOLENE_NOM = Tx_("správca")   # všeobecné pomenovanie v programe (aj db.APP_DEFAULTS["admin.name_nom"]) – nie je to vlastné meno inštalácie
NOM = db.APP_DEFAULTS.get("admin.name_nom") or PREDVOLENE_NOM      # kto?  („rozhoduje …“)
DAT = db.APP_DEFAULTS.get("admin.name_dat") or Tx_("správcovi", _kontext="sluzba_rozhranie")    # komu? („posúvam …“)
GEN = db.APP_DEFAULTS.get("admin.name_gen") or Tx_("správcu")      # koho? („asistent …“, „upozorniť …“)
INS = db.APP_DEFAULTS.get("admin.name_ins") or Tx_("správcom")     # s kým? („dohodnúť so …“)
FULL = db.APP_DEFAULTS.get("admin.full_name") or ""
ORG = db.APP_DEFAULTS.get("org.name") or ""
# 18. 11. 2026: názov inštalácie a adresa aplikácie pre texty upozornení a mailov (predtým napevno „office.local“ a jeho adresa)
NAZOV = db.APP_DEFAULTS.get("instalacia.nazov") or "BenBen Office"
APP_BASE = (os.environ.get("V6_PUBLIC_BASE") or db.APP_DEFAULTS.get("server.app_base") or db.APP_DEFAULTS.get("server.public_base") or "").rstrip("/")


def odkaz(cesta="/"):
    """Adresa v aplikácii (napr. '/#case/<id>') → celý odkaz, alebo '' keď inštalácia nemá nastavenú adresu (server.app_base / server.public_base)."""
    return APP_BASE + cesta if APP_BASE else ""


def riadok_detail(case_id):
    """Riadok „Detail: <odkaz na detail prípadu>“ na koniec upozornenia; bez nastavenej adresy prázdny text (žiadny vymyslený odkaz)."""
    o = odkaz(f"/#case/{case_id}")
    return f"\nDetail: {o}" if o else ""


def velke(text):
    """Prvé písmeno veľké (na začiatok vety alebo ako meno autora správy); zvyšok bez zmeny."""
    return text[:1].upper() + text[1:]


def autor():
    """Meno správcu ako autor správy v záznamoch (Telegram, Správy) v jazyku INŠTALÁCIE – slovensky velke(NOM) ako doteraz; v inom jazyku
    vlastné meno z nastavení inštalácie alebo všeobecné pomenovanie (auto_odpoved.meno_spravcu; krok 9 angličtiny, 24. 11. 2026)."""
    from src.modules import auto_odpoved   # noqa: E402 – až pri použití (auto_odpoved načíta tento modul)
    return velke(auto_odpoved.meno_spravcu("NOM"))


_ZNACKY = {"{spravca}": NOM, "{spravcovi}": DAT, "{spravcu}": GEN, "{spravcom}": INS}


def dopln(text):
    """P3 (17. 11. 2026): v textoch profilov smie byť namiesto mena správcu značka {spravca} / {spravcovi} / {spravcu} / {spravcom}
    (VEĽKÝMI = meno veľkými). Značka sa pri načítaní nahradí menom z nastavení inštalácie; text bez značiek sa nemení."""
    if not text or "{" not in text:
        return text
    for znacka, meno in _ZNACKY.items():
        text = text.replace(znacka, meno).replace(znacka.upper(), meno.upper())
    return text
