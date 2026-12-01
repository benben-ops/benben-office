"""SQLite store — schéma + prístup. Multi-user ready (user_id stĺpce).

Kľúč emailu = RFC822 Message-ID (stabilný naprieč IMAP UID-mi).
Žiadna závislosť na Google ani na starých projektoch.
"""
import json
import logging
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from src.i18n import Tx_

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _now():
    return datetime.now(timezone.utc).isoformat()


def load_settings():
    cesta = os.path.join(BASE_DIR, "config", "settings.json")
    if not os.path.isfile(cesta) and "unittest" in sys.modules:
        # P1c (17. 11. 2026): testy v čerstvej kópii bez nastavení inštalácie bežia nad vzorom; služba bez settings.json ďalej skončí chybou
        cesta = os.path.join(BASE_DIR, "config", "settings.example.json")
    with open(cesta) as f:
        return json.load(f)


def db_path():
    """Cesta k DB. Env V6_DB_PATH má prednosť (testy / paralelný server nad kópiou DB)."""
    p = os.environ.get("V6_DB_PATH") or load_settings().get("db_path", "data/emailtasks.db")
    return p if os.path.isabs(p) else os.path.join(BASE_DIR, p)


def get_conn():
    path = db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _ensure_wal(conn, path)
    return conn


def _ensure_wal(conn, path):
    """V6 F5: PRAGMA journal_mode=WAL — perzistentné v súbore DB, idempotentné (ďalšie volania
    už len vrátia "wal"). Prvé prepnutie potrebuje exkluzívny prístup; ak PRAGMA vráti iný režim
    alebo zlyhá (zámok iného procesu, RO médium), LEN zaloguj a pokračuj — nikdy nepadaj."""
    try:
        mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        if str(mode).lower() != "wal":
            logging.getLogger("emailtasks.db").warning(
                "PRAGMA journal_mode=WAL nezabralo (ostáva %s) na %s", mode, path)
    except sqlite3.Error as e:
        logging.getLogger("emailtasks.db").warning("PRAGMA journal_mode=WAL zlyhalo na %s: %s", path, e)


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT,
    email TEXT UNIQUE,
    pw_hash TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    user_id INTEGER,
    email TEXT,
    kind TEXT,
    imap_host TEXT, imap_port INTEGER,
    smtp_host TEXT, smtp_port INTEGER,
    secret_ref TEXT,
    capabilities TEXT,
    last_uid INTEGER DEFAULT 0,         -- inkrementálny sync: najvyšší spracovaný UID
    uidvalidity INTEGER,               -- IMAP UIDVALIDITY (zmena → reset last_uid)
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS emails (
    id TEXT,                             -- RFC822 Message-ID (PK je (user_id, id) — multi-user izolácia)
    user_id INTEGER,
    account_id TEXT,
    thread_ref TEXT,                     -- In-Reply-To / References root
    from_addr TEXT, from_name TEXT, domain TEXT,
    to_addr TEXT,
    subject TEXT, date TEXT, ts INTEGER,
    snippet TEXT, body TEXT,
    folder TEXT, flags TEXT, raw_uid INTEGER,
    unread INTEGER DEFAULT 1,
    ai_category TEXT, ai_verdict TEXT, ai_kind TEXT,
    ai_confidence REAL, ai_analysis TEXT, ai_done INTEGER DEFAULT 0,
    body_fetched INTEGER DEFAULT 0,    -- 0=len metadáta (telo lazy), 1=telo stiahnuté
    attachment_count INTEGER DEFAULT 0,
    attachments_fetched INTEGER DEFAULT 0,
    has_attachment INTEGER DEFAULT 0,
    synced_at TEXT,
    PRIMARY KEY (user_id, id)          -- dvaja užívatelia môžu mať ten istý Message-ID nezávisle
);
CREATE INDEX IF NOT EXISTS idx_emails_account ON emails(account_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_emails_ai ON emails(ai_done);

CREATE TABLE IF NOT EXISTS email_locations (  -- fyzické kópie mailu per účet (catch-all doručuje 1 mail do N schránok)
    user_id INTEGER,
    email_id TEXT,                       -- emails.id (Message-ID)
    account_id TEXT,
    raw_uid INTEGER,
    PRIMARY KEY (user_id, email_id, account_id, raw_uid)  -- duplicitný Message-ID môže mať 2 uid aj v JEDNEJ schránke
);
CREATE INDEX IF NOT EXISTS idx_locations_account ON email_locations(account_id, raw_uid);

CREATE TABLE IF NOT EXISTS decisions (
    id TEXT PRIMARY KEY,
    user_id INTEGER,
    email_id TEXT,
    type TEXT,
    state TEXT DEFAULT 'pending',        -- pending | executed | failed
    payload TEXT,
    recorded_at TEXT, executed_at TEXT, result TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    user_id INTEGER,
    title TEXT, notes TEXT,
    due TEXT, status TEXT DEFAULT 'open', priority TEXT,
    linked_email_id TEXT,
    shared_with TEXT,
    source TEXT,                         -- manual | ai
    created_at TEXT, updated_at TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    user_id INTEGER,
    summary TEXT, start TEXT, end TEXT,
    location TEXT, attendees TEXT, notes TEXT,
    linked_email_id TEXT,
    ical_uid TEXT,
    source TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS learning (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    pattern_key TEXT, pattern_val TEXT,
    confidence REAL, source TEXT,
    updated_at TEXT,
    UNIQUE(user_id, pattern_key)
);

CREATE TABLE IF NOT EXISTS mail_chats (
    id TEXT PRIMARY KEY,
    user_id INTEGER,
    email_id TEXT,                       -- RFC822 Message-ID (emails.id) — chat scoped na konkrétny mail
    role TEXT,                           -- 'user' | 'assistant'
    text TEXT,
    ts TEXT
);
CREATE INDEX IF NOT EXISTS idx_mail_chats ON mail_chats(user_id, email_id, ts);

CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    user_id INTEGER,
    thread_id TEXT,                      -- konverzačné vlákno orchestrátora (default 'main')
    role TEXT,                           -- 'user' | 'assistant'
    text TEXT,
    ts TEXT
);
CREATE INDEX IF NOT EXISTS idx_chats ON chats(user_id, thread_id, ts);

CREATE TABLE IF NOT EXISTS chat_proposals (
    token TEXT PRIMARY KEY,              -- navrhnutá WRITE akcia orchestrátora, čaká na potvrdenie
    user_id INTEGER,
    name TEXT,
    args TEXT,                           -- JSON
    ts TEXT
);
CREATE INDEX IF NOT EXISTS idx_chat_proposals ON chat_proposals(user_id, ts);

CREATE TABLE IF NOT EXISTS settings (
    user_id INTEGER,
    key TEXT,
    value TEXT,
    updated_at TEXT,
    PRIMARY KEY (user_id, key)
);

CREATE TABLE IF NOT EXISTS cases (
    id TEXT,                             -- case key = doména (PK je (user_id, id) — multi-user izolácia)
    user_id INTEGER DEFAULT 1,
    kind TEXT DEFAULT 'domain',          -- domain | (neskôr thread)
    title TEXT,
    watched INTEGER DEFAULT 0,           -- 1 = sledované (hore, AI auto-analýza)
    blocked INTEGER DEFAULT 0,           -- 1 = vylúčené z navrhovania prípadov
    state TEXT,                          -- snapshot: resolved|action_pending|task_active|awaiting_reply|info
    resolved_at TEXT,
    last_ai_at TEXT, last_ai_result TEXT, -- JSON: summary + recommendation + per-message verdikty
    last_analyzed_ts INTEGER,            -- watermark: ts najnovšej správy v poslednom AI rozbore
    analyzed_count INTEGER DEFAULT 0,    -- koľko správ už bolo zahrnutých do rozboru
    analyzing INTEGER DEFAULT 0,         -- 1 = práve prebieha AI rozbor (status na dlaždici)
    notes TEXT,
    created_at TEXT, updated_at TEXT,
    PRIMARY KEY (user_id, id)            -- dvaja užívatelia môžu nezávisle sledovať tú istú doménu
);

CREATE TABLE IF NOT EXISTS case_actions (   -- vyžadované akcie prípadu (z AI analýzy), HITL — src/modules/cases.py
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    case_id TEXT,                        -- cases.id (doména / e-mail odosielateľa)
    email_id TEXT,                       -- emails.id (Message-ID); NULL = akcia z odporúčania bez konkrétnej správy
    kind TEXT,                           -- reply | task | event | read | none
    proposed_at TEXT,
    status TEXT DEFAULT 'pending',       -- pending | accepted | done | rejected | modified
    note TEXT,
    updated_at TEXT
);
-- UNIQUE(user_id, case_id, email_id, kind): NULL email_id sa v SQLite UNIQUE nerovná → COALESCE na '' (dedup aj pre NULL)
CREATE UNIQUE INDEX IF NOT EXISTS idx_case_actions_uq ON case_actions(user_id, case_id, COALESCE(email_id,''), kind);
CREATE INDEX IF NOT EXISTS idx_case_actions_case ON case_actions(user_id, case_id, status);

CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email_id TEXT,                       -- emails.id (Message-ID)
    user_id INTEGER DEFAULT 1,
    filename TEXT,
    mime_type TEXT,
    size_bytes INTEGER,
    content_id TEXT,                     -- CID (bez <>) pre inline obrázky
    is_inline INTEGER DEFAULT 0,         -- 1 = inline (napr. obrázok v tele), 0 = bežná príloha
    file_path TEXT,                      -- relatívna cesta na disku (data/attachments/...)
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_attachments_email ON attachments(email_id);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER,
    created_at TEXT,
    expires_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

-- Modulový systém: admin definuje/povoľuje moduly, prideľuje práva užívateľom.
CREATE TABLE IF NOT EXISTS modules (
    key TEXT PRIMARY KEY,                 -- napr. 'ekonomika', 'core'
    name TEXT, description TEXT,
    enabled INTEGER DEFAULT 0,            -- 1 = admin povolil modul pre používanie
    config TEXT,                          -- JSON (prompty, nastavenia modulu)
    version TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS user_modules (
    user_id INTEGER,
    module_key TEXT,
    granted INTEGER DEFAULT 0,            -- 1 = admin pridelil modul tomuto userovi
    granted_at TEXT,
    PRIMARY KEY (user_id, module_key)
);
CREATE TABLE IF NOT EXISTS sender_rules (   -- v7 F3: naučené pravidlá per odosielateľ
    user_id INTEGER NOT NULL,
    sender_key TEXT NOT NULL,              -- 'email:adresa' | 'domain:doména'
    action TEXT NOT NULL,                  -- mark_read | archive | delete | none
    action_params TEXT,                    -- JSON (rezerva: šablóna odpovede a pod.)
    confidence REAL DEFAULT 0,
    hits INTEGER DEFAULT 0,                -- potvrdenia (user urobil navrhnuté)
    misses INTEGER DEFAULT 0,              -- zmeny (user urobil niečo iné)
    source TEXT DEFAULT 'learned',         -- learned | manual | ai
    last_used_ts INTEGER,
    updated_at INTEGER,
    PRIMARY KEY (user_id, sender_key)
);
CREATE TABLE IF NOT EXISTS reply_drafts (   -- v7 D1: AI pripravené odpovede (Navrhnuté odpovede)
    id TEXT PRIMARY KEY,                   -- uuid
    user_id INTEGER NOT NULL,
    email_id TEXT NOT NULL,                -- pôvodná správa (vlákno cez In-Reply-To)
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    attach TEXT,                           -- JSON [att_id, …] — normalizované, stiahnuté prílohy
    source TEXT NOT NULL DEFAULT 'assistant',  -- assistant | mailchat | button | autoproc
    reason TEXT,
    recipient_changed INTEGER DEFAULT 0,   -- S4: príjemca ≠ odosielateľ originálu ani user
    status TEXT DEFAULT 'draft',           -- draft | sent | dismissed
    created_ts INTEGER, sent_ts INTEGER, sent_message_id TEXT
);
CREATE TABLE IF NOT EXISTS mail_proposals ( -- v7 F3: návrh akcie per mail (confirm-first)
    user_id INTEGER NOT NULL,
    email_id TEXT NOT NULL,
    action TEXT NOT NULL,                  -- mark_read | archive | delete | none (=multi-option)
    params TEXT,
    confidence REAL DEFAULT 0,
    reason TEXT,                           -- vysvetlenie návrhu pre UI
    options TEXT,                          -- JSON multi-option pre neznámych senderov
    status TEXT DEFAULT 'pending',         -- pending | approved | changed | auto_done | dismissed
    created_ts INTEGER,
    decided_ts INTEGER,
    PRIMARY KEY (user_id, email_id)
);
"""


# Predvolená pätička oznamu robota (tg_oznam.paticka) – slovenský text je kľúč prekladu; uložená alebo vlastná veta inštalácie je údaj (krok 9 angličtiny, 24. 11. 2026).
TG_PATICKA = Tx_("ℹ️ Toto je oznam robota – na túto správu tu, prosím, neodpovedaj. Odpoveď napíš {spravcovi} do súkromného rozhovoru na Telegrame.")

# Defaulty pre app nastavenia uložené v DB tabuľke settings (nie v settings.json).
APP_DEFAULTS = {
    "sync.window_days": "90",     # rozsah prečítaného kontextu (unread sú vždy zahrnuté)
    "sent.window_days": "90",     # Odoslaná pošta (23. 10. 2026): okno syncu IMAP Sent priečinkov (src/pipeline/sync_sent.py)
    "triage.cap_per_run": "150",  # max e-mailov na jeden triage beh (runaway poistka)
    "cases.auto_analyze": "0",    # 1 = auto AI rozbor sledovaných prípadov pri novej pošte
    "cases.ai_member_cap": "30",  # strop prvej (bootstrap) AI analýzy prípadu
    "cases.ai_new_cap": "50",     # payload-safety: max nových správ na jeden inkrement
    "cases.freemail_domains": "", # ďalšie freemail domény (k zabudovaným) — pri nich = prípad podľa e-mailu
    "cases.analyze_attachments": "0",  # 1 = pri AI analýze prípadu zohľadniť aj prílohy (obrázky/dokumenty); drahšie (Read+vision)
    "cases.ai_attach_cap": "6",   # max. počet príloh poslaných AI na jednu analýzu prípadu (poistka nákladov)
    # Per-message AI chat — povolené nástroje (untrusted e-mail → konzervatívne; Bash/Write/Edit NIKDY)
    "mailchat.tool.read": "1",    # Read obmedzený na adresár príloh tohto mailu (default ON)
    "mailchat.tool.grep": "0",
    "mailchat.tool.glob": "0",
    "mailchat.tool.websearch": "0",
    "mailchat.tool.webfetch": "0",
    # v7 autoproc — návrhy akcií per mail + učenie zo sender_rules
    "autoproc.enabled": "1",      # 0 = kill-switch (žiadne nové návrhy)
    "autoproc.min_conf": "0.6",   # prah istoty pravidla/triage pre jednoznačný návrh
    # Telegram upozornenia na novú poštu v sledovaných prípadoch (src/modules/notify.py)
    "notify.enabled": "0",        # 1 = po fetch/sync poslať Telegram správu za každý sledovaný prípad s novou poštou
    "notify.telegram_chat_id": "",  # prázdne = allowFrom[0] z ~/.claude/channels/telegram/access.json (len admin)
    "notify.telegram_token_file": "~/.claude/channels/telegram/.env",  # riadok TELEGRAM_BOT_TOKEN=…
    "notify.remind_hours": "24",  # pripomienka otvorených akcií prípadu (reply/task/event) max 1× za N hodín
    "notify.include_summary": "0",  # V6 F5.6: 1 = AI súhrn v Telegram správe (default len odosielateľ/predmet/ID/úroveň)
    "notify.poll_enabled": "0",     # V6 F4: 1 = Telegram príkazy (long-poll) — len s vlastným tokenom V6
    "notify.claude_buttons": "0",   # 2026-09-23: tlačidlá „Preskúmať <prípad>" pod Telegram správou (docs/CLAUDE-SIGNAL.md)
    "reviews.enabled": "1",         # 2026-09-23 F6: pravidlo pre Google recenzie (docs/REVIEWS-RULE.md)
    "reviews.mode": "auto",         # auto = návrh odpovede odoslať hneď | propose = len Telegram návrh
    "reviews.to_addr": "",          # adresa, kam idú odpovede na recenzie — hodnota inštalácie je v config/local-defaults.json
    "reviews.cc_self": "1",         # kópia na adresu účtu, kam upozornenie prišlo
    "reviews.max_age_days": "30",
    "reviews.ai": "1",              # pri recenzii s textom skúsiť AI motor (inak šablóna)
    # F1 komunikačný firewall (11. 11. 2026, src/modules/comm_firewall.py, plans/plan-komunikacny-firewall-v1-2026-11-11.md): všetko zakázané okrem skupín
    "comm.firewall": '{"default": "deny", "log": true}',
    # členovia skupín (INTERNE, SYSTEM) a povinná kópia sú údaje inštalácie → config/local-defaults.json; tu len prázdna kostra
    "comm.groups": '{"AUTO": {"clenovia_zdroj": "cases.auto", "kanaly": ["email", "tg", "chat"], "limit_den": 40, "cc_povinne": []}, "INTERNE": {"clenovia": [], "kanaly": ["email", "tg", "chat"], "limit_den": null}, "SYSTEM": {"clenovia": [], "len_akcie": ["reviews", "mail_unread_tick", "reset_hesla", "notify_admin"]}, "JEDNORAZOVO": {"clenovia_zdroj": "comm.tickets", "limit_den": 5}}',
    "comm.tickets": "[]",           # JSON [{adresa|chat_id, platnost_do ISO, dovod, vytvoril}] — len akciou comm_ticket_set (24 h)
    # Komunikácia v2 krok 10a (16. 11. 2026, comm_firewall.posud_system): systémové správy a moduly (ranný súhrn, report zálohy, monitor…)
    "comm.system_rezim": "zapisuj",  # zapisuj = len zápis do prehľadu, nič sa nezastaví | vynucuj = zamietnuté sa neodošle (len akcia comm_system_rezim_set)
    # Overený pôvod aktéra (23. 11. 2026, src/modules/povod.py): ľudské meno aktéra bez značky pôvodu
    "comm.povod_rezim": "zapisuj",   # zapisuj = rozhodnutie ako doteraz + audit comm_povod | vynucuj = posúdi sa podľa pravidiel ako AI (len akcia comm_povod_rezim_set)
    # Komunikácia v2 krok 7 (16. 11. 2026, src/modules/tg_kanal.py): kanál osobného bota (Telegram Business) vo v6 — PREDVOLENE VYPNUTÝ;
    # zapína LEN akcia správcu tg_kanal_set. Meno bota, spojenie a pozícia nemajú predvolenú hodnotu (prázdne = kanál stojí s dôvodom).
    "tg_kanal.enabled": "0",
    "tg_kanal.token_file": "~/.config/office/osobny-bot.token",   # HARDCODED všeobecná cesta produktu (22. 11. 2026: bez mena pôvodnej inštalácie – tá má svoju cestu v config/local-defaults.json); súbor mimo repozitára (600); obsah číta len služba pri zapnutom kanáli
    # Správy › Telegram, oznam robota centrály (18. 11. 2026, src/modules/tg_cesty.py): veta pridaná na koniec každého oznamu — cesta je
    # jednosmerná, odpoveď patrí do súkromného rozhovoru so správcom. Značka {spravcovi} = meno správcu z nastavení inštalácie.
    "tg_oznam.paticka": TG_PATICKA,   # krok 9 angličtiny: predvolená veta programu – v inej než slovenskej inštalácii ju tg_cesty.paticka preloží
    "tg_kanal.suhrn_cas": "19:00",  # denný súhrn Telegram rozhovorov bez AI (src/modules/tg_suhrn.py) — ako večerný súhrn mosta
    # V6 F5b: bezpečnosť sessions a požiadaviek (src/modules/auth.py, src/api/guards.py)
    "auth.idle_hours": "24",        # session neplatná bez aktivity N hodín (last_seen)
    "auth.absolute_days": "30",     # session neplatná N dní od vytvorenia (created_at)
    "auth.session_hash": "0",       # krok B (23. 11. 2026): 1 = kľúč relácie je v tabuľke sessions len ako odtlačok SHA-256; prepína LEN scripts/relacie_odtlacky.py (najprv reštart brány a dlaždíc)
    "auth.allowed_origins": "127.0.0.1,localhost",  # CSV hostov Origin/Referer pre POST; HARDCODED len tento počítač (22. 11. 2026: bez mena pôvodnej inštalácie) – mená inštalácie sú v config/local-defaults.json
    "auth.lockout_base_sec": "30",  # lockout účtu po 5 zlyhaniach: base·2^n, strop 15 min
    "auto.overenie_odosielatela": "vynucovat",   # B1 (1. 12. 2026): vypnute | zaznam | vynucovat – režim Auto a recenzie odpovedajú len overenému odosielateľovi (src/modules/overenie_odosielatela.py); existujúca inštalácia dostane pri aktualizácii „zaznam“ (db_schema_v6.existujuca_instalacia_overenie)
    "auto.overenie_server": "",                  # B1: mená serverov (authserv-id), ktorých hlavičku s výsledkom overenia služba uzná, oddelené čiarkou; prázdne = podľa servera a domény schránky
    "auth.admin_keys": "auto.,triage.,auth.,sync.window_days,sync.core_path,report.",  # prefixy globálnych nastavení — zapisuje len admin (F1: + report.; A1 1. 12. 2026: + sync.core_path – priečinok na serveri, z ktorého sa importuje a do ktorého sa zapisuje)
    # F1 ranný súhrn (6. 11. 2026, src/modules/reports.py): jedna Telegram správa denne; kým admin nezapne report.enabled, nič sa neposiela
    "report.enabled": "0",
    "report.time": "07:00",        # lokálny čas odoslania
    "report.weekly_day": "1",      # 1 = pondelok … 7 = nedeľa: deň týždenných sekcií
    "report.posta": "daily",       # report.<modul> = off | daily | weekly
    "report.zalohy": "daily",
    "report.infra": "daily",
    # ďalšie sekcie súhrnu sú údaj inštalácie: zoznam „hlasenia.sekcie“ v config/local-defaults.json (režim report.<kluc> určuje ich „rezim“)
}


# P1b krok 2 (17. 11. 2026): nastavenia, ktorých hodnota je údaj inštalácie — tu prázdne / všeobecné, skutočné v config/local-defaults.json
APP_DEFAULTS.update({
    "ekonomika.app_dir": "",       # priečinok aplikácie modulu Ekonomika (prázdne = modul nie je pripojený)
    "admin.cc_email": "",          # kópia systémových mailov správcovi (prázdne = bez kópie)
    "msg.mail_from_email": "",     # adresa účtu, z ktorého idú systémové maily (prázdne = prvý účet správcu)
    "server.public_base": "",      # verejná adresa portálu pre odkazy v mailoch (napr. https://office.example.com); prázdne = len tento počítač
    # Názov a adresa inštalácie (18. 11. 2026, src/modules/spravca.py): texty upozornení a mailov ich berú odtiaľto, nie z kódu.
    "instalacia.nazov": "BenBen Office",   # názov produktu; ako sa inštalácia volá v textoch („Reakcia: <názov> → Správy“); inštalácia si ho mení v config/local-defaults.json
    "server.app_base": "",         # adresa TEJTO aplikácie pre odkazy v upozorneniach (Detail prípadu, Hlásenia); prázdne = server.public_base; bez oboch sa odkaz nepridá
    "server.reset_path": "/?reset=",   # cesta odkazu na nastavenie hesla (inštalácia za vlastným medzičlánkom môže mať inú)
    "ai.platba": "",               # krok S5 (19. 11. 2026): čím sa platí AI motor služby – prihlasenie | kluc (src/modules/ai_motor_platba.py); mení správca v Nastavenia › AI motor (hodnota v DB); prázdne = prihlasenie
    "ai.motor_ui": "",             # "1" = sekcia Nastavenia › AI motor (stav, prihlásenie, skúška, odhlásenie programu claude); predvolene vypnuté
    "ai.jazyk_vystupov": "",       # krok 7 angličtiny (23. 11. 2026): v akom jazyku píše AI texty pre človeka – sk | en; prázdne = jazyk inštalácie (ui.language); src/ai/jazyk_vystupov.py
    # Centrála (18. 11. 2026): Nastavenia › Centrála (správca, len na čítanie) – prázdne = časť obrazovky hlási „nenastavené“ (src/modules/centrala.py)
    "centrala.tmux_session": "",       # názov okna tmux, v ktorom beží centrála
    "centrala.permissions_file": "",   # súbor povolení projektu centrály (len sa číta)
    "centrala.denied_log": "",         # súbor zamietnutí Claude Code, JSON riadky (len sa číta)
    "centrala.docs_dir": "",           # priečinok dokumentácie centrály (len názvy a dátumy)
    "centrala.setup_dir": "",          # krok 3 (19. 11. 2026): priečinok balíka zapnutia centrály; prázdne = <priečinok jadra>/../install/controller-setup
    "auto.odosiela": "",               # krok 3 (18. 11. 2026): kto odosiela automatickú odpoveď – centrala | sluzba | nasucho; mení správca na karte Centrála (hodnota v DB), src/modules/auto_rezim.py; prázdne = podľa inštalácie (má centrálu → centrala, nemá → sluzba; src/modules/centrala_instalacia.py)
    "auto.preskumat": "",              # krok S3 (19. 11. 2026): kto vybaví tlačidlo Preskúmať – centrala | sluzba (src/modules/preskumat_sluzba.py); prázdne = podľa inštalácie
    "auto.zapis": "",                  # krok S2 (18. 11. 2026): kto zapíše úlohu / udalosť / poznámku na žiadosť osoby – centrala | sluzba (src/modules/auto_zapis.py); prázdne = podľa inštalácie
    "auto.prieskum": "",               # K2 (18. 11. 2026): kto vykoná prieskum na internete na žiadosť osoby – centrala | sluzba (src/modules/prieskum.py); prázdne = podľa inštalácie
    "auto.prieskum_limit_den": "2",    # K2: najviac prieskumov na osobu a deň (1 až 20)
    "centrala.upozornit_min": "10",    # krok 2 (18. 11. 2026): po koľkých minútach čakania znamenia Auto ide správcovi jedno upozornenie a karta ho zvýrazní; "0" = bez upozornenia
    "ui.uvod": "",                 # úvodná stránka po prihlásení: prázdne = Portál; inak pohľad (napr. "triage", "mod:ekonomika") – každý používateľ si ho volí na Portáli (src/modules/portal.py)
    "ui.language": "sk",           # jazyk inštalácie (jazyková vrstva, 22. 11. 2026): sk | en; platí, kým si človek nezvolí iný prepínačom (voľba sa pamätá v zariadení – cookie lang – a pri účte ako nastavenie používateľa s týmto kľúčom); src/i18n
    "ui.mobile_offer": "",         # "1" = na úzkom displeji ponúknuť mobilné zobrazenie /m (kým nie je hotové celé, predvolene vypnuté)
    "server.lan_hint": "",         # text adresy pre sieť vypísaný pri štarte, {port} sa doplní (prázdne = všeobecná veta)
    "ui.me_name": "Admin",         # meno správcu v zdieľaní úloh na obrazovke
    "ui.me_init": "AD",            # iniciály správcu
    # P1b krok 3 (17. 11. 2026): meno správcu v textoch pre osoby a pre AI (tri pády), podpisy a názvy inštalácie
    "admin.name_nom": Tx_("správca"), "admin.name_dat": Tx_("správcovi", _kontext="sluzba_rozhranie"), "admin.name_gen": Tx_("správcu"), "admin.name_ins": Tx_("správcom"),
    "admin.full_name": "",         # celé meno vlastníka pre rozpoznanie zdieľaní (prázdne = žiadne)
    "reviews.sign": "",            # podpis pod odpoveďou na recenziu
    "reviews.contact": "",         # kontakt ponúknutý pri zlej recenzii
    "reviews.shop_desc": "e-shopu",  # opis obchodu v zadaní pre AI („Si zákaznícka podpora …“)
    "org.name": "",                # názov organizácie v zadaniach pre AI
    "media_gemini.env_file": "",   # súbor s kľúčom služby prepisu médií (prázdne = funkcia hlási, že nie je nastavená)
    "archiv.projekt": "",          # názov susedného projektu s archívom podkladov (ak archiv.root nie je nastavené)
    "hlas.server_json": "",        # nastavenia hlasovej služby
    # K3 (19. 11. 2026, src/modules/hlas_odpoved.py): výroba hlasu z textu odpovede – nástroj a interpreter sú údaj inštalácie; prázdne = odpoveď ide len textom
    "hlas.nastroj": "",            # celá cesta k nástroju hlas_z_textu.py (text → OGG/Opus)
    "hlas.python": "",             # celá cesta k interpreteru, pod ktorým má nástroj svoje knižnice
    "vysledky.ai_dopyty_dni": "400",   # Výsledky krok 1 (19. 11. 2026): koľko dní sa držia riadky počítadla dopytov AI (src/modules/vysledky_ai.py; najmenej 30)
})


# Základný modul 'core' nemá manifest – jeho názov a popis sú tu. Do tabuľky modules sa zapisujú slovensky (kľúč prekladu, ako pri manifestoch);
# na obrazovku ich prekladá mods.pre_spravu (krok 7 angličtiny, 23. 11. 2026).
CORE_NAZOV = Tx_("Jadro (e-maily, úlohy, kalendár)")
CORE_POPIS = Tx_("Základný modul — vždy aktívny")


def _local_defaults():
    """P1b krok 1 (17. 11. 2026): predvolené hodnoty TEJTO inštalácie (adresy, členovia skupín poistky, cesty, správca) nie sú
    v kóde, ale v súkromnom config/local-defaults.json (vzor: local-defaults.example.json). Súbor je voliteľný — bez neho platia
    všeobecné hodnoty vyššie (prázdna adresa / prázdni členovia = funkcia hlási, že nie je nastavená). Poškodený súbor = chyba pri štarte."""
    cesta = os.environ.get("OFFICE_LOCAL_DEFAULTS")
    if cesta is None and "unittest" in sys.modules:
        # P1b krok 6: testy nezávisia od nastavení inštalácie — pri behu testov platí tests/data/local-defaults.test.json (vymyslené údaje);
        # premenná sa nastaví aj pre podprocesy, ktoré testy spúšťajú. Živá služba unittest nenačíta.
        test_subor = os.path.join(BASE_DIR, "tests", "data", "local-defaults.test.json")
        if os.path.isfile(test_subor):   # kým testovací súbor neexistuje (testy ešte používajú údaje inštalácie), platí súbor inštalácie
            cesta = test_subor
            os.environ["OFFICE_LOCAL_DEFAULTS"] = cesta
    if cesta is None:
        cesta = os.path.join(BASE_DIR, "config", "local-defaults.json")
    elif cesta and not os.path.isabs(cesta):
        cesta = os.path.join(BASE_DIR, cesta)
    if not cesta or not os.path.isfile(cesta):
        return {}
    with open(cesta, encoding="utf-8") as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("_")}


LOCAL_DEFAULTS = _local_defaults()
APP_DEFAULTS.update({k: v for k, v in LOCAL_DEFAULTS.items() if not k.startswith("seed.") and isinstance(v, str)})   # zoznamy a slovníky čítajú moduly priamo z LOCAL_DEFAULTS


def get_settings(conn, user_id=1):
    return {r["key"]: r["value"] for r in
            conn.execute("SELECT key, value FROM settings WHERE user_id=?", (user_id,))}


def get_setting(conn, key, user_id=1):
    """Jedna hodnota s fallbackom na APP_DEFAULTS (prázdne = default)."""
    r = conn.execute("SELECT value FROM settings WHERE user_id=? AND key=?", (user_id, key)).fetchone()
    if r and r["value"] not in (None, ""):
        return r["value"]
    return APP_DEFAULTS.get(key)


def set_settings(conn, updates, user_id=1):
    for k, v in (updates or {}).items():
        conn.execute(
            """INSERT INTO settings(user_id, key, value, updated_at) VALUES (?,?,?,?)
               ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
            (user_id, k, str(v), _now()),
        )
    conn.commit()


def _columns(conn, table):
    return {c[1] for c in conn.execute(f"PRAGMA table_info({table})")}


def migrate_add_columns(conn):
    """Idempotentné pridanie stĺpcov pre windowed sync (add-only, neničí dáta).
    accounts.last_uid/uidvalidity, emails.body_fetched."""
    specs = {
        "users": [("role", "TEXT DEFAULT 'user'")],
        "accounts": [("last_uid", "INTEGER DEFAULT 0"), ("uidvalidity", "INTEGER")],
        "emails": [("body_fetched", "INTEGER DEFAULT 0"),
                   ("attachment_count", "INTEGER DEFAULT 0"),
                   ("attachments_fetched", "INTEGER DEFAULT 0"),
                   ("has_attachment", "INTEGER DEFAULT 0")],
        "cases": [("last_analyzed_ts", "INTEGER"), ("analyzed_count", "INTEGER DEFAULT 0"),
                  ("analyzing", "INTEGER DEFAULT 0")],
    }
    added = []
    for table, cols in specs.items():
        existing = _columns(conn, table)
        for name, decl in cols:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                added.append(f"{table}.{name}")
    if added:
        # existujúce riadky s telom (body != '') sú už stiahnuté → body_fetched=1
        if "emails.body_fetched" in added:
            conn.execute("UPDATE emails SET body_fetched=1 WHERE body IS NOT NULL AND body != ''")
        conn.commit()
    return added


def get_sync_state(conn, account_id):
    r = conn.execute("SELECT last_uid, uidvalidity FROM accounts WHERE id=?", (account_id,)).fetchone()
    if not r:
        return {"last_uid": 0, "uidvalidity": None}
    return {"last_uid": r["last_uid"] or 0, "uidvalidity": r["uidvalidity"]}


def set_sync_state(conn, account_id, last_uid, uidvalidity):
    conn.execute(
        "UPDATE accounts SET last_uid=?, uidvalidity=? WHERE id=?",
        (last_uid, uidvalidity, account_id),
    )
    conn.commit()


def _id_is_int(conn, table):
    for c in conn.execute(f"PRAGMA table_info({table})"):
        if c[1] == "id":
            return "INT" in (c[2] or "").upper()
    return False


def migrate_to_uuid(conn):
    """Migrácia tasks/events/decisions z INTEGER id → TEXT UUID (kvôli cross-PC sync).
    Zachová všetky dáta (priradí UUID každému existujúcemu riadku). Idempotentné."""
    changed = []
    for table in ("tasks", "events", "decisions"):
        if not _id_is_int(conn, table):
            continue
        cols = [c[1] for c in conn.execute(f"PRAGMA table_info({table})")]
        rows = conn.execute(f"SELECT * FROM {table}").fetchall()
        conn.execute(f"ALTER TABLE {table} RENAME TO {table}__old")
        conn.executescript(SCHEMA)  # vytvorí nový {table} s TEXT id (ostatné IF NOT EXISTS preskočí)
        non_id = [c for c in cols if c != "id"]
        collist = ", ".join(["id"] + non_id)
        ph = ", ".join(["?"] * (1 + len(non_id)))
        for r in rows:
            conn.execute(f"INSERT INTO {table}({collist}) VALUES ({ph})",
                         [str(uuid.uuid4())] + [r[c] for c in non_id])
        conn.execute(f"DROP TABLE {table}__old")
        changed.append(table)
    if changed:
        conn.commit()
    return changed


def migrate_cases_composite_pk(conn):
    """cases: PK (id) → (user_id, id). Bez toho dvaja užívatelia nemôžu sledovať tú istú doménu
    (kolízia globálneho PK). Rebuild tabuľky (SQLite nevie ALTER PK). Idempotentné."""
    pk_cols = {c[1] for c in conn.execute("PRAGMA table_info(cases)") if c[5] > 0}
    if pk_cols >= {"user_id", "id"}:
        return False  # už migrované
    cols = [c[1] for c in conn.execute("PRAGMA table_info(cases)")]
    rows = conn.execute("SELECT * FROM cases").fetchall()
    conn.execute("ALTER TABLE cases RENAME TO cases__old")
    conn.executescript(SCHEMA)  # vytvorí nové cases s composite PK (ostatné IF NOT EXISTS preskočí)
    collist = ", ".join(cols)
    ph = ", ".join(["?"] * len(cols))
    for r in rows:
        conn.execute(f"INSERT INTO cases({collist}) VALUES ({ph})", [r[c] for c in cols])
    conn.execute("DROP TABLE cases__old")
    conn.commit()
    return True


def migrate_emails_composite_pk(conn):
    """emails: PK (id) → (user_id, id). Bez toho upsert ON CONFLICT(id) prepíše riadok iného
    užívateľa s rovnakým Message-ID (a stráca jeho izoláciu). Rebuild tabuľky. Idempotentné.
    Indexy po RENAME ostávajú na starej tabuľke → po DROPe ich explicitne obnovíme."""
    pk_cols = {c[1] for c in conn.execute("PRAGMA table_info(emails)") if c[5] > 0}
    if pk_cols >= {"user_id", "id"}:
        return False  # už migrované
    cols = [c[1] for c in conn.execute("PRAGMA table_info(emails)")]
    collist = ", ".join(cols)
    conn.execute("ALTER TABLE emails RENAME TO emails__old")
    conn.executescript(SCHEMA)  # nové emails s composite PK (indexy idx_emails_* ostávajú na __old)
    conn.execute(f"INSERT INTO emails({collist}) SELECT {collist} FROM emails__old")
    conn.execute("DROP TABLE emails__old")  # uvoľní aj staré idx_emails_* názvy
    conn.executescript(
        "CREATE INDEX IF NOT EXISTS idx_emails_account ON emails(account_id, ts DESC);"
        "CREATE INDEX IF NOT EXISTS idx_emails_ai ON emails(ai_done);")
    conn.commit()
    return True


def migrate_attachments_per_user(conn):
    """Fix 2: presun príloh zo starého `data/attachments/<key>/` do `data/attachments/<user_id>/<key>/`
    + sprísnenie oprávnení. Idempotentné: rozlišuje podľa počtu segmentov cesty (2 = staré, 3 = nové)."""
    base = os.path.join(BASE_DIR, "data", "attachments")
    if not os.path.isdir(base):
        return 0
    moved = 0
    for r in conn.execute("SELECT id, user_id, file_path FROM attachments").fetchall():
        fp = r["file_path"]
        if not fp:
            continue
        abs_old = fp if os.path.isabs(fp) else os.path.join(BASE_DIR, fp)
        try:
            rel = os.path.relpath(abs_old, base)
        except ValueError:
            continue
        parts = rel.split(os.sep)
        if rel.startswith("..") or len(parts) != 2:   # mimo / už nové (3 segmenty) → preskoč
            continue
        new_dir = os.path.join(base, str(r["user_id"]), parts[0])
        os.makedirs(new_dir, exist_ok=True)
        new_abs = os.path.join(new_dir, parts[1])
        if os.path.exists(abs_old) and not os.path.exists(new_abs):
            try:
                os.replace(abs_old, new_abs)
            except OSError:
                continue
        conn.execute("UPDATE attachments SET file_path=? WHERE id=?",
                     (os.path.relpath(new_abs, BASE_DIR), r["id"]))
        moved += 1
    conn.commit()
    # uprac prázdne staré priečinky (po presune)
    for name in os.listdir(base):
        d = os.path.join(base, name)
        if os.path.isdir(d):
            try:
                if not os.listdir(d):
                    os.rmdir(d)
            except OSError:
                pass
    return moved


def init_db():
    conn = get_conn()
    conn.executescript(SCHEMA)
    migrate_to_uuid(conn)      # INTEGER id → UUID (ak treba)
    migrate_add_columns(conn)  # windowed-sync stĺpce (ak treba)
    migrate_cases_composite_pk(conn)   # cases PK (id) → (user_id, id) — multi-user izolácia
    migrate_emails_composite_pk(conn)  # emails PK (id) → (user_id, id) — multi-user izolácia (H-D)
    from src.store import db_schema_v6
    db_schema_v6.ensure(conn)          # V6 F0: pending_writes, audit_log, emails.starred/policy_verdict
    from src.store import db_schema_sent
    db_schema_sent.ensure(conn)        # Odoslaná pošta (23. 10. 2026): sent_emails + sent_sync_state (oddelené od emails)
    from src.store import db_schema_automatizacia
    db_schema_automatizacia.ensure(conn)   # A0 AUTOMATIZÁCIA (9. 11. 2026): automations + automation_runs + mail_rules (add-only)
    from src.store import db_schema_komunikacia
    db_schema_komunikacia.ensure(conn)     # K0 KOMUNIKÁCIA (12. 11. 2026): osoby, osoba_kanaly, osoba_opravnenia, rola_pristup, charaktery + seed 24 profilov
    from src.store import db_schema_vysledky
    db_schema_vysledky.ensure(conn)        # Výsledky krok 1 (19. 11. 2026): ai_dopyty – počítadlo dopytov na AI motor (len čísla) + čistenie starých riadkov
    try:
        from src.modules import automatizacia
        automatizacia.seed(conn)       # A0: 46 položiek inventára (INSERT OR IGNORE – idempotentné, upravené riadky nemení)
        from src.modules import mail_rules
        mail_rules.seed_default_rules(conn)   # A2 (9. 11. 2026): 5 pravidiel pošty R1–R4 (len chýbajúce; register len ak kľúč chýba)
    except Exception as e:
        print(f"⚠️ automatizacia seed: {type(e).__name__}: {e}")
    # default single-user (multi-user neskôr)
    conn.execute(
        "INSERT OR IGNORE INTO users(id, name, email, created_at) VALUES (1, ?, ?, ?)",
        (LOCAL_DEFAULTS.get("seed.admin_name") or "Admin", LOCAL_DEFAULTS.get("seed.admin_email") or "admin@example.com", _now()),
    )
    # 'core' = vstavaný modul (vždy zapnutý) — drží prompt-override pre základný pipeline.
    conn.execute(
        """INSERT OR IGNORE INTO modules(key, name, description, enabled, config, version, created_at, updated_at)
           VALUES ('core', ?, ?, 1, '{}', '1', ?, ?)""",
        (CORE_NAZOV, CORE_POPIS, _now(), _now()))
    conn.commit()
    migrate_accounts_from_json(conn)  # seed účtov z JSON ak je tabuľka prázdna (DB = zdroj pravdy)
    # Modulový systém: init schém modulov + registrácia manifestov (lazy import — vyhne sa cyklu).
    try:
        from src import mods
        mods.init_all_schemas(conn)
        mods.sync_registry(conn)
    except Exception as e:
        print(f"⚠️ mods init: {type(e).__name__}: {e}")
    migrate_attachments_per_user(conn)  # Fix 2: per-user priečinky príloh (idempotentné)
    harden_permissions()              # 4A-6: DB 600, secrets 700, prílohy 600/700
    return conn


def sync_account_row(conn, acc):
    """Zapíše/aktualizuje account row z accounts.json záznamu."""
    conn.execute(
        """INSERT INTO accounts(id, user_id, email, kind, imap_host, imap_port,
                                smtp_host, smtp_port, secret_ref, capabilities, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET
             email=excluded.email, kind=excluded.kind,
             imap_host=excluded.imap_host, imap_port=excluded.imap_port,
             smtp_host=excluded.smtp_host, smtp_port=excluded.smtp_port,
             secret_ref=excluded.secret_ref, capabilities=excluded.capabilities""",
        (acc["id"], acc.get("user_id", 1), acc["email"], acc.get("kind", "imap"),
         acc["imap"]["host"], acc["imap"]["port"],
         acc["smtp"]["host"], acc["smtp"]["port"],
         acc["secret_ref"], json.dumps(acc.get("capabilities", {})), _now()),
    )
    conn.commit()


# ── Účty: DB = zdroj pravdy (shaper na nested dict, ako bol pôvodný accounts.json) ──
def account_to_dict(r):
    """DB row → nested dict (rovnaký kontrakt ako záznam v config/accounts.json).
    Zvyšok systému (imap_client.connect, sync, triage, cases) očakáva tento tvar."""
    try:
        caps = json.loads(r["capabilities"]) if r["capabilities"] else {}
    except (ValueError, TypeError):
        caps = {}
    return {
        "id": r["id"], "user_id": r["user_id"], "email": r["email"], "kind": r["kind"],
        "imap": {"host": r["imap_host"], "port": r["imap_port"], "ssl": True},
        "smtp": {"host": r["smtp_host"], "port": r["smtp_port"], "starttls": True},
        "secret_ref": r["secret_ref"], "capabilities": caps,
    }


def list_accounts(conn, user_id=None):
    """Všetky účty (alebo len daného usera) ako nested dicty. Zdroj pravdy pre celý systém."""
    if user_id is None:
        rows = conn.execute("SELECT * FROM accounts ORDER BY id")
    else:
        rows = conn.execute("SELECT * FROM accounts WHERE user_id=? ORDER BY id", (user_id,))
    return [account_to_dict(r) for r in rows]


def get_account(conn, account_id, user_id=None):
    if user_id is None:
        r = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    else:
        r = conn.execute("SELECT * FROM accounts WHERE id=? AND user_id=?", (account_id, user_id)).fetchone()
    return account_to_dict(r) if r else None


def upsert_account_fields(conn, f):
    """CRUD upsert z UI (flat polia: id,user_id,email,kind,imap_host,imap_port,
    smtp_host,smtp_port,secret_ref,capabilities). created_at sa pri UPDATE zachová."""
    conn.execute(
        """INSERT INTO accounts(id, user_id, email, kind, imap_host, imap_port,
                                smtp_host, smtp_port, secret_ref, capabilities, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET
             email=excluded.email, kind=excluded.kind,
             imap_host=excluded.imap_host, imap_port=excluded.imap_port,
             smtp_host=excluded.smtp_host, smtp_port=excluded.smtp_port,
             secret_ref=excluded.secret_ref, capabilities=excluded.capabilities""",
        (f["id"], f.get("user_id", 1), f["email"], f.get("kind", "imap"),
         f["imap_host"], int(f["imap_port"]), f["smtp_host"], int(f["smtp_port"]),
         f["secret_ref"], json.dumps(f.get("capabilities", {"email": True})), _now()),
    )
    conn.commit()


def delete_account(conn, account_id, user_id):
    """Owner-scoped zmazanie účtu. Vracia True ak sa riadok zmazal."""
    cur = conn.execute("DELETE FROM accounts WHERE id=? AND user_id=?", (account_id, user_id))
    conn.commit()
    return cur.rowcount > 0


def harden_permissions():
    """4A-6 — sprísni oprávnenia citlivých súborov. Idempotentné, volá sa pri init_db
    (umask 0002 inak recykluje DB na 644 = world-readable). Vracia zoznam upravených."""
    fixed = []
    try:
        p = db_path()
        if os.path.exists(p):
            os.chmod(p, 0o600)          # DB len pre vlastníka (obsahuje celú poštu)
            fixed.append("db:600")
            d = os.path.dirname(p)       # data/ — uzavri traverzal k DB aj prílohám (obsah mailov)
            if os.path.isdir(d):
                os.chmod(d, 0o700)
                fixed.append("data-dir:700")
    except OSError:
        pass
    try:
        sd = os.path.join(BASE_DIR, "config", "secrets")
        if os.path.isdir(sd):
            os.chmod(sd, 0o700)         # adresár secretov nelistovateľný pre group/world
            fixed.append("secrets-dir:700")
            for fn in os.listdir(sd):
                fp = os.path.join(sd, fn)
                if os.path.isfile(fp):
                    os.chmod(fp, 0o600)  # App Passwords len pre vlastníka
    except OSError:
        pass
    try:
        ad = os.path.join(BASE_DIR, "data", "attachments")   # Fix 1: prílohy 700/600 (k data/ 700)
        if os.path.isdir(ad):
            for root, dirs, files in os.walk(ad):
                try:
                    os.chmod(root, 0o700)
                except OSError:
                    pass
                for fn in files:
                    try:
                        os.chmod(os.path.join(root, fn), 0o600)
                    except OSError:
                        pass
            fixed.append("attachments:700/600")
    except OSError:
        pass
    return fixed


def migrate_accounts_from_json(conn):
    """Jednorazový seed DB accounts z config/accounts.json (LEN ak je tabuľka prázdna).
    Po seede je DB zdroj pravdy — JSON sa už nečíta (okrem núdzového fallbacku)."""
    if conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] > 0:
        return 0
    path = os.path.join(BASE_DIR, "config", "accounts.json")
    if not os.path.exists(path):
        return 0
    with open(path) as fh:
        accs = json.load(fh).get("accounts", [])
    for a in accs:
        sync_account_row(conn, a)
    return len(accs)


def upsert_email(conn, e):
    """Idempotentný upsert emailu (kľúč = Message-ID). Zachová AI polia ak už existujú.
    First-wins: stav riadku (flags/unread/raw_uid/folder/synced_at) mení LEN sync účtu,
    ktorý mail vlastní (emails.account_id) — cudzí účet (catch-all kópia) stav neprepíše,
    zapíše sa len jeho fyzická poloha do email_locations."""
    conn.execute(
        """INSERT INTO emails(id, user_id, account_id, thread_ref, from_addr, from_name,
                domain, to_addr, subject, date, ts, snippet, body, folder, flags, raw_uid,
                unread, synced_at, starred)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(user_id, id) DO UPDATE SET
             flags     = CASE WHEN excluded.account_id = emails.account_id THEN excluded.flags     ELSE emails.flags     END,
             unread    = CASE WHEN excluded.account_id = emails.account_id THEN excluded.unread    ELSE emails.unread    END,
             starred   = CASE WHEN excluded.account_id = emails.account_id THEN excluded.starred   ELSE emails.starred   END,
             raw_uid   = CASE WHEN excluded.account_id = emails.account_id THEN excluded.raw_uid   ELSE emails.raw_uid   END,
             folder    = CASE WHEN excluded.account_id = emails.account_id THEN excluded.folder    ELSE emails.folder    END,
             synced_at = CASE WHEN excluded.account_id = emails.account_id THEN excluded.synced_at ELSE emails.synced_at END""",
        (e["id"], e.get("user_id", 1), e["account_id"], e.get("thread_ref"),
         e.get("from_addr"), e.get("from_name"), e.get("domain"), e.get("to_addr"),
         e.get("subject"), e.get("date"), e.get("ts", 0), e.get("snippet"), e.get("body"),
         e.get("folder"), e.get("flags"), e.get("raw_uid"), e.get("unread", 1), _now(),
         1 if "\\Flagged" in (e.get("flags") or "") else 0),
    )
    if e.get("raw_uid") is not None:
        upsert_location(conn, e.get("user_id", 1), e["id"], e["account_id"], e["raw_uid"])


def upsert_location(conn, user_id, email_id, account_id, raw_uid):
    """Zapíše fyzickú polohu mailu v konkrétnej schránke (idempotentné)."""
    conn.execute(
        """INSERT OR IGNORE INTO email_locations(user_id, email_id, account_id, raw_uid)
           VALUES (?,?,?,?)""",
        (user_id, email_id, account_id, raw_uid))


def get_locations(conn, user_id, email_id, primary_account_id=None):
    """Fyzické kópie mailu — primárny účet (emails.account_id) prvý, ostatné za ním."""
    rows = conn.execute(
        "SELECT account_id, raw_uid FROM email_locations WHERE user_id=? AND email_id=?",
        (user_id, email_id)).fetchall()
    if primary_account_id is None:
        return rows
    return sorted(rows, key=lambda r: 0 if r["account_id"] == primary_account_id else 1)


def delete_location(conn, user_id, email_id, account_id, raw_uid):
    """Zmaže KONKRÉTNU kópiu (acc+uid) — duplicitný Message-ID môže mať v účte viac uid."""
    conn.execute(
        "DELETE FROM email_locations WHERE user_id=? AND email_id=? AND account_id=? AND raw_uid=?",
        (user_id, email_id, account_id, raw_uid))


def get_case(conn, case_id, user_id=1):
    return conn.execute("SELECT * FROM cases WHERE id=? AND user_id=?", (case_id, user_id)).fetchone()


def all_cases(conn, user_id=1):
    return {r["id"]: r for r in conn.execute("SELECT * FROM cases WHERE user_id=?", (user_id,))}


def upsert_case(conn, case_id, fields=None, user_id=1):
    """Zaistí riadok prípadu (INSERT OR IGNORE) a aktualizuje zadané polia. Vracia riadok."""
    fields = fields or {}
    now = _now()
    conn.execute(
        "INSERT OR IGNORE INTO cases(id, user_id, kind, title, created_at, updated_at) VALUES (?,?,?,?,?,?)",
        (case_id, user_id, fields.get("kind", "domain"), fields.get("title", case_id), now, now))
    allowed = {"kind", "title", "watched", "blocked", "state", "resolved_at", "last_ai_at", "last_ai_result",
               "last_analyzed_ts", "analyzed_count", "analyzing", "notes"}
    upd = {k: v for k, v in fields.items() if k in allowed}
    if upd:
        sets = ", ".join(f"{k}=?" for k in upd) + ", updated_at=?"
        conn.execute(f"UPDATE cases SET {sets} WHERE id=? AND user_id=?",
                     list(upd.values()) + [now, case_id, user_id])
    conn.commit()
    return get_case(conn, case_id, user_id)


# ── case_actions: vyžadované akcie prípadu (model: docs/plans/case-actions-v1.md) ──
CASE_ACTION_KINDS = ("reply", "task", "event", "read", "none")
CASE_ACTION_STATUSES = ("pending", "accepted", "done", "rejected", "modified")
CASE_ACTION_OPEN = ("pending", "accepted", "modified")   # otvorené = stále vyžadované (uzavrie auto-splnenie alebo user)


def add_case_action(conn, user_id, case_id, email_id, kind, note=None):
    """Vloží pending akciu; duplicita (user, case, email, kind) sa ticho ignoruje. True = nový riadok."""
    if kind not in CASE_ACTION_KINDS:
        return False
    now = _now()
    cur = conn.execute(
        """INSERT OR IGNORE INTO case_actions(user_id, case_id, email_id, kind, proposed_at, status, note, updated_at)
           VALUES (?,?,?,?,?,'pending',?,?)""",
        (user_id, case_id, email_id, kind, now, (note or None), now))
    return cur.rowcount > 0


def list_case_actions(conn, user_id, case_id, statuses=None):
    q = "SELECT * FROM case_actions WHERE user_id=? AND case_id=?"
    args = [user_id, case_id]
    if statuses:
        q += f" AND status IN ({','.join('?' * len(statuses))})"
        args += list(statuses)
    return conn.execute(q + " ORDER BY id", args).fetchall()


def set_case_action(conn, action_id, user_id, status, note=None, kind=None):
    """Zmena stavu (a voliteľne druhu) akcie — owner-scoped. Vracia aktualizovaný riadok alebo None."""
    if status not in CASE_ACTION_STATUSES:
        return None
    sets, args = ["status=?", "updated_at=?"], [status, _now()]
    if note is not None:
        sets.append("note=?"); args.append(note)
    if kind is not None:
        if kind not in CASE_ACTION_KINDS:
            return None
        sets.append("kind=?"); args.append(kind)
    args += [action_id, user_id]
    conn.execute(f"UPDATE case_actions SET {', '.join(sets)} WHERE id=? AND user_id=?", args)
    conn.commit()
    return conn.execute("SELECT * FROM case_actions WHERE id=? AND user_id=?", (action_id, user_id)).fetchone()


def set_body(conn, msg_id, body, snippet, account_id):
    """Lazy/pred-triage doplnenie tela → body_fetched=1. Scope account_id (PK je (user_id,id))."""
    conn.execute(
        "UPDATE emails SET body=?, snippet=?, body_fetched=1 WHERE id=? AND account_id=?",
        (body, snippet, msg_id, account_id),
    )
    conn.commit()


def _safe_name(name, fallback="subor"):
    """Bezpečný názov súboru/adresára (alfanum + ._- ), bez traversal."""
    s = "".join(c if (c.isalnum() or c in "._-") else "_" for c in (name or "")).strip("._")
    return (s or fallback)[:120]


def save_attachments(conn, msg_id, user_id, items, dir_key=None, account_id=None):
    """Uloží prílohy na disk (data/attachments/<user_id>/<dir_key>/) + metadata do DB.
    items = list dictov s kľúčmi: filename, mime_type, size_bytes, content_id, is_inline, payload(bytes).
    Per-user segmentácia na disku + oprávnenia 700 (priečinky) / 600 (súbory).
    Vždy nastaví emails.attachments_fetched=1 a attachment_count (aj pri 0 prílohách)."""
    folder_key = _safe_name(str(dir_key if dir_key is not None else msg_id), "mail")
    folder = os.path.join(BASE_DIR, "data", "attachments", str(user_id), folder_key)
    saved = 0
    for i, it in enumerate(items or []):
        payload = it.get("payload")
        if payload is None:
            continue
        os.makedirs(folder, exist_ok=True)
        for d in (os.path.dirname(folder), folder):   # data/attachments/<uid> aj <uid>/<key>
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
        fname = _safe_name(it.get("filename"), f"priloha-{i}")
        path = os.path.join(folder, f"{i}_{fname}")
        try:
            with open(path, "wb") as f:
                f.write(payload)
            os.chmod(path, 0o600)                      # príloha len pre vlastníka (OS úroveň)
        except OSError:
            continue
        rel = os.path.relpath(path, BASE_DIR)
        conn.execute(
            """INSERT INTO attachments(email_id, user_id, filename, mime_type, size_bytes,
                                       content_id, is_inline, file_path, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (msg_id, user_id, it.get("filename") or fname, it.get("mime_type"),
             it.get("size_bytes"), it.get("content_id"), 1 if it.get("is_inline") else 0,
             rel, _now()),
        )
        saved += 1
    # has_attachment = aspoň 1 reálna (ne-inline) príloha (ako paperclip v Gmaile)
    has_real = 1 if any(not it.get("is_inline") for it in (items or []) if it.get("payload") is not None) else 0
    if account_id is not None:
        conn.execute(
            "UPDATE emails SET attachment_count=?, attachments_fetched=1, has_attachment=? WHERE id=? AND account_id=?",
            (saved, has_real, msg_id, account_id),
        )
    else:  # back-compat: scope aspoň user_id
        conn.execute(
            "UPDATE emails SET attachment_count=?, attachments_fetched=1, has_attachment=? WHERE id=? AND user_id=?",
            (saved, has_real, msg_id, user_id),
        )
    conn.commit()
    return saved


def set_has_attachment_by_uid(conn, account_id, flags_map):
    """Bulk update has_attachment podľa {raw_uid: bool} (z BODYSTRUCTURE sweepu)."""
    n = 0
    for uid, has in (flags_map or {}).items():
        conn.execute("UPDATE emails SET has_attachment=? WHERE account_id=? AND raw_uid=?",
                     (1 if has else 0, account_id, uid))
        n += 1
    conn.commit()
    return n


def get_attachments(conn, msg_id, user_id):
    """Metadata príloh pre správu (bez binárnych dát). Scope user_id (Message-ID nie je globálne unik.)."""
    return conn.execute(
        """SELECT id, filename, mime_type, size_bytes, content_id, is_inline, file_path
           FROM attachments WHERE email_id=? AND user_id=? ORDER BY is_inline, id""", (msg_id, user_id)
    ).fetchall()


def get_attachment(conn, att_id):
    """Jedna príloha podľa id (pre servovanie súboru). Vracia aj user_id (ownership check)."""
    return conn.execute(
        "SELECT id, email_id, user_id, filename, mime_type, file_path FROM attachments WHERE id=?",
        (att_id,)
    ).fetchone()


def count_emails(conn, account_id=None):
    if account_id:
        return conn.execute("SELECT COUNT(*) FROM emails WHERE account_id=?", (account_id,)).fetchone()[0]
    return conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0]


def recent_emails(conn, limit=20):
    return conn.execute(
        "SELECT id, from_name, from_addr, domain, subject, date, unread FROM emails ORDER BY ts DESC LIMIT ?",
        (limit,),
    ).fetchall()


if __name__ == "__main__":
    c = init_db()
    print(f"✓ DB inicializovaná: {db_path()}")
    print(f"  tabuľky: {[r[0] for r in c.execute('SELECT name FROM sqlite_master WHERE type=\"table\"')]}")
