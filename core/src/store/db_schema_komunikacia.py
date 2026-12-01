"""K0 modul KOMUNIKÁCIA (12. 11. 2026, plans/plan-modul-komunikacia-v1 + v2, súhlas usera TG) — schéma + seedy.

Jedna entita OSOBA (registrovaná = má účet v `users`, neregistrovaná = len kanály + profil odpovedí), kanály (e-mail, Telegram),
oprávnenia per osoba, prístup rolí k modulom a profily odpovedí (charaktery, súbory data/charaktery/<id>.md).
Všetko add-only a idempotentné (CREATE TABLE IF NOT EXISTS + INSERT OR IGNORE); existujúce tabuľky sa NEMENIA — `cases.auto`,
`notify.telegram_chat_id` a `case_parties` ostávajú ako kompatibilná vrstva (migrácia src/modules/komunikacia_migracia.py).
Volá sa z db.init_db(); testy volajú ensure(conn) nad dočasnou DB.
"""
import os

from src.store.db import BASE_DIR, _now
from src.i18n import Txi, Tx_

STAVY = ("registrovany", "neregistrovany")
ROLY = ("admin", "interny", "uctovnik", "zakaznik", "ziak", "partner", "kontakt", "neregistrovany")
KANALY = ("email", "tg")
ZDROJE = ("migracia", "tg", "ucet", "rucne")
# moduly pre maticu rola × modul (sekcia Moduly / src/mods + pripady, dokumenty, nakupy — plán v1 §2, zadanie K0 bod 1)
MODULY = ("automatizacia", "ekonomika", "hlas", "msg", "recenzie", "webshop", "pripady", "dokumenty", "nakupy")
CHARAKTERY_DIR = os.path.join("data", "charaktery")
TYPY_PRILOH = ("obrazok", "dokument", "video", "zvuk", "ostatne")   # Komunikácia v2 krok 4: typy príloh (tabuľka osoba_prilohy)
SMERY = ("von", "dnu")                                              # von = AI → osoba, dnu = osoba → my
# Komunikácia v2 krok 5: stupne „čo AI smie pre osobu robiť“ (stĺpec osoby.stupen; NULL = predvolené podľa účtu a modulov — komunikacia.stupen_osoby)
STUPNE = (1, 2, 3)
STUPNE_NAZVY = {1: Tx_("Len rozhovor"), 2: Tx_("Rozhovor a čítanie"), 3: Tx_("Rozhovor, čítanie a zápis")}
# Komunikácia v2 krok 6: nastavenia prenesené z mosta (stĺpce osoby; NULL = správanie ako pred krokom 6): cieľ rozhovoru (vnútorný), oneskorenie
# návrhu odpovede v sekundách, počet výmen histórie v prompte, limit automatických odpovedí za hodinu
STLPCE_K06 = (("ciel", "TEXT"), ("oneskorenie_s", "INTEGER"), ("kontext_n", "INTEGER"), ("limit_hod", "INTEGER"))
# Komunikácia v2 krok 8b: skupina má vlastné pravidlá podobné osobe (stĺpce kanal_skupiny; NULL = predvolené — src/modules/skupiny.py);
# sukromne = 1: pravidlá skupiny platia aj pre súkromný chat člena s botom skupiny
STLPCE_K08B = (("profil", "TEXT"), ("model", "TEXT"), ("stupen", "INTEGER"), ("limit_den", "INTEGER"), ("limit_hod", "INTEGER"),
               ("oneskorenie_s", "INTEGER"), ("kontext_n", "INTEGER"), ("ciel", "TEXT"), ("sukromne", "INTEGER NOT NULL DEFAULT 0"),
               ("prijem", "INTEGER"), ("odoslanie", "INTEGER"), ("media_prijem", "INTEGER"), ("media_odoslanie", "INTEGER"))

SCHEMA_KOMUNIKACIA = """
CREATE TABLE IF NOT EXISTS osoby (                 -- K0: jedna entita OSOBA (registrovaná / neregistrovaná)
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL DEFAULT 1,            -- vlastník evidencie (admin služby)
    meno TEXT NOT NULL,
    stav TEXT NOT NULL CHECK (stav IN ('registrovany', 'neregistrovany')),
    rola TEXT NOT NULL,                            -- admin|interny|uctovnik|zakaznik|ziak|partner|kontakt|neregistrovany
    ucet_user_id INTEGER,                          -- users.id (len registrovaný)
    auto INTEGER NOT NULL DEFAULT 0,               -- 1 = skupina AUTO firewallu (AI smie odpovedať sama)
    charakter TEXT,                                -- charaktery.id; NULL = predvoľba podľa roly
    model TEXT,                                    -- fable|opus|sonnet|haiku; NULL = model centrály
    limit_den INTEGER,                             -- denný limit automatických odpovedí; NULL = strop skupiny AUTO
    telefon TEXT, adresa1 TEXT, adresa2 TEXT, poznamka TEXT,
    aktivny INTEGER NOT NULL DEFAULT 1,
    zdroj TEXT NOT NULL DEFAULT 'rucne',           -- migracia|tg|ucet|rucne
    created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_osoby_ucet ON osoby(ucet_user_id);
CREATE INDEX IF NOT EXISTS idx_osoby_auto ON osoby(user_id, auto);

CREATE TABLE IF NOT EXISTS osoba_kanaly (          -- kanály osoby: e-mail adresa | Telegram chat_id (bez limitu počtu)
    osoba_id TEXT NOT NULL,
    kanal TEXT NOT NULL CHECK (kanal IN ('email', 'tg')),
    hodnota TEXT NOT NULL,                         -- adresa (lower) | chat_id ako text
    primarny INTEGER NOT NULL DEFAULT 0,
    zdroj TEXT NOT NULL DEFAULT 'rucne',           -- ucet|rucne|migracia|tg
    overene_ts TEXT,
    UNIQUE (kanal, hodnota)
);
CREATE INDEX IF NOT EXISTS idx_osoba_kanaly_osoba ON osoba_kanaly(osoba_id);

CREATE TABLE IF NOT EXISTS osoba_opravnenia (      -- prepínače per osoba (predvoľby podľa roly: OPRAVNENIA_PREDVOLBY)
    osoba_id TEXT PRIMARY KEY,
    prijem INTEGER NOT NULL DEFAULT 1,             -- správy sa archivujú do prípadu
    odoslanie INTEGER NOT NULL DEFAULT 1,          -- AI smie odpovedať
    media_prijem INTEGER NOT NULL DEFAULT 1,
    media_odoslanie INTEGER NOT NULL DEFAULT 0,
    eskalacia INTEGER NOT NULL DEFAULT 1,
    kopia_adminovi INTEGER NOT NULL DEFAULT 1,     -- most chat_copy_owner
    memo INTEGER NOT NULL DEFAULT 1,               -- most chat_memo
    digest INTEGER NOT NULL DEFAULT 0,             -- most chat_digest
    ticho_od TEXT, ticho_do TEXT                   -- tiché hodiny HH:MM (most tg_quiet)
);

CREATE TABLE IF NOT EXISTS rola_pristup (          -- matica rola × modul (prístup k obsahu modulu v odpovediach AI)
    rola TEXT NOT NULL,
    modul TEXT NOT NULL,
    povolene INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (rola, modul)
);

CREATE TABLE IF NOT EXISTS charaktery (            -- profily odpovedí (systémová rola pre AI); text v súbore data/charaktery/<id>.md
    id TEXT PRIMARY KEY,
    nazov TEXT NOT NULL,
    popis_kratky TEXT,
    pre_stav TEXT NOT NULL DEFAULT 'oba',          -- registrovany|neregistrovany|oba
    predvolena_pre_rolu TEXT,                      -- CSV rolí, pre ktoré je profil predvolený (NULL = žiadna)
    subor TEXT NOT NULL,                           -- relatívna cesta k .md
    odoslanie_zakazane INTEGER NOT NULL DEFAULT 0  -- 1 = žiadna odpoveď (spamer, atacker) — len log + upozornenie
);

CREATE TABLE IF NOT EXISTS osoba_profily (         -- viac profilov na osobu (18. 11. 2026): ĎALŠIE profily popri hlavnom (osoby.charakter sa nemení)
    osoba_id TEXT NOT NULL,
    charakter_id TEXT NOT NULL,                    -- charaktery.id; nikdy rovnaký ako hlavný profil osoby, nikdy profil so zákazom odpovede
    poradie INTEGER NOT NULL DEFAULT 1,            -- 1 | 2 (najviac 2 ďalšie profily — src/modules/komunikacia_profily.py)
    PRIMARY KEY (osoba_id, charakter_id)
);

CREATE TABLE IF NOT EXISTS auto_navrhy (           -- Komunikácia v2 krok 1 (16. 11. 2026): návrhy automatických odpovedí z AI motora BEZ nástrojov
    id TEXT PRIMARY KEY,                           -- token návrhu (akcie auto_draft → auto_send; src/modules/auto_odpoved.py)
    user_id INTEGER NOT NULL DEFAULT 1,
    case_id TEXT NOT NULL,
    osoba_id TEXT,
    kanal TEXT NOT NULL,                           -- email | tg | chat
    ref TEXT,                                      -- rowid mailu | id prípadu (tg) | id vlákna (chat)
    typ TEXT NOT NULL,                             -- odpoved | eskalacia | system | podklad | ticho
    text TEXT, podpis TEXT, dotaz TEXT, dovod TEXT, podklad TEXT,
    podvrh TEXT,                                   -- JSON zoznam nálezov detektora podvrhu ([] = nič)
    istota REAL,
    model TEXT,                                    -- model, ktorým motor návrh napísal
    vytvorene TEXT NOT NULL,
    stav TEXT NOT NULL DEFAULT 'novy',             -- novy | odoslany
    odoslane TEXT, odoslane_ref TEXT
);
CREATE INDEX IF NOT EXISTS idx_auto_navrhy_case ON auto_navrhy(user_id, case_id, vytvorene);

CREATE TABLE IF NOT EXISTS osoba_prilohy (         -- Komunikácia v2 krok 4 (16. 11. 2026): prílohy podľa typu a smeru (src/modules/prilohy_typy.py)
    osoba_id TEXT NOT NULL,
    typ TEXT NOT NULL,                             -- obrazok | dokument | video | zvuk | ostatne (TYPY_PRILOH)
    smer TEXT NOT NULL CHECK (smer IN ('von', 'dnu')),   -- von = AI → osoba, dnu = osoba → my
    povolene INTEGER NOT NULL,
    max_mb INTEGER,                                -- najväčšia veľkosť jednej prílohy (len smer von); NULL = predvolená
    PRIMARY KEY (osoba_id, typ, smer)              -- chýbajúci riadok = predvolená hodnota (prilohy_typy.predvolene)
);

CREATE TABLE IF NOT EXISTS kanal_skupiny (         -- Komunikácia v2 krok 8 (16. 11. 2026): povolenia Komunikácie pre Telegram skupinu (src/modules/kanaly.py)
    chat_id TEXT PRIMARY KEY,                      -- číslo chatu skupiny (kľúč v configs/groups.json bota)
    bot TEXT NOT NULL,                             -- ktorý bot skupinu obsluhuje (bat_bot)
    nazov TEXT,
    povolene INTEGER NOT NULL DEFAULT 1,
    prilohy_von TEXT,                              -- krok 8: CSV typov; od kroku 8b sa NEPOUŽÍVA (hodnota sa pri štarte prenesie do skupina_prilohy)
    poznamka TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS skupina_clenovia (      -- krok 8: osoby priradené k skupine (zoznam členov sa z Telegramu nečíta — vedie ho správca)
    chat_id TEXT NOT NULL,
    osoba_id TEXT NOT NULL,
    rola TEXT,                                     -- rola v skupine, voľný text
    poznamka TEXT,
    created_at TEXT,
    PRIMARY KEY (chat_id, osoba_id)
);

CREATE TABLE IF NOT EXISTS skupina_prilohy (       -- Komunikácia v2 krok 8b (16. 11. 2026): prílohy skupiny podľa typu a smeru (src/modules/skupiny.py)
    chat_id TEXT NOT NULL,
    typ TEXT NOT NULL,                             -- TYPY_PRILOH — rovnaké typy, smery a predvolené hodnoty ako osoba_prilohy
    smer TEXT NOT NULL CHECK (smer IN ('von', 'dnu')),
    povolene INTEGER NOT NULL,
    max_mb INTEGER,                                -- najväčšia veľkosť jednej prílohy (len smer von); NULL = predvolená
    PRIMARY KEY (chat_id, typ, smer)               -- chýbajúci riadok = predvolená hodnota (prilohy_typy.predvolene)
);

CREATE TABLE IF NOT EXISTS tg_neznami (            -- Komunikácia v2 krok 7 (16. 11. 2026): neznáme chaty osobného bota (src/modules/tg_kanal_prijem.py)
    chat_id INTEGER PRIMARY KEY,                   -- TEXT SPRÁV SA NEUKLADÁ — len kto písal a koľkokrát
    meno TEXT,                                     -- meno z Telegramu (alebo meno osoby bez prípadu / s vypnutým príjmom)
    prva TEXT NOT NULL,
    posledna TEXT NOT NULL,
    pocet INTEGER NOT NULL DEFAULT 0,
    upozornene TEXT                                -- čas posledného upozornenia správcovi (najviac raz za 24 h na chat)
);
"""

# ── predvoľby ────────────────────────────────────────────────────────────────
# oprávnenia podľa roly (zadanie K0 bod 1): neregistrovaný bez odoslania, kým nemá auto
OPRAVNENIA_ZAKLAD = {"prijem": 1, "odoslanie": 1, "media_prijem": 1, "media_odoslanie": 0, "eskalacia": 1,
                     "kopia_adminovi": 1, "memo": 1, "digest": 0}
OPRAVNENIA_PREDVOLBY = {
    "admin": {**OPRAVNENIA_ZAKLAD, "kopia_adminovi": 0, "eskalacia": 0},
    "interny": dict(OPRAVNENIA_ZAKLAD),
    "uctovnik": dict(OPRAVNENIA_ZAKLAD),
    "zakaznik": dict(OPRAVNENIA_ZAKLAD),
    "ziak": {**OPRAVNENIA_ZAKLAD, "digest": 1},
    "partner": dict(OPRAVNENIA_ZAKLAD),
    "kontakt": dict(OPRAVNENIA_ZAKLAD),
    "neregistrovany": {**OPRAVNENIA_ZAKLAD, "odoslanie": 0, "memo": 0},
}

# rola × modul — explicitné pravidlá (plán v1 Q5, user „áno"): ekonomika = uctovnik+admin, webshop = admin+interny, nakupy = admin;
# admin má všetko; neregistrovany nič. Ostatné kombinácie dopĺňa migrácia podľa SÚČASNÉHO pridelenia modulov (user_modules) a potom 0.
ROLA_PRISTUP_PRAVIDLA = (
    [("admin", m, 1) for m in MODULY]
    + [("neregistrovany", m, 0) for m in MODULY]
    + [(r, "ekonomika", 1 if r in ("admin", "uctovnik") else 0) for r in ROLY]
    + [(r, "webshop", 1 if r in ("admin", "interny") else 0) for r in ROLY]
    + [(r, "nakupy", 1 if r == "admin" else 0) for r in ROLY]
)

# charaktery: (id, nazov, popis_kratky, pre_stav, predvolena_pre_rolu CSV|None, odoslanie_zakazane)
CHARAKTERY_SEED = (
    # 7 prevzatých z mosta (telegram-business-most/most/roles/*.md, obsah 1:1)
    ("monk", Tx_("Monk (detektív)"), Tx_("Hra: AI v roli detektíva Adriana Monka; nič reálne o správcovi, reálne veci eskaluje."), "oba", None, 0),
    ("ziak-9", Tx_("Darko – učiteľský pomocník (9. ročník)"), Tx_("Učenie: príprava na Testovanie 9 a prijímačky, trpezlivý pomocník s pamäťou."), "oba", "ziak", 0),
    ("asistent", Tx_("Asistent správcu"), Tx_("Vecný, krátky, zdvorilý asistent; peniaze, zmluvy, reklamácie a súkromie odovzdáva správcovi."), "oba",
     "admin,interny,zakaznik,partner,kontakt", 0),
    ("menu", Tx_("Menu – uvítanie a ponuka režimov"), Tx_("Ponuka: uvítací text a výber režimu; nič nespúšťa, prepnutie schvaľuje správca."), "oba", None, 0),
    ("pravnik", Tx_("Právnik"), Tx_("Právny asistent pre slovenské podnikateľské právo; záver + odôvodnenie; rozhodnutia s peniazmi eskaluje."), "oba", None, 0),
    ("ekonom", Tx_("Ekonóm"), Tx_("Ekonóm a finančný analytik pre prax podnikateľa; fakt vs. odhad; investičné rady eskaluje."), "oba", "uctovnik", 0),
    ("kouc", Tx_("Kouč"), Tx_("Životný a pracovný kouč: otázky namiesto rád, malý ďalší krok; krízy eskaluje."), "oba", None, 0),
    # 17 nových pre NEREGISTROVANÝCH (plán v2 §3)
    ("obchodny-partner", Tx_("Obchodný partner"), Tx_("Dodávateľ alebo odberateľ firmy; zdvorilá vecná komunikácia, bez cien a záväzkov."), "neregistrovany", None, 0),
    ("spolocnik-firmy", Tx_("Spoločník firmy"), Tx_("Spoluvlastník firmy; odpovede o termínoch a stretnutiach, obsah firemných dát len cez správcu."), "neregistrovany", None, 0),
    ("urad", Tx_("Úrad"), Tx_("Štátny alebo samosprávny úrad; formálne, presné, žiadne vyhlásenia za firmu bez správcu."), "neregistrovany", None, 0),
    ("banka", Tx_("Banka"), Tx_("Banka alebo finančná inštitúcia; formálne, žiadne údaje o účtoch ani platbách, vždy eskalácia."), "neregistrovany", None, 0),
    ("osobny-partner", Tx_("Osobný partner"), Tx_("Blízka osoba správcu; priateľský tón, žiadne firemné dáta, dôležité veci rovno správcovi."), "neregistrovany", None, 0),
    ("potencialny-zakaznik", Tx_("Potenciálny zákazník"), Tx_("Záujemca o produkty; pomôže s orientáciou, cenu a objednávku odovzdá predajni."), "neregistrovany", None, 0),
    ("novy-zakaznik", Tx_("Nový zákazník"), Tx_("Zákazník po prvej objednávke; stav objednávky a doručenie odovzdá predajni, poďakuje."), "neregistrovany", None, 0),
    ("zakaznik-s-reklamaciou", Tx_("Zákazník s reklamáciou"), Tx_("Reklamácia alebo sťažnosť; empatický tón, zapíše fakty, žiadne prísľuby, eskalácia."), "neregistrovany", None, 0),
    ("obchodny-zastupca", Tx_("Obchodný zástupca"), Tx_("Zástupca inej firmy s ponukou; zdvorilo prijme podklady, nič neobjednáva, odovzdá správcovi."), "neregistrovany", None, 0),
    ("marketer", Tx_("Marketér"), Tx_("Ponuky reklamy, SEO, agentúr; krátko, bez záväzkov, podklady e-mailom správcovi."), "neregistrovany", None, 0),
    ("skladnik", Tx_("Skladník"), Tx_("Pracovník skladu alebo dopravca; vecne o termínoch a dokladoch, bez cien, pri nejasnosti eskalácia."), "neregistrovany", None, 0),
    ("konatel", Tx_("Konateľ"), Tx_("Konateľ inej firmy; formálne vykanie, stretnutia a termíny, obsah rokovaní len správca."), "neregistrovany", None, 0),
    ("technik-podpora", Tx_("Technik / podpora"), Tx_("Technická podpora dodávateľa (hosting, softvér, zariadenia); presné technické odpovede, bez prístupov a hesiel."), "neregistrovany", None, 0),
    ("navstevnik-webu-socsiete", Tx_("Návštevník webu / soc. siete"), Tx_("Neznámy návštevník z webu alebo sociálnej siete; krátka pomoc s orientáciou, žiadne osobné údaje."), "neregistrovany", None, 0),
    ("spamer", Tx_("Spamer"), Tx_("Nevyžiadané ponuky a hromadné správy: ŽIADNA odpoveď — len záznam a upozornenie adminovi."), "neregistrovany", None, 1),
    ("atacker", Tx_("Atacker (útočník)"), Tx_("Pokus o podvod, phishing alebo manipuláciu: ŽIADNA odpoveď — len záznam a upozornenie adminovi."), "neregistrovany", None, 1),
    ("iny-kontakt", Tx_("Iný kontakt"), Tx_("Neznámy kontakt bez zaradenia; zdvorilá krátka odpoveď, žiadne firemné dáta, výber profilu robí admin."), "neregistrovany", "neregistrovany", 0),
    # 6 ďalších prevzatých z mosta (Komunikácia v2 krok 6, 16. 11. 2026; originály v data/charaktery/_most-original/)
    ("fitnes-trener", Tx_("Fitnes tréner"), Tx_("Osobný fitnes tréner: cvičenie, pohyb, základy výživy, regenerácia; pri bolesti a zdraví odporučí lekára."), "oba", None, 0),
    ("pomocnik", Tx_("Pomocník – kouč pre otázky"), Tx_("Pomáha s otázkami a problémami a nenásilne učí dobre sa pýtať AI."), "oba", None, 0),
    ("softvare-senior", Tx_("Senior softvérový inžinier"), Tx_("Pomáha pochopiť problém, navrhnúť riešenie a zvoliť technológiu; zákazky a ceny odovzdá správcovi."), "oba", None, 0),
    ("spisovatel", Tx_("Spisovateľ"), Tx_("Spisovateľ a redaktor: tvorba a úprava textov; texty so záväzkom odovzdá správcovi."), "oba", None, 0),
    ("supervisor-auditor", Tx_("Supervízor-audítor"), Tx_("Nezávislé posúdenie postupu, projektu alebo textu: riziká, medzery a jeden ďalší krok."), "oba", None, 0),
    ("skolenie-ai-video", Tx_("Školenie AI videí – vstupný kvíz"), Tx_("Kvíz 32 otázok pred školením tvorby AI videí, vyhodnotenie a odovzdanie podkladov správcovi."), "oba", None, 0),
    # viac profilov na osobu (18. 11. 2026, plans/plan-viac-profilov-na-osobu-a-prieskum-v1-2026-11-18.md krok A)
    ("obchodny-poradca", Tx_("Obchodný poradca – prieskum trhu"), Tx_("Overenie nápadu alebo služby: dopyt, konkurencia a ceny, komu a ako predávať; nič nezverejňuje, právne kroky odporučí overiť."), "oba", None, 0),
)

# rola → predvolený charakter (z CHARAKTERY_SEED.predvolena_pre_rolu; zadanie K0 bod 2)
ROLA_CHARAKTER = {}
for _c in CHARAKTERY_SEED:
    for _r in (_c[4] or "").split(","):
        if _r.strip():
            ROLA_CHARAKTER[_r.strip()] = _c[0]


def charakter_path(cid):
    return os.path.join(BASE_DIR, CHARAKTERY_DIR, f"{cid}.md")


def seed_charaktery(conn):
    """Idempotentný seed profilov z CHARAKTERY_SEED (24 + 6 z kroku 6 + 1 z 18. 11. 2026; INSERT OR IGNORE — upravené riadky sa nemenia). → {"vlozene": n, "chybaju_subory": [...]}."""
    n, missing = 0, []
    for cid, nazov, popis, pre_stav, pre_rolu, zakaz in CHARAKTERY_SEED:
        n += conn.execute(
            "INSERT OR IGNORE INTO charaktery(id, nazov, popis_kratky, pre_stav, predvolena_pre_rolu, subor, odoslanie_zakazane) VALUES (?,?,?,?,?,?,?)",
            (cid, Txi(nazov), Txi(popis), pre_stav, pre_rolu, f"{CHARAKTERY_DIR}/{cid}.md", int(zakaz))).rowcount     # prvotné naplnenie v jazyku inštalácie (krok 4d)
        if not os.path.isfile(charakter_path(cid)):
            missing.append(cid)
    return {"vlozene": n, "chybaju_subory": missing}


def ensure(conn):
    """Tabuľky + seedy (idempotentné). Vracia {"charaktery": n, "rola_pristup": 0, "chybaju_subory": [...]}. Commit robí volajúci (init_db).
    23. 11. 2026: do starej tabuľky rola_pristup sa už nič nezapisuje (tabuľka v DB ostáva); kľúč "rola_pristup" ostáva kvôli volajúcim, vždy 0."""
    conn.executescript(SCHEMA_KOMUNIKACIA)
    if "stupen" not in {r[1] for r in conn.execute("PRAGMA table_info(osoby)")}:   # krok 5 (16. 11. 2026): add-only, idempotentne (vzor messages_tg.ensure)
        conn.execute("ALTER TABLE osoby ADD COLUMN stupen INTEGER")
    for stlpec, typ in STLPCE_K06:   # krok 6 (16. 11. 2026): nastavenia prenesené z mosta — add-only, idempotentne
        if stlpec not in {r[1] for r in conn.execute("PRAGMA table_info(osoby)")}:
            conn.execute(f"ALTER TABLE osoby ADD COLUMN {stlpec} {typ}")
    if "hlas" not in {r[1] for r in conn.execute("PRAGMA table_info(osoby)")}:   # hlas odpovedí podľa osoby (19. 11. 2026, src/modules/hlas_hlasy.py); NULL = predvolený hlas inštalácie
        conn.execute("ALTER TABLE osoby ADD COLUMN hlas TEXT")
    # 1. 12. 2026 (plans/plan-auto-eskalacia-pracu-preberie-centrala-v1-2026-12-01.md): osoby.praca_centraly = 1 → vec, ktorú by automat posunul
    # správcovi, preberá centrála (NULL / 0 = ako doteraz); auto_navrhy.praca_centraly = 1 → tento návrh typu eskalacia je práca pre centrálu
    for tabulka in ("osoby", "auto_navrhy"):
        if "praca_centraly" not in {r[1] for r in conn.execute(f"PRAGMA table_info({tabulka})")}:
            conn.execute(f"ALTER TABLE {tabulka} ADD COLUMN praca_centraly INTEGER")
    for stlpec, typ in STLPCE_K08B:   # krok 8b (16. 11. 2026): vlastné pravidlá skupiny — add-only, idempotentne
        if stlpec not in {r[1] for r in conn.execute("PRAGMA table_info(kanal_skupiny)")}:
            conn.execute(f"ALTER TABLE kanal_skupiny ADD COLUMN {stlpec} {typ}")
    # krok 8b: jednorazový prenos kanal_skupiny.prilohy_von (krok 8) → skupina_prilohy; skupina, ktorá už má riadky smeru von, sa nemení
    for r in conn.execute("SELECT chat_id, prilohy_von FROM kanal_skupiny WHERE prilohy_von IS NOT NULL AND chat_id NOT IN "
                          "(SELECT chat_id FROM skupina_prilohy WHERE smer='von')").fetchall():
        for t in TYPY_PRILOH:
            conn.execute("INSERT OR IGNORE INTO skupina_prilohy(chat_id, typ, smer, povolene, max_mb) VALUES (?,?,'von',?,NULL)",
                         (r[0], t, 1 if t in r[1].split(",") else 0))
    ch = seed_charaktery(conn)
    conn.commit()
    return {"charaktery": ch["vlozene"], "rola_pristup": 0, "chybaju_subory": ch["chybaju_subory"], "ts": _now()}
