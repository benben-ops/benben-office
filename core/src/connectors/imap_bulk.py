"""F2 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §6): IMAP operácie nad správami
MIMO INBOXu — obnova z Archívu/Koša do Doručených a trvalé vymazanie z Koša.

Prečo samostatný modul: po MOVE (archív/kôš) má správa v cieľovom priečinku INÝ UID a emails.raw_uid je zastaraný
(ukazuje na pôvodný INBOX uid, ktorý môže patriť inej správe). Preto sa správa hľadá podľa RFC822 Message-ID
(UID SEARCH HEADER Message-ID — overený vzor imap_client.find_uid_by_message_id) priamo v zdrojovom priečinku.

restore: Kôš → UID MOVE do INBOX (RFC 6851, Gmail aj bežný IMAP).
         Gmail archív (\\All = „Všetky správy") → UID COPY do INBOX (pridá štítok Doručené); MOVE von z All Mail
         by správu v Gmaile presunul do Koša. ** NEOVERENÉ live ** — účet test-example-org mal 5. 11. 2026
         AUTHENTICATIONFAILED, live test obnovy z archívu sa odkladá (TESTING-PROTOCOL T1.7 vzor).
purge:   +\\Deleted + EXPUNGE v Koši (NEZVRATNÉ) — len pre správy vo folder='trash'.

Používa imap_client.connect (volané až pri behu → testy ho nahrádzajú helpers.patched_imap) a jeho privátne
pomocníky _special_folders/_trash_folder/_safe_logout (rovnaký vzor ako actions_flags → imap_client).
"""
import imaplib

from src.connectors import imap_client
from src.i18n import Tx


def _uids(typ, data):
    if typ != "OK" or not data or not data[0]:
        return []
    return [u.decode() if isinstance(u, bytes) else str(u) for u in data[0].split()]


def _hladaj(conn, mid):
    """A3 (1. 12. 2026): hľadanie podľa Message-ID rovnako bezpečne ako imap_client.find_uid_by_message_id – hodnota je hlavička od
    odosielateľa a imaplib argumenty do úvodzoviek neobaľuje. Hodnota s úvodzovkou, spätnou lomkou alebo riadiacim znakom (aj prázdna)
    sa na server neposiela (→ prázdny zoznam = správa sa nenašla), ostatné ide ako jeden reťazec v úvodzovkách."""
    mid = str(mid or "")
    if not mid or imap_client._MID_ZAKAZANE_RE.search(mid):
        return []
    return _uids(*conn.uid("SEARCH", None, "HEADER", "Message-ID", '"%s"' % mid))


def bulk_by_message_id(account, items, source, op, folder="INBOX"):
    """items = [(key, message_id)], source ∈ archived|trash, op ∈ restore|purge.
    → (applied: {key: nový INBOX uid | None}, failed: {key: chyba}). Jedno spojenie na účet.
    Chyby s predponou 'permanent:' sa neopakujú (rovnaký význam ako v imap_client._bulk_apply)."""
    if not items:
        return {}, {}
    conn = imap_client.connect(account)
    try:
        gmail_archiv = False
        if source == "archived":
            src, gmail_archiv = imap_client._archive_folder(conn)   # 27. 11. 2026: archív aj na bežných schránkach (nielen Gmail \\All)
        else:
            src = imap_client._trash_folder(conn)
        if not src:
            return {}, {k: Tx("permanent: zdrojový priečinok (archív/kôš) nenájdený") for k, _ in items}
        conn.select('"%s"' % src)   # read-write
        applied, failed = {}, {}
        for key, mid in items:
            try:
                uids = _hladaj(conn, mid)
                if not uids:
                    failed[key] = Tx("permanent: správa sa v priečinku nenašla (už presunutá alebo vymazaná)")
                    continue
                uid = uids[-1]
                if op == "purge":
                    typ, _ = conn.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
                elif source == "archived" and gmail_archiv:
                    typ, _ = conn.uid("COPY", uid, '"%s"' % folder)   # Gmail \All: COPY = pridať štítok INBOX (neoverené live)
                else:
                    typ, _ = conn.uid("MOVE", uid, '"%s"' % folder)
                if typ == "OK":
                    applied[key] = None
                else:
                    failed[key] = Tx("server nevrátil OK")
            except (imaplib.IMAP4.error, OSError) as e:
                failed[key] = f"{type(e).__name__}: {str(e)[:120]}"
        if op == "purge":
            if applied:
                conn.expunge()
            return applied, failed
        if applied:   # nový UID v Doručených → emails.raw_uid + email_locations (inak až po ďalšom stiahnutí)
            conn.select(folder)
            for key, mid in items:
                if key not in applied:
                    continue
                try:
                    u = _hladaj(conn, mid)
                    applied[key] = int(u[-1]) if u else None
                except (imaplib.IMAP4.error, OSError, ValueError):
                    applied[key] = None
        return applied, failed
    finally:
        imap_client._safe_logout(conn)
