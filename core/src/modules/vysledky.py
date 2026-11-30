"""Modul „Výsledky“ (20. 11. 2026, kroky 3 až 5 plánu modulu Výsledky): čo kancelária spravila – pohľad používateľa „Moje výsledky“
a pohľad správcu „Výsledky systému“. Tento súbor len ČÍTA: uzavreté dni z denného súhrnu (src/modules/vysledky_suhrn.py), dnešok
ľahkým výpočtom (src/modules/vysledky_ukazovatele.py), ktorý sa drží DNES_SEK sekúnd.

Odpoveď obsahuje LEN kľúče ukazovateľov, dni a čísla – žiadny obsah správ, žiadne adresy, žiadne mená kontaktov. Jediné mená, ktoré
môže niesť, sú zobrazované mená účtov inštalácie v rozpade po ľuďoch (nižšie).

  prehlad(conn, uid, pohlad="moje", obdobie=7) → {ok, pohlad, obdobie, smie_system, dni, u, stav, moduly, suhrn, rozpad_po_ludoch[, ludia][, po_ludoch]}
      u[kľúč] = {dnes, d7, d30, d90, celkom, od, rad}   rad = hodnoty po dňoch za zvolené obdobie (najstarší → dnes)
      None = „bez údajov“ (zdroj sa ešte nezapisoval alebo deň nemá súhrn) – nikdy sa nenahrádza nulou
      od = deň, odkedy sa ukazovateľ počíta (obrazovka ukáže poznámku, keď je neskôr než začiatok obdobia)

Oddelenie používateľov: číslo používateľa dáva volajúci z prihlásenej relácie (src/api/routes_vysledky.py), nikdy z požiadavky.
Pohľad „moje“ číta len riadky toho používateľa a len ukazovatele, ktoré patria osobe; veci bez vlastníka (rutiny, AI motor, poistka,
prihlásenia, počet aktívnych) sú len v pohľade „system“, ktorý dostane iba správca (inak BezOpravnenia).
Rozpad po ľuďoch (krok 5): vypínač v nastaveniach inštalácie ROZPAD_KEY (config/local-defaults.json; nie databáza – nedá sa zapnúť
akciou služby). Stav vypínača nesie každá odpoveď (zapnutý vidí každý používateľ na svojej obrazovke vetou). Čísla po ľuďoch vydá
služba LEN správcovi, LEN v pohľade „system“ a LEN pri výslovnom true – kľúč po_ludoch; v každom inom prípade v odpovedi kľúč nie je
a nie je v nej ani jedno číslo ani meno po človeku.
  po_ludoch = {ludia: [{meno, u: {kľúč: {dnes, d7, d30, d90, celkom}}}], bez_modulu: počet}
      ludia       účty s prideleným modulom Výsledky (len tie vetu o zapnutí vidia), v pevnom poradí podľa čísla účtu – nikdy podľa
                  výsledkov; bez poradia, bez porovnania, bez radu po dňoch; len kľúče ROZPAD_KLUCE (výstupy)
      meno        zobrazované meno účtu; prázdne alebo so znakom @ sa nahradí textom „účet č. N“ (adresa von nejde nikdy)
      bez_modulu  koľko účtov v rozpade nie je, lebo modul pridelený nemajú
"""
import time

from src.store import db
from src.modules import auth, vysledky_suhrn as S, vysledky_ukazovatele as U
from src.i18n import Tx

MOJE, SYSTEM = "moje", "system"
OBDOBIA = (7, 30, 90)
ROZPAD_KEY = "vysledky.rozpad_po_ludoch"
ZAPNUTY, VYPNUTY, NENASTAVENY, NEPLATNY = "zapnuty", "vypnuty", "nenastaveny", "neplatny"
DNES_SEK = 300             # HARDCODED (plán, časť C): dnešné čísla a stav zásob sa držia 5 minút
MODUL_SPRAVY = "msg"
MODUL = "vysledky"
# rozpad po ľuďoch nesie len výstupy (štyri karty navrchu obrazovky), nie podrobnosti modulov
ROZPAD_KLUCE = ("maily_clovek", "maily_automat", "navrhy_pouzivatel", "navrhy_auto", "odoslane_clovek", "odpovede_automat",
                "pripady_automat", "kroky_automat", "ulohy_ai", "skupiny_automatika", "pravidla_posty")
OKNA = (("d7", 7), ("d30", 30), ("d90", 90))

_pamat = {}                # (cesta databázy, čo, deň | kto) → (čas, hodnota)


class BezOpravnenia(Exception):
    pass


def vymaz_pamat():
    _pamat.clear()


def rozpad_po_ludoch():
    """Stav vypínača: zapnuty | vypnuty | nenastaveny (kľúč v nastaveniach chýba) | neplatny (iná hodnota než true / false).
    Zapnutý je len pri výslovnom true; nenastavený a neplatný sa správajú ako vypnutý a správca to na obrazovke vidí."""
    if ROZPAD_KEY not in db.LOCAL_DEFAULTS:
        return NENASTAVENY
    v = db.LOCAL_DEFAULTS[ROZPAD_KEY]
    return ZAPNUTY if v is True else VYPNUTY if v is False else NEPLATNY


def _drz(kluc, teraz, vyrob):
    p = _pamat.get(kluc)
    if p and 0 <= teraz - p[0] < DNES_SEK:
        return p[1]
    hodnota = vyrob()
    for k in [k for k, (t, _h) in _pamat.items() if not 0 <= teraz - t < DNES_SEK]:
        del _pamat[k]
    _pamat[kluc] = (teraz, hodnota)
    return hodnota


def _spravca(conn, uid):
    r = conn.execute("SELECT role FROM users WHERE id = ?", (uid,)).fetchone()
    return bool(r) and r[0] == "admin"


def _od_zdrojov(zdroje_od, prvy_uzavrety, dnes, zive):
    """Zdroj → deň, odkedy sa počíta | None. Základ = prvý deň súhrnu (bez súhrnu dnešok); neskoršie zdroje = prvý výskyt v inštalácii."""
    od = {U.ZAKLAD: prvy_uzavrety or dnes}
    for kluc, (zdroj, _patri) in U.UKAZOVATELE.items():
        if zdroj == U.ZAKLAD:
            continue
        d = zdroje_od.get(kluc) or (dnes if kluc in zive else None)
        if d and (zdroj not in od or d < od[zdroj]):
            od[zdroj] = d
    return od


def _okno(hodnoty, n):
    cisla = [h for h in hodnoty[-n:] if h is not None]
    return sum(cisla) if cisla else None


def prehlad(conn, uid, pohlad=MOJE, obdobie=7, teraz=None):
    """→ slovník pre obrazovku. ValueError = zlý vstup; BezOpravnenia = pohľad „system“ žiada účet, ktorý nie je správca."""
    if isinstance(uid, bool) or not isinstance(uid, int) or uid <= 0:
        raise ValueError(Tx("výsledky: chýba prihlásený používateľ"))
    pohlad = str(pohlad or MOJE)
    if pohlad not in (MOJE, SYSTEM):
        raise ValueError(Tx("pohlad: moje alebo system"))
    try:
        obdobie = int(obdobie)
    except (TypeError, ValueError):
        obdobie = None
    if obdobie not in OBDOBIA:
        raise ValueError(Tx("obdobie: ") + ", ".join(str(o) for o in OBDOBIA))
    spravca = _spravca(conn, uid)
    system = pohlad == SYSTEM
    if system and not spravca:
        raise BezOpravnenia(Tx("výsledky systému vidí len správca"))
    teraz = int(teraz if teraz is not None else time.time())
    kto = S.VSETCI if system else uid
    spravy = system or auth.has_module(conn, uid, MODUL_SPRAVY)
    kluce = [k for k in U.OSOBNE if spravy or k not in U.SPRAVY] + (list(U.SYSTEMOVE) if system else [])

    dnes = S.dnes(teraz)
    dni = [S.posun(dnes, -i) for i in range(max(OBDOBIA) - 1, -1, -1)]
    cesta = db.db_path()
    zive_vsetci = _drz((cesta, "dnes", dnes), teraz, lambda: U.spocitaj(conn, dnes))      # všetci naraz; von ide len výrez nižšie
    zive = {}
    for (u, k), n in zive_vsetci.items():
        if system or u == uid:
            zive[k] = zive.get(k, 0) + n
    zavrete, prvy = S.uzavrete(conn, dni[0]), S.prvy_uzavrety(conn)
    po_dnoch, spolu = S.riadky(conn, kto, dni[0]), S.celkom(conn, kto)
    od_zdroja = _od_zdrojov(S.zdroje_od(conn), prvy, dnes, {k for (_u, k) in zive_vsetci})

    def ukazovatel(k, zive, po_dnoch, spolu):
        """Jeden ukazovateľ jedného vlastníka → (súčty za okná, deň „od“, hodnoty po dňoch); bez zdroja všetko None."""
        od = od_zdroja.get(U.UKAZOVATELE[k][0])
        if od is None:
            return {"dnes": None, **{n: None for n, _d in OKNA}, "celkom": None}, None, [None] * len(dni)
        hodnoty = [zive.get(k, 0) if d == dnes else (po_dnoch.get(d, {}).get(k, 0) if d >= od and d in zavrete else None) for d in dni]
        return {"dnes": hodnoty[-1], **{n: _okno(hodnoty, d) for n, d in OKNA}, "celkom": spolu.get(k, 0) + hodnoty[-1]}, od, hodnoty

    u_out = {}
    for k in kluce:
        sucty, od, hodnoty = ukazovatel(k, zive, po_dnoch, spolu)
        u_out[k] = {**sucty, "od": od, "rad": hodnoty[-obdobie:]}

    zaciatok = max(prvy, dni[0]) if prvy else dnes
    out = {"ok": True, "pohlad": pohlad, "obdobie": obdobie, "smie_system": spravca, "dni": dni[-obdobie:], "u": u_out,
           "stav": _drz((cesta, "stav", kto), teraz, lambda: U.stav(conn, None if system else uid)),
           "moduly": {MODUL_SPRAVY: spravy},
           "suhrn": {"prvy_den": prvy, "udaje_k": S.posledne_uzavretie(conn),
                     "chybajuce_dni": sum(1 for d in dni[:-1] if d >= zaciatok and d not in zavrete)},
           "rozpad_po_ludoch": rozpad_po_ludoch()}
    if system:
        akt = S.aktivni(conn, dni[0])
        akt[dnes] = {u for (u, k) in zive_vsetci if k == U.AKTIVNY and u > 0}
        pocet = lambda n: len(set().union(*[akt.get(d, set()) for d in dni[-n:]]))   # noqa: E731 – von ide len počet, nikdy čísla účtov
        out["ludia"] = {"dnes": pocet(1), "d7": pocet(7), "d30": pocet(30), "d90": pocet(90)}
        if out["rozpad_po_ludoch"] == ZAPNUTY:      # len správca (overené vyššie), len pohľad Systém, len výslovné true
            ludia, bez_modulu = [], 0
            for cislo, meno in conn.execute("SELECT id, name FROM users ORDER BY id").fetchall():   # pevné poradie – nikdy podľa výsledkov
                if not auth.has_module(conn, cislo, MODUL):
                    bez_modulu += 1                 # kto modul nemá, vetu o zapnutí nevidí → v rozpade nie je
                    continue
                zive_u = {k: n for (u, k), n in zive_vsetci.items() if u == cislo}
                po_dnoch_u, spolu_u = S.riadky(conn, cislo, dni[0]), S.celkom(conn, cislo)
                meno = str(meno or "").strip()
                ludia.append({"meno": meno if meno and "@" not in meno else Tx("účet č. {cislo}", cislo=cislo),
                              "u": {k: ukazovatel(k, zive_u, po_dnoch_u, spolu_u)[0] for k in ROZPAD_KLUCE}})
            out["po_ludoch"] = {"ludia": ludia, "bez_modulu": bez_modulu}
    return out
