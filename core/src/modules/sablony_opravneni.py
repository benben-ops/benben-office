"""Komunikácia v2 – krok 12a (16. 11. 2026, plans/plan-komunikacia-v2-krok12a-2026-11-16.md S1): šablóny oprávnení osoby.

Správca jedným krokom nastaví osobe zmysluplnú sadu: stupeň, oprávnenia, prílohy typ × smer, strop nástrojov AI chatu, limit za hodinu,
oneskorenie, dĺžku kontextu a cieľ rozhovoru. Šablóna sa NIKDY nepoužije sama (ani pri založení osoby) – len výslovným krokom správcu
(akcia osoba_sablona_pouzi v src/ai/actions_osoby.py: návrh → potvrdenie).

Hodnoty šablón sú ODVODENÉ z nastavenia živých osôb k 16. 11. 2026 (len čítanie DB), nie vymyslené:
  ziak              = osoba bez účtu s profilom žiaka (denný súhrn zapnutý, kontext 30 výmen, oneskorenie 0 s, cieľ rozhovoru)
  uctovnik          = osoba s účtom a profilom ekonóma (stupeň 3, posielanie príloh zapnuté, strop nástrojov = len čítanie príloh)
  ucastnik_skolenia = osoba bez účtu, účastníčka školenia (AI neodpovedá, bez pamäte)
  zakaznik          = najprísnejšia sada podľa plánu (stupeň 1, príjem a odpoveď, prílohy a nástroje vypnuté, bez pamäte a súhrnu;
                      dohľad správcu – eskalácia a kópia – ostáva zapnutý)
Šablóna obsahuje LEN polia, ktoré zdrojová osoba naozaj mala nastavené; pole, ktoré v šablóne nie je, sa pri použití nemení.
Neobsahuje Auto, model, profil, kanály, meno, limit za deň ani najväčšiu veľkosť prílohy.

  zoznam()                               → [{id, nazov, popis, stupen, polia, opravnenia, prilohy, nastroje}]
  nahlad(conn, osoba_id, sablona)        → {id, meno, sablona, nazov, rozdiely[{cast, kluc, nazov, teraz, po, text}], poznamky[]} – nič nezapisuje
  pouzi(conn, admin_uid, osoba_id, sablona, actor) → zapíše PRESNE rozdiely z náhľadu cez existujúce funkcie (komunikacia.nastav_osobu,
                                           nastav_opravnenie, nastav_strop, prilohy_typy.nastav – každá s vlastným auditom) + audit osoba_sablona
Pravidlá: osoba správcu sa šablónou nemení; osoba bez účtu má stupeň najviac 1 a nástroje sa jej nenastavujú; strop nástrojov šablóna
NIKDY nezvyšuje (nástroj, ktorý správca osobe nepovolil, ostáva vypnutý) – smie ho len znížiť. Funkcie NEcommitujú (commit robí volajúci)."""
from src.store.db_schema_komunikacia import SMERY, STUPNE_NAZVY, TYPY_PRILOH
from src.modules import komunikacia, prilohy_typy
from src.i18n import Tx, Txi, Tx_

AUDIT = "osoba_sablona"
_PRILOHY_PREDVOLENE = {"von": {"obrazok": 1, "dokument": 1, "video": 0, "zvuk": 0, "ostatne": 0}, "dnu": {t: 1 for t in TYPY_PRILOH}}
_PRILOHY_NIC = {s: {t: 0 for t in TYPY_PRILOH} for s in SMERY}
_CIEL_ZIAK = "Zisti, ktoré učivo (slovenčina, matematika) mu robí problémy a čo ho baví; nič neponúkaj, nič nepredávaj."

SABLONY = {
    "ziak": {
        "nazov": Tx_("Žiak"), "popis": Tx_("osoba bez účtu, AI s ňou vedie rozhovor; denný súhrn správcovi, dlhší kontext, bez posielania príloh"),
        "stupen": 1, "polia": {"limit_hod": 0, "oneskorenie_s": 0, "kontext_n": 30, "ciel": _CIEL_ZIAK},
        "opravnenia": {"prijem": 1, "odoslanie": 1, "media_prijem": 1, "media_odoslanie": 0, "eskalacia": 1, "kopia_adminovi": 1, "memo": 1, "digest": 1},
        "prilohy": _PRILOHY_PREDVOLENE, "nastroje": {}},
    "uctovnik": {
        "nazov": Tx_("Účtovník"), "popis": Tx_("osoba s účtom: rozhovor, čítanie podkladov aj zápis; AI smie posielať prílohy (obrázky a dokumenty)"),
        "stupen": 3, "polia": {"limit_hod": 0},
        "opravnenia": {"prijem": 1, "odoslanie": 1, "media_prijem": 1, "media_odoslanie": 1, "eskalacia": 1, "kopia_adminovi": 1, "memo": 1, "digest": 0},
        "prilohy": _PRILOHY_PREDVOLENE, "nastroje": {"read": 1, "grep": 0, "glob": 0, "websearch": 0, "webfetch": 0}},
    "ucastnik_skolenia": {
        "nazov": Tx_("Účastník školenia"), "popis": Tx_("osoba bez účtu: správy sa prijímajú, AI neodpovedá a nič si nepamätá"),
        "stupen": 1, "polia": {"limit_hod": 0},
        "opravnenia": {"prijem": 1, "odoslanie": 0, "media_prijem": 1, "media_odoslanie": 0, "eskalacia": 1, "kopia_adminovi": 1, "memo": 0, "digest": 0},
        "prilohy": _PRILOHY_PREDVOLENE, "nastroje": {}},
    "zakaznik": {
        "nazov": Tx_("Zákazník"), "popis": Tx_("najprísnejšia sada: len rozhovor, žiadne prílohy, žiadne nástroje, bez pamäte; dohľad správcu zapnutý"),
        "stupen": 1, "polia": {"limit_hod": 0},
        "opravnenia": {"prijem": 1, "odoslanie": 1, "media_prijem": 0, "media_odoslanie": 0, "eskalacia": 1, "kopia_adminovi": 1, "memo": 0, "digest": 0},
        "prilohy": _PRILOHY_NIC, "nastroje": {n: 0 for n in komunikacia.NASTROJE_CHATU}},
}
NAZVY_OPR = {"prijem": Tx_("Príjem správ"), "odoslanie": Tx_("AI smie odpovedať"), "media_prijem": Tx_("Príjem príloh"), "media_odoslanie": Tx_("Posielanie príloh"),
             "eskalacia": Tx_("Eskalácia správcovi pri neistote"), "kopia_adminovi": Tx_("Kópia každej odpovede správcovi"), "memo": Tx_("Pamäť medzi dňami"),
             "digest": Tx_("Denný súhrn")}
NAZVY_POLI = {"limit_hod": Tx_("Limit za hodinu"), "oneskorenie_s": Tx_("Oneskorenie odpovede (s)"), "kontext_n": Tx_("Dĺžka kontextu (výmeny)"), "ciel": Tx_("Cieľ rozhovoru")}
NAZVY_NASTR = {"read": Tx_("Čítať prílohy správy"), "grep": Tx_("Hľadať v prílohách"), "glob": Tx_("Vypísať prílohy"), "websearch": Tx_("Hľadať na webe"),
               "webfetch": Tx_("Načítať stránku z webu")}
SMER_TXT = {"von": Tx_("AI → osoba"), "dnu": Tx_("osoba → my")}
_ZAP = {1: Tx_("zapnuté"), 0: Tx_("vypnuté")}


def zoznam():
    """Šablóny s hodnotami (čítacia akcia osoba_sablony_list a výber v karte osoby). Text cieľa sa nevypisuje – len či ho šablóna nesie."""
    return [{"id": sid, "nazov": Tx(s["nazov"]), "popis": Tx(s["popis"]), "stupen": s["stupen"],
             "polia": {k: (Tx("zadaný v šablóne") if k == "ciel" else v) for k, v in s["polia"].items()},
             "opravnenia": dict(s["opravnenia"]), "prilohy": {sm: dict(s["prilohy"][sm]) for sm in SMERY}, "nastroje": dict(s["nastroje"])}
            for sid, s in SABLONY.items()]


def _sablona(sablona):
    sid = str(sablona or "").strip().lower()
    if sid not in SABLONY:
        raise ValueError(Tx("neznáma šablóna '{sablona}' (povolené: {1})", sablona=sablona, **{"1": ', '.join(SABLONY)}))
    return sid, SABLONY[sid]


def _osoba(conn, osoba_id):
    o = komunikacia._osoba_or_error(conn, osoba_id)
    if o.get("ucet_user_id") and komunikacia._ucet_spravca(conn, o["ucet_user_id"]):
        raise ValueError(Tx("osoba správcu sa šablónou nemení (správca nie je oprávneniami obmedzený)"))
    return o


def _pole_txt(k, v):
    if k == "ciel":
        return Tx("zadaný") if v else Tx("nezadaný")
    if v is None:
        return Tx("bez limitu") if k == "limit_hod" else Tx("predvolené")
    return str(v)


def _typ_prilohy(typ):
    """Krátky názov typu prílohy v jazyku požiadavky („video“ je v oboch jazykoch rovnaké a v slovníku nie je) – krok 4d (23. 11. 2026)."""
    n = prilohy_typy.NAZVY[typ]
    return (n if typ == "video" else Tx(n)).split(" (")[0]


def _rozdiel(cast, kluc, nazov, teraz, po, **navyse):
    return {"cast": cast, "kluc": kluc, "nazov": nazov, "teraz": teraz, "po": po, "text": f"{nazov}: {teraz} → {po}", **navyse}


def _opravnenia_ulozene(conn, o):
    """Uložené prepínače osoby (bez zásahu profilu) – rovnaký základ, s akým porovnáva komunikacia.nastav_opravnenie."""
    r = conn.execute("SELECT * FROM osoba_opravnenia WHERE osoba_id=?", (o["id"],)).fetchone()
    return dict(r) if r else komunikacia._opravnenia_predvolba(conn, o)


def nahlad(conn, osoba_id, sablona):
    """Rozdiely „pole: teraz → po“ medzi dnešným nastavením osoby a šablónou. Nič nezapisuje."""
    sid, s = _sablona(sablona)
    o = _osoba(conn, osoba_id)
    ucet = o.get("ucet_user_id")
    rozdiely, poznamky = [], []
    # stupeň: osoba bez účtu najviac 1
    ciel_st = s["stupen"] if ucet else 1
    if s["stupen"] > 1 and not ucet:
        poznamky.append(Tx("Stupeň „{1}“ sa nedá nastaviť – osoba nemá účet v aplikácii; ostáva „{STUPNE_NAZVY[1]}“.", **{"1": Tx(STUPNE_NAZVY[s['stupen']]), "STUPNE_NAZVY[1]": Tx(STUPNE_NAZVY[1])}))
    teraz_st = komunikacia.stupen_osoby(conn, o)
    if teraz_st != ciel_st:
        rozdiely.append(_rozdiel("osoba", "stupen", Tx("Čo AI smie pre osobu robiť"), Tx(STUPNE_NAZVY[teraz_st]), Tx(STUPNE_NAZVY[ciel_st]), hodnota=ciel_st))
    # limit za hodinu, oneskorenie, dĺžka kontextu, cieľ rozhovoru
    for k, v in s["polia"].items():
        if k not in o:
            poznamky.append(Tx("{NAZVY_POLI[k]} sa ešte nedá uložiť – stĺpec vznikne pri štarte služby.", **{"NAZVY_POLI[k]": Tx(NAZVY_POLI[k])}))
            continue
        po = (v or None) if k in ("limit_hod", "ciel") else v
        teraz = ((o.get(k) or "").strip() or None) if k == "ciel" else o.get(k)
        if teraz != po:
            po_txt = Tx("text zo šablóny") if k == "ciel" else _pole_txt(k, po)
            rozdiely.append(_rozdiel("osoba", k, Tx(NAZVY_POLI[k]), _pole_txt(k, teraz), po_txt, hodnota=v))
    # prepínače oprávnení
    ulozene = _opravnenia_ulozene(conn, o)
    for k, v in s["opravnenia"].items():
        teraz = 1 if int(ulozene.get(k) or 0) else 0
        if teraz != v:
            rozdiely.append(_rozdiel("opravnenie", k, Tx(NAZVY_OPR[k]), Tx(_ZAP[teraz]), Tx(_ZAP[v]), hodnota=v))
    # prílohy typ × smer (najväčšia veľkosť sa nemení)
    pov = prilohy_typy.povolenia(conn, o["id"])
    for smer in SMERY:
        for typ in TYPY_PRILOH:
            v, teraz = s["prilohy"][smer][typ], pov[smer][typ]["povolene"]
            if teraz != v:
                rozdiely.append(_rozdiel("priloha", f"{smer}:{typ}", Tx("Príloha {SMER_TXT[smer]} – {1}", **{"SMER_TXT[smer]": Tx(SMER_TXT[smer]), "1": _typ_prilohy(typ)}),
                                         Tx(_ZAP[teraz]), Tx(_ZAP[v]), hodnota=v, typ=typ, smer=smer))
    # strop nástrojov AI chatu: len osoba s účtom; šablóna strop NIKDY nezvyšuje
    if s["nastroje"] and not ucet:
        poznamky.append(Tx("Nástroje AI sa nenastavujú – osoba nemá účet v aplikácii (má ich vypnuté)."))
    elif s["nastroje"]:
        strop = komunikacia.strop_nastrojov(conn, ucet)
        for n, v in s["nastroje"].items():
            if v and not strop[n]:
                poznamky.append(Tx("Nástroj „{NAZVY_NASTR[n]}“ ostáva vypnutý – šablóna strop správcu nezvyšuje (povoľ ho v karte osoby).", **{"NAZVY_NASTR[n]": Tx(NAZVY_NASTR[n])}))
            elif not v and strop[n]:
                rozdiely.append(_rozdiel("nastroj", n, Tx("Nástroj AI chatu – {NAZVY_NASTR[n]}", **{"NAZVY_NASTR[n]": Tx(NAZVY_NASTR[n])}), Tx(_ZAP[1]), Tx(_ZAP[0]), hodnota=0))
    return {"id": o["id"], "meno": o["meno"], "sablona": sid, "nazov": Tx(s["nazov"]), "rozdiely": rozdiely, "poznamky": poznamky}


def pouzi(conn, admin_uid, osoba_id, sablona, actor):
    """Zapíše presne rozdiely z náhľadu (každý cez existujúcu funkciu s jej auditom) + súhrnný audit osoba_sablona. Bez rozdielov = bez zápisu."""
    from src.modules import audit
    n = nahlad(conn, osoba_id, sablona)
    oid = n["id"]
    polia = {r["kluc"]: r["hodnota"] for r in n["rozdiely"] if r["cast"] == "osoba"}
    if polia:
        komunikacia.nastav_osobu(conn, admin_uid, oid, actor, **polia)
    for r in n["rozdiely"]:
        if r["cast"] == "opravnenie":
            komunikacia.nastav_opravnenie(conn, admin_uid, oid, actor, r["kluc"], str(r["hodnota"]))
        elif r["cast"] == "priloha":
            prilohy_typy.nastav(conn, admin_uid, oid, r["typ"], r["smer"], bool(r["hodnota"]), None, actor)
        elif r["cast"] == "nastroj":
            komunikacia.nastav_strop(conn, admin_uid, oid, r["kluc"], False, actor)
    zvysok = nahlad(conn, oid, n["sablona"])["rozdiely"]
    if zvysok:   # poistka: zápis sa musí zhodovať s náhľadom; volajúci (akcia) pri chybe vráti všetko späť
        raise ValueError(Tx("šablónu sa nepodarilo použiť celú: ") + "; ".join(r["text"] for r in zvysok))
    if n["rozdiely"]:
        audit.log(conn, admin_uid, actor, AUDIT, oid, None, ok=True, detail=Txi("{1}: šablóna {2}, zmenených polí {3}", **{"1": n['meno'], "2": Txi(SABLONY[n['sablona']]['nazov']), "3": len(n['rozdiely'])}))
    return {"id": oid, "sablona": n["sablona"], "nazov": n["nazov"], "zmenene": len(n["rozdiely"]),
            "rozdiely": [r["text"] for r in n["rozdiely"]], "poznamky": n["poznamky"]}
