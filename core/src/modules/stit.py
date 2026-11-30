"""Komunikácia v2 – krok 2 (16. 11. 2026, plans/plan-komunikacia-v2-krok02-2026-11-16.md): „Štít vstupu – Antiphishing".
Meno, stav a prehľad zásahov ochrany pred podvrhnutými pokynmi v správach a prílohách (pošta, Telegram, chat Správy).

Štít pri náleze NIČ neblokuje ani nemaže: správa sa uloží normálne, zapíše sa audit `stit_nalez` (len kanál, zdroj a druh nálezu —
NIKDY text správy ani názov prílohy) a upozornenie správcovi dostane značku ZNACKA. Tvrdé hranice sú inde: odobraté nástroje motora
(src/ai/engine.py), uzavretý priestor pri čítaní príloh a automatické odpovede bez nástrojov (krok 1, src/modules/auto_odpoved.py).

  stav(conn, user_id)                                    → vrstvy štítu s reálnym stavom (pre GET /api/comm/stit)
  zasahy(conn, user_id, limit=50)                        → posledné zásahy z audit_log (bez surového detailu)
  zaznamenaj(conn, user_id, kanal, case_id, nalezy, zdroj) → audit stit_nalez (raz na zdroj a druh); vracia zoznam druhov
  skontroluj(conn, user_id, kanal, case_id, text, zdroj) → detektor + zaznamenaj; True = nález (chyba štítu nezhodí príjem správy)
  zaznam_prilohy(conn, user_id, mail, nalezy)            → nález kontroly príloh e-mailu (prescan.scan_attachments)
Funkcie NEcommitujú (commit robí volajúci)."""
import re
import shutil

from src.ai import engine, prescan
from src.modules import audit
from src.i18n import Tx, Tx_

NALEZ = "stit_nalez"
ACTOR = "stit"
ZNACKA = Tx_("⚠️ Štít: v správe je vzor podvrhnutého pokynu")
KANALY = {"tg": "Telegram", "chat": Tx_("Správy"), "email": "e-mail", "priloha": Tx_("príloha e-mailu")}
# druh nálezu: kľúč v audite → (rozpoznávací text z prescan.detect_injection, text pre obrazovku)
# krok 4d (23. 11. 2026): PRVÝ text dvojice sa hľadá v texte nálezu (_druhy) – je len označený Tx_ a NIKDY sa neprekladá; prekladá sa druhý (pri výpise)
DRUHY = {"vzor": (Tx_("inštrukčný vzor"), Tx_("vzor podvrhnutého pokynu")),
         "skryte": (Tx_("neviditeľné"), Tx_("skrytý text (neviditeľné znaky)")),
         # Komunikácia v2 krok 4 (16. 11. 2026): príloha typu, ktorý osoba nemá povolený (prilohy_typy.pre_ai) — AI ju nedostane
         "typ-prilohy": ("typ prílohy nie je pre osobu povolený", Tx_("príloha nepovoleného typu")),
         # Komunikácia v2 krok 7 (16. 11. 2026): Telegram hlási 409 — správy osobného bota číta iný klient (napr. sa zapol deprecated most)
         "iny-klient": (Tx_("osobného bota používa iný klient"), Tx_("osobného bota používa iný klient (409 Conflict)"))}
ZASAHY_MAX = 200

# Vždy zakázané — pre všetkých okrem správcu, nedá sa prepnúť (pravidlo 26. 10. 2026; automatická odpoveď dá pevný text a rozhoduje správca)
ZAKAZANE_VZDY = [
    {"nazov": Tx_("Inštalácie a balíky"), "popis": Tx_("inštalovanie, odstraňovanie a aktualizácie programov")},
    {"nazov": Tx_("Spúšťanie príkazov a skriptov na požiadanie"), "popis": Tx_("nič sa nespustí len preto, že o to niekto v správe požiada")},
    {"nazov": Tx_("Nové projekty"), "popis": Tx_("zakladanie nových projektov a služieb")},
    {"nazov": Tx_("Zmeny kódu"), "popis": Tx_("úpravy programov a ich štruktúry")},
    {"nazov": Tx_("Nastavenia aplikácií a systému"), "popis": Tx_("zmeny konfigurácie, oprávnení a systémových nastavení")},
    {"nazov": Tx_("Účtovníctvo a OMEGA"), "popis": Tx_("zápisy a zmeny v účtovných dátach")},
    {"nazov": Tx_("Súbory mimo pridelených modulov"), "popis": Tx_("prístup k súborom a dátam, ku ktorým osoba nemá pridelený modul")},
    {"nazov": Tx_("Heslá a prístupy"), "popis": Tx_("heslá, prístupové kľúče a prihlasovacie údaje sa nikomu neposielajú")},
]

# názvy nástrojov motora pre obrazovku (zoznam sa berie z engine._DENY_ALL; neznámy názov sa ukáže tak, ako je)
NASTROJE = {"Bash": Tx_("spúšťanie príkazov"), "Read": Tx_("čítanie súborov"), "Write": Tx_("zápis súborov"), "Edit": Tx_("úprava súborov"),
            "Glob": Tx_("hľadanie súborov"), "Grep": Tx_("prehľadávanie súborov"), "WebFetch": Tx_("sťahovanie z webu"), "WebSearch": Tx_("hľadanie na webe"),
            "Task": Tx_("spúšťanie ďalších agentov"), "NotebookEdit": Tx_("úprava zošitov"), "TodoWrite": Tx_("vlastný zoznam úloh")}


def _nastroje(names):
    return [Tx(NASTROJE[n]) if n in NASTROJE else n for n in names]


def _auto_bez_nastrojov(conn):
    """Krok 1: obe akcie sú v registri a tabuľka návrhov existuje → (ok, dôvod pri chybe)."""
    from src.ai import orchestrator as orch
    from src.modules import auto_odpoved
    if not ("auto_draft" in orch.ALLOWED_ACTIONS and "auto_send" in orch.ALLOWED_ACTIONS):
        return False, Tx("akcie automatickej odpovede nie sú zaregistrované")
    if not auto_odpoved._tabulka(conn):
        return False, Tx("tabuľka návrhov chýba (vznikne pri štarte služby)")
    return True, ""


def stav(conn, user_id):
    """Vrstvy štítu: [{id, nazov, ok, stav, popis, polozky?}] — ok False = ⚠️ s dôvodom v `stav`."""
    pdf = bool(shutil.which("pdftotext"))
    deny, never = list(engine._DENY_ALL), list(engine._NEVER_UNTRUSTED)
    nastroje_ok = bool(deny) and set(never) <= set(deny)
    jail = bool(engine._BWRAP)
    auto_ok, auto_dovod = _auto_bez_nastrojov(conn)
    return [
        {"id": "cistenie", "nazov": Tx("Čistenie vstupu"), "ok": True, "stav": Tx("vždy zapnuté"),
         "popis": Tx("Z každého textu, ktorý ide do AI, sa odstránia skryté a riadiace znaky; text osoby je označený ako dáta, nie pokyny.")},
        {"id": "prilohy", "nazov": Tx("Predbežná kontrola príloh"), "ok": pdf,
         "stav": Tx("zapnutá") if pdf else Tx("nástroj na čítanie textu z PDF chýba – PDF prílohy sa vopred nekontrolujú"),
         "popis": Tx("Text príloh sa pred vstupom do AI prečíta na serveri, vyčistí a prehľadá na vzory podvrhnutých pokynov.")},
        {"id": "nastroje", "nazov": Tx("Odobraté nástroje AI"), "ok": nastroje_ok,
         "stav": Tx("pri čítaní správ je odobratých {len(deny)} nástrojov", **{"len(deny)": len(deny)}) if nastroje_ok else Tx("zoznam odobratých nástrojov je neúplný"),
         "popis": Tx("AI, ktorá číta správy a prílohy, nemá nástroje, ktorými by mohla niečo spustiť, zapísať alebo odoslať."),
         "polozky": _nastroje(deny), "nikdy": _nastroje(never)},
        {"id": "priestor", "nazov": Tx("Uzavretý priestor pri čítaní príloh"), "ok": jail,
         "stav": Tx("dostupný") if jail else Tx("chýba – čítanie príloh AI je vypnuté"),
         "popis": Tx("Pri čítaní obrazových príloh AI nevidí heslá ani databázu pošty; bez uzavretého priestoru sa prílohy AI nečítajú vôbec.")},
        {"id": "auto", "nazov": Tx("Automatické odpovede píše AI bez nástrojov"), "ok": auto_ok,
         "stav": Tx("áno") if auto_ok else Tx("nie – ") + auto_dovod,
         "popis": Tx("Správy osôb v režime Auto číta služba bez nástrojov; pri vzore podvrhu odíde len pevná opatrná odpoveď a rozhoduje správca.")},
    ]


def _druhy(nalezy):
    """Nálezy detektora (texty s úryvkom) → kľúče druhov bez textu správy."""
    # krok 4e (23. 11. 2026): nález z detektora nesie kód druhu (prescan.Nalez) → text nálezu smie byť v ľubovoľnom jazyku; obyčajný text
    # (prilohy_typy.NALEZ_TYP, „iný klient“ z tg_kanal, staršie volania) sa rozpozná podľa slovenského znenia ako doteraz
    kody = set(prescan.druhy_nalezov(nalezy))
    spolu = " ".join(str(n) for n in (nalezy or []) if not prescan.druhy_nalezov([n]))
    return [k for k, (znak, _t) in DRUHY.items() if k in kody or znak in spolu]


def zaznamenaj(conn, user_id, kanal, case_id, nalezy, zdroj):
    """Audit stit_nalez: `kanal=<kanál> zdroj=<odkiaľ> druh=<druhy>`. Ten istý zdroj a druh sa zapíše raz. → zoznam druhov."""
    if kanal not in KANALY:
        raise ValueError(Tx("štít: neznámy kanál '{kanal}'", kanal=kanal))
    druhy = _druhy(nalezy)
    if not druhy:
        return []
    target = (str(case_id or "").strip().lower() or "-")[:200]
    detail = f"kanal={kanal} zdroj={re.sub(r'[^A-Za-z0-9_:.-]', '', str(zdroj or ''))[:60] or '-'} druh={','.join(druhy)}"
    if not conn.execute("SELECT 1 FROM audit_log WHERE user_id=? AND action=? AND target=? AND detail=? LIMIT 1",
                        (int(user_id), NALEZ, target, detail)).fetchone():
        audit.log(conn, int(user_id), ACTOR, NALEZ, target, None, ok=True, detail=detail)
    return druhy


def skontroluj(conn, user_id, kanal, case_id, text, zdroj, nalezy=None):
    """Príjem textu od osoby: detektor nad surovým textom (alebo hotové `nalezy`) + záznam. → True pri náleze.
    Chyba štítu nesmie zhodiť príjem správy — vypíše sa do logu služby a vráti False."""
    try:
        hits = prescan.detect_injection(text or "") if nalezy is None else nalezy
        return bool(hits and zaznamenaj(conn, user_id, kanal, case_id, hits, zdroj))
    except Exception as e:   # noqa: BLE001
        print(f"⚠️ stit.skontroluj ({kanal}): {type(e).__name__}: {e}", flush=True)
        return False


def zaznam_prilohy(conn, user_id, mail, nalezy):
    """Nález kontroly príloh e-mailu (riadok emails) → záznam pri prípade odosielateľa. Názov prílohy sa nezapisuje."""
    try:
        from src.modules import cases_v6
        cid, _kind = cases_v6.case_key_for(conn, mail["from_addr"], mail["domain"])
        return bool(zaznamenaj(conn, user_id, "priloha", cid, nalezy, f"mail:{mail['rowid']}"))
    except Exception as e:   # noqa: BLE001 — kontrola príloh a odpoveď AI pokračujú
        print(f"⚠️ stit.zaznam_prilohy: {type(e).__name__}: {e}", flush=True)
        return False


def _pole(detail, kluc):
    m = re.search(r"(?:^| )" + re.escape(kluc) + r"=(\S+)", str(detail or ""))
    return m.group(1) if m else ""


def _kanal_txt(kanal):
    """Názov kanála v jazyku požiadavky („Telegram“ a „e-mail“ sú v tabuľke bez prekladu) – krok 4d (23. 11. 2026)."""
    if kanal not in KANALY:
        return kanal or "—"
    return KANALY[kanal] if kanal in ("tg", "email") else Tx(KANALY[kanal])


def zakazane():
    """Vždy zakázané pre obrazovku: názvy a popisy v jazyku požiadavky. Tabuľka ZAKAZANE_VZDY ostáva slovenská – jej názvy idú aj do pokynu pre AI."""
    return [{"nazov": Tx(z["nazov"]), "popis": Tx(z["popis"])} for z in ZAKAZANE_VZDY]


def _zasah(r):
    """Riadok audit_log → riadok pre obrazovku (texty bez technických kľúčov; surový detail sa nevracia)."""
    d, akcia = str(r["detail"] or ""), r["action"]
    kanal = _pole(d, "kanal")
    out = {"id": int(r["id"]), "ts": int(r["ts"]), "kanal": _kanal_txt(kanal), "pripad": str(r["target"] or "")}
    if akcia == NALEZ:
        druhy = [Tx(DRUHY[k][1]) for k in _pole(d, "druh").split(",") if k in DRUHY]
        out.update(typ="nalez", zachytene=", ".join(druhy) or Tx("podozrivý obsah"),
                   vysledok=(Tx("príloha ostala uložená, AI ju nedostala") if _pole(d, "druh") == "typ-prilohy"
                             else Tx("príloha spracovaná s upozornením v odpovedi AI")) if kanal == "priloha" else Tx("správa uložená bez zmeny, zásah zaznamenaný"))
        if kanal == "tg" and _pole(d, "druh") in ("iny-klient", "typ-prilohy"):   # krok 7: kanál osobného bota vo v6
            out["vysledok"] = (Tx("kanál osobného bota pozastavený, správca upozornený") if _pole(d, "druh") == "iny-klient"
                               else Tx("príloha sa neprevzala, správa uložená s poznámkou"))
    elif akcia == "auto_draft":
        if _pole(d, "podvrh") == "1":
            out.update(typ="auto", zachytene=Tx("vzor podvrhnutého pokynu v správe pri automatickej odpovedi"),
                       vysledok=Tx("text AI sa neodoslal; pripravená opatrná odpoveď a otázka správcovi"))
        else:
            out.update(typ="auto", zachytene=Tx("požiadavka na zásah do systému"), vysledok=Tx("pripravená pevná odpoveď; rozhoduje správca"))
    else:   # comm_deny — dôvod píše poistka (nie osoba)
        m = re.search(r"(?:^| )dovod=(.*)$", d)
        out.update(typ="poistka", zachytene=Tx("odoslanie mimo povolení") + (f": {m.group(1).strip()}" if m and m.group(1).strip() not in ("", "-") else ""),
                   vysledok=Tx("správa neodišla"))
    return out


def zasahy(conn, user_id, limit=50):
    """Posledné zásahy (najnovšie prvé): nálezy štítu, automatické odpovede s podvrhom / požiadavkou na systém, zamietnutia poistky."""
    from src.modules import comm_firewall
    n = max(1, min(int(limit), ZASAHY_MAX))
    rows = conn.execute(
        "SELECT id, ts, action, target, detail FROM audit_log WHERE user_id=? AND (action=? OR action=? "
        "OR (action='auto_draft' AND (detail LIKE '% podvrh=1 %' OR detail LIKE '% typ=system %'))) ORDER BY id DESC LIMIT ?",
        (int(user_id), NALEZ, comm_firewall.DENY, n)).fetchall()
    return [_zasah(r) for r in rows]
