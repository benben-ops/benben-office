"""Kôš a Archív v zozname povolených akcií (25. 11. 2026) — aby centrála vedela nájsť správu, ktorá sa omylom dostala do Koša
(hromadné „Kôš“ 25. 11. 2026), a vrátiť ju do Doručených bez priameho prístupu do databázy. Samostatný súbor kvôli limitu 800 riadkov.

Registrácia: orchestrator_v6 na konci registra volá `ACTIONS.update(actions_kos.ACTIONS)` (vzor actions_ulohy).
  trash_open {odosielatel?, priecinok?, limit?}    čítanie: správy v Koši (alebo v Archíve) – id, od, predmet, dátum, kategória, hviezdička
  restore_mail {ids? | odosielatel?, limit?}       zápis: obnova z Koša/Archívu do Doručených (IMAP-first, tá istá akcia restore ako
                                                   obrazovka – actions_bulk.start: bulk_log + súhrnný audit s aktérom + audit každej správy)
Zápis ide cez návrh a potvrdenie ako ostatné akcie; všetko je viazané na vlastníka (cudzia správa = „nenájdená“). Nič sa neposiela
(len presun v schránke používateľa) – komunikačná poistka (spec „firewall“) sa preto akcií netýka.
"""
from src.modules import actions_bulk
from src.i18n import Tx, Tx_

LIMIT_MAX = 200
LIMIT_PREDVOLENY = 50
PRIECINKY = ("trash", "archived")


def _filter_odosielatel(odosielatel):
    """'adresa@doména' → (lower(from_addr)=?), 'doména' / '@doména' → (lower(domain)=?); prázdne → bez filtra."""
    v = str(odosielatel or "").strip().lower().strip("<>")
    if not v:
        return "", ()
    if "@" in v and not v.startswith("@"):
        return " AND lower(from_addr)=?", (v,)
    return " AND lower(domain)=?", (v.lstrip("@"),)


def _ids(text):
    """'12, 13 14' → [12, 13, 14]; neplatné → ValueError."""
    out = []
    for kus in str(text or "").replace(",", " ").split():
        if not kus.isdigit():
            raise ValueError(Tx("ids musí byť zoznam čísel oddelených čiarkou (rowid z trash_open)"))
        out.append(int(kus))
    return out


def _spravy(conn, uid, priecinky, ids=None, odosielatel=None, limit=None):
    """Správy používateľa v daných priečinkoch podľa zoznamu rowid alebo odosielateľa/domény, najnovšie prvé."""
    q = ",".join("?" * len(priecinky))
    sql = (f"SELECT rowid, from_name, from_addr, domain, subject, date, ts, ai_category, starred, folder FROM emails "
           f"WHERE user_id=? AND folder IN ({q})")
    par = [int(uid), *priecinky]
    if ids:
        sql += f" AND rowid IN ({','.join('?' * len(ids))})"
        par += ids
    f_sql, f_par = _filter_odosielatel(odosielatel)
    sql += f_sql + " ORDER BY ts DESC LIMIT ?"
    par += [*f_par, min(int(limit or LIMIT_PREDVOLENY), LIMIT_MAX)]
    return conn.execute(sql, par).fetchall()


# ── čítanie ──────────────────────────────────────────────────────────────────
def _read_trash(conn, uid, odosielatel=None, priecinok=None, limit=None, **_):
    priecinok = priecinok or "trash"
    rows = _spravy(conn, uid, (priecinok,), odosielatel=odosielatel, limit=limit)
    return {"priecinok": priecinok, "pocet": len(rows), "spravy": [
        {"id": r["rowid"], "od": r["from_name"] or r["from_addr"] or "", "adresa": r["from_addr"] or "", "predmet": r["subject"] or "",
         "datum": r["date"] or "", "kategoria": r["ai_category"] or "", "hviezdicka": bool(r["starred"])} for r in rows]}


# ── zápis ────────────────────────────────────────────────────────────────────
def _vyber(conn, uid, a):
    """Správy na obnovu podľa argumentov (ids má prednosť pred odosielateľom). ValueError pri chybnom vstupe."""
    ids = _ids(a.get("ids")) if a.get("ids") else None
    if ids is not None and len(ids) > LIMIT_MAX:
        raise ValueError(Tx("najviac {n} správ naraz", n=LIMIT_MAX))
    if not ids and not str(a.get("odosielatel") or "").strip():
        raise ValueError(Tx("zadaj ids (rowid z trash_open) alebo odosielatel (adresa alebo doména)"))
    return _spravy(conn, uid, PRIECINKY, ids=ids, odosielatel=None if ids else a.get("odosielatel"),
                   limit=len(ids) if ids else a.get("limit"))


def _v_restore(conn, uid, a):
    try:
        rows = _vyber(conn, uid, a)
    except ValueError as e:
        return False, str(e)
    if not rows:
        return False, Tx("v Koši ani v Archíve sa nenašla žiadna taká správa")
    return True, None


def _label_restore(conn, uid, a):
    try:
        rows = _vyber(conn, uid, a)
    except ValueError:
        rows = []
    prvy = (rows[0]["subject"] or "")[:60] if rows else ""
    return Tx("Obnoviť do Doručených – počet správ: {n} (napr. „{predmet}“)", n=len(rows), predmet=prvy)


def _exec_restore(uid, a, actor):
    from src.store import db
    conn = db.get_conn()
    try:
        rowids = [r["rowid"] for r in _vyber(conn, uid, a)]
    finally:
        conn.close()
    if not rowids:
        return {"ok": False, "error": Tx("v Koši ani v Archíve sa nenašla žiadna taká správa")}
    res = actions_bulk.start(uid, "restore", rowids, actor=actor, sync=True)   # synchrónne: skript centrály je samostatný proces
    if not res.get("ok"):
        return res
    return {"ok": True, "obnovene": len(res.get("applied") or []), "zlyhalo": res.get("failed") or [], "bulk_id": res.get("bulk_id"),
            "audit_id": res.get("audit_id")}


_ODOSIELATEL = {"type": "str", "max": 200, "desc": "e-mail odosielateľa alebo doména (bez @ alebo s @ na začiatku = doména)"}
_LIMIT = {"type": "int", "min": 1, "max": LIMIT_MAX, "desc": "najviac N správ (predvolene 50, najviac 200)"}

ACTIONS = {
    "trash_open": {"kind": "read", "handler": _read_trash,
                   "schema": {"odosielatel": _ODOSIELATEL, "priecinok": {"type": "str", "max": 10, "enum": PRIECINKY, "desc": "trash (predvolene) | archived"},
                              "limit": _LIMIT},
                   "desc": "Správy v Koši (alebo v Archíve) používateľa, najnovšie prvé: {priecinok, pocet, spravy[{id (rowid), od, adresa, predmet, datum, kategoria, hviezdicka}]}."},
    "restore_mail": {"kind": "write", "destructive": False, "label": Tx_("Obnoviť správy z Koša alebo Archívu do Doručených"), "label_fn": _label_restore,
                     "actor_arg": True,
                     "schema": {"ids": {"type": "str", "max": 2000, "desc": "rowid správ z trash_open oddelené čiarkou (najviac 200)"},
                                "odosielatel": _ODOSIELATEL, "limit": _LIMIT},
                     "validate": _v_restore, "exec": _exec_restore,
                     "desc": "Obnova z Koša/Archívu do Doručených (IMAP-first, ako tlačidlo na obrazovke) podľa ids alebo odosielateľa/domény s limitom; nič neposiela."},
}
