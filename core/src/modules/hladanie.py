"""Hľadanie vo všetkých priečinkoch (25. 11. 2026): jeden dopyt prehľadá všetko, čo patrí prihlásenému používateľovi,
a vráti výsledok po sekciách v pevnom poradí. Volá ho GET /api/hladaj (src/api/routes_hladanie.py), obrazovka ui/hladanie.js.

Sekcie (poradie = SEKCIE; jedna položka je len v jednej sekcii – podľa jej skutočného miesta):
  inbox     Doručené: tabuľka emails mimo Archívu a Koša (= zoznam Triage, vrátane Treba odpovedať), okrem tých, ktoré patria do waiting
  waiting   Čaká sa na odpoveď: emails mimo Archívu a Koša s ai_kind='wait' bez ✔ Hotovo (rovnaký výber ako ui/counts.js LISTS.waiting
            a src/api/counts.py „waiting“); správa s ✔ Hotovo patrí do Doručených (tam ju ukazuje aj Triage)
  drafts    Navrhnuté odpovede: reply_drafts so stavom draft (rovnako ako serialize.drafts)
  sent      Odoslaná pošta: tabuľka sent_emails (bez okna sent.window_days – hľadá sa v celej histórii)
  messages  Správy: vlákna modulu Správy, ktorých je používateľ členom (len s prideleným modulom msg); zhoda v správe alebo predmete
            vlákna, výsledok = jedno vlákno (posledná zhodná správa); e-mailové záznamy vlákien (kind='email') sa vynechávajú –
            sú to kópie mailov, ktoré už sú v sekciách pošty
  archive   Archív: emails.folder='archived'
  trash     Kôš: emails.folder='trash'

Druh dopytu (rozlis):
  „@doména“        doména odosielateľa (emails.domain alebo adresa odosielateľa) alebo adresáta (Komu; v Odoslanej Komu a Kópia);
                   v Správach vlákno prípadu tej domény alebo prípadu adresy z tej domény
  celá adresa      odosielateľ alebo adresát (v Odoslanej a v Navrhnutých podľa príjemcu); v Správach vlákno prípadu tej adresy
  iný text         ako doteraz v Triage (odosielateľ, doména, predmet, úryvok, verdikt AI) + Komu a uložené telo; v Odoslanej ako /api/sent
Bez sťahovania tiel z poštového servera – len to, čo už je v databáze. Porovnanie bez ohľadu na veľkosť písmen aj pri diakritike
(funkcia v Pythone zaregistrovaná na spojenie; SQLite lower() mení len ASCII). Viditeľnosť: user_id = prihlásený (ako všetky pohľady pošty)."""
import re
from datetime import datetime

SEKCIE = ("inbox", "waiting", "drafts", "sent", "messages", "archive", "trash")
LIMIT = 50          # položiek na sekciu v prvej odpovedi (zvyšok cez „zobraziť ďalšie“ = sekcia + od)
MAX_LIMIT = 200
MAX_Q = 200         # dlhší dopyt sa oreže

_DOMENA_RE = re.compile(r"@[\w-]+(?:\.[\w-]+)+")
_ADRESA_RE = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")


def rozlis(q):
    """→ (rezim, hodnota): ('domena', 'firma.test') | ('adresa', 'jan@firma.test') | ('text', 'ponuka'); hodnota malými písmenami."""
    q = (q or "").strip()[:MAX_Q].lower()
    if _DOMENA_RE.fullmatch(q):
        return "domena", q[1:]
    if _ADRESA_RE.fullmatch(q):
        return "adresa", q
    return "text", q


def _porovnania(rezim, h):
    """(adresy(*polia) → bool, text(*polia) → bool) pre daný druh dopytu."""
    if rezim == "domena":
        rx = re.compile(r"@" + re.escape(h) + r"(?![\w.-])", re.I)
    elif rezim == "adresa":
        rx = re.compile(r"(?<![\w.+'-])" + re.escape(h) + r"(?![\w.-])", re.I)
    else:
        rx = None

    def adresy(*polia):
        return bool(rx) and any(p and rx.search(p) for p in polia)

    def text(*polia):
        return any(p and h in p.lower() for p in polia)
    return adresy, text


def _registruj(conn, rezim, h):
    adresy, text = _porovnania(rezim, h)
    if rezim == "domena":
        def mail(from_addr, domain, to_addr, *_):
            return int((domain or "").lower() == h or adresy(from_addr, to_addr))
        def prip(case_id, *_):
            c = (case_id or "").lower()
            return int(c == h or c.endswith("@" + h))
    elif rezim == "adresa":
        def mail(from_addr, domain, to_addr, *_):
            return int(adresy(from_addr, to_addr))
        def prip(case_id, *_):
            return int((case_id or "").lower() == h)
    else:
        def mail(from_addr, domain, to_addr, *ostatne):
            return int(text(from_addr, domain, to_addr, *ostatne))
        def prip(case_id, *ostatne):
            return int(text(case_id, *ostatne))
    conn.create_function("hl_mail", -1, mail)          # (od, doména, komu, [meno, predmet, úryvok, telo, verdikt])
    conn.create_function("hl_prip", -1, prip)          # (prípad vlákna, [predmet vlákna, telo správy])
    conn.create_function("hl_odosl", -1, lambda od, komu, kopia, *ost: int(       # Odoslaná / Navrhnuté: adresát (+ text)
        adresy(komu, kopia) if rezim != "text" else text(od, komu, kopia, *ost)))


def _cas(ts):
    from src.api import serialize
    return serialize._short_time(ts)


def _farby(conn, uid):
    from src.api import serialize
    ids = [r["id"] for r in conn.execute("SELECT id FROM accounts WHERE user_id=? ORDER BY id", (uid,))]
    return {a: serialize.ACCT_PALETTE[i % len(serialize.ACCT_PALETTE)] for i, a in enumerate(ids)}


def _maily(conn, uid, farby):
    from src.modules import actions_done
    handled = actions_done.handled_map(conn, uid)
    rows = conn.execute(
        """SELECT rowid, id, account_id, from_name, from_addr, domain, to_addr, subject, snippet, ts, unread, folder,
                  ai_kind, ai_category, has_attachment
           FROM emails WHERE user_id=? AND hl_mail(from_addr, domain, to_addr, from_name, subject, snippet, body, ai_verdict)
           ORDER BY ts DESC, rowid DESC""", (uid,)).fetchall()
    out = {"inbox": [], "waiting": [], "archive": [], "trash": []}
    for r in rows:
        f = r["folder"] or ""
        sek = ("archive" if f == "archived" else "trash" if f == "trash"
               else "waiting" if (r["ai_kind"] == "wait" and r["id"] not in handled) else "inbox")
        out[sek].append({
            "typ": "mail", "id": str(r["rowid"]), "acct": r["account_id"], "acct_color": farby.get(r["account_id"], "#9A93A8"),
            "from": r["from_name"] or r["from_addr"] or "?", "from_addr": r["from_addr"] or "", "to": r["to_addr"] or "",
            "subj": r["subject"] or "", "snip": r["snippet"] or "", "ts": r["ts"] or 0, "time": _cas(r["ts"]),
            "unread": bool(r["unread"]), "folder": f if f in ("archived", "trash") else "inbox",
            "priority": r["ai_category"] or "info", "has_attachment": bool(r["has_attachment"]),
        })
    return out


def _navrhy(conn, uid):
    rows = conn.execute(
        """SELECT id, to_addr, subject, body, created_ts, source FROM reply_drafts
           WHERE user_id=? AND status='draft' AND hl_odosl('', to_addr, '', subject, body)
           ORDER BY created_ts DESC""", (uid,)).fetchall()
    return [{"typ": "draft", "id": r["id"], "to": r["to_addr"] or "", "subj": r["subject"] or "", "snip": (r["body"] or "")[:200],
             "ts": r["created_ts"] or 0, "time": _cas(r["created_ts"]), "source": r["source"]} for r in rows]


def _odoslane(conn, uid, farby):
    rows = conn.execute(
        """SELECT id, account_id, from_addr, to_addr, cc_addr, subject, snippet, ts, has_attachment FROM sent_emails
           WHERE user_id=? AND hl_odosl(from_addr, to_addr, cc_addr, subject, snippet, body)
           ORDER BY ts DESC, id DESC""", (uid,)).fetchall()
    return [{"typ": "sent", "id": str(r["id"]), "acct": r["account_id"], "acct_color": farby.get(r["account_id"], "#9A93A8"),
             "to": r["to_addr"] or "", "cc": r["cc_addr"] or "", "subj": r["subject"] or "", "snip": r["snippet"] or "",
             "ts": r["ts"] or 0, "time": _cas(r["ts"]), "has_attachment": bool(r["has_attachment"])} for r in rows]


def _iso_ts(s):
    try:
        return int(datetime.fromisoformat(str(s)).timestamp())
    except (TypeError, ValueError):
        return 0


def _spravy(conn, uid):
    from src.modules import messages
    if not messages.has_module(conn, uid):
        return []
    rows = conn.execute(
        """SELECT x.id, x.thread_id, x.body, x.kind, x.created_at, t.subject, t.case_id
           FROM msg_messages x JOIN msg_members m ON m.thread_id=x.thread_id AND m.user_id=?
           JOIN msg_threads t ON t.id=x.thread_id
           WHERE x.deleted_at IS NULL AND x.kind!='email' AND hl_prip(t.case_id, t.subject, x.body)
           ORDER BY x.created_at DESC, x.id DESC""", (uid,)).fetchall()
    vlakna, poradie = {}, []
    for r in rows:
        v = vlakna.get(r["thread_id"])
        if v:
            v["n"] += 1
            continue
        vlakna[r["thread_id"]] = v = {"typ": "thread", "id": r["thread_id"], "subject": r["subject"] or "", "case_id": r["case_id"] or "",
                                      "snip": (messages._telo_na_vypis(r) or "")[:200], "kind": r["kind"],
                                      "ts": _iso_ts(r["created_at"]), "n": 1}
        v["time"] = _cas(v["ts"])
        poradie.append(v)
    return poradie


def _mena(conn, uid, v):
    """Názov vlákna ako v zozname Správ: predmet, inak prípad, inak mená ostatných členov."""
    if v["subject"] or v["case_id"]:
        return v["subject"] or v["case_id"]
    from src.modules import messages
    return ", ".join(r["name"] or "" for r in messages.members(conn, v["id"]) if r["user_id"] != uid)


def hladaj(conn, uid, q, sekcia=None, od=0, limit=LIMIT):
    """{ok, q, rezim, sekcie: [{key, total, od, items, more}]} – všetky sekcie v poradí SEKCIE (aj prázdne, total 0),
    alebo len jedna (sekcia=…, od=… pre „zobraziť ďalšie“). Prázdny dopyt → sekcie []."""
    q = (q or "").strip()[:MAX_Q]
    if not q:
        return {"ok": True, "q": "", "rezim": "text", "sekcie": []}
    rezim, h = rozlis(q)
    _registruj(conn, rezim, h)
    kde = [sekcia] if sekcia else list(SEKCIE)
    farby = _farby(conn, uid)
    data = {}
    if {"inbox", "waiting", "archive", "trash"} & set(kde):
        data.update(_maily(conn, uid, farby))
    if "drafts" in kde:
        data["drafts"] = _navrhy(conn, uid)
    if "sent" in kde:
        data["sent"] = _odoslane(conn, uid, farby)
    if "messages" in kde:
        data["messages"] = _spravy(conn, uid)
    limit = max(1, min(int(limit or LIMIT), MAX_LIMIT))
    od = max(0, int(od or 0))
    out = []
    for k in kde:
        vsetko = data.get(k) or []
        items = vsetko[od:od + limit]
        if k == "messages":
            for v in items:
                v["title"] = _mena(conn, uid, v)
        out.append({"key": k, "total": len(vsetko), "od": od, "items": items, "more": od + limit < len(vsetko)})
    return {"ok": True, "q": q, "rezim": rezim, "sekcie": out}
