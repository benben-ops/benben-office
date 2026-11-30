"""Stav mailu v DB po ÚSPEŠNOM IMAP zápise (V6 F0.1) — jediné miesto, kde sa mení
emails.unread/starred/folder na základe akcie usera. Volá ho actions_flags (okamžite po OK
od servera) aj pending.retry (po neskoršom OK). Bez IMAP OK sa DB nemení.

op ∈ seen|unseen|flag|unflag|archive|trash  ↔  akcia mark_read|mark_unread|flag|unflag|archive|delete
"""
import uuid
from datetime import datetime, timezone

from src.modules import autoproc

ACTION_TO_OP = {"mark_read": "seen", "mark_unread": "unseen", "flag": "flag", "unflag": "unflag",
                "archive": "archive", "delete": "trash",
                "restore": "inbox"}   # F2 (5. 11. 2026): obnova z Archívu/Koša do Doručených (actions_bulk + imap_bulk)
OP_TO_ACTION = {v: k for k, v in ACTION_TO_OP.items()}

# op → SET klauzula (konštanty, nie user-vstup)
_OP_SET = {
    "seen": "unread=0",
    "unseen": "unread=1, ai_done=0",          # znova spracovať pri ďalšom behu triage
    "flag": "starred=1",
    "unflag": "starred=0",
    "archive": "folder='archived', unread=0",
    "trash": "folder='trash', unread=0",
    "inbox": "folder='INBOX'",                # F2: restore — unread/starred ostávajú, raw_uid dopĺňa actions_bulk
}
# akcie, po ktorých sa učí autoproc (návrh uzavrieť ako approved/changed) — flag/unflag nie sú návrhy
_LEARN_ACTIONS = {"mark_read", "mark_unread", "archive", "delete", "create_task", "reply"}


def _now():
    return datetime.now(timezone.utc).isoformat()


def drop_locations(conn, user_id, email_id):
    """Po archive/trash: INBOX kópie zanikli (MOVE mení uid) → locations mailu preč."""
    conn.execute("DELETE FROM email_locations WHERE user_id=? AND email_id=?", (user_id, email_id))


def record_decision(conn, email_id, atype, user_id):
    """Rozhodnutie usera (learning, append-only). UUID id (cross-PC sync). Volá autoproc len pre
    akcie, ktoré sú návrhmi (flag/unflag by inak omylom uzavreli návrh ako 'changed')."""
    conn.execute(
        """INSERT INTO decisions(id, user_id, email_id, type, state, recorded_at, executed_at)
           VALUES (?, ?, ?, ?, 'executed', ?, ?)""",
        (str(uuid.uuid4()), user_id, email_id, atype, _now(), _now()),
    )
    if atype in _LEARN_ACTIONS:
        autoproc.on_decision(conn, user_id, email_id, atype)


def apply_db(conn, user_id, rowid, email_id, op):
    """DB zmena po IMAP OK (bez commitu — volajúci commitne spolu s auditom)."""
    conn.execute(f"UPDATE emails SET {_OP_SET[op]} WHERE rowid=? AND user_id=?", (rowid, user_id))
    if op in ("archive", "trash"):
        drop_locations(conn, user_id, email_id)
    record_decision(conn, email_id, OP_TO_ACTION[op], user_id)
