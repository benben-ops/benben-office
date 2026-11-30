"""Inštalácia bez centrály (18. 11. 2026, krok S1 plánu „centrála na serveri“ – variant A: úlohy kancelárie robí služba).

Či inštalácia centrálu MÁ, hovorí jediné nastavenie inštalácie `centrala.tmux_session` (config/local-defaults.json → db.APP_DEFAULTS):
vyplnené = má, prázdne = nemá. Nič sa neodvodzuje z bežiacich procesov; či okno práve beží, je iná otázka (centrala.okno()).
Od toho závisia predvolené hodnoty prepínačov „kto to robí“ (hodnota v databáze správcu → nastavenie inštalácie → podľa inštalácie):
  auto.odosiela   kto odosiela automatickú odpoveď   (src/modules/auto_rezim.py)   má centrálu → centrala, nemá → sluzba
  auto.zapis      kto zapíše úlohu / udalosť / poznámku na žiadosť osoby (src/modules/auto_zapis.py)   má → centrala, nemá → sluzba
  auto.preskumat  kto vybaví tlačidlo Preskúmať (src/modules/preskumat_sluzba.py, krok S3)              má → centrala, nemá → sluzba
Podklad z modulov (krok S4, src/modules/podklad_spravca.py) prepínač nemá: s centrálou ho pripraví centrála, bez nej je odovzdaný správcovi.
Voľba `centrala` na inštalácii bez centrály neplatí: nedá sa zvoliť a uložená sa správa ako `sluzba` – karta to povie (žiadna tichá náhrada).

  ma()                          má inštalácia centrálu?
  volba(conn, kluc, povolene)   → (platná hodnota, None | text chyby pre kartu)
  nastav(...)                   zmena prepínača z karty Nastavenia › Centrála + záznam stará → nová
  kto_co(conn)                  riadky „kto robí čo“ pre kartu (aj pre ďalšie kroky plánu: Preskúmať, podklad, modul Projekty)
"""
from src.store import db
from src.modules import audit
from src.i18n import Tx, Tx_

KEY = "centrala.tmux_session"
CENTRALA, SLUZBA, SPRAVCA = "centrala", "sluzba", "spravca"
KTO = {CENTRALA: Tx_("centrála"), SLUZBA: Tx_("služba"), SPRAVCA: Tx_("čaká na správcu")}
POPIS_BEZ = [
    Tx_("Centrála je voliteľný asistent s vlastnými nástrojmi, ktorý beží mimo služby. Kým nie je zapnutá, robí úlohy "
    "kancelárie služba sama a to, čo nevie, nechá čakať na správcu."),
    Tx_("Služba sama sťahuje a triedi poštu, píše návrhy odpovedí, odosiela automatické odpovede osobám s príznakom Auto a zapisuje úlohy, "
    "udalosti a poznámky, o ktoré osoba požiada. Adresáta vždy posudzuje poistka komunikácie; platia limity osôb a prednosť človeka."),
    Tx_("Tlačidlo Preskúmať: služba pripraví návrh odpovede do Navrhnutých odpovedí a upozorní vás; návrh odošlete alebo zahodíte sami. "
    "Tlačidlo „Hotovo“ z rannej a poobednej správy uzavrie úlohu, ak jeho textu zodpovedá práve jedna otvorená úloha."),
    Tx_("AI motor služby nemá nástroje: číta len text, ktorý mu služba dá, a vracia text. Zápis a odoslanie robí služba pevným postupom, "
    "nie AI – text osoby sa nikdy nevykoná ako pokyn."),
    Tx_("Čo služba nevie (podklad z modulov, rutiny, návrh, ktorý sa nepodarilo pripraviť), ostáva nižšie v časti „Čaká na správcu“ "
    "a príde na to upozornenie. Pri žiadosti o podklad dostane osoba vetu, že žiadosť je odovzdaná vám. Položku vybavíte ručne "
    "v aplikácii a na karte ju uzavriete."),
]


def ma():
    """Má inštalácia centrálu? Len podľa nastavenia inštalácie – bez pozerania na procesy."""
    return bool(str(db.APP_DEFAULTS.get(KEY) or "").strip())


def dovod():
    return (Tx("inštalácia centrálu má (nastavenie {KEY} je vyplnené)", KEY=KEY) if ma()
            else Tx("táto inštalácia centrálu nemá (nastavenie {KEY} je prázdne)", KEY=KEY))


def predvolene():
    return CENTRALA if ma() else SLUZBA


def dostupna(hodnota):
    """→ (dá sa hodnota zvoliť?, dôvod pre kartu). Voľba `centrala` je len na inštalácii, ktorá centrálu má."""
    if hodnota == CENTRALA and not ma():
        return False, Tx("voľba „centrála“ nie je dostupná – ") + dovod()
    return True, None


def volba(conn, kluc, povolene):
    """(hodnota, chyba). Prázdne = predvolená podľa inštalácie; neznáma alebo nedostupná hodnota → predvolená + text chyby na kartu."""
    raw = str(db.get_setting(conn, kluc, 1) or "").strip().lower()
    if not raw:
        return predvolene(), None
    if raw not in povolene:
        return predvolene(), Tx("nastavenie {kluc} má neznámu hodnotu „{raw[:30]}“ – služba sa správa ako pri hodnote {predvolene()}", kluc=kluc, **{"raw[:30]": raw[:30], "predvolene()": predvolene()})
    if not dostupna(raw)[0]:
        return SLUZBA, Tx("nastavenie {kluc} má hodnotu {raw}, ale {dovod()} – služba sa správa ako pri hodnote {SLUZBA}", kluc=kluc, raw=raw, SLUZBA=SLUZBA, **{"dovod()": dovod()})
    return raw, None


def nastav(admin_id, kluc, povolene, hodnota, akcia):
    """→ {ok, stara, nova} | {ok: False, error}. Zapisuje do nastavení správcu (user 1) a do záznamu; oprávnenie overuje volajúci."""
    nova = str(hodnota or "").strip().lower()
    if nova not in povolene:
        return {"ok": False, "error": Tx("neplatná hodnota – povolené: ") + ", ".join(povolene)}
    ok, preco = dostupna(nova)
    if not ok:
        return {"ok": False, "error": preco}
    conn = db.get_conn()
    try:
        stara = volba(conn, kluc, povolene)[0]
        db.set_settings(conn, {kluc: nova}, 1)
        audit.log(conn, int(admin_id), "ui", akcia, kluc, None, ok=True, detail=f"{stara[:30] or '-'} → {nova}")
        conn.commit()
        return {"ok": True, "stara": stara, "nova": nova}
    finally:
        conn.close()


def rezimy(povolene, popis):
    """Polohy prepínača pre kartu: [{id, popis, dostupny, dovod}]."""
    return [{"id": r, "popis": popis[r], "dostupny": dostupna(r)[0], "dovod": dostupna(r)[1]} for r in povolene]


def kto_co(conn):
    """Kto robí ktorú úlohu kancelárie: [{id, uloha, kto: centrala | sluzba | spravca, kto_text, popis}]."""
    from src.modules import auto_rezim, auto_zapis, preskumat_sluzba
    c = ma()
    pre = preskumat_sluzba.rezim(conn)[0]   # krok S3
    odo, zap = auto_rezim.rezim(conn)[0], auto_zapis.rezim(conn)[0]
    bez = SPRAVCA if not c else CENTRALA
    if odo == auto_rezim.SLUZBA:
        odpovede = (SLUZBA, Tx("návrh píše aj odosiela služba, s poistkou komunikácie a limitmi"))
    elif odo == auto_rezim.NASUCHO:
        odpovede = (bez, Tx("nasucho: služba nič neodosiela, len zapisuje, čo by odoslala") + ("" if c else Tx(" – odpovedať musí správca ručne")))
    else:
        odpovede = (CENTRALA, Tx("návrh píše služba, odoslanie spúšťa centrála"))
    from src.modules import prieskum   # K2 (18. 11. 2026): prieskum na internete na žiadosť osoby s povoleným webom
    pri = prieskum.rezim(conn)[0]
    riadky = [
        ("odpovede", Tx("Automatické odpovede osobám"), *odpovede),
        ("zapis", Tx("Zápis na žiadosť osoby (úloha, udalosť, poznámka)"), zap,
         Tx("zapíše služba pevným postupom hneď po odoslaní potvrdenia") if zap == SLUZBA else Tx("osobe odíde potvrdenie, zápis urobí centrála")),
        ("preskumat", Tx("Preskúmať prípad"), pre,
         Tx("služba dá AI motoru bez nástrojov pripraviť návrh do Navrhnutých odpovedí a upozorní správcu; odošle ho len správca") if pre == SLUZBA
         else Tx("centrála prípad prečíta a navrhne odpoveď")),
        ("podklad", Tx("Podklad z modulov (čísla, doklady)"), bez,
         Tx("osobe odíde potvrdenie, podklad pripraví centrála") if c
         else Tx("osobe odíde veta, že žiadosť je odovzdaná správcovi; položka čaká v časti „Čaká na správcu“ a správcovi príde upozornenie")),
        ("prieskum", Tx("Prieskum na internete na žiadosť osoby"), pri,
         Tx("osobe odíde potvrdenie, prieskum spustí služba (AI motor len s vyhľadávaním a čítaním stránok) a výsledok pošle osobe") if pri == SLUZBA
         else Tx("osobe odíde potvrdenie, prieskum urobí a pošle centrála")),
        ("rutiny", Tx("Rutiny (časovače a pravidlá pošty)"), bez,
         Tx("po znamení ich spúšťa centrála") if c else Tx("znamenie rutiny nemá kto vyzdvihnúť – ostáva čakať na správcu")),
    ]
    return [{"id": i, "uloha": u, "kto": k, "kto_text": Tx(KTO[k]), "popis": p} for i, u, k, p in riadky]


def prehlad(conn):
    """Údaje pre kartu a pre ďalšie moduly: {ma, dovod, kto_co}."""
    return {"ma": ma(), "dovod": dovod(), "kto_co": kto_co(conn)}
