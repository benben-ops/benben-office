"""Centrála – čakajúce znamenia (18. 11. 2026, krok 2 plánu Centrala/docs/plan-implementacie-v1): zoznam, zrušenie z aplikácie,
uvoľnenie po ručnej odpovedi a upozornenie správcovi po N minútach.

Znamenie = nastavenie správcu (user 1) s časom vzniku: `cases.auto_pending.<prípad>` (Auto odpoveď), `cases.preskumat_pending.<prípad>`
(tlačidlo Preskúmať), `signal.<projekt>.<rutina>` (rutina). Číta ich skript sledovania centrály; služba ich tu len vypisuje a ruší.
  cakajuce(conn)            čo naozaj čaká (kľúč nastavenia ostáva vnútri služby – von ide len odtlačok `id` a skrátený názov)
  zrus(admin_id, id, ts)    zrušenie z karty Nastavenia › Centrála: len znamenie, ktoré práve čaká a má ten istý čas; audit bez adresy
  rucna_odpoved(...)        odpovedal po vzniku znamenia osobe prípadu niekto iný než automat? (e-mail, chat, Telegram)
  uvolni_po_odpovedi()      hneď po potvrdenej akcii odoslania: uvoľní znamenia Auto, na ktoré už odpoveď odišla
  upozorni(...)             jedno upozornenie správcovi na znamenie Auto, ktoré čaká dlhšie než `centrala.upozornit_min`
Nastavenie inštalácie `centrala.upozornit_min` (db.APP_DEFAULTS / config/local-defaults.json): minúty; 0 = bez upozornenia;
neplatná hodnota = upozornenie sa neposiela a karta to povie (žiadna náhradná hodnota).
Príznak „upozornené“: `cases.auto_pending_upozornene.<prípad>` = čas znamenia (prežije reštart služby; maže ho case_auto.zrus_pending).
"""
import hashlib
import json
import os
import re
import time
from datetime import datetime

from src.store import db
from src.modules import audit, case_auto, spravca
from src.i18n import Tx, Txi

ZNAMENIA = ((case_auto.PENDING_PREFIX, "auto"), ("cases.preskumat_pending.", "preskumat"), ("signal.", "rutina"))
NIE_ZNAMENIE = "signal.payload."     # údaje k znameniu rutiny, nie znamenie
NASTAVENIE = "centrala.upozornit_min"
AUDIT_ZRUSENE = "centrala_znamenie_zrusene"
AUDIT_UPOZORNENIE = "auto_upozornenie"
AUDIT_UVOLNENE = "auto_pending_uvolnene"
AKCIE_ODOSLANIA = ("send_reply", "msg_send", "tg_send", "auto_send")   # po ich potvrdení sa hneď skúša uvoľnenie znamenia
N_SPRAV = 30                         # koľko posledných odchádzajúcich správ / odpovedí prípadu sa prezerá
_ADRESA = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_CISLO = re.compile(r"\d{6,}")


def cisty(s, n=160):
    """Text do výstupu: bez adries a dlhých čísel (čísla chatov), skrátený."""
    return _CISLO.sub(Tx("[číslo]"), _ADRESA.sub(Tx("[adresa]"), str(s or "")))[:n]


def epoch(v):
    """Čas zo zdroja (sekundy od 1970 alebo ISO text) → sekundy; nečitateľné → None."""
    try:
        return int(float(v))
    except (TypeError, ValueError):
        try:
            return int(datetime.fromisoformat(str(v)).timestamp())
        except (TypeError, ValueError):
            return None


def upozornit_min():
    """(minúty, None) alebo (None, dôvod). 0 = upozornenie vypnuté; prázdna alebo neplatná hodnota sa nenahrádza."""
    raw = str(db.APP_DEFAULTS.get(NASTAVENIE, "")).strip()
    if not raw:
        return None, Tx("nastavenie {NASTAVENIE} je prázdne", NASTAVENIE=NASTAVENIE)
    if not raw.isdigit() or int(raw) > 1440:
        return None, Tx("nastavenie {NASTAVENIE} má neplatnú hodnotu (čaká sa celé číslo 0 až 1440)", NASTAVENIE=NASTAVENIE)
    return int(raw), None


def _odtlacok(kluc):
    return hashlib.sha256(kluc.encode("utf-8")).hexdigest()[:16]


def cakajuce(conn):
    """Znamenia, ktoré práve čakajú: [{id, kluc, druh, zvysok, nazov, ts, upozornene}] od najstaršieho. `kluc` a `zvysok` von nejdú."""
    rows = conn.execute("SELECT key, value, updated_at FROM settings WHERE user_id=1 AND value<>'' AND (key LIKE 'cases.auto\\_pending.%' ESCAPE '\\' "
                        "OR key LIKE 'cases.preskumat\\_pending.%' ESCAPE '\\' OR key LIKE 'signal.%')").fetchall()
    out = []
    for r in rows:
        if r["key"].startswith(NIE_ZNAMENIE):
            continue
        prefix, druh = next((p, d) for p, d in ZNAMENIA if r["key"].startswith(p))
        zvysok = r["key"][len(prefix):]
        z = {"id": _odtlacok(r["key"]), "kluc": r["key"], "druh": druh, "zvysok": zvysok, "upozornene": None,
             "nazov": cisty(zvysok, 60) if druh == "rutina" else case_auto.short(zvysok), "ts": epoch(r["value"]) or epoch(r["updated_at"])}
        if druh == "auto":
            p = conn.execute("SELECT value, updated_at FROM settings WHERE user_id=1 AND key=?", (case_auto.UPOZORNENE_PREFIX + zvysok,)).fetchone()
            if p and (p["value"] or "").strip() == str(r["value"]).strip():
                z["upozornene"] = epoch(p["updated_at"])
        out.append(z)
    return sorted(out, key=lambda z: z["ts"] or 0)


def zrus(admin_id, zid, ts):
    """Zrušenie znamenia z obrazovky (oprávnenie overuje volajúci). Ruší sa len to, čo práve čaká, a len ak sa čas zhoduje s tým,
    čo správca videl. → {ok, druh, nazov} | {ok: False, error}. Audit: skrátený názov, žiadna adresa."""
    conn = db.get_conn()
    try:
        z = next((x for x in cakajuce(conn) if x["id"] == str(zid or "")), None)
        if not z:
            return {"ok": False, "error": Tx("také znamenie už nečaká")}
        if str(z["ts"]) != str(ts):
            return {"ok": False, "error": Tx("znamenie sa medzitým zmenilo – obnov stav a skús znova")}
        if z["druh"] == "auto":
            from src.modules import podklad_spravca   # krok S4: bez centrály sa s položkou uzavrie aj práca odovzdaná správcovi
            podklad_spravca.uzavri(conn, admin_id, z["zvysok"])
            case_auto.zrus_pending(conn, z["zvysok"], 1)
        else:
            db.set_settings(conn, {z["kluc"]: ""}, 1)
        vek = max(0, (int(time.time()) - z["ts"]) // 60) if z["ts"] else "?"
        audit.log(conn, int(admin_id), "ui", AUDIT_ZRUSENE, z["nazov"], None, ok=True, detail=f"druh={z['druh']} cakalo_min={vek}")
        conn.commit()
        return {"ok": True, "druh": z["druh"], "nazov": z["nazov"]}
    finally:
        conn.close()


def _patri_pripadu(conn, user_id, cid, adresa):
    a = (adresa or "").strip().lower()
    if not a:
        return False
    if a == cid or a.rpartition("@")[2] == cid:
        return True
    try:
        from src.modules import komunikacia
        if a in {v for k, v in komunikacia._kanaly_pripadu(conn, user_id, cid) if k == "email"}:
            return True
        return komunikacia.case_id_for_kanal(conn, user_id, "email", a) == cid
    except Exception as e:   # noqa: BLE001 – staršia databáza bez tabuliek osôb: adresa sa k prípadu nepriradí, chyba sa vypíše
        print(f"⚠️ centrala_znamenia._patri_pripadu: {type(e).__name__}: {e}")
        return False


def rucna_odpoved(conn, case_id, user_id, od_ts):
    """Odišla po čase `od_ts` osobe prípadu odpoveď mimo automatu? Vracia kanál („email“ | „chat“ | „telegram“) alebo None.
    E-mail: vykonaná odpoveď (decisions typ reply) adresátovi prípadu – akcia send_reply nemá riadok v audite s prípadom.
    Chat a Telegram: odchádzajúca správa správcu vo vláknach prípadu (ručná, aktér claude po súhlase aj správca sám)."""
    cid, od = (case_id or "").strip().lower(), int(od_ts)
    for r in conn.execute("SELECT payload, recorded_at FROM decisions WHERE user_id=? AND type='reply' AND state='executed' "
                          "ORDER BY recorded_at DESC LIMIT ?", (int(user_id), N_SPRAV)).fetchall():
        t = epoch(r["recorded_at"])
        if t is None or t < od:
            continue
        try:
            komu = (json.loads(r["payload"] or "{}") or {}).get("to")
        except ValueError:
            continue
        if _patri_pripadu(conn, user_id, cid, komu):
            return "email"
    for m in conn.execute("SELECT m.kind, m.direction, m.created_at FROM msg_messages m JOIN msg_threads t ON t.id=m.thread_id "
                          "WHERE t.case_id=? AND t.case_owner_user_id=? AND m.sender_user_id=? AND m.deleted_at IS NULL AND m.kind<>'system' "
                          "ORDER BY m.id DESC LIMIT ?", (cid, int(user_id), int(user_id), N_SPRAV)).fetchall():
        t = epoch(m["created_at"])
        if t is None or t < od:
            continue
        if m["kind"] in ("text", "claude") and m["direction"] in (None, "", "out"):
            return "chat"
        if m["kind"] in ("telegram", "email") and m["direction"] == "out":
            return "telegram" if m["kind"] == "telegram" else "email"
    return None


def uvolni_po_odpovedi(user_id=1):
    """Po potvrdenej akcii odoslania: uvoľní znamenia Auto, na ktoré už odpoveď odišla (nečaká sa na 5-minútový beh). → počet."""
    conn = db.get_conn()
    try:
        n = sum(1 for z in cakajuce(conn) if z["druh"] == "auto" and case_auto.clear_pending_if_replied(conn, z["zvysok"], user_id))
        conn.commit()
        return n
    finally:
        conn.close()


def _stav_navrhu(conn, cid, now):
    from src.modules import auto_odpoved
    r = conn.execute("SELECT vytvorene FROM auto_navrhy WHERE case_id=? AND stav='novy' ORDER BY vytvorene DESC LIMIT 1", (cid,)).fetchone()
    if not r:
        return Txi("návrh odpovede zatiaľ nie je pripravený")
    t = epoch(r["vytvorene"])
    if t is not None and now - t <= auto_odpoved.TTL_SEC:
        return Txi("návrh odpovede je pripravený")
    return Txi("návrh odpovede už vypršal (platí {auto_odpoved.TTL_SEC // 60} min)", **{"auto_odpoved.TTL_SEC // 60": auto_odpoved.TTL_SEC // 60})


def upozorni(conn, user_id, case_id, raw, send_fn=None, now=None):
    """Jedno upozornenie správcovi na znamenie Auto, ktoré čaká dlhšie než nastavený počet minút. Volá case_auto.tick (necommituje).
    Text je bez obsahu správy a bez adresy. `send_fn(text)` nahrádza odoslanie v testoch; bez neho ide cesta upozornení služby
    (notify.send_telegram) a rešpektuje sa OFFICE_AI_NOTIFY=0 aj notify.enabled. Neúspešné odoslanie príznak nezapíše → ďalší beh skúsi znova."""
    lim, _dovod = upozornit_min()
    cid, now = (case_id or "").strip().lower(), int(now or time.time())
    if not lim or now - int(raw) < lim * 60:
        return False
    if (db.get_setting(conn, case_auto.UPOZORNENE_PREFIX + cid, user_id) or "").strip() == str(raw).strip():
        return False
    if send_fn is None:
        from src.modules import notify
        if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0" or not notify.enabled(conn, user_id):
            return False
        send_fn = lambda t: notify.send_telegram(t, user_id, conn)   # noqa: E731
    vek = (now - int(raw)) // 60
    from src.modules import centrala_instalacia
    if centrala_instalacia.ma():
        kto, kde = Txi("centrála ju zatiaľ neodoslala"), Txi("stav centrály, znamenie sa tam dá zrušiť")
    else:   # krok S1: inštalácia bez centrály – položka čaká na správcu
        kto, kde = Txi("čaká na vás, služba ju sama nevybavila"), Txi("časť „Čaká na správcu“, znamenie sa tam dá zrušiť")
    text = (Txi("⏳ Automatická odpoveď pre {case_auto.short(cid)} čaká už {vek} min – {kto}.\nStav: {_stav_navrhu(conn, cid, now)}.\nKde: {spravca.NAZOV} → Nastavenia › Centrála ({kde}).", vek=vek, kto=kto, kde=kde, **{"case_auto.short(cid)": case_auto.short(cid), "_stav_navrhu(conn, cid, now)": _stav_navrhu(conn, cid, now), "spravca.NAZOV": spravca.NAZOV}))
    if send_fn(text) is False:
        return False
    db.set_settings(conn, {case_auto.UPOZORNENE_PREFIX + cid: str(raw).strip()}, user_id)
    audit.log(conn, user_id, "system", AUDIT_UPOZORNENIE, cid, None, ok=True, detail=Txi("čaká {vek} min, prah {lim} min", vek=vek, lim=lim))
    return True
