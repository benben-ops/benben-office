"""Automatické správy v pošte (bezpečnostné opravy – vlna 2, A11, 1. 12. 2026).

Správa, ktorú poslal automat (odpoveď v neprítomnosti, potvrdenie prijatia, hromadná pošta), sa do režimu Auto nepúšťa: dva automaty by
si odpovedali dokola, kým sa neminie denný limit. Rozpoznanie podľa hlavičiek (RFC 3834): `Auto-Submitted` s inou hodnotou než `no`
alebo `Precedence: bulk | auto_reply`. Príznak sa zisťuje pri sťahovaní (imap_client._parse_header_fields → kľúč `automat`) a ukladá
do stĺpca `emails.automat` (add-only, db_schema_v6.COLUMNS_V6). Kým stĺpec v databáze nie je (skript centrály pred reštartom služby),
všetko sa správa ako doteraz – žiadna správa nie je označená.
Naše odpovede režimu Auto nesú `Auto-Submitted: auto-replied` (smtp_client.send_mail, parameter auto)."""
import sqlite3

PRECEDENCE = ("bulk", "auto_reply")


def z_hlaviciek(msg):
    """email.message.Message → True, ak správu podľa hlavičiek poslal automat."""
    auto = str(msg.get("Auto-Submitted") or "").split(";", 1)[0].strip().lower()
    return bool(auto and auto != "no") or str(msg.get("Precedence") or "").strip().lower() in PRECEDENCE


def oznac(conn, e):
    """Po uložení stiahnutej správy (pipeline/sync.py): zapíše príznak automatu. Bez commitu – commit robí volajúci spolu so správou."""
    if not e.get("automat"):
        return
    try:
        conn.execute("UPDATE emails SET automat=1 WHERE user_id=? AND id=?", (e.get("user_id", 1), e["id"]))
    except sqlite3.OperationalError:   # stĺpec ešte nie je (databáza pred migráciou) – príznak sa nezapíše, nič iné sa nemení
        pass


def z_mailov(conn, user_id, email_ids):
    """Z daných Message-ID vráti množinu tých, ktoré sú označené ako automat."""
    ids = [i for i in (email_ids or ()) if i]
    if not ids:
        return set()
    try:
        return {r[0] for r in conn.execute("SELECT id FROM emails WHERE user_id=? AND automat=1 AND id IN (%s)" % ",".join("?" * len(ids)),
                                           [int(user_id)] + ids)}
    except sqlite3.OperationalError:
        return set()


def vsetky(conn, user_id, email_ids):
    """True, ak je aspoň jedna správa a VŠETKY sú od automatu (nová pošta prípadu neobsahuje nič od človeka)."""
    ids = {i for i in (email_ids or ()) if i}
    return bool(ids) and z_mailov(conn, user_id, ids) == ids
