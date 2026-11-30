"""Spoločné pomôcky modulov actions_* – čas, koreň projektu, zápis rozhodnutia (krok 12b, 16. 11. 2026: vyčlenené z actions.py bez zmeny logiky; volajúci ďalej používajú actions.* – spätný import v actions.py)."""
import os
from datetime import datetime, timezone

from src.modules import mail_state

_record = mail_state.record_decision

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _now():
    return datetime.now(timezone.utc).isoformat()


def _epoch():
    return int(datetime.now(timezone.utc).timestamp())
