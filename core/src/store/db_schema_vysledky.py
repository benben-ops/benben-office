"""Výsledky, krok 1 (19. 11. 2026): tabuľka dopytov na AI motor – len čísla o volaní, NIKDY text dopytu ani odpovede.

Jeden riadok = jedno volanie src/ai/engine.run_claude (zapisuje src/modules/vysledky_ai.py po skončení volania).
Čas `ts` je celé číslo sekúnd – ten istý tvar ako záznam udalostí (audit_log.ts); iný tvar času sa tu nepoužíva.
Idempotentné (CREATE IF NOT EXISTS), len pridáva. Volá sa z db.init_db(); testy volajú ensure(conn) nad dočasnou databázou.
Čistenie: riadky staršie než lehota z nastavenia inštalácie (vysledky_ai.dni()) sa mažú pri štarte služby a raz denne pri zápise.
"""

SCHEMA_VYSLEDKY = """
CREATE TABLE IF NOT EXISTS ai_dopyty (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,              -- začiatok volania, sekundy (ako audit_log.ts)
    ucel TEXT NOT NULL,               -- na čo sa motor volal: pevný zoznam vysledky_ai.UCELY, neznámy = ine
    model TEXT,                       -- model volania (názov z nastavení alebo model osoby)
    trvanie_ms INTEGER NOT NULL,      -- od začiatku volania po jeho koniec
    vysledok TEXT NOT NULL,           -- ok | chyba | cas (vypršal čas)
    chyba TEXT,                       -- druh chyby bez textu: cas | platba | navratovy_kod | spustenie | ine; pri ok prázdne
    user_id INTEGER,                  -- komu volanie patrí; prázdne = volanie bez vlastníka (systémové)
    platba TEXT,                      -- prihlasenie | kluc; prázdne = spôsob sa nezistil (motor sa nespustil)
    nastroje INTEGER NOT NULL DEFAULT 0,   -- počet nástrojov povolených motoru v tomto volaní
    vstup_zn INTEGER,                 -- dĺžka dopytu v znakoch (číslo o spotrebe, nie obsah)
    vystup_zn INTEGER                 -- dĺžka odpovede v znakoch; pri chybe prázdne
);
CREATE INDEX IF NOT EXISTS idx_ai_dopyty_ts ON ai_dopyty(ts);
CREATE INDEX IF NOT EXISTS idx_ai_dopyty_user_ts ON ai_dopyty(user_id, ts);
"""

# Výsledky, krok 2 (20. 11. 2026): denný súhrn – len počty. Zapisuje src/modules/vysledky_suhrn.py (skript scripts/vysledky_den.py),
# číta src/modules/vysledky.py. Riadok s hodnotou 0 sa neukladá: deň zapísaný vo vysledky_dni je uzavretý a chýbajúci riadok v ňom
# znamená nulu; deň, ktorý vo vysledky_dni nie je, znamená „bez údajov“. Uzavretý deň sa už neprepisuje.
SUHRN_PRIKAZY = (
    """CREATE TABLE IF NOT EXISTS vysledky_den (
        den TEXT NOT NULL,                -- miestny deň inštalácie RRRR-MM-DD
        user_id INTEGER NOT NULL,         -- komu číslo patrí; 0 = veci bez vlastníka (rutiny, AI motor, poistka, prihlásenia)
        ukazovatel TEXT NOT NULL,         -- kľúč zo zoznamu src/modules/vysledky_ukazovatele.py
        hodnota INTEGER NOT NULL,
        PRIMARY KEY (den, user_id, ukazovatel)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_vysledky_den_user ON vysledky_den(user_id, den)",
    """CREATE TABLE IF NOT EXISTS vysledky_dni (
        den TEXT PRIMARY KEY,             -- uzavretý deň
        uzavrete INTEGER NOT NULL         -- kedy bol uzavretý, sekundy (ako audit_log.ts)
    )""",
)


def ensure_suhrn(conn):
    """Tabuľky denného súhrnu: len pridáva, opakované volanie nič nemení. Po jednom príkaze (nie executescript), aby sa dalo volať
    aj uprostred transakcie volajúceho (init_schema modulu). Commit robí volajúci."""
    for prikaz in SUHRN_PRIKAZY:
        conn.execute(prikaz)


def ensure(conn):
    conn.executescript(SCHEMA_VYSLEDKY)
    ensure_suhrn(conn)
    conn.commit()
    try:   # čistenie pri štarte; chyba čistenia štart služby nezastaví
        from src.modules import vysledky_ai
        vysledky_ai.vycisti(conn)
        conn.commit()
    except Exception as e:   # noqa: BLE001
        print(f"⚠️ výsledky: čistenie dopytov AI pri štarte zlyhalo ({type(e).__name__})", flush=True)
