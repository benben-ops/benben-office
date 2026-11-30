"""Statické súbory UI (vyčlenené z app.py — V6 F5b, limit 800 riadkov). Správanie nezmenené:
schválené UI z ui/, index len po prihlásení (inak login.html), /assets/ bez traversal."""
import os
from src.i18n import Tx

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UI_DIR = os.path.join(BASE_DIR, "ui")

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/app_moduly.js": ("app_moduly.js", "application/javascript; charset=utf-8"),   # krok 12b (16. 11. 2026): časti app.js (rozdelenie bez zmeny logiky), poradie načítania v index.html
    "/app_pohlady.js": ("app_pohlady.js", "application/javascript; charset=utf-8"),
    "/app_nastavenia.js": ("app_nastavenia.js", "application/javascript; charset=utf-8"),
    "/app_pripady.js": ("app_pripady.js", "application/javascript; charset=utf-8"),
    "/app_mail.js": ("app_mail.js", "application/javascript; charset=utf-8"),
    "/app_asistent.js": ("app_asistent.js", "application/javascript; charset=utf-8"),
    "/app_start.js": ("app_start.js", "application/javascript; charset=utf-8"),
    "/policy.js": ("policy.js", "application/javascript; charset=utf-8"),
    "/roles.js": ("roles.js", "application/javascript; charset=utf-8"),
    "/ai_motor.js": ("ai_motor.js", "application/javascript; charset=utf-8"),   # AI motor (17. 11. 2026)
    "/centrala.js": ("centrala.js", "application/javascript; charset=utf-8"),   # Centrála (18. 11. 2026): Nastavenia › Centrála (správca, len na čítanie)
    "/centrala_pohlad.js": ("centrala_pohlad.js", "application/javascript; charset=utf-8"),   # Centrála (19. 11. 2026): položka v menu, vlastný pohľad a stav navrchu karty (správca)
    "/m/m_centrala.js": ("m/m_centrala.js", "application/javascript; charset=utf-8"),   # mobil: Centrála ako vlastná obrazovka z „Viac“ (19. 11. 2026)
    "/stroj.js": ("stroj.js", "application/javascript; charset=utf-8"),   # Hardvér a systém (19. 11. 2026): stav tohto počítača (len správca)
    "/stroj.css": ("stroj.css", "text/css; charset=utf-8"),                # štýly doplnkov obrazovky a stavu na dlaždici Portálu (kroky 7 a 8 plánu v2)
    "/m/m_stroj.js": ("m/m_stroj.js", "application/javascript; charset=utf-8"),   # mobil: Hardvér a systém z „Viac“ (19. 11. 2026)
    "/centrala_zapnutie.js": ("centrala_zapnutie.js", "application/javascript; charset=utf-8"),   # Centrála krok 3 (19. 11. 2026): časť „Zapnutie centrály“ na karte (správca)
    "/m/m_aimotor.js": ("m/m_aimotor.js", "application/javascript; charset=utf-8"),
    "/portal": ("portal.html", "text/html; charset=utf-8"),   # Portál (18. 11. 2026): samostatná stránka – rozcestník inštalácie
    "/portal_page.js": ("portal_page.js", "application/javascript; charset=utf-8"),
    "/users.js": ("users.js", "application/javascript; charset=utf-8"),   # F22 (8. 11. 2026): Nastavenia › Používatelia (admin)
    "/cases.js": ("cases.js", "application/javascript; charset=utf-8"),
    "/messages.js": ("messages.js", "application/javascript; charset=utf-8"),   # F8 Správy (30. 9. 2026)
    "/sent.js": ("sent.js", "application/javascript; charset=utf-8"),   # Odoslaná pošta (23. 10. 2026)
    "/counts.js": ("counts.js", "application/javascript; charset=utf-8"),   # F1 (5. 11. 2026): počítadlá, definície sekcií, ✔ Hotovo
    "/bulk.js": ("bulk.js", "application/javascript; charset=utf-8"),   # F2 (5. 11. 2026): výber + hromadné akcie + Späť (maily, drafty, Archív/Kôš)
    "/hladanie.js": ("hladanie.js", "application/javascript; charset=utf-8"),   # 25. 11. 2026: hľadanie vo všetkých priečinkoch + Otvoriť / Otvoriť všetky v Prípadoch
    "/bulk_cases.js": ("bulk_cases.js", "application/javascript; charset=utf-8"),   # F2: Prípady — filter/triedenie/výber, detail hromadne
    "/bulk_tasks.js": ("bulk_tasks.js", "application/javascript; charset=utf-8"),   # F2: Úlohy — Hotové, výber, hromadne, AI-auto, odkaz na mail
    "/audit.js": ("audit.js", "application/javascript; charset=utf-8"),   # F2: Nastavenia › Audit s „vrátiť"
    "/groups.js": ("groups.js", "application/javascript; charset=utf-8"),   # F3 (5. 11. 2026): 🧩 Skupiny — zoznam, editor, chip, zoskupenie
    "/flow.js": ("flow.js", "application/javascript; charset=utf-8"),   # F4 (5. 11. 2026): lehota „čaká sa", Vyriešené vs. akcie, 📅 udalosť
    "/groups_auto.js": ("groups_auto.js", "application/javascript; charset=utf-8"),   # F5a/F5c (5. 11. 2026): celá skupina klikom + automatika skupiny
    "/groups_suggest.js": ("groups_suggest.js", "application/javascript; charset=utf-8"),   # F5b (5. 11. 2026): odporúčanie pre skupinu
    "/navrhy_karta.js": ("navrhy_karta.js", "application/javascript; charset=utf-8"),   # karta „Návrhy (N)“ nad zoznamom Triage (19. 11. 2026)
    "/reports.js": ("reports.js", "application/javascript; charset=utf-8"),   # F1 ranný súhrn (6. 11. 2026): stránka Hlásenia + nastavenia
    "/automatizacia.js": ("automatizacia.js", "application/javascript; charset=utf-8"),   # A1 AUTOMATIZÁCIA (9. 11. 2026): modul/dlaždica UI
    "/dokumenty.js": ("dokumenty.js", "application/javascript; charset=utf-8"),   # modul Dokumenty (18. 11. 2026): archív dokladov
    "/vysledky.js": ("vysledky.js", "application/javascript; charset=utf-8"),   # modul Výsledky (20. 11. 2026): čo kancelária spravila – Moje / Systém (používa ho aj mobil)
    "/grafy.js": ("grafy.js", "application/javascript; charset=utf-8"),         # spoločné kreslenie malých grafov bez knižnice (20. 11. 2026)
    "/vysledky.css": ("vysledky.css", "text/css; charset=utf-8"),               # štýly modulu Výsledky a grafov (plná verzia aj mobil)
    "/m/m_vysledky.js": ("m/m_vysledky.js", "application/javascript; charset=utf-8"),   # mobil: Výsledky z „Viac“ (20. 11. 2026)
    "/mcp.js": ("mcp.js", "application/javascript; charset=utf-8"),   # modul MCP (26. 11. 2026): MCP pripojenia inštalácie a ich stav
    "/projekty.js": ("projekty.js", "application/javascript; charset=utf-8"),   # modul Projekty (19. 11. 2026): zoznam projektov, vlastná evidencia, stav centrály
    "/komunikacia.js": ("komunikacia.js", "application/javascript; charset=utf-8"),   # menu Komunikácia v1 (16. 11. 2026): osoby, profily, poistka (len správca)
    "/komunikacia_prilohy.js": ("komunikacia_prilohy.js", "application/javascript; charset=utf-8"),   # Komunikácia v2 krok 4 (16. 11. 2026): prílohy podľa typu v karte osoby
    "/komunikacia_osoba.js": ("komunikacia_osoba.js", "application/javascript; charset=utf-8"),   # Komunikácia v2 krok 6 (16. 11. 2026): nastavenia z mosta v karte osoby + nová osoba
    "/komunikacia_kanaly.js": ("komunikacia_kanaly.js", "application/javascript; charset=utf-8"),   # Komunikácia v2 krok 8 (16. 11. 2026): záložka Kanály — boty, Telegram skupiny, členovia
    "/komunikacia_skupiny.js": ("komunikacia_skupiny.js", "application/javascript; charset=utf-8"),   # Komunikácia v2 krok 8b (16. 11. 2026): záložka Skupiny — pravidlá skupín a členovia
    "/settings_fold.js": ("settings_fold.js", "application/javascript; charset=utf-8"),   # F3 firewall/UX (11. 11. 2026): Nastavenia — sekcie predvolene zbalené
    "/msgw/widget.js": ("msgwidget.js", "application/javascript; charset=utf-8"),   # F8 E4 (5. 10. 2026): plávajúce okno, vkladá nginx do každého modulu
    "/msgw/widget.css": ("msgwidget.css", "text/css; charset=utf-8"),
    # Mobilné zobrazenie M1 (17. 11. 2026, plans/plan-mobilne-zobrazenie-v1): samostatná obrazovka nad tým istým rozhraním
    "/m": ("m/index.html", "text/html; charset=utf-8"),
    "/m/": ("m/index.html", "text/html; charset=utf-8"),
    "/m/m.css": ("m/m.css", "text/css; charset=utf-8"),
    "/m/m.js": ("m/m.js", "application/javascript; charset=utf-8"),
    "/m/m_posta.js": ("m/m_posta.js", "application/javascript; charset=utf-8"),
    "/m/m_odpovede.js": ("m/m_odpovede.js", "application/javascript; charset=utf-8"),
    "/m/m_ulohy.js": ("m/m_ulohy.js", "application/javascript; charset=utf-8"),   # mobil: Úlohy, Kalendár, Prípady (18. 11. 2026)
    "/m/m_kalendar.js": ("m/m_kalendar.js", "application/javascript; charset=utf-8"),
    "/m/m_pripady.js": ("m/m_pripady.js", "application/javascript; charset=utf-8"),
    "/m/m_spravy.js": ("m/m_spravy.js", "application/javascript; charset=utf-8"),   # mobil: Správy, Skupiny, Nastavenia (18. 11. 2026)
    "/m/m_spravy_vlakno.js": ("m/m_spravy_vlakno.js", "application/javascript; charset=utf-8"),
    "/m/m_skupiny.js": ("m/m_skupiny.js", "application/javascript; charset=utf-8"),
    "/m/m_skupiny_auto.js": ("m/m_skupiny_auto.js", "application/javascript; charset=utf-8"),   # mobil: karta „Automatika skupiny“ + značka „návrh“ (19. 11. 2026)
    "/m/m_navrhy.js": ("m/m_navrhy.js", "application/javascript; charset=utf-8"),   # mobil: karta „Návrhy (N)“ navrchu Pošty (19. 11. 2026)
    "/m/m_nastavenia.js": ("m/m_nastavenia.js", "application/javascript; charset=utf-8"),
    "/m/m_centrala_zapnutie.js": ("m/m_centrala_zapnutie.js", "application/javascript; charset=utf-8"),   # mobil: časť „Zapnutie centrály“ v karte Centrála (19. 11. 2026)
    "/m/m_projekty.js": ("m/m_projekty.js", "application/javascript; charset=utf-8"),   # mobil: Projekty – zoznam, filter, detail (19. 11. 2026, len čítanie)
    "/m/m_viac.js": ("m/m_viac.js", "application/javascript; charset=utf-8"),
    "/m/m_start.js": ("m/m_start.js", "application/javascript; charset=utf-8"),
    "/m_ponuka.js": ("m_ponuka.js", "application/javascript; charset=utf-8"),   # ponuka mobilného zobrazenia na úzkom displeji
    "/tokens.js": ("tokens.js", "application/javascript; charset=utf-8"),
    "/login.js": ("login.js", "application/javascript; charset=utf-8"),
    "/vendor/marked.min.js": ("vendor/marked.min.js", "application/javascript; charset=utf-8"),
    "/vendor/purify.min.js": ("vendor/purify.min.js", "application/javascript; charset=utf-8"),
}
ASSET_TYPES = {"png": "image/png", "ico": "image/x-icon", "svg": "image/svg+xml",
               "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp",
               "js": "application/javascript; charset=utf-8", "css": "text/css; charset=utf-8"}


def send_file(h, fname, ctype):
    path = os.path.join(UI_DIR, fname)
    if not os.path.isfile(path):
        h._send("404", code=404)
        return True
    with open(path, "rb") as f:
        data = f.read()
    if fname.endswith(".html"):   # jazyková vrstva (22. 11. 2026): jazyk požiadavky a značka slovníka do stránky
        from src.api import routes_i18n
        data = routes_i18n.html(h, data)
    h._send(data, ctype)
    return True


def handle_get(h, path):
    """True = statická odpoveď odoslaná (vrátane 404 pre zlé /assets/ cesty)."""
    if path in STATIC:
        if path in ("/", "/index.html", "/m", "/m/", "/portal") and not h._auth_user():   # appka len po prihlásení
            return send_file(h, "login.html", "text/html; charset=utf-8")
        if path == "/m_ponuka.js":   # ponuka mobilného zobrazenia len tam, kde ju inštalácia zapla (ui.mobile_offer = "1"); inak prázdny súbor
            from src.store import db
            if (db.APP_DEFAULTS.get("ui.mobile_offer") or "") != "1":
                h._send(Tx("/* ponuka mobilného zobrazenia je vypnutá (ui.mobile_offer) */"), "application/javascript; charset=utf-8")
                return True
        fname, ctype = STATIC[path]
        return send_file(h, fname, ctype)
    if path.startswith("/i18n/"):   # slovník obrazovky (verejný – treba ho už na prihlasovacej obrazovke)
        from src.api import routes_i18n
        return routes_i18n.handle_get(h, path)
    if path == "/login.html":
        return send_file(h, "login.html", "text/html; charset=utf-8")
    if path == "/favicon.ico":
        return send_file(h, "assets/favicon.ico", "image/x-icon")
    if path.startswith("/assets/"):
        rel = path[len("/assets/"):]
        if not rel or "/" in rel or ".." in rel:   # bez vnorenia / traversal
            h._send("404", code=404)
            return True
        ext = rel.rsplit(".", 1)[-1].lower()
        return send_file(h, os.path.join("assets", rel), ASSET_TYPES.get(ext, "application/octet-stream"))
    return False
