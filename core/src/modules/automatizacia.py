"""A0 – evidencia automatizácií (9. 11. 2026, plán plans/plan-automatizacia-v1-2026-11-09.md §2 body 1–2, §5 fáza A0).

Jeden register (`automations`) + jedna evidencia behov (`automation_runs`), zdroje udalostí rovnocenné. Zápis behu má 3 cesty
s rovnakým API: python (tento modul) · CLI `scripts/beh.py` (timery/cron iných projektov) · whitelist akcia `automation_run`
(centrála/agenti cez claude_case.py). Existujúce zdroje stavu sa načítavajú ADAPTÉRMI (len čítanie zdroja, zápis do
automation_runs s trigger_ref `<zdroj>:<id>` → UNIQUE(key, trigger_ref) = dedup, opakované volanie nič nepridá).

  register_upsert / list_automations / prepnut                 register
  beh_start → beh_krok → beh_koniec | beh_jednorazovo            beh (status running → ok|warn|error|skipped, ms doplnené)
  posledny_beh / prehlad / tok / historia                       čítanie pre dlaždicu (A1) a API /api/mod/automatizacia/<akcia>
  adapter_group_auto / adapter_reviews / adapter_reports / adapter_ekonomika / adapter_agenti / adapter_logy
  adapter_audit_auto (A4)                                        AUTO odpovede centrály z audit_log → 'rezim-auto-odpoved-bez-ok'
  registruj_rutiny_projektov (A4)                               rutiny s AI z projekty.json → 'rutina-<slug>-<rutina>' (zápis: centrála beh.py)
  obnov_adaptery                                                 volá všetky (fail-open per adaptér, vráti počty)
  seed(conn, path)                                               46 položiek z config/automatizacie-seed-DRAFT-2026-11-09.json
                                                                 (INSERT OR IGNORE – už upravené riadky sa nemenia)

Zásady: nikdy sa neukladá obsah mailov ani e-mailové adresy (scrub _bez_adries), chyby adaptérov nezhodia volajúceho,
SQLite WAL (krátke transakcie, viac procesov: beh.py + služba + claude_case).
"""
import glob
import json
import os
import re
import sqlite3
import time
import unicodedata
from datetime import datetime, timedelta, timezone

from src.store import db
from src.i18n import Tx, Txi
from src.modules import automatizacia_logy   # S4 (0.18.6): výsledok z logu v jazyku inštalácie

BASE_DIR = db.BASE_DIR
WORK_DIR = os.path.dirname(BASE_DIR)
# P1b krok 4 (17. 11. 2026): zoznam automatizácií je údaj inštalácie — súbor inventára, počet, prepis kľúčov, logy a cesty registrov
# sú v config/local-defaults.json (kľúč „automatizacia“). Bez neho je register prázdny a adaptéry logov nič nesledujú.
_LOCAL = db.LOCAL_DEFAULTS.get("automatizacia") or {}
SEED_PATH = os.path.join(BASE_DIR, _LOCAL.get("seed_file") or "config/automatizacie-seed.json")   # cesta od koreňa projektu
SEED_COUNT = int(_LOCAL.get("seed_count") or 0)

ZDROJE = ("mail", "cas", "signal", "rutina", "cron", "centrala", "agent", "ine")
REZIMY = ("navrh", "auto", "info")
STATUSY = ("running", "ok", "warn", "error", "skipped")
KROK_STAVY = ("ok", "warn", "error", "skipped", "running")
DNI_PREHLAD = 7
MAX_TEXT = 2000
MAX_ODKAZ = 500
MAX_TRIGGER = 200
STALE_FAKTOR = 1.5                 # log starší než 1.5 × perióda → warn

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# kľúče, ktoré adaptéry používajú (musia sedieť so seedom – prepis slugov podľa n inventára)
KEY_SKUPINY = "skupiny-automatika"
KEY_RECENZIE = "recenzia-google"
KEY_RANNY_SUHRN = "ranny-suhrn"
KEY_EKO_REFRESH = "ekonomika-refresh"
KEY_EKO_TG = "ekonomika-tg"
KEY_AUTO = "rezim-auto-odpoved-bez-ok"        # A4 (9. 11. 2026): režim AUTO (seed n=10) – behy z audit_log action auto_reply

SEED_KEY_OVERRIDE = {int(k): v for k, v in (_LOCAL.get("seed_key_override") or {}).items()}   # n v inventári → key (ostatné = slug z názvu)
SEED_ZDROJ_OVERRIDE = {int(k): v for k, v in (_LOCAL.get("seed_zdroj_override") or {}).items()}

# adaptér súborových logov: key → (glob cesty relatívne k WORK_DIR, očakávaná perióda v sekundách[, názov na obrazovke – 19. 11. 2026])
LOGY = {k: (v[0], int(v[1]), (str(v[2]).strip() if len(v) > 2 and v[2] else None)) for k, v in (_LOCAL.get("logy") or {}).items()}
EKONOMIKA_DB = os.path.join(WORK_DIR, _LOCAL["ekonomika_db"]) if _LOCAL.get("ekonomika_db") else ""
PROJEKTY_JSON = os.path.join(WORK_DIR, _LOCAL["projekty_json"]) if _LOCAL.get("projekty_json") else ""


# ── pomocné ──────────────────────────────────────────────────────────────────
def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _ms_between(a, b):
    try:
        da, dbb = datetime.fromisoformat(a), datetime.fromisoformat(b)
        if da.tzinfo is None:
            da = da.replace(tzinfo=dbb.tzinfo)
        if dbb.tzinfo is None:
            dbb = dbb.replace(tzinfo=da.tzinfo)
        return max(0, int((dbb - da).total_seconds() * 1000))
    except (TypeError, ValueError):
        return None


def _bez_adries(text, limit=MAX_TEXT):
    """Odstráni e-mailové adresy (nikdy do evidencie) a oreže dĺžku."""
    if text is None:
        return None
    s = _EMAIL_RE.sub("<adresa>", str(text))
    return s[:limit]


def slug(text, max_len=60):
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    s = re.sub(r"-{2,}", "-", s)
    return (s[:max_len].rstrip("-")) or "automatizacia"


def _json_list(v):
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, str):
        try:
            x = json.loads(v)
            return x if isinstance(x, list) else []
        except ValueError:
            return []
    return []


def ensure(conn):
    """Lazy založenie tabuliek (len ak chýbajú – executescript by commitol otvorenú transakciu volajúceho)."""
    from src.store import db_schema_automatizacia
    if not db_schema_automatizacia.has_tables(conn):
        db_schema_automatizacia.ensure(conn)


def _row(r):
    if r is None:
        return None
    d = dict(r)
    if "kroky" in d:
        d["kroky"] = _json_list(d.get("kroky"))
    return d


# ── register ─────────────────────────────────────────────────────────────────
def register_upsert(conn, rec):
    """Upsert záznamu registra. rec: {key, nazov, zdroj, spustac?, kde?, kroky? (list|JSON), vystup?, vlastnik?, rezim?, zapnuta?,
    log_zdroj?, adapter?, poradie?}. Mení len dodané polia (ostatné ostávajú). → key. ValueError pri zlom vstupe."""
    ensure(conn)
    key = slug(rec.get("key") or rec.get("nazov"))
    zdroj = str(rec.get("zdroj") or "ine")
    if zdroj not in ZDROJE:
        raise ValueError(Tx("zdroj: {zdroj} (povolené {1})", zdroj=repr(zdroj), **{"1": ', '.join(ZDROJE)}))
    rezim = str(rec.get("rezim") or "info")
    if rezim not in REZIMY:
        raise ValueError(Tx("rezim: {rezim} (povolené {1})", rezim=repr(rezim), **{"1": ', '.join(REZIMY)}))
    nazov = str(rec.get("nazov") or key).strip()[:200]
    kroky = rec.get("kroky")
    kroky_json = None if kroky is None else json.dumps([str(k)[:300] for k in _json_list(kroky)], ensure_ascii=False)
    now = _now_iso()
    conn.execute(
        """INSERT INTO automations(key, nazov, zdroj, spustac, kde, kroky, vystup, vlastnik, rezim, zapnuta, log_zdroj, adapter, poradie,
                                   created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(key) DO UPDATE SET
             nazov=excluded.nazov, zdroj=excluded.zdroj,
             spustac=COALESCE(excluded.spustac, automations.spustac), kde=COALESCE(excluded.kde, automations.kde),
             kroky=COALESCE(excluded.kroky, automations.kroky), vystup=COALESCE(excluded.vystup, automations.vystup),
             vlastnik=COALESCE(excluded.vlastnik, automations.vlastnik), rezim=excluded.rezim,
             zapnuta=COALESCE(excluded.zapnuta, automations.zapnuta), log_zdroj=COALESCE(excluded.log_zdroj, automations.log_zdroj),
             adapter=COALESCE(excluded.adapter, automations.adapter), poradie=COALESCE(excluded.poradie, automations.poradie),
             updated_at=excluded.updated_at""",
        (key, nazov, zdroj, rec.get("spustac"), rec.get("kde"), kroky_json, rec.get("vystup"), rec.get("vlastnik"), rezim,
         (None if rec.get("zapnuta") is None else (1 if rec.get("zapnuta") else 0)), rec.get("log_zdroj"), rec.get("adapter"),
         rec.get("poradie"), now, now))
    return key


def _ensure_key(conn, key, nazov, zdroj, adapter=None, vlastnik=None, kde=None):
    """Adaptéry: ak automatizácia v registri chýba, založí ju (INSERT OR IGNORE – nikdy neprepíše existujúcu)."""
    now = _now_iso()
    conn.execute(
        """INSERT OR IGNORE INTO automations(key, nazov, zdroj, kde, vlastnik, rezim, zapnuta, adapter, created_at, updated_at)
           VALUES (?,?,?,?,?,'info',1,?,?,?)""", (key, nazov, zdroj, kde, vlastnik, adapter, now, now))


def get_automation(conn, key):
    ensure(conn)
    return _row(conn.execute("SELECT * FROM automations WHERE key=?", (key,)).fetchone())


def list_automations(conn, zdroj=None):
    ensure(conn)
    if zdroj:
        rows = conn.execute("SELECT * FROM automations WHERE zdroj=? ORDER BY poradie, key", (zdroj,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM automations ORDER BY poradie, key").fetchall()
    return [_row(r) for r in rows]


def prepnut(conn, key, zapnuta):
    """Zapnúť/vypnúť automatizáciu v registri (A0 = len príznak; vykonávanie podľa príznaku = A2). → True ak existuje."""
    ensure(conn)
    cur = conn.execute("UPDATE automations SET zapnuta=?, updated_at=? WHERE key=?", (1 if zapnuta else 0, _now_iso(), key))
    return cur.rowcount == 1


# ── beh ──────────────────────────────────────────────────────────────────────
def _check_status(status):
    if status not in STATUSY:
        raise ValueError(Tx("status: {status} (povolené {1})", status=repr(status), **{"1": ', '.join(STATUSY)}))


def _check_key(conn, key):
    if not conn.execute("SELECT 1 FROM automations WHERE key=?", (key,)).fetchone():
        raise ValueError(Tx("neznáma automatizácia: {key}", key=key))


def beh_start(conn, key, trigger_ref=None, actor="system", user_id=1, started=None):
    """Začne beh (status running). trigger_ref (dedup) – ak už beh s rovnakým (key, trigger_ref) existuje → vráti jeho id, nič nepridá.
    → run_id. Neznámy key → ValueError (bez tichého fallbacku)."""
    ensure(conn)
    _check_key(conn, key)
    tr = (str(trigger_ref)[:MAX_TRIGGER] if trigger_ref else None)
    if tr:
        r = conn.execute("SELECT id FROM automation_runs WHERE key=? AND trigger_ref=?", (key, tr)).fetchone()
        if r:
            return r["id"]
    cur = conn.execute(
        "INSERT INTO automation_runs(key, user_id, started, status, trigger_ref, kroky, actor) VALUES (?,?,?,?,?,?,?)",
        (key, int(user_id or 1), started or _now_iso(), "running", tr, "[]", str(actor or "system")[:60]))
    return cur.lastrowid


def beh_krok(conn, run_id, nazov, stav, ms=None, detail=None):
    """Pripojí krok {nazov, stav, ms, detail} k behu (JSON list). → počet krokov. Neznámy beh → ValueError."""
    if stav not in KROK_STAVY:
        raise ValueError(Tx("stav kroku: {stav} (povolené {1})", stav=repr(stav), **{"1": ', '.join(KROK_STAVY)}))
    r = conn.execute("SELECT kroky FROM automation_runs WHERE id=?", (int(run_id),)).fetchone()
    if not r:
        raise ValueError(Tx("beh {run_id} neexistuje", run_id=run_id))
    kroky = _json_list(r["kroky"])
    kroky.append({"nazov": str(nazov)[:120], "stav": stav, "ms": (int(ms) if ms is not None else None),
                  "detail": _bez_adries(detail, 300), "ts": _now_iso()})
    conn.execute("UPDATE automation_runs SET kroky=? WHERE id=?", (json.dumps(kroky, ensure_ascii=False), int(run_id)))
    return len(kroky)


def beh_koniec(conn, run_id, status, vysledok=None, odkaz=None, chyba=None, audit_ids=None, finished=None):
    """Ukončí beh: status, finished, ms (= finished − started), výsledok/odkaz/chyba/audit_ids. → dict behu."""
    _check_status(status)
    if status == "running":
        raise ValueError(Tx("beh_koniec: status nesmie byť running"))
    r = conn.execute("SELECT * FROM automation_runs WHERE id=?", (int(run_id),)).fetchone()
    if not r:
        raise ValueError(Tx("beh {run_id} neexistuje", run_id=run_id))
    fin = finished or _now_iso()
    ms = _ms_between(r["started"], fin) if r["started"] else None
    if isinstance(audit_ids, (list, tuple)):
        audit_ids = ",".join(str(int(x)) for x in audit_ids if x is not None)
    conn.execute(
        """UPDATE automation_runs SET status=?, finished=?, ms=?, vysledok=COALESCE(?, vysledok), odkaz=COALESCE(?, odkaz),
           chyba=COALESCE(?, chyba), audit_ids=COALESCE(?, audit_ids) WHERE id=?""",
        (status, fin, ms, _bez_adries(vysledok), (str(odkaz)[:MAX_ODKAZ] if odkaz else None), _bez_adries(chyba),
         (str(audit_ids)[:500] if audit_ids else None), int(run_id)))
    return get_beh(conn, run_id)


def beh_jednorazovo(conn, key, status, vysledok=None, odkaz=None, chyba=None, trigger_ref=None, actor="system", user_id=1,
                    kroky=None, started=None, finished=None, audit_ids=None, ms=None):
    """Beh zapísaný naraz (start + koniec). trigger_ref dedup: existujúci (key, trigger_ref) → vráti existujúci id bez zmeny.
    kroky = list textov alebo list dictov {nazov, stav, ms, detail}. → run_id."""
    ensure(conn)
    _check_status(status)
    if status == "running":
        raise ValueError(Tx("beh_jednorazovo: status nesmie byť running"))
    _check_key(conn, key)
    tr = (str(trigger_ref)[:MAX_TRIGGER] if trigger_ref else None)
    if tr:
        r = conn.execute("SELECT id FROM automation_runs WHERE key=? AND trigger_ref=?", (key, tr)).fetchone()
        if r:
            return r["id"]
    st = started or _now_iso()
    fin = finished or st
    ks = []
    for k in (kroky or []):
        if isinstance(k, dict):
            ks.append({"nazov": str(k.get("nazov") or "?")[:120], "stav": (k.get("stav") if k.get("stav") in KROK_STAVY else "ok"),
                       "ms": (int(k["ms"]) if k.get("ms") is not None else None), "detail": _bez_adries(k.get("detail"), 300)})
        else:
            ks.append({"nazov": str(k)[:120], "stav": "ok", "ms": None, "detail": None})
    if isinstance(audit_ids, (list, tuple)):
        audit_ids = ",".join(str(int(x)) for x in audit_ids if x is not None)
    if ms is None:
        ms = _ms_between(st, fin)
    cur = conn.execute(
        """INSERT INTO automation_runs(key, user_id, started, finished, status, trigger_ref, kroky, vysledok, odkaz, chyba, audit_ids, ms, actor)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (key, int(user_id or 1), st, fin, status, tr, json.dumps(ks, ensure_ascii=False), _bez_adries(vysledok),
         (str(odkaz)[:MAX_ODKAZ] if odkaz else None), _bez_adries(chyba), (str(audit_ids)[:500] if audit_ids else None),
         (int(ms) if ms is not None else None), str(actor or "system")[:60]))
    return cur.lastrowid


def get_beh(conn, run_id):
    return _row(conn.execute("SELECT * FROM automation_runs WHERE id=?", (int(run_id),)).fetchone())


def posledny_beh(conn, key):
    ensure(conn)
    return _row(conn.execute("SELECT * FROM automation_runs WHERE key=? ORDER BY started DESC, id DESC LIMIT 1", (key,)).fetchone())


# ── čítanie pre dlaždicu / API ───────────────────────────────────────────────
def prehlad(conn, dni=DNI_PREHLAD):
    """Pre každú automatizáciu: register + posledný beh (status, started, finished, ms, vysledok, chyba) + počty za N dní (behy/chyby)."""
    ensure(conn)
    since = (datetime.now().astimezone() - timedelta(days=int(dni))).isoformat(timespec="seconds")
    counts = {r["key"]: r for r in conn.execute(
        """SELECT key, COUNT(*) behy, SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) chyby,
                  SUM(CASE WHEN status='warn' THEN 1 ELSE 0 END) varovania
           FROM automation_runs WHERE started>=? GROUP BY key""", (since,)).fetchall()}
    last = {}
    for r in conn.execute(
            """SELECT r.* FROM automation_runs r JOIN (SELECT key, MAX(id) mid FROM automation_runs GROUP BY key) m ON m.mid=r.id""").fetchall():
        last[r["key"]] = r
    out = []
    for a in list_automations(conn):
        k = a["key"]
        lb, c = last.get(k), counts.get(k)
        out.append({
            "key": k, "nazov": automatizacia_logy.nazov(k, a["nazov"]), "zdroj": a["zdroj"], "rezim": a["rezim"], "zapnuta": int(a["zapnuta"] or 0),
            "vlastnik": a.get("vlastnik"), "spustac": a.get("spustac"), "adapter": a.get("adapter"), "poradie": a.get("poradie"),
            "posledny": ({"id": lb["id"], "status": lb["status"], "started": lb["started"], "finished": lb["finished"], "ms": lb["ms"],
                          "vysledok": automatizacia_logy.vysledok_pre_citatela(lb["vysledok"]), "chyba": lb["chyba"], "odkaz": lb["odkaz"], "actor": lb["actor"]} if lb else None),
            "behy_7d": int(c["behy"]) if c else 0, "chyby_7d": int(c["chyby"] or 0) if c else 0,
            "varovania_7d": int(c["varovania"] or 0) if c else 0,
        })
    return {"dni": int(dni), "pocet": len(out), "polozky": out}


def tok(conn, key):
    """Kroky z registra (očakávaný tok) + stav krokov z posledného behu (spárované podľa poradia, potom podľa názvu)."""
    a = get_automation(conn, key)
    if not a:
        return None
    lb = posledny_beh(conn, key)
    kroky_reg = a.get("kroky") or []
    kroky_beh = (lb or {}).get("kroky") or []
    by_name = {str(k.get("nazov", "")).lower(): k for k in kroky_beh if isinstance(k, dict)}
    out = []
    for i, nazov in enumerate(kroky_reg):
        kb = kroky_beh[i] if i < len(kroky_beh) and isinstance(kroky_beh[i], dict) else by_name.get(str(nazov).lower())
        out.append({"i": i + 1, "nazov": nazov, "stav": (kb or {}).get("stav"), "ms": (kb or {}).get("ms"), "detail": (kb or {}).get("detail")})
    extra = [k for k in kroky_beh[len(kroky_reg):] if isinstance(k, dict)] if len(kroky_beh) > len(kroky_reg) else []
    return {"key": key, "nazov": automatizacia_logy.nazov(key, a["nazov"]), "zdroj": a["zdroj"], "spustac": a.get("spustac"), "vystup": a.get("vystup"),
            "rezim": a["rezim"], "zapnuta": int(a["zapnuta"] or 0), "kroky": out, "kroky_navyse": extra,
            "posledny": ({"id": lb["id"], "status": lb["status"], "started": lb["started"], "finished": lb["finished"], "ms": lb["ms"],
                          "vysledok": automatizacia_logy.vysledok_pre_citatela(lb["vysledok"]), "chyba": lb["chyba"], "odkaz": lb["odkaz"], "trigger_ref": lb["trigger_ref"]} if lb else None)}


def historia(conn, key, limit=50, len_chyby=False):
    ensure(conn)
    sql, args = "SELECT * FROM automation_runs WHERE key=?", [key]
    if len_chyby:
        sql += " AND status IN ('error','warn')"
    sql += " ORDER BY started DESC, id DESC LIMIT ?"
    args.append(max(1, min(int(limit or 50), 500)))
    behy = [_row(r) for r in conn.execute(sql, args).fetchall()]
    for b in behy:   # R5 (0.18.7): výsledok na obrazovku v jazyku prihláseného (uložený riadok sa nemení)
        b["vysledok"] = automatizacia_logy.vysledok_pre_citatela(b.get("vysledok"))
    return behy


def list_mail_rules(conn, user_id=None):
    ensure(conn)
    if user_id is None:
        rows = conn.execute("SELECT * FROM mail_rules ORDER BY user_id, poradie, id").fetchall()
    else:
        rows = conn.execute("SELECT * FROM mail_rules WHERE user_id=? ORDER BY poradie, id", (int(user_id),)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["podmienky"] = json.loads(d.get("podmienky") or "{}")
        except ValueError:
            d["podmienky"] = {}
        out.append(d)
    return out


# ── adaptéry (len čítanie zdroja → automation_runs, dedup cez trigger_ref) ───
def _ins(conn, key, status, trigger_ref, **kw):
    """INSERT behu cez beh_jednorazovo; vráti 1 ak pribudol nový riadok, 0 ak dedup."""
    before = conn.total_changes
    beh_jednorazovo(conn, key, status, trigger_ref=trigger_ref, **kw)
    return 1 if conn.total_changes > before else 0


def adapter_group_auto(conn):
    """group_automation_runs → key 'skupiny-automatika' (trigger_ref group_auto:<id>)."""
    ensure(conn)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='group_automation_runs'").fetchone():
        return 0
    _ensure_key(conn, KEY_SKUPINY, Txi("automatika skupín (pravidlo usera)"), "mail", adapter="group_auto", vlastnik="v6/groups_auto")
    n = 0
    for r in conn.execute("SELECT * FROM group_automation_runs ORDER BY id").fetchall():
        ts = datetime.fromtimestamp(int(r["ts"] or 0), timezone.utc).astimezone().isoformat(timespec="seconds") if r["ts"] else None
        status = "error" if r["error"] else ("skipped" if (r["mode"] == "preview") else "ok")
        vys = Txi("{1} {2}: kandidáti {3}, vykonané {4}", **{"1": r['mode'], "2": r['action'], "3": int(r['matched'] or 0), "4": int(r['applied'] or 0)})
        n += _ins(conn, KEY_SKUPINY, status, f"group_auto:{r['id']}", vysledok=vys, chyba=r["error"], user_id=r["user_id"] or 1,
                  started=ts, finished=ts, actor=f"adapter:{r['actor'] or 'group-auto'}", audit_ids=r["audit_id"],
                  odkaz=f"#skupina/{r['group_id']}" if r["group_id"] else None)
    return n


def adapter_reviews(conn):
    """settings reviews.sent.<rowid> → key 'recenzia-google' (trigger_ref reviews:<rowid>); bez mien a adries."""
    ensure(conn)
    _ensure_key(conn, KEY_RECENZIE, Txi("Google recenzie → návrh odpovede"), "mail", adapter="reviews", vlastnik="v6/reviews")
    n = 0
    for r in conn.execute("SELECT user_id, key, value FROM settings WHERE key LIKE 'reviews.sent.%'").fetchall():
        rowid = r["key"].split(".")[-1]
        try:
            ts = datetime.fromtimestamp(int(r["value"]), timezone.utc).astimezone().isoformat(timespec="seconds")
        except (TypeError, ValueError):
            ts = None
        n += _ins(conn, KEY_RECENZIE, "ok", f"reviews:{rowid}", vysledok=Txi("návrh odpovede odoslaný"), user_id=r["user_id"] or 1,
                  started=ts, finished=ts, actor="adapter:reviews", odkaz=f"#mail/{rowid}")
    return n


def adapter_reports(conn):
    """reports_log → 'ranny-suhrn'; _hlasenia/<modul>.json → 'hlasenie-<modul>' (status ok/warn/alarm→error);
    _hlasenia/nad-skenom/<modul>.json → 'hlasenie-<modul>-nad-skenom' (všeobecná kontrola popri vlastných kontrolách inštalácie)."""
    ensure(conn)
    n = 0
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reports_log'").fetchone():
        _ensure_key(conn, KEY_RANNY_SUHRN, Txi("ranný súhrn hlásení"), "cas", adapter="reports", vlastnik="v6/reports")
        for r in conn.execute("SELECT id, day, kind, sent_ok, ts FROM reports_log ORDER BY id").fetchall():
            ts = datetime.fromtimestamp(int(r["ts"] or 0), timezone.utc).astimezone().isoformat(timespec="seconds") if r["ts"] else None
            n += _ins(conn, KEY_RANNY_SUHRN, "ok" if r["sent_ok"] else "error", f"reports_log:{r['id']}",
                      vysledok=f"{r['kind']} {r['day']}", chyba=(None if r["sent_ok"] else Txi("Telegram neprijal")),
                      started=ts, finished=ts, actor="adapter:reports", odkaz="/#hlasenia")
    try:
        from src.modules import reports
        stavy = reports.list_status()
    except Exception:
        stavy = {}
    for modul, s in stavy.items():
        key = f"hlasenie-{slug(modul)}"
        _ensure_key(conn, key, Txi("hlásenie modulu {modul}", modul=modul), "cron", adapter="reports", vlastnik=modul)
        status = {"ok": "ok", "warn": "warn", "alarm": "error"}.get(s.get("status"), "warn")
        if (s.get("meta") or {}).get(reports.META_NEKONTROLUJE):   # sekcia, ktorá nemá čím kontrolovať: nie je to úspech ani varovanie
            status = "skipped"
        n += _ins(conn, key, status, f"hlasenie:{modul}:{s.get('ts')}", vysledok=" · ".join([s.get("title") or ""] + list(s.get("lines") or []))[:MAX_TEXT],
                  started=s.get("ts"), finished=s.get("ts"), actor="adapter:hlasenia", odkaz=s.get("detail_url") or "/#hlasenia")
    try:   # všeobecná kontrola nad skenom stroja, vykonaná popri vlastných kontrolách inštalácie (do textu správy nejde)
        from src.modules import hlasenia_sken
        popri = hlasenia_sken.list_popri()
    except Exception:
        popri = {}
    for modul, s in popri.items():
        key = f"hlasenie-{slug(modul)}-nad-skenom"
        _ensure_key(conn, key, Txi("hlásenie modulu {modul} nad skenom", modul=modul), "cron", adapter="reports", vlastnik=modul)
        n += _ins(conn, key, {"ok": "ok", "warn": "warn", "alarm": "error"}.get(s.get("status"), "warn"), f"hlasenie-nad-skenom:{modul}:{s.get('ts')}",
                  vysledok=" · ".join([str(s.get("title") or "")] + [str(x) for x in s.get("lines") or []])[:MAX_TEXT],
                  started=s.get("ts"), finished=s.get("ts"), actor="adapter:hlasenia", odkaz="/#view:stroj")
    return n


def adapter_ekonomika(conn, path=EKONOMIKA_DB):
    """ekonomika_daily.db tabuľka runs (started, finished, step refresh|load|telegram, status, rows, note) → 'ekonomika-refresh' / 'ekonomika-tg'.
    Súbor chýba → 0 (preskočí). Len čítanie (mode=ro)."""
    ensure(conn)
    if not os.path.isfile(path):
        return 0
    try:
        src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        src.row_factory = sqlite3.Row
        rows = src.execute("SELECT id, started, finished, step, status, rows, note FROM runs ORDER BY id").fetchall()
        src.close()
    except sqlite3.Error:
        return 0
    _ensure_key(conn, KEY_EKO_REFRESH, "ekonomika-refresh.timer", "cron", adapter="ekonomika", vlastnik=_LOCAL.get("vlastnik_ekonomika") or "ekonomika")
    _ensure_key(conn, KEY_EKO_TG, "ekonomika-tg.timer", "cron", adapter="ekonomika", vlastnik=_LOCAL.get("vlastnik_ekonomika") or "ekonomika")
    n = 0
    for r in rows:
        key = KEY_EKO_TG if (r["step"] or "") == "telegram" else KEY_EKO_REFRESH
        st = str(r["status"] or "").lower()
        status = "ok" if st == "ok" else ("skipped" if st in ("skip", "skipped") else "error")
        vys = Txi("{1}: riadkov {2}", **{"1": r['step'], "2": r['rows'] if r['rows'] is not None else '-'}) + (f" · {r['note']}" if r["note"] else "")
        n += _ins(conn, key, status, f"eko:{r['id']}", vysledok=vys, chyba=(None if status != "error" else (r["note"] or st)),
                  started=_iso_from_sql(r["started"]), finished=_iso_from_sql(r["finished"] or r["started"]), actor="adapter:ekonomika",
                  kroky=[{"nazov": r["step"], "stav": status}])
    return n


def _iso_from_sql(s):
    if not s:
        return None
    try:
        return datetime.strptime(str(s), "%Y-%m-%d %H:%M:%S").astimezone().isoformat(timespec="seconds")
    except ValueError:
        return str(s)


def adapter_agenti(conn, projekty_path=PROJEKTY_JSON):
    """<projekt>/sessions/_stav.json (hook session_zaznam.py) → key 'rutina-<slug>' (trigger_ref agent:<agent_id>).
    hotovo → ok; porušenie → error; nedokončené/eskalácia → warn."""
    ensure(conn)
    try:
        with open(projekty_path, encoding="utf-8") as f:
            reg = json.load(f)
    except (OSError, ValueError):
        return 0
    n = 0
    for p in (reg.get("projekty") if isinstance(reg, dict) else reg) or []:
        sd = p.get("sessions_dir")
        if not sd:
            continue
        path = os.path.join(sd, "_stav.json")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                s = json.load(f)
        except (OSError, ValueError):
            continue
        key = f"rutina-{slug(p.get('slug') or s.get('projekt'))}"
        _ensure_key(conn, key, Txi("rutiny agenta {1}", **{"1": p.get('slug')}), "agent", adapter="agenti", vlastnik=p.get("slug"),
                    kde=Txi("agent {1} (sessions/_stav.json)", **{"1": p.get('slug')}))
        stav = str(s.get("stav") or "").lower()
        if s.get("porusenie"):
            status = "error"
        elif stav == "hotovo":
            status = "ok"
        elif stav in ("bezi", "beží", "running"):
            status = "running"
        else:
            status = "warn"
        if status == "running":
            continue   # beh ešte nemá koniec – zapíše sa pri ďalšom obnovení
        vys = Txi("{stav}; tokeny {1}; websearch {2}", stav=stav, **{"1": s.get('tokeny_beh'), "2": s.get('websearch_beh')}) + (f" · {s.get('poznamka')}" if s.get("poznamka") else "")
        chyba = ("; ".join(str(x) for x in s["porusenie"]) if s.get("porusenie") else None)
        n += _ins(conn, key, status, f"agent:{s.get('agent_id') or s.get('koniec')}", vysledok=vys, chyba=chyba,
                  started=s.get("zaciatok"), finished=s.get("koniec"), actor=f"adapter:agent:{s.get('agent_type') or '?'}",
                  odkaz=s.get("posledny_zaznam"))
    return n


def adapter_logy(conn, logy=None, now=None):
    """Súborové logy z inventára §3 (bez journalctl): mtime + posledný riadok → stav ok/warn podľa veku vs. očakávanej periódy.
    trigger_ref log:<key>:<mtime> → opakované volanie bez zmeny súboru nič nepridá."""
    ensure(conn)
    now = now or time.time()
    n = 0
    for key, zaznam in (logy or LOGY).items():
        pattern, period = zaznam[0], zaznam[1]
        nazov = (zaznam[2] if len(zaznam) > 2 else None) or key     # bez názvu v nastavení ostáva kľúč (pôvodné správanie)
        paths = sorted(glob.glob(pattern if os.path.isabs(pattern) else os.path.join(WORK_DIR, pattern)), key=lambda p: os.path.getmtime(p))
        if not paths:
            continue
        path = paths[-1]
        try:
            mtime = os.path.getmtime(path)
            last = _posledny_riadok(path)
        except OSError:
            continue
        _ensure_key(conn, key, nazov, "cron", adapter="logy", kde=os.path.relpath(path, WORK_DIR))
        if nazov != key:     # riadok založený ešte bez názvu dostane názov z nastavenia; názov upravený správcom sa nemení
            conn.execute("UPDATE automations SET nazov=?, updated_at=? WHERE key=? AND nazov=?", (nazov, _now_iso(), key, key))
        age = now - mtime
        status = "ok" if age <= period * STALE_FAKTOR else "warn"
        ts = datetime.fromtimestamp(mtime).astimezone().isoformat(timespec="seconds")
        n += _ins(conn, key, status, f"log:{key}:{int(mtime)}", vysledok=automatizacia_logy.vysledok(last), chyba=(None if status == "ok" else Txi("log starý {int(age // 3600)} h (perióda {int(period // 3600)} h)", **{"int(age // 3600)": int(age // 3600), "int(period // 3600)": int(period // 3600)})),
                  started=ts, finished=ts, actor="adapter:logy", odkaz=path)
    return n


def _posledny_riadok(path, max_bytes=4096):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - max_bytes))
        tail = f.read().decode("utf-8", "replace")
    lines = [ln.strip() for ln in tail.splitlines() if ln.strip()]
    return _bez_adries(lines[-1], 300) if lines else None


def adapter_audit_auto(conn):
    """A4 (9. 11. 2026, plán §4 R6 / §5 A4): AUTO odpovede centrály (prípady s príznakom auto – postup centrály pre signály, režim AUTO) sú v audit_log
    ako actor claude-auto, action auto_reply, target = prípad, detail = „<kanál> <ref> <súhrn>“ (case_auto.log_reply) → key
    'rezim-auto-odpoved-bez-ok' (trigger_ref audit:<id>). Ukladá sa len kanál; prípad = e-mail → nikdy do odkazu (adresy nie)."""
    ensure(conn)
    try:
        rows = conn.execute("SELECT id, ts, user_id, actor, target, ok, detail FROM audit_log WHERE action='auto_reply' ORDER BY id").fetchall()
    except sqlite3.OperationalError:
        return 0
    if not rows:
        return 0
    _ensure_key(conn, KEY_AUTO, Txi("režim AUTO (odpoveď bez „ok“)"), "mail", adapter="audit_auto", vlastnik=Txi("centrála / case_auto.py"),
                kde=Txi("centrála (CLAUDE-SIGNAL „Režim AUTO“) → claude_case.py act"))
    n = 0
    for r in rows:
        kanal = (str(r["detail"] or "").split(" ", 1)[0] or "?")[:30]
        ts = int(r["ts"] or 0)
        kedy = datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds") if ts else None
        cid = str(r["target"] or "").strip()
        n += _ins(conn, KEY_AUTO, "ok" if r["ok"] else "error", f"audit:{r['id']}", vysledok=Txi("AUTO odpoveď · kanál {kanal}", kanal=kanal),
                  odkaz=(f"#case/{cid}" if cid and "@" not in cid else None), chyba=(None if r["ok"] else "auto_reply ok=0"),
                  started=kedy, finished=kedy, actor=f"adapter:audit:{r['actor'] or '?'}", user_id=r["user_id"] or 1, audit_ids=[r["id"]])
    return n


ADAPTERY = ("group_auto", "reviews", "reports", "ekonomika", "agenti", "logy", "audit_auto")


def obnov_adaptery(conn):
    """Zavolá všetky adaptéry (fail-open per adaptér). → {adaptér: počet nových behov | 'chyba: …'}."""
    out = {}
    for name in ADAPTERY:
        fn = globals()[f"adapter_{name}"]
        try:
            out[name] = fn(conn)
            conn.commit()
        except Exception as e:   # noqa: BLE001 – adaptér nikdy nezhodí ostatné
            conn.rollback()
            out[name] = Tx("chyba: {type(e).__name__}: {str(e)[:120]}", **{"type(e).__name__": type(e).__name__, "str(e)[:120]": str(e)[:120]})
    return out



def registruj_rutiny_projektov(conn, projekty_path=PROJEKTY_JSON):
    """A4 (9. 11. 2026): rutiny S AI z registra projektov (`rutiny[]` s neprázdnou `rola`) → register automatizácií
    `rutina-<slug>-<rutina>` (zdroj rutina, režim info, BEZ adaptéra = priamy zápis centrály: `beh.py start … --actor centrala`
    pri delegácii, `beh.py koniec` po kontrole hand-backu – podľa postupu centrály pre delegovanie). Kľúč `rutina-<slug>`
    (adaptér agenti) ostáva = ľubovoľný beh agenta projektu z sessions/_stav.json. Rutiny bez AI (timery/cron) majú vlastné kľúče
    (ekonomika-refresh, report-backup, webshop-cron-*) – sem nepatria. Idempotentné: upsert, `zapnuta` existujúcich sa nemení.
    Nie je súčasťou seedu/init_db (počty registra v testoch nezmenené) – volá scripts/a4_rutiny_register.py. → zoznam kľúčov."""
    ensure(conn)
    try:
        with open(projekty_path, encoding="utf-8") as f:
            reg = json.load(f)
    except (OSError, ValueError):
        return []
    keys = []
    for p in (reg.get("projekty") if isinstance(reg, dict) else reg) or []:
        s_ = p.get("slug")
        for r in p.get("rutiny") or []:
            if not s_ or not r.get("nazov") or not r.get("rola"):
                continue
            key = f"rutina-{slug(s_)}-{slug(r['nazov'])}"
            ex = get_automation(conn, key)     # NOT NULL zapnuta: upsert s NULL padne aj pri ON CONFLICT (A3 pozn.) → prenášať existujúcu hodnotu
            register_upsert(conn, {"key": key, "nazov": f"{s_} · {r['nazov']}", "zdroj": "rutina", "rezim": "info",
                                   "spustac": r.get("cas"), "kde": r.get("spusta"), "vystup": r.get("vystup"), "vlastnik": s_,
                                   "kroky": [Txi("delegácia (centrála → beh.py start)"), Txi("agent {s_} ({1}, rola {2})", s_=s_, **{"1": r.get('model') or Txi('model z registra'), "2": r['rola']}),
                                             Txi("kontrola hand-backu (centrála → beh.py koniec ok|warn|error + odkaz na záznam)")],
                                   "zapnuta": (1 if ex is None else ex["zapnuta"]), "poradie": 900})
            keys.append(key)
    conn.commit()
    return keys


# ── seed z inventára ─────────────────────────────────────────────────────────
def _zdroj_zo_seedu(item):
    n = int(item.get("n") or 0)
    if n in SEED_ZDROJ_OVERRIDE:
        return SEED_ZDROJ_OVERRIDE[n]
    kde, spustac, nazov = (item.get("kde") or ""), (item.get("spustac") or ""), (item.get("nazov") or "")
    txt = f"{nazov} {kde}".lower()
    if "timer" in txt or nazov.lower().startswith("cron") or kde.lower().startswith("cron") or "crontab" in txt:
        return "cron"
    if "centrál" in txt or "croncreate" in txt:
        return "centrala"
    if "agent" in txt:
        return "agent"
    if "signál" in txt or "signal" in txt:
        return "signal"
    sp = spustac.lower()
    if re.search(r"po (každom |)(fetch|triage|autoproc|skupin)|nový mail|mail od|hook fetchu|v každom fetchi|tlačidlo", sp):
        return "mail"
    if re.search(r"každých|tick|denne|1×|long-poll|\bmin\b|po `report", sp):
        return "cas"
    return "ine"


def _kroky_zo_seedu(text):
    parts = [p.strip() for p in re.split(r"\s*→\s*", str(text or "")) if p.strip()]
    return parts[:20]


def seed(conn, path=SEED_PATH):
    """Načíta 46 položiek inventára do registra (INSERT OR IGNORE – existujúce/upravené riadky sa NEMENIA). → počet nových."""
    ensure(conn)
    if not os.path.isfile(path):
        return 0
    with open(path, encoding="utf-8") as f:
        items = json.load(f)
    if isinstance(items, dict):
        items = items.get("polozky") or items.get("items") or []
    seen, n = set(), 0     # kľúče použité v TOMTO behu seedu (dve položky s rovnakým slugom → -2, -3 …; deterministické)
    now = _now_iso()
    for it in items:
        num = int(it.get("n") or 0)
        key = SEED_KEY_OVERRIDE.get(num) or slug(it.get("nazov"))
        base, i = key, 2
        while key in seen:
            key = f"{base}-{i}"; i += 1
        seen.add(key)
        kde = str(it.get("kde") or "")
        vlastnik = kde.split("`")[1] if "`" in kde else kde[:80]
        cur = conn.execute(
            """INSERT OR IGNORE INTO automations(key, nazov, zdroj, spustac, kde, kroky, vystup, vlastnik, rezim, zapnuta, log_zdroj, adapter,
                                                 poradie, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,'info',?,?,?,?,?,?)""",
            (key, str(it.get("nazov") or key)[:200], _zdroj_zo_seedu(it), it.get("spustac"), kde,
             json.dumps(_kroky_zo_seedu(it.get("kroky")), ensure_ascii=False), it.get("vystup"), vlastnik[:120],
             0 if "nenasaden" in str(it.get("stav") or "").lower() else 1, it.get("log"),
             _adapter_pre_key(key), num, now, now))
        if cur.rowcount == 1:
            n += 1
    conn.commit()
    return n


def _adapter_pre_key(key):
    if key == KEY_SKUPINY:
        return "group_auto"
    if key == KEY_RECENZIE:
        return "reviews"
    if key == KEY_RANNY_SUHRN:
        return "reports"
    if key in (KEY_EKO_REFRESH, KEY_EKO_TG):
        return "ekonomika"
    if key.startswith("rutina-"):
        return "agenti"
    if key in LOGY:
        return "logy"
    return None
