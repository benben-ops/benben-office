"""A0 – evidencia automatizácií (9. 11. 2026, plán plans/plan-automatizacia-v1-2026-11-09.md §2, §5 fáza A0).

Jeden register (`automations`), jedna evidencia behov (`automation_runs`), veľa zdrojov (adaptéry + API + CLI + whitelist akcia).
Tabuľka `mail_rules` je v A0 LEN schéma (engine pravidiel pošty = fáza A2).

Add-only (CREATE TABLE IF NOT EXISTS + indexy), idempotentné; volá sa z db.init_db() hneď za db_schema_sent.ensure
a lazy z automatizacia.ensure. Nikdy sa sem nezapisuje obsah mailov ani adresy – len identifikátory a stavy.

  automations      key (slug) → názov, zdroj udalosti (mail|cas|signal|rutina|cron|centrala|agent|ine), spúšťač, kde beží,
                   kroky (JSON list textov), očakávaný výstup, vlastník (projekt/modul), režim navrh|auto|info, zapnutá,
                   log_zdroj (kde je dnes log), adapter (ktorý adaptér ju plní), poradie (z inventára)
  automation_runs  každý beh: key, user_id, started/finished (ISO), status running|ok|warn|error|skipped, trigger_ref
                   (`<zdroj>:<id>` – UNIQUE kde nie NULL = dedup adaptérov), kroky (JSON list {nazov, stav, ms, detail}),
                   vysledok, odkaz (URL/cesta), chyba, audit_ids (CSV id audit_log), ms (trvanie), actor
  mail_rules       pravidlo pošty per user: podmienky (JSON: from_like, domain, subject_re, ai_kind, account_id) → handler
                   (`<modul>.<akcia>`), režim navrh|auto, zapnuté, poradie, posledný beh
"""

SCHEMA_AUTOMATIZACIA = """
CREATE TABLE IF NOT EXISTS automations (            -- A0: register automatizácií (1 riadok = 1 automatizácia)
    key TEXT PRIMARY KEY,                             -- slug (ascii kebab), napr. skupiny-automatika
    nazov TEXT NOT NULL,
    zdroj TEXT NOT NULL CHECK (zdroj IN ('mail','cas','signal','rutina','cron','centrala','agent','ine')),
    spustac TEXT,                                     -- popis spúšťača (interval, čas, udalosť)
    kde TEXT,                                         -- kde beží (služba v6 / timer / cron / centrála / agent)
    kroky TEXT,                                       -- JSON list textov krokov (tok udalosť → kroky → výsledok)
    vystup TEXT,                                      -- očakávaný výsledok
    vlastnik TEXT,                                    -- projekt / modul
    rezim TEXT NOT NULL DEFAULT 'info' CHECK (rezim IN ('navrh','auto','info')),   -- info = len evidencia (adaptéry)
    zapnuta INTEGER NOT NULL DEFAULT 1,
    log_zdroj TEXT,                                   -- kde je dnes log/stav (z inventára)
    adapter TEXT,                                     -- názov adaptéra, ktorý behy dopĺňa (NULL = priamy zápis)
    poradie INTEGER,                                  -- poradie v inventári / UI
    created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_automations_zdroj ON automations(zdroj, poradie);

CREATE TABLE IF NOT EXISTS automation_runs (        -- A0: evidencia behov (adaptéry, API, CLI beh.py, akcia automation_run)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL REFERENCES automations(key),
    user_id INTEGER NOT NULL DEFAULT 1,
    started TEXT,                                     -- ISO čas začiatku
    finished TEXT,                                    -- ISO čas konca (NULL = running)
    status TEXT NOT NULL CHECK (status IN ('running','ok','warn','error','skipped')),
    trigger_ref TEXT,                                 -- `<zdroj>:<id>` (mail rowid, timer, signál, riadok zdrojovej tabuľky) – dedup
    kroky TEXT,                                       -- JSON list {nazov, stav, ms, detail}
    vysledok TEXT,                                    -- krátky text výsledku (bez obsahu mailov / adries)
    odkaz TEXT,                                       -- URL / cesta (session záznam, súbor, #case/<id>)
    chyba TEXT,
    audit_ids TEXT,                                   -- CSV id riadkov audit_log
    ms INTEGER,                                       -- trvanie v ms
    actor TEXT                                        -- system | timer | ui | claude | claude-auto | cli | adapter:<meno>
);
CREATE INDEX IF NOT EXISTS idx_automation_runs_key_started ON automation_runs(key, started DESC);
CREATE INDEX IF NOT EXISTS idx_automation_runs_status ON automation_runs(status, started DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_automation_runs_trigger ON automation_runs(key, trigger_ref) WHERE trigger_ref IS NOT NULL;

CREATE TABLE IF NOT EXISTS mail_rules (             -- A0: len schéma; engine = fáza A2 (hook v run.run_fetch)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    nazov TEXT NOT NULL,
    podmienky TEXT NOT NULL DEFAULT '{}',             -- JSON {from_like, domain, subject_re, ai_kind, account_id}
    handler TEXT NOT NULL,                            -- `<modul>.<akcia>` (src/mods/<modul>/manifest.py handle)
    rezim TEXT NOT NULL DEFAULT 'navrh' CHECK (rezim IN ('navrh','auto')),
    zapnute INTEGER NOT NULL DEFAULT 1,
    poradie INTEGER DEFAULT 0,
    posledny_beh TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_mail_rules_user ON mail_rules(user_id, zapnute, poradie);
"""

TABLES = ("automations", "automation_runs", "mail_rules")


def ensure(conn):
    """Vytvorí tabuľky + indexy (idempotentné). executescript commitne otvorenú transakciu – volať mimo transakcie."""
    conn.executescript(SCHEMA_AUTOMATIZACIA)
    conn.commit()


def has_tables(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?,?)", TABLES).fetchall()
    return len(rows) == len(TABLES)
