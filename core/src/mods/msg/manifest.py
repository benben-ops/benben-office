"""Modul „Správy" (chat-office, F8) — manifest pre registry src/mods (12. 10. 2026).

Schéma a logika modulu sú v src/modules/messages*.py a src/store/db_schema_msg.py (nie tu); manifest existuje preto,
aby /api/modules vrátil kľúč 'msg' a UI (ui/app.js, moduleByKey('msg')) zobrazilo položku „💬 Správy" v ľavom menu.
Bez manifestu bola položka skrytá a Správy boli dostupné len cez plávajúce okno (zistené 12. 10. 2026 zo screenshotu Bohuslava).
"nav" zámerne chýba — položku pridáva app.js sám (inak by bola dvakrát).
"""
from src.i18n import Tx, Tx_

MANIFEST = {
    "key": "msg",
    "name": Tx_("Správy"),
    "description": Tx_("Chat-office: správy medzi používateľmi aplikácie viazané na prípady; e-mail, chat a Telegram v jednom vlákne."),
    "version": "1.1",
    "mail_actions": [],
}


def init_schema(conn):
    """Idempotentné — skutočnú schému drží db_schema_msg.ensure (volané z db_schema_v6)."""
    return None


def handle(action, payload, ctx):
    return {"error": Tx("modul msg nemá akciu '{action}' (Správy používajú /api/msg/*)", action=action)}
