"""Udalosti kalendára v zozname povolených akcií (24. 11. 2026) — aby centrála zapísala udalosť zo správy správcu (napr. snímka pozvánky)
bez väzby na e-mail a bez priameho zápisu do databázy. Vzor: src/ai/actions_ulohy.py. Samostatný súbor kvôli limitu 800 riadkov.

Registrácia: orchestrator_v6 na konci registra volá `ACTIONS.update(actions_udalosti.ACTIONS)`.
  events_open {od?, do?, limit?}                                                        čítanie: udalosti používateľa v rozsahu dátumov (s id)
  create_event_manual {summary, date, time?, date_end?, time_end?, location?, notes?}   zápis: ručná udalosť (aj viacdňová)
  update_event_manual {event_id, summary?, date?, time?, date_end?, time_end?, location?, notes?}   zápis: úprava
  delete_event_manual {event_id}                                                        zápis (deštruktívny): zmazanie
Čas: bez `time` začiatok o 09:00 – rovnako ako create_event z e-mailu a úprava na obrazovke kalendára (služba celodenné udalosti nezapisuje,
plná verzia by pri udalosti bez času ukázala „o 00:00“). Bez `time_end` koniec = začiatok + 60 min v deň `date_end` (bez neho v deň `date`).
Zápisy idú cez návrh a potvrdenie; vykonanie volá funkcie src/modules/actions_events.py (create_event_manual / update_event / delete_event)
a zapíše audit (event_create / event_update / event_delete s aktérom). Všetko viazané na vlastníka – cudzia udalosť = „udalosť nenájdená“.
Nič sa nikomu neposiela (akcie nemajú `firewall`, poistka komunikácie sa ich netýka).
"""
import re
from datetime import date, datetime, timedelta

from src.store import db
from src.modules import actions_events
from src.ai.actions_ulohy import _datum, _zapis
from src.i18n import Tx, Tx_

LIMIT_MAX = 200
CAS_BEZ = "09:00"          # začiatok bez času – zvyklosť služby (actions_events.create_event, ui/app_pohlady.js eventSave)
TRVANIE_MIN = 60           # koniec bez času – rovnaké predvolené trvanie ako create_event
_CAS = re.compile(r"^\d{2}:\d{2}$")
_CASOVE = ("date", "time", "date_end", "time_end")


def _cas(v, nazov):
    """'' | 'HH:MM' → to isté; inak ValueError."""
    v = str(v or "").strip()
    if not v:
        return ""
    if not _CAS.match(v) or int(v[:2]) > 23 or int(v[3:]) > 59:
        raise ValueError(Tx("{nazov} musí byť čas v tvare HH:MM", nazov=nazov))
    return v


def termin(a):
    """Argumenty → (start, end) ISO 'RRRR-MM-DDTHH:MM:00' bez časového pásma (ako create_event); chyba → ValueError so slovenským textom."""
    d = _datum(a.get("date"), "date")
    if not d:
        raise ValueError(Tx("chýba povinný argument {k}", k="date"))
    de = _datum(a.get("date_end"), "date_end") or d
    t, te = _cas(a.get("time"), "time") or CAS_BEZ, _cas(a.get("time_end"), "time_end")
    if de < d:
        raise ValueError(Tx("date_end nesmie byť pred date"))
    start = datetime.fromisoformat(f"{d}T{t}:00")
    end = datetime.fromisoformat(f"{de}T{te}:00") if te else datetime.combine(date.fromisoformat(de), start.time()) + timedelta(minutes=TRVANIE_MIN)
    if end <= start:
        raise ValueError(Tx("koniec udalosti musí byť po začiatku"))
    return start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")


def _udalost(conn, uid, event_id):
    return conn.execute("SELECT id, summary, start, end FROM events WHERE id=? AND user_id=?", (str(event_id or ""), int(uid))).fetchone()


# ── čítanie ──────────────────────────────────────────────────────────────────
def _read_open(conn, uid, od=None, do=None, limit=None, **_):
    """Udalosti používateľa, ktoré zasahujú do rozsahu [od, do] (dátumy vrátane). Bez `od` = od dnes; bez `do` = bez konca.
    Zoradené podľa začiatku."""
    try:
        od = _datum(od, "od") or datetime.now().astimezone().strftime("%Y-%m-%d")
        do = _datum(do, "do")
    except ValueError as e:
        return {"error": str(e)}
    if do and do < od:
        return {"error": Tx("do nesmie byť pred od")}
    rows = conn.execute("SELECT id, summary, start, end, location, notes, source, linked_email_id FROM events WHERE user_id=? ORDER BY start",
                        (int(uid),)).fetchall()
    out = []
    for r in rows:
        s = str(r["start"] or "")[:10]
        k = str(r["end"] or "")[:10] or s
        if not s or k < od or (do and s > do):
            continue
        out.append({"id": str(r["id"]), "summary": r["summary"] or "", "start": r["start"] or "", "end": r["end"] or "",
                    "location": r["location"] or "", "notes": r["notes"] or "", "source": r["source"] or "",
                    "z_mailu": bool(r["linked_email_id"])})
    n = min(int(limit or LIMIT_MAX), LIMIT_MAX)
    return {"pocet": len(out), "od": od, "do": do, "udalosti": out[:n]}


# ── zápis ────────────────────────────────────────────────────────────────────
def _v_create(conn, uid, a):
    if not str(a.get("summary") or "").strip():
        return False, Tx("prázdny názov udalosti")
    try:
        termin(a)
    except ValueError as e:
        return False, str(e)
    return True, None


def _v_update(conn, uid, a):
    if not _udalost(conn, uid, a.get("event_id")):
        return False, Tx("udalosť nenájdená")
    if all(a.get(k) is None for k in ("summary", "location", "notes") + _CASOVE):
        return False, Tx("nič na úpravu")
    if a.get("summary") is not None and not str(a["summary"]).strip():
        return False, Tx("prázdny názov udalosti")
    if any(a.get(k) is not None for k in _CASOVE):
        if not str(a.get("date") or "").strip():
            return False, Tx("zmena času udalosti vyžaduje date (a podľa potreby time, date_end, time_end)")
        try:
            termin(a)
        except ValueError as e:
            return False, str(e)
    return True, None


def _v_delete(conn, uid, a):
    if not _udalost(conn, uid, a.get("event_id")):
        return False, Tx("udalosť nenájdená")
    return True, None


def _exec_create(uid, a, actor):
    start, end = termin(a)
    res = actions_events.create_event_manual(uid, a.get("summary"), start, end, a.get("location") or "", a.get("notes") or "")
    _zapis(uid, actor, "event_create", res.get("event_id"), res, f"start={start} end={end} nazov={str(a.get('summary') or '')[:120]}")
    return res


def _exec_update(uid, a, actor):
    start = end = None
    if any(a.get(k) is not None for k in _CASOVE):
        start, end = termin(a)
    res = actions_events.update_event(a.get("event_id"), uid, summary=a.get("summary"), start=start, end=end,
                                      location=a.get("location"), notes=a.get("notes"))
    polia = [k for k in ("summary", "location", "notes") if a.get(k) is not None] + (["start", "end"] if start else [])
    _zapis(uid, actor, "event_update", a.get("event_id"), res, "polia=" + ",".join(polia) + (f" start={start} end={end}" if start else ""))
    return res


def _exec_delete(uid, a, actor):
    conn = db.get_conn()
    try:
        u = _udalost(conn, uid, a.get("event_id"))
    finally:
        conn.close()
    res = actions_events.delete_event(a.get("event_id"), uid)
    _zapis(uid, actor, "event_delete", a.get("event_id"), res,
           f"start={(u['start'] if u else '') or '-'} nazov={str((u['summary'] if u else '') or '')[:120]}")
    return res


def _kedy(start, end):
    return start[:16].replace("T", " ") + " – " + (end[11:16] if end[:10] == start[:10] else end[:16].replace("T", " "))


def _label_create(conn, uid, a):
    try:
        kedy = _kedy(*termin(a))
    except ValueError:
        kedy = "?"
    return Tx("Vytvoriť udalosť: {nazov} ({kedy})", nazov=str(a.get("summary") or "")[:80], kedy=kedy)


def _label_update(conn, uid, a):
    u = _udalost(conn, uid, a.get("event_id"))
    return Tx("Upraviť udalosť: {nazov}", nazov=str((u["summary"] if u else "") or "")[:80])


def _label_delete(conn, uid, a):
    u = _udalost(conn, uid, a.get("event_id"))
    return Tx("Zmazať udalosť: {nazov} ({kedy})", nazov=str((u["summary"] if u else "") or "")[:80],
              kedy=_kedy(str(u["start"] or ""), str(u["end"] or "")) if u else "?")


_ID = {"event_id": {"type": "str", "required": True, "max": 64, "desc": "id udalosti (z events_open)"}}
_POLIA = {"date": {"type": "str", "max": 10, "desc": "deň začiatku RRRR-MM-DD"},
          "time": {"type": "str", "max": 5, "desc": "čas začiatku HH:MM; bez neho 09:00"},
          "date_end": {"type": "str", "max": 10, "desc": "deň konca RRRR-MM-DD (viacdňová udalosť); bez neho deň začiatku"},
          "time_end": {"type": "str", "max": 5, "desc": "čas konca HH:MM; bez neho začiatok + 60 min v deň konca"},
          "location": {"type": "str", "max": 200}, "notes": {"type": "str", "max": 4000}}

ACTIONS = {
    "events_open": {"kind": "read", "handler": _read_open,
                    "schema": {"od": {"type": "str", "max": 10, "desc": "udalosti, ktoré končia v tento deň alebo neskôr (RRRR-MM-DD); bez neho dnes"},
                               "do": {"type": "str", "max": 10, "desc": "udalosti, ktoré začínajú najneskôr v tento deň (RRRR-MM-DD)"},
                               "limit": {"type": "int", "min": 1, "max": LIMIT_MAX}},
                    "desc": "Udalosti kalendára používateľa v rozsahu dátumov: {pocet, od, do, udalosti[{id, summary, start, end, location, notes, source, z_mailu}]}."},
    "create_event_manual": {"kind": "write", "destructive": False, "label": Tx_("Vytvoriť udalosť"), "label_fn": _label_create, "actor_arg": True,
                            "schema": {"summary": {"type": "str", "required": True, "max": 200}, **_POLIA,
                                       "date": {**_POLIA["date"], "required": True}},
                            "validate": _v_create, "exec": _exec_create, "desc": "Ručná udalosť kalendára bez väzby na e-mail (aj viacdňová)."},
    "update_event_manual": {"kind": "write", "destructive": False, "label": Tx_("Upraviť udalosť"), "label_fn": _label_update, "actor_arg": True,
                            "schema": {**_ID, "summary": {"type": "str", "max": 200}, **_POLIA},
                            "validate": _v_update, "exec": _exec_update,
                            "desc": "Zmení len uvedené polia; zmena času = nové date (+ time?, date_end?, time_end?) podľa pravidiel create_event_manual."},
    "delete_event_manual": {"kind": "write", "destructive": True, "label": Tx_("Zmazať udalosť"), "label_fn": _label_delete, "actor_arg": True,
                            "schema": dict(_ID), "validate": _v_delete, "exec": _exec_delete, "desc": "Natrvalo zmaže udalosť z kalendára."},
}
