"""Modul „Hlasová asistentka" (9. 11. 2026, pokyn Bohuslava TG) — dlaždica v office.local pre vstup na hlasovú stránku
modulu office-voice (služba hlas-sekretar).

Krok 4 štandardu pripájania modulov (26. 11. 2026, rozhodnutie správcu 4 z 24. 11. 2026): hlasová služba je za bránou kancelárie
(webový server s overením authgate, X-Gate-App hlas) a prihlasuje sa reláciou kancelárie – vlastný kľúč služby zanikol. Akcia `vstup`
preto nič nečíta zo súborov služby a prehliadaču neposiela žiadny kľúč: vráti adresu stránky za bránou na tom istom hostiteľovi,
ktorý použil prehliadač (LAN, Tailscale alebo MagicDNS), s fragmentom #z=portal (stránka vie, že prišla z dlaždice) a voliteľnou kartou.
Port brány je údaj inštalácie v nastavení modulu (`bona_port`). Modul nemá vlastné tabuľky.
"""
import json
import re
from src.i18n import Tx, Tx_

MANIFEST = {
    "key": "hlas",
    "name": Tx_("Hlasová asistentka"),
    "description": Tx_("Vstup na hlasovú asistentku (hovor cez prehliadač, zadania centrále) bez zadávania tokenu – pod prihlásením do aplikácie."),
    "version": "1",
    "nav": {"ic": "🎙", "label": Tx_("Hlasová asistentka")},
    "mail_actions": [],
    "default_config": {
        # krok 4: port brány, za ktorou je hlasová služba (služba sama počúva len na 127.0.0.1). Nový kľúč – starý `port` (8450, priamy
        # vstup na službu) môže ostať v uloženom nastavení modulu, ale už sa nepoužíva.
        "bona_port": 8451,
        "host_map": {},   # 9. 11. 2026 11:17: certifikát z mkcert CA vydaný → mapovanie mien stroja na IP vypnuté (ponechané pre inštalácie bez neho)
    },
}

_HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,120}$")


def init_schema(conn):
    return None


def _config(conn):
    cfg = dict(MANIFEST["default_config"])
    row = conn.execute("SELECT config FROM modules WHERE key=?", (MANIFEST["key"],)).fetchone()
    if row and row[0]:
        try:
            cfg.update(json.loads(row[0]) or {})
        except (TypeError, ValueError):
            pass
    return cfg


def _port(cfg):
    try:
        return int(cfg.get("bona_port") or MANIFEST["default_config"]["bona_port"])
    except (TypeError, ValueError):
        return int(MANIFEST["default_config"]["bona_port"])


def handle(action, payload, ctx):
    conn = ctx["conn"]
    cfg = _config(conn)
    if action == "stav":
        return {"ok": True, "port": _port(cfg)}
    if action == "vstup":
        host = str((payload or {}).get("host") or "").strip()
        if not _HOST_RE.match(host):
            return {"ok": False, "error": Tx("neplatný host")}
        host = (cfg.get("host_map") or {}).get(host.lower(), host)
        tab = str((payload or {}).get("tab") or "").strip()
        tab_q = f"&tab={tab}" if tab in ("hovor", "nastavenia", "dennik") else ""   # N3 (9. 11. 2026): odkaz priamo na kartu (Nastavenia)
        port = _port(cfg)
        return {"ok": True, "url": f"https://{host}:{port}/#z=portal{tab_q}", "host": host, "port": port}
    return {"ok": False, "error": Tx("modul hlas nemá akciu '{action}'", action=action)}
