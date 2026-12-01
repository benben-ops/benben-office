"""Menu Komunikácia v1 (16. 11. 2026, plans/plan-menu-komunikacia-v1-2026-11-16.md) — zápisové akcie osôb pre orchestrator_v6.

Registrácia: orchestrator_v6 na konci registra volá `ACTIONS.update(actions_osoby.ACTIONS)`. Samostatný súbor, aby orchestrator_v6.py
neprekročil 800 riadkov. Všetky akcie: len správca (users.role = 'admin'), návrh → potvrdenie tokenom, audit v module komunikacia.
Režim AUTO (actor claude-auto) osoby meniť nesmie. UI (ui/komunikacia.js) volá tie isté akcie cez POST /api/chat/action + /api/chat/confirm.
"""
from src.store import db
from src.modules import hlas_hlasy, komunikacia as komunikacia_mod, prilohy_typy, sablony_opravneni
from src.store.db_schema_komunikacia import SMERY, TYPY_PRILOH
from src.i18n import Tx, Tx_

AI_AUTO_ACTOR = "claude-auto"
AI_AUTO_ACTORS = (AI_AUTO_ACTOR, "sluzba-auto")   # krok 3 (18. 11. 2026): aktér služby sa posudzuje rovnako ako claude-auto


def _v_osoba(conn, uid, a):
    """Menu Komunikácia v1 (16. 11. 2026): zápisy osôb len správca; osoba musí existovať."""
    r = conn.execute("SELECT role FROM users WHERE id=?", (int(uid),)).fetchone()
    if not (r and r["role"] == "admin"):
        return False, Tx("len admin")
    if not komunikacia_mod.osoba_get(conn, str(a.get("osoba_id") or "").strip()):
        return False, Tx("osoba neexistuje")
    return True, None


def _v_spravca(conn, uid, a):
    """Komunikácia v2 krok 6 (16. 11. 2026): založenie osoby len správca (osoba ešte neexistuje)."""
    r = conn.execute("SELECT role FROM users WHERE id=?", (int(uid),)).fetchone()
    return (True, None) if (r and r["role"] == "admin") else (False, Tx("len admin"))


def _v_osoba_ucet(conn, uid, a):
    """Komunikácia v2 krok 3 (16. 11. 2026): strop nástrojov AI chatu sa nastavuje len osobe s účtom."""
    ok, err = _v_osoba(conn, uid, a)
    if not ok:
        return ok, err
    if not komunikacia_mod.osoba_get(conn, str(a.get("osoba_id") or "").strip()).get("ucet_user_id"):
        return False, Tx("osoba nemá účet v aplikácii")
    return True, None


def _exec_osoba(fn):
    """Menu Komunikácia v1: zápisové akcie osoby (vlastné spojenie + commit, audit v module komunikacia).
    Režim AUTO (actor claude-auto) osoby meniť nesmie — zmeny osôb sú rozhodnutie správcu."""
    def run(uid, a, actor):
        if actor in AI_AUTO_ACTORS:
            return {"ok": False, "error": Tx("zmeny osôb nie sú v režime AUTO povolené (len správca)")}
        conn = db.get_conn()
        try:
            res = fn(conn, uid, a, actor); conn.commit()
            return {"ok": True, "result": res}
        except ValueError as e:
            conn.rollback(); return {"ok": False, "error": str(e)}
        finally:
            conn.close()
    return run


def _osoba_polia(a):
    return {k: a[k] for k in komunikacia_mod.POLIA_OSOBY if k in a}


# ── Komunikácia v2 krok 12a (16. 11. 2026): šablóny oprávnení osoby (src/modules/sablony_opravneni.py) ──
def _admin(conn, uid):
    r = conn.execute("SELECT role FROM users WHERE id=?", (int(uid),)).fetchone()
    return bool(r and r["role"] == "admin")


def _read_sablony(conn, uid, **_):
    return {"sablony": sablony_opravneni.zoznam()} if _admin(conn, uid) else {"error": Tx("len admin")}


def _read_sablona_nahlad(conn, uid, osoba_id=None, sablona=None, **_):
    if not _admin(conn, uid):
        return {"error": Tx("len admin")}
    try:
        return sablony_opravneni.nahlad(conn, osoba_id, sablona)
    except ValueError as e:
        return {"error": str(e)}


def _v_sablona(conn, uid, a):
    """Len správca; osoba aj šablóna musia existovať a osoba nesmie byť správca (náhľad nič nezapisuje)."""
    ok, err = _v_osoba(conn, uid, a)
    if not ok:
        return ok, err
    try:
        sablony_opravneni.nahlad(conn, a.get("osoba_id"), a.get("sablona"))
    except ValueError as e:
        return False, str(e)
    return True, None


def _label_sablona(conn, uid, a):
    """Text návrhu: rozdiely, ktoré sa po potvrdení zapíšu (rovnaké ako v náhľade)."""
    n = sablony_opravneni.nahlad(conn, a.get("osoba_id"), a.get("sablona"))
    zm = "; ".join(r["text"] for r in n["rozdiely"]) or Tx("bez zmien – osoba už šablóne zodpovedá")
    return Tx("Použiť šablónu oprávnení „{1}“ pre osobu {2} (len admin): {zm}", zm=zm, **{"1": n['nazov'], "2": n['meno']})


def _v_skuska(conn, uid, a):
    """Skúška hlasu z karty osoby (19. 11. 2026): len správca, osoba existuje, hlas je v zozname inštalácie, výroba hlasu je nastavená."""
    ok, err = _v_osoba(conn, uid, a)
    return hlas_hlasy.over_skusku(conn, uid, a) if ok else (ok, err)


ACTIONS = {
    "osoba_set":        {"kind": "write", "destructive": False, "label": Tx_("Zmeniť nastavenie osoby (Auto, profil, model, limit — len admin)"), "actor_arg": True,
                         "schema": {"osoba_id": {"type": "str", "required": True, "max": 40},
                                    "auto": {"type": "bool"}, "aktivny": {"type": "bool"},
                                    "charakter": {"type": "str", "max": 40, "desc": "id profilu odpovedí (hlavný profil)"},
                                    # viac profilov na osobu (18. 11. 2026): text, lebo schéma akcií pozná len str / int / bool
                                    "dalsie_profily": {"type": "str", "max": 100,
                                                       "desc": "ďalšie profily popri hlavnom: id oddelené čiarkou, najviac 2 (napr. „pravnik,obchodny-poradca“); "
                                                               "prázdne = žiadny ďalší profil"},
                                    "model": {"type": "str", "max": 10, "desc": "fable | opus | sonnet | haiku | prázdne = model centrály"},
                                    "limit_den": {"type": "int", "min": 0, "max": komunikacia_mod.LIMIT_MAX, "desc": "0 = predvolený limit"},
                                    "meno": {"type": "str", "max": 120}, "poznamka": {"type": "str", "max": 500},
                                    "stupen": {"type": "int", "min": 1, "max": 3,   # Komunikácia v2 krok 5 (16. 11. 2026)
                                               "desc": "čo AI smie pre osobu robiť: 1 len rozhovor | 2 aj čítanie | 3 aj zápis; osoba bez účtu najviac 1"},
                                    # Komunikácia v2 krok 6 (16. 11. 2026): nastavenia prenesené z mosta
                                    "ciel": {"type": "str", "max": komunikacia_mod.CIEL_MAX, "desc": "cieľ rozhovoru (vnútorný, osobe sa neprezrádza); prázdne = zrušiť"},
                                    "oneskorenie_s": {"type": "int", "min": 0, "max": 3600, "desc": "o koľko sekúnd neskôr služba pripraví návrh odpovede (najmenej 5 s)"},
                                    "kontext_n": {"type": "int", "min": 1, "max": 50, "desc": "počet výmen histórie v podklade pre AI (nezadané = 6)"},
                                    "limit_hod": {"type": "int", "min": 0, "max": 100, "desc": "najviac automatických odpovedí za hodinu; 0 = bez hodinového limitu"},
                                    # hlas odpovedí podľa osoby (19. 11. 2026, src/modules/hlas_hlasy.py)
                                    "hlas": {"type": "str", "max": 80, "desc": "kľúč hlasu zo zoznamu hlasov inštalácie (hlas.hlasy); prázdne = predvolený hlas inštalácie"},
                                    # 1. 12. 2026 (plans/plan-auto-eskalacia-pracu-preberie-centrala-v1-2026-12-01.md)
                                    "praca_centraly": {"type": "bool", "desc": "true = vec, ktorú by automat posunul správcovi, vybaví centrála (osobe „Pripravím a pošlem.“); "
                                                                               "zásahy do aplikácií a kódu, nález štítu a neoverený odosielateľ ostávajú správcovi; len inštalácia s centrálou"}},
                         "validate": _v_osoba,
                         "exec": _exec_osoba(lambda conn, uid, a, actor: komunikacia_mod.nastav_osobu(conn, uid, a["osoba_id"], actor, **_osoba_polia(a))),
                         "desc": "Karta osoby: zmení len uvedené polia; režim AUTO (claude-auto) túto akciu vykonať nesmie."},
    "osoba_nova":       {"kind": "write", "destructive": False, "label": Tx_("Založiť novú osobu bez účtu (len admin)"), "actor_arg": True,
                         "schema": {"meno": {"type": "str", "required": True, "max": 120},
                                    "kanal": {"type": "str", "required": True, "enum": ("email", "tg")},
                                    "hodnota": {"type": "str", "required": True, "max": 200, "desc": "e-mail alebo Telegram chat_id"},
                                    "charakter": {"type": "str", "required": True, "max": 40, "desc": "id profilu odpovedí"},
                                    "model": {"type": "str", "max": 10, "desc": "fable | opus | sonnet | haiku | prázdne = model centrály"},
                                    "limit_den": {"type": "int", "min": 0, "max": komunikacia_mod.LIMIT_MAX, "desc": "0 = predvolený limit"},
                                    "poznamka": {"type": "str", "max": 500}},
                         "validate": _v_spravca,
                         "exec": _exec_osoba(lambda conn, uid, a, actor: komunikacia_mod.zaloz_osobu(
                             conn, uid, a["meno"], a["kanal"], a["hodnota"], a["charakter"], actor,
                             **{k: a[k] for k in komunikacia_mod.POLIA_NOVEJ if k in a})),
                         "desc": "Krok 6: osoba bez účtu s jedným kanálom a profilom; Auto vypnuté, oprávnenia predvolené; kanál nesmie patriť inej osobe."},
    "osoba_opravnenie_set": {"kind": "write", "destructive": False, "label": Tx_("Prepnúť oprávnenie osoby (len admin)"), "actor_arg": True,
                         "schema": {"osoba_id": {"type": "str", "required": True, "max": 40},
                                    "kluc": {"type": "str", "required": True, "enum": komunikacia_mod.OPRAVNENIA_BOOL + komunikacia_mod.OPRAVNENIA_CAS},
                                    "hodnota": {"type": "str", "max": 5, "desc": "0 | 1; pri ticho_od / ticho_do čas HH:MM alebo prázdne"}},
                         "validate": _v_osoba,
                         "exec": _exec_osoba(lambda conn, uid, a, actor: komunikacia_mod.nastav_opravnenie(conn, uid, a["osoba_id"], actor, a["kluc"], a.get("hodnota", ""))),
                         "desc": "media_odoslanie = posielanie príloh (vynucuje firewall), odoslanie = AI smie odpovedať."},
    "osoba_kanal_add":  {"kind": "write", "destructive": False, "label": Tx_("Pridať kanál osobe (len admin)"), "actor_arg": True,
                         "schema": {"osoba_id": {"type": "str", "required": True, "max": 40}, "kanal": {"type": "str", "required": True, "enum": ("email", "tg")},
                                    "hodnota": {"type": "str", "required": True, "max": 200, "desc": "e-mail alebo Telegram chat_id"}},
                         "validate": _v_osoba,
                         "exec": _exec_osoba(lambda conn, uid, a, actor: komunikacia_mod.pridaj_kanal_osobe(conn, uid, a["osoba_id"], actor, a["kanal"], a["hodnota"]))},
    "osoba_kanal_del":  {"kind": "write", "destructive": False, "label": Tx_("Odobrať kanál osobe (len admin)"), "actor_arg": True,
                         "schema": {"osoba_id": {"type": "str", "required": True, "max": 40}, "kanal": {"type": "str", "required": True, "enum": ("email", "tg")},
                                    "hodnota": {"type": "str", "required": True, "max": 200}},
                         "validate": _v_osoba,
                         "exec": _exec_osoba(lambda conn, uid, a, actor: komunikacia_mod.odober_kanal_osobe(conn, uid, a["osoba_id"], actor, a["kanal"], a["hodnota"])),
                         "desc": "Kanál zo schránky účtu sa odobrať nedá."},
    # hlas odpovedí podľa osoby (19. 11. 2026): skúška vybraného hlasu z karty osoby – správcovi alebo osobe (src/modules/hlas_hlasy.py)
    "osoba_hlas_skuska": {"kind": "write", "destructive": True, "label": Tx_("Skúška hlasu odpovedí (len admin, z obrazovky)"), "actor_arg": True,
                         "label_fn": hlas_hlasy.text_navrhu,
                         "schema": {"osoba_id": {"type": "str", "required": True, "max": 40},
                                    "hlas": {"type": "str", "max": 80, "desc": "kľúč hlasu zo zoznamu inštalácie; prázdne = predvolený hlas inštalácie"},
                                    "komu": {"type": "str", "required": True, "enum": hlas_hlasy.KOMU,
                                             "desc": "spravca = skúška príde len správcovi; osoba = odíde osobe jej Telegramom (poistka a limity ako každé odoslanie)"}},
                         "validate": _v_skuska,
                         "exec": lambda uid, a, actor: hlas_hlasy.skuska(uid, a["osoba_id"], a.get("hlas"), a["komu"], actor),
                         "desc": "Vyrobí poslednú hlasovú odpoveď osobe (inak neutrálnu vetu) vybraným hlasom. Len človek z obrazovky – centrála ani služba ju nespúšťa; "
                                 "najviac raz za 30 s na osobu; záznam hlas_skuska."},
    # Komunikácia v2 krok 3 (16. 11. 2026): strop nástrojov AI pre účet osoby. K1 (18. 11. 2026): strop platí pre osobu vo všetkých cestách –
    # okno aplikácie (voľba používateľa ∩ strop), automatické odpovede e-mail / Telegram / chat a prieskum na internete (websearch + webfetch)
    "osoba_nastroj_set": {"kind": "write", "destructive": False, "label": Tx_("Povoliť / zakázať nástroj AI osobe (len admin)"), "actor_arg": True,
                         "schema": {"osoba_id": {"type": "str", "required": True, "max": 40},
                                    "nastroj": {"type": "str", "required": True, "enum": komunikacia_mod.NASTROJE_CHATU},
                                    "on": {"type": "bool", "required": True, "desc": "true = nástroj je pre osobu povolený (v okne aplikácie si ho zapína sama), false = nie"}},
                         "validate": _v_osoba_ucet,
                         "exec": _exec_osoba(lambda conn, uid, a, actor: komunikacia_mod.nastav_strop(conn, uid, a["osoba_id"], a["nastroj"], a["on"], actor)),
                         "desc": "Strop nástrojov AI osoby vo všetkých kanáloch; websearch + webfetch spolu = smie prieskum na internete. "
                                 "Len osoba s účtom; účet správcu sa neobmedzuje. Príkazový riadok a zápis súborov sa nedá povoliť nikomu."},
    # Komunikácia v2 krok 4 (16. 11. 2026): prílohy podľa typu a smeru (pod hlavnými prepínačmi media_odoslanie / media_prijem)
    "osoba_priloha_set": {"kind": "write", "destructive": False, "label": Tx_("Povoliť / zakázať typ prílohy osobe (len admin)"), "actor_arg": True,
                         "schema": {"osoba_id": {"type": "str", "required": True, "max": 40},
                                    "typ": {"type": "str", "required": True, "enum": TYPY_PRILOH},
                                    "smer": {"type": "str", "required": True, "enum": SMERY, "desc": "von = AI → osoba, dnu = osoba → my"},
                                    "povolene": {"type": "bool", "required": True},
                                    "max_mb": {"type": "int", "min": 0, "max": prilohy_typy.MAX_MB_STROP,
                                               "desc": "najväčšia veľkosť jednej prílohy v MB (len smer von); 0 = predvolená"}},
                         "validate": _v_osoba,
                         "exec": _exec_osoba(lambda conn, uid, a, actor: prilohy_typy.nastav(
                             conn, uid, a["osoba_id"], a["typ"], a["smer"], a["povolene"], a.get("max_mb"), actor)),
                         "desc": "Vynucuje poistka (von) a príjem príloh pre AI (dnu); vypnutý hlavný prepínač osoby má prednosť."},
    # Komunikácia v2 krok 12a (16. 11. 2026): šablóny oprávnení — nikdy sa nepoužijú samy, len výslovným krokom správcu
    "osoba_sablony_list": {"kind": "read", "handler": _read_sablony, "schema": {},
                         "desc": "Krok 12a: šablóny oprávnení osoby (žiak, účtovník, účastník školenia, zákazník) s hodnotami. Len správca."},
    "osoba_sablona_nahlad": {"kind": "read", "handler": _read_sablona_nahlad,
                         "schema": {"osoba_id": {"type": "str", "required": True, "max": 40},
                                    "sablona": {"type": "str", "required": True, "enum": tuple(sablony_opravneni.SABLONY)}},
                         "desc": "Krok 12a: čo by šablóna osobe zmenila (zoznam „pole: teraz → po“); nič nezapisuje. Len správca."},
    "osoba_sablona_pouzi": {"kind": "write", "destructive": False, "label": Tx_("Použiť šablónu oprávnení pre osobu (len admin)"), "actor_arg": True,
                         "label_fn": _label_sablona,
                         "schema": {"osoba_id": {"type": "str", "required": True, "max": 40},
                                    "sablona": {"type": "str", "required": True, "enum": tuple(sablony_opravneni.SABLONY)}},
                         "validate": _v_sablona,
                         "exec": _exec_osoba(lambda conn, uid, a, actor: sablony_opravneni.pouzi(conn, uid, a["osoba_id"], a["sablona"], actor)),
                         "desc": "Krok 12a: nastaví stupeň, oprávnenia, prílohy, strop nástrojov a limity podľa šablóny; osobu správcu nemení, "
                                 "strop nástrojov nezvyšuje. Návrh vypíše rozdiely. LEN na výslovný pokyn správcu."},
}
