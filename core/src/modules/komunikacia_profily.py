"""Viac profilov na osobu (18. 11. 2026, plans/plan-viac-profilov-na-osobu-a-prieskum-v1-2026-11-18.md krok B).

Osoba má HLAVNÝ profil (osoby.charakter — bez zmeny) a najviac MAX_DALSIE ďalších profilov v tabuľke `osoba_profily`
(osoba_id, charakter_id, poradie; schéma src/store/db_schema_komunikacia.py). Samostatný súbor, aby komunikacia.py neprekročila 800 riadkov.

Pravidlá (návrh kapitola 2): čo profily dovoľujú (témy), sa sčíta; zákazy bezpečnosti platia zo všetkých profilov; tón a dĺžku určuje hlavný
profil; „vždy zakázané pre každého okrem správcu“ nemení žiadny profil. Profil so zákazom odpovede (spamer, atacker) sa ako ďalší prideliť nedá.

  idy(conn, osoba_id)                 → [id] ďalších profilov v poradí (len existujúce profily)
  dalsie(conn, osoba_id, with_text)   → [{id, nazov, popis, text}] do karty osoby (komunikacia.karta_osoby → pole `dalsie_profily`)
  priprav(conn, o, polia, zm)         → kontrola pre akciu osoba_set (komunikacia.nastav_osobu); (staré, nové) alebo None = bez zmeny
  zapis(conn, osoba_id, ids)          → prepíše ďalšie profily osoby (commit robí volajúci)
  hlavicka(dalsie) / blok_pre_ai(dalsie, hlavny) → doplnok do komunikacia.text_profilu_pre_ai (bez ďalších profilov '' a [] = výstup ako doteraz)
  skratka(conn, osoba_id)             → „ + pravnik, obchodny-poradca“ do riadku signálu (komunikacia.signal_riadok)
Všetko funguje aj nad databázou bez tabuľky (služba pred reštartom): čítanie = žiadne ďalšie profily, zápis = zrozumiteľná chyba.
"""
import re
from src.i18n import Tx

MAX_DALSIE = 2
NADPIS = "## Ďalšie oblasti, v ktorých smieš tejto osobe pomáhať"
ODDELOVAC_AUDIT = "+"   # hodnota v zázname zmien musí byť bez medzier (ui/komunikacia.js zmenaTxt)


def _tabulka(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='osoba_profily'").fetchone())


def idy(conn, osoba_id):
    """[id] ďalších profilov osoby v poradí; profil, ktorý už v zozname profilov nie je, sa vynechá."""
    if not _tabulka(conn):
        return []
    return [r[0] for r in conn.execute(
        "SELECT p.charakter_id FROM osoba_profily p JOIN charaktery c ON c.id = p.charakter_id WHERE p.osoba_id=? ORDER BY p.poradie, p.rowid",
        (osoba_id,))][:MAX_DALSIE]


def dalsie(conn, osoba_id, with_text=True):
    """Ďalšie profily do karty osoby: [{id, nazov, popis, text}] (text len pri with_text; chýbajúci súbor → pole chyba)."""
    from src.modules import komunikacia
    out = []
    for cid in idy(conn, osoba_id):
        ch = komunikacia.charakter_get(conn, cid, with_text=with_text)
        if not ch:
            continue
        p = {"id": ch["id"], "nazov": ch["nazov"], "popis": ch["popis_kratky"]}
        if with_text:
            p["text"] = ch.get("text", "")
            if ch.get("chyba"):
                p["chyba"] = ch["chyba"]
        out.append(p)
    return out


def _zoznam(hodnota):
    """Vstup akcie: zoznam id alebo text s id oddelenými čiarkou (aj bodkočiarkou, plusom, medzerou); prázdne = žiadny ďalší profil."""
    if hodnota is None or isinstance(hodnota, bool):
        return []
    casti = hodnota if isinstance(hodnota, (list, tuple)) else re.split(r"[,;+\s]+", str(hodnota))
    return [str(c).strip() for c in casti if str(c or "").strip()]


def over(conn, hodnota, hlavny):
    """Kontrola nového zoznamu ďalších profilov proti hlavnému profilu `hlavny`. → [id]; chyba → ValueError s textom pre správcu."""
    ids = _zoznam(hodnota)
    if not ids:
        return []
    if not _tabulka(conn):
        raise ValueError(Tx("ďalšie profily sa ešte nedajú uložiť — tabuľka vznikne pri štarte služby (reštart služby)"))
    if not hlavny:
        raise ValueError(Tx("osoba nemá hlavný profil — najprv jej nastav Profil odpovedí"))
    if len(set(ids)) != len(ids):
        raise ValueError(Tx("ten istý profil je medzi ďalšími profilmi viackrát"))
    if len(ids) > MAX_DALSIE:
        raise ValueError(Tx("osoba môže mať najviac {MAX_DALSIE} ďalšie profily", MAX_DALSIE=MAX_DALSIE))
    for cid in ids:
        r = conn.execute("SELECT odoslanie_zakazane FROM charaktery WHERE id=?", (cid,)).fetchone()
        if not r:
            raise ValueError(Tx("neznámy profil '{cid}'", cid=cid))
        if cid == hlavny:
            raise ValueError(Tx("profil '{cid}' je hlavný profil osoby — ako ďalší sa prideliť nedá", cid=cid))
        if int(r[0] or 0):
            raise ValueError(Tx("profil '{cid}' zakazuje odpovede — ako ďalší profil sa prideliť nedá", cid=cid))
    return ids


def priprav(conn, o, polia, zm):
    """Kontrola pre osoba_set: `polia` = vstup akcie, `zm` = už skontrolované zmeny polí osoby (hlavný profil sa berie NOVÝ, ak sa mení).
    → (staré [id], nové [id]) ak sa ďalšie profily menia, inak None. Zmena hlavného profilu na profil, ktorý je medzi ďalšími, je chyba
    (nič sa ticho neodoberá)."""
    hlavny = zm["charakter"] if "charakter" in zm else o.get("charakter")
    stare = idy(conn, o["id"])
    if "dalsie_profily" not in polia:
        if "charakter" in zm and hlavny in stare:
            raise ValueError(Tx("profil '{hlavny}' má osoba medzi ďalšími profilmi — najprv ho odtiaľ odober", hlavny=hlavny))
        return None
    nove = over(conn, polia["dalsie_profily"], hlavny)
    return None if nove == stare else (stare, nove)


def zapis(conn, osoba_id, ids):
    """Prepíše ďalšie profily osoby (poradie 1, 2). Volať len so zoznamom z over(). Commit robí volajúci."""
    conn.execute("DELETE FROM osoba_profily WHERE osoba_id=?", (osoba_id,))
    for i, cid in enumerate(ids, 1):
        conn.execute("INSERT INTO osoba_profily(osoba_id, charakter_id, poradie) VALUES (?,?,?)", (osoba_id, cid, i))


def do_auditu(ids):
    return ODDELOVAC_AUDIT.join(ids) or "-"


def pocty(conn):
    """{id profilu: počet osôb, ktoré ho majú ako ďalší} — záložka Profily."""
    if not _tabulka(conn):
        return {}
    return {r[0]: int(r[1]) for r in conn.execute("SELECT charakter_id, COUNT(*) FROM osoba_profily GROUP BY charakter_id")}


def skratka(conn, osoba_id):
    """Doplnok za hlavný profil v riadku signálu: „ + pravnik, obchodny-poradca“; bez ďalších profilov ''."""
    ids = idy(conn, osoba_id)
    return " + " + ", ".join(ids) if ids else ""


def hlavicka(dalsie_profily):
    """Doplnok do prvého riadku bloku pre AI; bez ďalších profilov ''."""
    return " · ďalšie profily: " + ", ".join(p["id"] for p in dalsie_profily) if dalsie_profily else ""


def blok_pre_ai(dalsie_profily, hlavny):
    """Riadky bloku „Ďalšie oblasti…“ za textom hlavného profilu (texty ďalších profilov + pravidlá pri rozpore). Bez ďalších profilov []."""
    if not dalsie_profily:
        return []
    out = [
        NADPIS,
        f"Osoba má okrem hlavného profilu ({hlavny or '-'}) aj ďalšie profily uvedené nižšie. Pravidlá:",
        "- Čo profily dovoľujú (témy a druhy pomoci), sa sčíta: požiadavka NIE JE mimo profilu, ak ju dovoľuje hlavný alebo niektorý ďalší profil.",
        "- Zákazy bezpečnosti platia vždy zo VŠETKÝCH profilov naraz (firemné dáta mimo modulov, sľuby, platby, zmluvy, zásahy do systému) — "
        "čo ktorýkoľvek profil zakazuje, ostáva zakázané.",
        "- Tón a dĺžku odpovede určuje hlavný profil; časti „Tón“ a „Dĺžka/jazyk“ ďalších profilov sa nepoužijú.",
        "- „Vždy zakázané pre každého okrem správcu“ nemení žiadny profil.",
        "",
    ]
    for i, p in enumerate(dalsie_profily, 1):
        out += [f"### Ďalší profil {i}: {p['id']} ({p.get('nazov') or '-'})",
                (p.get("text") or "").strip() or f"(profil {p['id']}: text chýba)", ""]
    return out
