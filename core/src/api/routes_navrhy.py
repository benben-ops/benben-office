"""Návrhy automatiky – jeden spojený zoznam (19. 11. 2026, plán plans/plan-mobil-navrhy-automatiky-v1-2026-11-19.md, krok B).
Hook 2 riadky na začiatku routes_policy.handle_get (po overení prihlásenia v app.py – bez cookie 401 rieši app.py).

  GET /api/navrhy?limit=20      len čítanie; všetko podľa prihláseného používateľa (cudzie skupiny ani cudzie návrhy sa nevrátia)

Spája dva existujúce druhy návrhov:
  skupina       odporúčanie pre skupinu z histórie rozhodnutí (groups_suggest.get) – len také, ktoré navrhuje akciu, nie je zamietnuté
                ani prijaté a skupina ešte nemá zapnutú automatiku (ani skúšobný režim)
  odosielatel   čakajúci návrh označenia odosielateľa (policy.list_proposals)
Nič nevykonáva: nemení maily, automatiku ani označenia odosielateľov. Jediný zápis je existujúca pamäť odporúčaní skupín
(tabuľka group_suggestions, platnosť 24 h) – tú zapisuje groups_suggest.get. Telo ani predmet mailu sa nevracajú.
Potvrdenia idú existujúcimi cestami: POST /api/groups/<id>/automation, POST /api/groups/<id>/suggest, POST /api/policy/confirm|reject.
Texty otázok a potvrdení sa skladajú tu, aby boli na mobile aj v plnej verzii rovnaké.
"""
import json
import time
from urllib.parse import urlparse, parse_qs

from src.store import db
from src.modules import groups, groups_auto, groups_suggest, policy
from src.i18n import Tx, Tx_, percent

PATH = "/api/navrhy"
LIMIT_DEFAULT = 20      # HARDCODED: koľko návrhov vráti jedno volanie, ak obrazovka nepovie inak
LIMIT_MAX = 50          # HARDCODED: horná hranica jedného volania
ZOBRAZIT = 3            # HARDCODED: koľko návrhov ukazuje karta naraz (rozhodnutie správcu 19. 11. 2026)
MIN_ISTOTA_SKUPINY = 0.4   # HARDCODED (kontrola centrály 19. 11. 2026): do karty a značky „návrh“ ide len odporúčanie skupiny s istotou aspoň 40 %;
                           # slabšie odporúčanie ostáva viditeľné v detaile skupiny (karta Automatika skupiny)
MAX_SKUPIN = 60         # HARDCODED: najviac toľko skupín sa prejde v jednom volaní
MAX_PREPOCTOV = 30      # HARDCODED: najviac toľko odporúčaní sa v jednom volaní počíta nanovo (ostatné pri ďalšom volaní)

ZVYK = {("mark_read", None): Tx_("zvyčajne len prečítaš"), ("mark_read", "archive"): Tx_("zvyčajne prečítaš a archivuješ"),
        ("mark_read", "delete"): Tx_("zvyčajne mažeš"), ("done", None): Tx_("zvyčajne označíš ako vybavené")}
VERDIKT = {
    "noise": (Tx_("Šum"), Tx_("vyzerajú ako nedôležité – označiť ako šum?")),
    "block": (Tx_("Blok"), Tx_("vyzerajú ako nežiaduce – blokovať?")),
    "watch": (Tx_("Sledovať"), Tx_("vyzerajú dôležité – sledovať?")),
    "normal": (Tx_("Normál"), Tx_("vyzerajú ako bežná pošta – označiť ako bežnú?")),
    "case": (Tx_("Prípad"), Tx_("patria k prípadu – viesť ako prípad?")),
}
PO_AUTO = {"archive": Tx_("pôjdu samy do archívu"), "trash": Tx_("pôjdu samy do koša (dajú sa vrátiť)")}


def _json(h, obj, code=200):
    h._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", code=code)
    return True


def _pct(x):
    return percent(round(float(x or 0) * 100))


def _skupina(g, r):
    name = g.get("name") or Tx("bez názvu")
    zvyk = ZVYK.get((r.get("action"), r.get("action2") or None))
    zvyk = Tx(zvyk) if zvyk else (Tx("zvyčajne vybavíš rovnako (") + groups_suggest.sentence_of(r) + ")")
    co = groups_suggest.sentence_of(r)
    return {
        "id": "skupina:" + str(g["id"]), "druh": "skupina", "group_id": str(g["id"]), "nazov": name, "ikona": g.get("icon") or "🧩",
        "otazka": Tx("Maily skupiny „{name}“ {zvyk} – mám to robiť sám?", name=name, zvyk=zvyk),
        "veta": Tx("Navrhovaná automatika: {co}.", co=co), "dovody": list(r.get("reasons") or []), "istota": float(r.get("confidence") or 0),
        "ano": Tx("Zapne sa skúšobný režim skupiny „{name}“ ({co}). Nič sa nevykoná – po každom stiahnutí pošty sa len zaznamená, čo by sa stalo. Naostro ju zapneš až potom v Skupinách.", name=name, co=co),
        "ano_hotovo": Tx("Skúšobný režim skupiny „{name}“ je zapnutý – nič sa nevykonáva", name=name),
        "nie_hotovo": Tx("Návrh je skrytý na 30 dní"),
        "pravidlo": {"mode": "preview", "scope": r.get("scope") or "new", "action": r.get("action"), "action2": r.get("action2") or None,
                     "action2_after_days": int(r.get("after_days") or 0), "exceptions": r.get("exceptions") or {}},
    }


def _odosielatel(conn, uid, p):
    key = p.get("key") or ""
    typ, _, val = key.partition(":")
    kto = (Tx("doménu ") if typ == "domain" else Tx("odosielateľa ")) + val
    od = (Tx("domény ") if typ == "domain" else Tx("odosielateľa ")) + val
    v = p.get("verdict")
    nazov, otazka = (Tx(VERDIKT[v][0], _kontext="sluzba_pripady_ukony"), Tx(VERDIKT[v][1])) if v in VERDIKT else (str(v), Tx("– potvrdiť navrhnuté označenie?"))
    mode = policy.get_mode(conn, uid, v) if v in policy.GATED_VERDICTS else None
    po = PO_AUTO.get(policy.AUTO_ACTION.get(v)) if mode == "auto" else None
    po = Tx(po) if po else None
    dalej = Tx("Ďalšie maily od neho {po}.", po=po) if po else Tx("Ďalšie maily od neho dostanú túto značku; nič sa s nimi samo nevykoná.")
    dovody = [x for x in [(p.get("reason") or "").strip()] if x] + [Tx("Istota návrhu: {1}.", **{"1": _pct(p.get('confidence'))})]
    return {
        "id": "odosielatel:" + str(p["email_id"]), "druh": "odosielatel", "email_id": p["email_id"], "kluc": key, "verdikt": v,
        "nazov": val, "ikona": "✉",
        "otazka": Tx("Maily od {od} {otazka}", od=od, otazka=otazka), "veta": Tx("Navrhované označenie: {nazov}.", nazov=nazov), "dovody": dovody,
        "istota": float(p.get("confidence") or 0), "vznik": int(p.get("created_ts") or 0),
        "ano": Tx("Označenie „{nazov}“ pre {kto} sa uloží ako tvoje pravidlo. {dalej} S doterajšími mailmi sa nič nestane.", nazov=nazov, kto=kto, dalej=dalej),
        "ano_hotovo": Tx("Uložené: {val} – {nazov}", val=val, nazov=nazov), "nie_hotovo": Tx("Návrh je zamietnutý"),
    }


def zoznam(conn, uid, limit=LIMIT_DEFAULT, now=None):
    """Spojený zoznam návrhov používateľa: najprv skupiny, potom odosielatelia; v každom druhu podľa istoty (vyššia prv).
    Zapisuje len pamäť odporúčaní skupín (commit robí volajúci). → {total, pocty, items[:limit], skupiny[], pocita_sa}"""
    now = int(now or time.time())
    sk, zvysok = [], 0
    gs = [g for g in groups.list_groups(conn, uid, include_hidden=False)][:MAX_SKUPIN]
    if gs:
        groups_suggest.ensure(conn)
        cerstve = {r["group_id"] for r in conn.execute(
            "SELECT group_id FROM group_suggestions WHERE user_id=? AND result IS NOT NULL AND computed_at>?",
            (uid, now - groups_suggest.CACHE_SEC))}
        auta = {a["group_id"]: a for a in groups_auto.list_all(conn, uid)}
        prepocty = 0
        for g in gs:
            a = auta.get(str(g["id"]))
            if a and a["mode"] != "off":
                continue                              # skupina už automatiku (alebo skúšobný režim) má
            if str(g["id"]) not in cerstve:
                if prepocty >= MAX_PREPOCTOV:
                    zvysok += 1
                    continue
                prepocty += 1
            r = groups_suggest.get(conn, uid, g["id"], now=now)
            if not r or not r.get("action") or r.get("dismissed") or r.get("state") == "accept":
                continue
            if float(r.get("confidence") or 0) < MIN_ISTOTA_SKUPINY:
                continue
            sk.append(_skupina(g, r))
    sk.sort(key=lambda x: (-x["istota"], x["nazov"]))
    od = [_odosielatel(conn, uid, p) for p in policy.list_proposals(conn, uid) if p.get("key") and p.get("email_id")]
    od.sort(key=lambda x: (-x["istota"], -x["vznik"], x["id"]))
    items = sk + od
    return {"total": len(items), "pocty": {"skupina": len(sk), "odosielatel": len(od)}, "items": items[:max(0, int(limit))],
            "skupiny": [x["group_id"] for x in sk], "pocita_sa": zvysok}


def handle_get(h, path):
    if path != PATH:
        return False
    uid = h._auth_user()["id"]
    q = parse_qs(urlparse(h.path).query)
    try:
        limit = max(1, min(LIMIT_MAX, int(q.get("limit", [str(LIMIT_DEFAULT)])[0])))
    except ValueError:
        limit = LIMIT_DEFAULT
    conn = db.get_conn()
    try:
        try:
            out = zoznam(conn, uid, limit)
        except Exception as e:   # noqa: BLE001 – zoznam návrhov nesmie zhodiť obrazovku pošty
            conn.rollback()
            return _json(h, {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}, 500)
        conn.commit()
        return _json(h, {"ok": True, "limit": limit, "zobrazit": ZOBRAZIT, **out})
    finally:
        conn.close()
