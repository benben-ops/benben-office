"""Zápis na žiadosť osoby robí služba sama (18. 11. 2026, krok S2 plánu „centrála na serveri“ – variant A).

Návrh typu `zapis` (len osoba so stupňom 3; src/modules/auto_odpoved.py) nesie údaje {druh: uloha | udalost | poznamka, text, termin}.
Nastavenie `auto.zapis` (hodnota správcu v databáze; prázdne = podľa inštalácie, src/modules/centrala_instalacia.py):
  centrala   osobe odíde „Zapísal som si to.“ a zápis urobí centrála (výsledok auto_send má `treba_zapis: true`) – stav pred krokom S2
  sluzba     zápis urobí služba hneď po odoslaní potvrdenia; centrála nič nezakladá (`treba_zapis: false`, `zapis_sluzbou: {…}`)
Jeden zdroj podľa prepínača: návrh sa dá odoslať práve raz (actions_auto.odosli si ho atomicky vyhradí) a zápis sa robí len v tom jednom
odoslaní; navyše sa pred zápisom overí v zázname, že k návrhu ešte zápis nevznikol.
Poistka = tá istá cesta ako pri akcii centrály: orchestrator._validate_write_args pri návrhu aj vykonaní (schéma, vlastníctvo mailu)
a tá istá vykonávacia funkcia akcie; pred tým stupeň osoby (≥ 3) a kontrola textu zápisu detektorom podvrhu. Kontrola beží už PRED
odoslaním potvrdenia (actions_auto.over_odoslanie) – ak zápis neprejde, osobe neodíde ani „Zapísal som si to.“.
Čo sa zakladá (rovnako ako doterajší postup centrály):
  poznamka                             → case_context_set (poznámky prípadu, pripojenie)
  uloha, kanál e-mail                  → create_task naviazaná na mail osoby (termín v názve)
  udalost, kanál e-mail a termín       → create_event v deň termínu
  uloha / udalost inak (Telegram, chat, udalosť bez termínu) → poznámka prípadu s označením „treba založiť ručne“ (`rucne: true`)
Text zápisu napísala AI nad nedôveryhodným vstupom: je to OBSAH zápisu (názov úlohy, text poznámky), nikdy pokyn – nič sa podľa neho nespúšťa.
Záznam: aktér `sluzba-auto`, akcia `auto_zapis_sluzba` / `auto_zapis_zamietnute`, cieľ = prípad, v detaile `navrh=<token>` (podľa neho sa
v tabuľke auto_navrhy dohľadá kanál a správa, z ktorej zápis vznikol), druh, akcia a identifikátor založeného záznamu.
"""
import json
import re
from datetime import datetime

from src.store import db
from src.ai import prescan
from src.modules import audit, auto_odpoved as ao, case_auto, centrala_instalacia, komunikacia
from src.modules.centrala_znamenia import cisty
from src.i18n import Tx, Txi, Tx_, den_rok

KEY = "auto.zapis"
CENTRALA, SLUZBA = centrala_instalacia.CENTRALA, centrala_instalacia.SLUZBA
REZIMY = (CENTRALA, SLUZBA)
AKTER = case_auto.ACTOR_SLUZBA
AUDIT_ZMENA, AUDIT_HOTOVY, AUDIT_ZAMIETNUTY = "auto_zapis_zmena", "auto_zapis_sluzba", "auto_zapis_zamietnute"
AUDIT_ZAPIS = (AUDIT_HOTOVY, AUDIT_ZAMIETNUTY)
VYSLEDOK = {AUDIT_HOTOVY: Tx_("zapísané", _kontext="sluzba_auto_poistka"), AUDIT_ZAMIETNUTY: Tx_("nezapísané")}
DRUH = {"uloha": Tx_("úloha"), "udalost": Tx_("udalosť"), "poznamka": Tx_("poznámka")}
MIN_STUPEN = ao.MIN_STUPEN["zapis"][0]
N_POSLEDNYCH = 10
POPIS = {CENTRALA: Tx_("Osobe odíde potvrdenie „Zapísal som si to.“ a úlohu, udalosť alebo poznámku založí centrála (stav pred krokom S2)."),
         SLUZBA: Tx_("Úlohu, udalosť alebo poznámku založí služba sama hneď po odoslaní potvrdenia, pevným postupom a s tou istou kontrolou. "
                 "Čo sa zapísať nepodarilo, ostáva čakať a je v zázname nižšie.")}


def rezim(conn):
    """(hodnota, chyba) – prázdne = podľa inštalácie; neznáma alebo nedostupná hodnota → predvolená + text chyby na kartu."""
    return centrala_instalacia.volba(conn, KEY, REZIMY)


def nastav(admin_id, hodnota):
    return centrala_instalacia.nastav(admin_id, KEY, REZIMY, hodnota, AUDIT_ZMENA)


def robi_sluzba(conn):
    return rezim(conn)[0] == SLUZBA


def _udaje(n):
    """Riadok návrhu → (druh, text, termin); ValueError s dôvodom, ak údaje zápisu nie sú platné."""
    try:
        z = json.loads(n["podklad"] or "")
    except ValueError:
        raise ValueError(Txi("návrh nemá čitateľné údaje zápisu")) from None
    if not isinstance(z, dict):
        raise ValueError(Txi("návrh nemá údaje zápisu"))
    druh, text, termin = z.get("druh"), " ".join(str(z.get("text") or "").split()), str(z.get("termin") or "").strip()
    if druh not in ao.ZAPIS_DRUHY or not text or len(text) > ao.ZAPIS_MAX:
        raise ValueError(Txi("údaje zápisu nie sú platné (druh alebo text)"))
    if termin:
        try:
            datetime.strptime(termin, "%Y-%m-%d")
        except ValueError:
            raise ValueError(Txi("termín zápisu nie je dátum RRRR-MM-DD")) from None
    if prescan.detect_injection(text):
        raise ValueError(Txi("text zápisu obsahuje vzor podvrhnutého pokynu – nič sa nezakladá"))
    return druh, text, termin


def plan(n):
    """Riadok návrhu → (názov akcie, argumenty, rucne, (druh, text, termin)). `rucne` = úlohu / udalosť nebolo na čo naviazať → poznámka prípadu."""
    druh, text, termin = _udaje(n)
    mail = n["kanal"] == "email" and str(n["ref"] or "").isdigit()
    if druh == "uloha" and mail:
        return "create_task", {"rowid": int(n["ref"]), "title": text + (Txi(" · termín {termin}", termin=termin) if termin else "")}, False, (druh, text, termin)
    if druh == "udalost" and mail and termin:
        return "create_event", {"rowid": int(n["ref"]), "summary": text, "date": termin}, False, (druh, text, termin)
    rucne = druh != "poznamka"
    obsah = (Txi("{1} · žiadosť osoby", **{"1": den_rok(datetime.now(), '%d. %m. %Y')}) + (Txi(" ({DRUH[druh]} – treba založiť ručne)", **{"DRUH[druh]": Txi(DRUH[druh])}) if rucne else "")
             + f": {text}" + (Txi(" · termín {termin}", termin=termin) if termin else ""))
    return ("case_context_set", {"case_id": n["case_id"], "section": "notes", "content": obsah, "mode": "append", "reason": f"auto_zapis navrh={n['id']}"},
            rucne, (druh, text, termin))


def over(conn, user_id, n, stage):
    """Poistka zápisu → (ok, dôvod). Volá sa pred odoslaním potvrdenia (návrh aj vykonanie) a znova tesne pred zápisom."""
    from src.ai import orchestrator as orch
    if n["typ"] != "zapis":
        return False, Txi("návrh nie je zápis")
    if komunikacia.stupen_osoby(conn, komunikacia.osoba_get(conn, n["osoba_id"])) < MIN_STUPEN:
        return False, Txi("osoba nemá stupeň zápisu")
    try:
        akcia, args, _rucne, _u = plan(n)
    except ValueError as e:
        return False, str(e)
    return orch._validate_write_args(akcia, args, conn, user_id, actor=AKTER, stage=stage)


def uz_zapisane(conn, token):
    """Vznikol už k návrhu zápis služby? (poistka proti dvojitému zápisu – hľadá sa v zázname)"""
    return conn.execute("SELECT 1 FROM audit_log WHERE action=? AND (detail LIKE ? OR detail=?) LIMIT 1",
                        (AUDIT_HOTOVY, f"navrh={token} %", f"navrh={token}")).fetchone() is not None


def _zaznam(user_id, n, akcia_auditu, ok, druh, akcia, ident, dovod):
    conn = db.get_conn()
    try:
        ref = n["ref"] if str(n["ref"] or "").isdigit() else "-"   # e-mail = číslo riadku správy, chat = číslo vlákna; Telegram = prípad (je v cieli)
        audit.log(conn, int(user_id), AKTER, akcia_auditu, n["case_id"], None, ok=ok,
                  detail=f"navrh={n['id']} druh={druh or '-'} kanal={n['kanal']} ref={ref} akcia={akcia or '-'} id={ident or '-'} dovod={cisty(dovod, 300) or '-'}")
        conn.commit()
    finally:
        conn.close()


def zapis(user_id, n):
    """Vykoná zápis k odoslanému návrhu → {ok: True, druh, akcia, id, rucne, text, termin} | {ok: False, dovod}. Nikdy výnimka;
    každý výsledok ide do záznamu. Volá sa práve raz – z jedného odoslania návrhu (actions_auto.odosli)."""
    from src.ai import orchestrator as orch
    uid, druh, akcia = int(user_id), None, None
    try:
        conn = db.get_conn()
        try:
            if uz_zapisane(conn, n["id"]):
                return {"ok": False, "dovod": Txi("zápis k tomuto návrhu už vznikol")}   # bez nového záznamu – pôvodný zápis v zázname je
            ok, err = over(conn, uid, n, "vykonanie")
            if ok:
                akcia, args, rucne, (druh, text, termin) = plan(n)
        finally:
            conn.close()
        if not ok:
            raise ValueError(err)
        spec = orch.ALLOWED_ACTIONS[akcia]
        res = spec["exec"](uid, args, AKTER) if spec.get("actor_arg") else spec["exec"](uid, args)
        if not (isinstance(res, dict) and res.get("ok")):
            raise ValueError((res or {}).get("error") or Txi("akcia zápisu zlyhala"))
    except Exception as e:   # noqa: BLE001 – potvrdenie osobe už odišlo; zápis sa neopakuje, dôvod ide do záznamu a položka ostáva čakať
        dovod = str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"
        _zaznam(uid, n, AUDIT_ZAMIETNUTY, False, druh, akcia, None, dovod)
        return {"ok": False, "dovod": dovod}
    ident = res.get("task_id") or res.get("event_id") or ""
    _zaznam(uid, n, AUDIT_HOTOVY, True, druh, akcia, ident, Txi("treba založiť ručne") if rucne else "")
    return {"ok": True, "druh": druh, "akcia": akcia, "id": ident, "rucne": rucne, "text": text, "termin": termin}


def _pole(detail, kluc):
    m = re.search(r"(?:^| )" + kluc + r"=(\S+)", str(detail or ""))
    return cisty(m.group(1), 40) if m else ""


def _druh_txt(kod):
    return Tx(DRUH[kod]) if kod in DRUH else "—"


def prehlad(conn):
    """Sekcia karty: {rezim, chyba, rezimy: [{id, popis, dostupny, dovod}], posledne: [{ts, druh, kanal, osoba, vysledok, vysledok_ok, akcia, dovod}]} – bez textu zápisu.
    vysledok_ok (22. 11. 2026) = zapísané; obrazovka podľa neho farbí riadok a nečíta zobrazený text."""
    hodnota, chyba = rezim(conn)
    rows = conn.execute("SELECT ts, action, target, detail FROM audit_log WHERE action IN (?,?) ORDER BY id DESC LIMIT ?", (*AUDIT_ZAPIS, N_POSLEDNYCH)).fetchall()
    return {"rezim": hodnota, "chyba": chyba, "rezimy": centrala_instalacia.rezimy(REZIMY, {k: Tx(v) for k, v in POPIS.items()}),
            "posledne": [{"ts": r["ts"], "druh": _druh_txt(_pole(r["detail"], "druh")), "kanal": _pole(r["detail"], "kanal"), "osoba": case_auto.short(r["target"]),
                          "vysledok": Tx(VYSLEDOK[r["action"]], _kontext="sluzba_auto_poistka"), "vysledok_ok": r["action"] == AUDIT_HOTOVY, "akcia": _pole(r["detail"], "akcia"),
                          "dovod": cisty(str(r["detail"] or "").partition(" dovod=")[2], 100)} for r in rows]}
