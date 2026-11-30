"""K0 KOMUNIKÁCIA — idempotentná migrácia (12. 11. 2026, plans/plan-modul-komunikacia-v2 §5 K0):
  users → osoby registrovaní (users.role admin → admin, inak interny; kanál email = users.email, zdroj ucet) + IMAP účty používateľa
  (accounts.email) ako ďalšie e-mail kanály; cases.auto CSV → osoby.auto = 1 (známe fakty: Helka = uctovnik, Lidka = JEDNA osoba
  s 2 e-mailmi, Damius = ziak s tg kanálom a profilom ziak-9; limit_den z cases.auto_daily_limit.<prípad>, model z cases.model.<prípad>);
  case_parties „tg:<chat_id>" → osoba_kanaly tg (neznámy kontakt = nová NEREGISTROVANÁ osoba, profil iny-kontakt; meno s „Prokop" → monk);
  Telegram chat admina (notify._chat_id user 1) → tg kanál osoby admina; rola_pristup podľa SÚČASNÉHO pridelenia modulov (user_modules).
Nič nemaže; cases.auto, cases.auto_daily_limit.*, notify.telegram_chat_id a case_parties ostávajú (kompatibilná vrstva).
Spúšťa sa pri štarte služby (src/api/app.py po db.init_db) a ručne:
  python3 -m src.modules.komunikacia_migracia --dry-run|--apply [--db <cesta>]   (env V6_DB_PATH má prednosť pred config)
Dry-run = všetko v transakcii + rollback, bez audit_log. Apply = commit + audit_log `komunikacia_migracia` (počty)."""
import argparse
import json
import os
import sys

from src.store import db
from src.modules import audit, komunikacia as km
from src.i18n import Tx, Txi

ACTOR = "system"
ACTION = "komunikacia_migracia"

# v3.1 (16. 11. 2026): Helka má profil „ekonom“ výslovne (predvoľba profilu podľa roly zrušená)
# známe fakty (zadanie K0 bod 3) — kľúč osoby → meno, rola, charakter, e-maily; CASE_TO_KNOWN: id prípadu → kľúč
# P1b krok 4 (17. 11. 2026): známe osoby sú údaj inštalácie → config/local-defaults.json (kľúč „komunikacia_migracia“); bez neho prázdne
_LOCAL = db.LOCAL_DEFAULTS.get("komunikacia_migracia") or {}
KNOWN = dict(_LOCAL.get("known") or {})
CASE_TO_KNOWN = dict(_LOCAL.get("case_to_known") or {})
PROFIL_PODLA_MENA = dict(_LOCAL.get("profil_podla_mena") or {})   # časť mena (malými) → profil pre neregistrovaný Telegram kontakt
GENERIC_ROLE = "interny"   # rola z users (ne-admin) — známy fakt ju smie spresniť (uctovnik, ziak)


def _c(counts, key, n=1):
    counts[key] = counts.get(key, 0) + n


def _kanal(conn, counts, oid, kanal, hodnota, primarny=0, zdroj="migracia"):
    try:
        st, owner = km.pridaj_kanal(conn, oid, kanal, hodnota, primarny=primarny, zdroj=zdroj)
    except ValueError as e:
        counts.setdefault("chyby", []).append(f"{kanal}:{hodnota}: {e}")
        return None
    if st == "vlozene":
        _c(counts, "kanaly_nove")
    elif owner != oid:
        counts.setdefault("konflikty", []).append(Txi("{kanal}:{hodnota} patrí osobe {owner}, nie {oid}", kanal=kanal, hodnota=hodnota, owner=owner, oid=oid))
    else:
        _c(counts, "kanaly_existujuce")
    return owner


def _users(conn, user_id, counts):
    for u in conn.execute("SELECT id, name, email, role FROM users ORDER BY id"):
        o = km.osoba_by_ucet(conn, u["id"])
        if not o:
            rola = "admin" if (u["role"] or "") == "admin" else GENERIC_ROLE
            oid = km.nova_osoba(conn, u["name"] or u["email"] or f"user {u['id']}", "registrovany", rola, user_id=user_id,
                                ucet_user_id=u["id"], zdroj="migracia")
            _c(counts, "osoby_nove")
        else:
            oid = o["id"]
            _c(counts, "osoby_existujuce")
        if u["email"] and "@" in u["email"]:
            _kanal(conn, counts, oid, "email", u["email"], primarny=1, zdroj="ucet")
        for a in conn.execute("SELECT email FROM accounts WHERE user_id=? AND COALESCE(email,'')<>'' ORDER BY rowid", (u["id"],)):
            _kanal(conn, counts, oid, "email", a["email"], zdroj="ucet")


def _case_tg_chats(conn, user_id, case_id):
    from src.modules import messages_tg
    out = []
    for p in conn.execute("SELECT addresses FROM case_parties WHERE user_id=? AND case_id=?", (int(user_id), case_id)):
        for a in messages_tg._parse_addresses(p["addresses"]):
            if a.lower().startswith(km.TG_PREFIX) and a[len(km.TG_PREFIX):].lstrip("-").isdigit():
                out.append(a[len(km.TG_PREFIX):])
    return out


def _resolve_known(conn, key):
    k = KNOWN[key]
    for e in k["emaily"]:
        o = km.osoba_by_kanal(conn, "email", e)
        if o:
            return o
    return None


def _auto_cases(conn, user_id, counts):
    from src.modules import case_auto
    for cid in case_auto.list_auto(conn, user_id):
        key = CASE_TO_KNOWN.get(cid)
        known = KNOWN.get(key) if key else None
        o = km.osoba_for_case(conn, user_id, cid) or (_resolve_known(conn, key) if known else None)
        if not o:
            if known:
                oid = km.nova_osoba(conn, known["meno"], "registrovany", known["rola"], user_id=user_id, charakter=known["charakter"], zdroj="migracia")
            elif "@" in cid:
                oid = km.nova_osoba(conn, cid, "registrovany", GENERIC_ROLE, user_id=user_id, zdroj="migracia")
            else:   # prípad bez e-mailu a bez známeho faktu (napr. Telegram kontakt) — meno z účastníka prípadu
                p = conn.execute("SELECT name FROM case_parties WHERE user_id=? AND case_id=? ORDER BY id LIMIT 1", (int(user_id), cid)).fetchone()
                oid = km.nova_osoba(conn, (p["name"] if p else cid), "registrovany", "kontakt", user_id=user_id, zdroj="migracia")
            _c(counts, "osoby_nove")
            o = km.osoba_get(conn, oid)
        oid = o["id"]
        if "@" in cid:
            _kanal(conn, counts, oid, "email", cid, zdroj="migracia")
        for e in (known or {}).get("emaily") or []:
            _kanal(conn, counts, oid, "email", e, zdroj="migracia")
        for chat in _case_tg_chats(conn, user_id, cid):
            _kanal(conn, counts, oid, "tg", chat, zdroj="migracia")
        upd = {}
        if not int(o["auto"] or 0):
            upd["auto"] = 1
            _c(counts, "auto_zapnute")
        lim = (db.get_setting(conn, case_auto.LIMIT_KEY + "." + cid, user_id) or "").strip()
        if lim.isdigit() and o["limit_den"] is None:
            upd["limit_den"] = int(lim)
        from src.modules import messages_tg
        model = messages_tg.get_model(conn, user_id, cid)
        if model and not o["model"]:
            upd["model"] = model
        if known and known["charakter"] and (not o["charakter"] or (o["zdroj"] == "migracia" and o["charakter"] in km.PROFIL_PREDVOLENY.values())):   # v3.1: predvolený profil z nova_osoba smie známy fakt spresniť
            upd["charakter"] = known["charakter"]
        if upd:
            km.uprav_osobu(conn, oid, **upd)
        if upd.get("auto") and not o["ucet_user_id"]:   # v3.1: osoba bez účtu so zapnutým Auto smie dostať odpoveď (ako komunikacia.set_auto_for_case)
            conn.execute("UPDATE osoba_opravnenia SET odoslanie=1 WHERE osoba_id=?", (oid,))


def _parties_tg(conn, user_id, counts):
    from src.modules import messages_tg
    for p in conn.execute("SELECT case_id, name, addresses FROM case_parties WHERE user_id=? ORDER BY id", (int(user_id),)):
        chats = [a[len(km.TG_PREFIX):] for a in messages_tg._parse_addresses(p["addresses"])
                 if a.lower().startswith(km.TG_PREFIX) and a[len(km.TG_PREFIX):].lstrip("-").isdigit()]
        if not chats:
            continue
        o = km.osoba_for_case(conn, user_id, p["case_id"])
        if not o:
            for chat in chats:
                if km.osoba_by_kanal(conn, "tg", chat):
                    o = km.osoba_by_kanal(conn, "tg", chat)
                    break
        if not o:
            charakter = next((prof for cast, prof in PROFIL_PODLA_MENA.items() if cast in (p["name"] or "").lower()), "iny-kontakt")   # profil podľa mena je údaj inštalácie
            oid = km.nova_osoba(conn, p["name"] or f"Telegram {chats[0]}", "neregistrovany", "neregistrovany", user_id=user_id,
                                charakter=charakter, zdroj="migracia", poznamka=Txi("z účastníka prípadu {1}", **{"1": p['case_id']}))
            _c(counts, "osoby_nove"); _c(counts, "neregistrovani_novi")
            o = km.osoba_get(conn, oid)
        for chat in chats:
            _kanal(conn, counts, o["id"], "tg", chat, zdroj="migracia")


def _admin_chat(conn, user_id, counts):
    from src.modules import notify
    o = km.osoba_by_ucet(conn, user_id)
    chat = notify._chat_id(conn, user_id)
    if o and chat and str(chat).lstrip("-").isdigit():
        _kanal(conn, counts, o["id"], "tg", str(chat), primarny=1, zdroj="ucet")
        counts["admin_tg"] = 1
    else:
        counts["admin_tg"] = 0


def run(conn, user_id=1, dry_run=False):
    """Celá migrácia nad otvoreným spojením. dry_run → rollback na konci, bez audit_log. → počty (dict)."""
    counts = {"dry_run": bool(dry_run), "osoby_nove": 0, "osoby_existujuce": 0, "kanaly_nove": 0, "kanaly_existujuce": 0,
              "auto_zapnute": 0, "roly_spresnene": 0, "neregistrovani_novi": 0, "opravnenia_nove": 0}
    _users(conn, user_id, counts)
    _auto_cases(conn, user_id, counts)
    _parties_tg(conn, user_id, counts)
    _admin_chat(conn, user_id, counts)
    for oid, in conn.execute("SELECT id FROM osoby"):   # chýbajúce oprávnenia (osoby vložené mimo nova_osoba)
        o = km.osoba_get(conn, oid)
        _c(counts, "opravnenia_nove", km.ensure_opravnenia(conn, oid, o["rola"], auto=int(o["auto"] or 0)))
    counts["osoby_spolu"] = conn.execute("SELECT COUNT(*) FROM osoby").fetchone()[0]
    counts["kanaly_spolu"] = conn.execute("SELECT COUNT(*) FROM osoba_kanaly").fetchone()[0]
    counts["charaktery_spolu"] = conn.execute("SELECT COUNT(*) FROM charaktery").fetchone()[0]
    counts["auto_osoby"] = conn.execute("SELECT COUNT(*) FROM osoby WHERE auto=1").fetchone()[0]
    counts["prehlad"] = prehlad(conn)
    if dry_run:
        conn.rollback()
        return counts
    short = {k: v for k, v in counts.items() if k not in ("prehlad", "dry_run")}
    audit.log(conn, user_id, ACTOR, ACTION, "osoby", None, ok=not counts.get("konflikty"), detail=json.dumps(short, ensure_ascii=False)[:500])
    conn.commit()
    return counts


def prehlad(conn):
    """[{id, meno, stav, rola, auto, charakter, limit_den, model, kanaly: ['email:x', 'tg:*']}] — tg chat_id sa maskuje (PII v logoch)."""
    out = []
    for o in conn.execute("SELECT id, meno, stav, rola, auto, charakter, limit_den, model FROM osoby ORDER BY stav, rola, meno"):
        ks = [(k["kanal"] + ":" + (k["hodnota"] if k["kanal"] == "email" else "…" + k["hodnota"][-3:])) for k in km.kanaly(conn, o["id"])]
        out.append({**dict(o), "kanaly": ks})
    return out


def run_standalone(user_id=1, dry_run=False):
    """Vlastné spojenie (štart služby). Schému zabezpečí init_db / ensure. → krátky súhrn (str)."""
    from src.store import db_schema_komunikacia
    conn = db.get_conn()
    try:
        db_schema_komunikacia.ensure(conn)
        c = run(conn, user_id, dry_run=dry_run)
        return (Txi("osoby {1} nové / {2} spolu, kanály {3} nové / {4}, auto {5}, rola_pristup +{6}, konflikty {7}", **{"1": c.get('osoby_nove', 0), "2": c.get('osoby_spolu', 0), "3": c.get('kanaly_nove', 0), "4": c.get('kanaly_spolu', 0), "5": c.get('auto_osoby', 0), "6": c.get('rola_pristup_nove', 0), "7": len(c.get('konflikty') or [])})
                + (" (dry-run)" if dry_run else ""))
    finally:
        conn.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=Tx("K0 migrácia osôb (idempotentná)"))
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true", help=Tx("len výpis počtov, rollback"))
    g.add_argument("--apply", action="store_true", help=Tx("zapísať + audit_log"))
    ap.add_argument("--db", help=Tx("cesta k DB (inak env V6_DB_PATH / config/settings.json db_path)"))
    ap.add_argument("--user", type=int, default=1)
    a = ap.parse_args(argv)
    if a.db:
        os.environ["V6_DB_PATH"] = os.path.abspath(a.db)
    from src.store import db_schema_komunikacia
    conn = db.get_conn()
    try:
        db_schema_komunikacia.ensure(conn)
        c = run(conn, a.user, dry_run=a.dry_run)
    finally:
        conn.close()
    print(json.dumps(c, ensure_ascii=False, indent=1))
    return 1 if c.get("konflikty") else 0


if __name__ == "__main__":
    sys.exit(main())
