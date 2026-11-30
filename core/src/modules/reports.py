"""Ranný súhrn hlásení — F1 jadro (6. 11. 2026, plán plans/plan-ranny-suhrn-hlaseni-v2-2026-11-06.md §3, §5 F1).

Zdroj pravdy = JSON súbory stavu producentov v adresári HLASENIA_DIR (predvolene ~/Claude/work_dir/_hlasenia/<modul>.json,
schéma docs/HLASENIA-schema-v1.md). Producent po behu zapíše JSON (write_status), nič neposiela. Agregátor (compose) ráno
súbory prečíta a zloží JEDNU Telegram správu (HTML, ≤ 4 000 zn.); chýbajúci alebo starý JSON = riadok „⚠️ bez hlásenia".

  write_status(modul, status, title, lines, period, detail_url, meta)   zápis JSON (aj z externých skriptov: python3 -c / sys.path)
  compose(conn, uid, now, weekly)                                        text správy (Telegram HTML)
  run_producers(conn, uid, now)                                          interní producenti posta / zalohy / infra → JSON
                                                                         (zalohy a infra: vlastné kontroly inštalácie alebo sken stroja – hlasenia_sken)
  daily_tick(now)                                                        plánovač (app._scheduler): report.time, dedup report.last_day
  send_now(conn, uid, now, weekly)                                       producenti + compose + notify.send_telegram(HTML) + reports_log
  overview / history                                                     stránka Hlásenia (ui/reports.js, src/api/routes_reports.py)

Nastavenia (settings usera admin): report.enabled (0!), report.time (07:00), report.weekly_day (1 = pondelok),
report.<modul> = off | daily | weekly (všeobecné sekcie daily; sekcie z nastavenia inštalácie hlasenia.sekcie podľa „rezim“, predvolene off), interné: report.last_day, report.last_try, report.fail_n.
Rešpektuje notify.enabled a OFFICE_AI_NOTIFY=0 (nič neposiela). Nikdy nezhodí scheduler (všetko fail-open s logom).
"""
import html
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone

from src.store import db
from src.modules import spravca
from src.i18n import Tx, Txi, Txn, Tx_, den as _den_kratko, instalacne

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WORK_DIR = os.path.dirname(BASE_DIR)                       # ~/Claude/work_dir
HLASENIA_DIR_DEFAULT = os.path.join(WORK_DIR, "_hlasenia")  # env HLASENIA_DIR (testy) má prednosť
PUBLIC_BASE = spravca.APP_BASE   # 18. 11. 2026: adresa aplikácie z nastavení inštalácie (env V6_PUBLIC_BASE → server.app_base → server.public_base)
PAGE_URL = spravca.odkaz("/#hlasenia")   # prázdne = inštalácia nemá nastavenú adresu → odkaz sa do súhrnu nepridá
LIMIT = 4000                      # notify.send_telegram reže text[:4000] → správa musí byť kratšia aj s HTML tagmi
STALE_DAILY = 26 * 3600
STALE_WEEKLY = 8 * 86400
RETRY_SEC = 600                   # po neúspešnom odoslaní ďalší pokus najskôr o 10 min, max 3 pokusy za deň
MAX_FAILS = 3
SSH_TIMEOUT = 10
STATUSES = ("ok", "warn", "alarm")
PERIODS = ("daily", "weekly")
STATUS_ICON = {"ok": "🟢", "warn": "🟠", "alarm": "🔴"}
ICON_NEKONTROLUJE = "⚪"
DAYS = (Tx_("pondelok"), Tx_("utorok"), Tx_("streda"), Tx_("štvrtok"), Tx_("piatok"), Tx_("sobota"), Tx_("nedeľa"))
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
GROUPS_SLUG = "skupiny"           # JSON z groups_auto._maybe_notify — zlúči sa do sekcie posta (nie samostatná sekcia)

# Sekcie súhrnu. V programe sú len všeobecné sekcie (má ich každá inštalácia); ďalšie sekcie sú údaj inštalácie a čítajú sa
# z nastavenia inštalácie „hlasenia.sekcie“ (config/local-defaults.json) – zoznam objektov:
#   {"kluc": "sklad", "ikona": "📦", "nazov": "Sklad", "rezim": "off", "za": "posta"}
#   kluc   povinný (a-z0-9_-), zároveň meno stavového súboru <kluc>.json a nastavenia report.<kluc>
#   nazov  povinný pri novej sekcii; ikona nepovinná (predvolená 🧩); rezim nepovinný: off | daily | weekly (predvolene off)
#   za     nepovinné: kľúč sekcie, hneď za ktorú sa nová sekcia zaradí; bez neho (alebo pri neznámom kľúči) ide na koniec
#   Položka s kľúčom všeobecnej sekcie mení len jej názov a ikonu (napr. {"kluc": "infra", "nazov": "Servery"}).
# Chybná položka sa preskočí so zrozumiteľnou vetou (log služby + obrazovka Hlásenia); služba kvôli nej nespadne.
CORE = [
    ("posta", "📬", Tx_("Pošta a prípady")),
    ("zalohy", "💾", Tx_("Zálohy")),
    ("infra", "🖥", Tx_("Stav počítača")),
]
INTERNAL = tuple(m[0] for m in CORE)                         # sekcie, ktorých stav zapisuje táto služba
CORE_MODE = {m[0]: "daily" for m in CORE}
SEKCIE_KEY = "hlasenia.sekcie"
IKONA_DEFAULT = "🧩"
NEKONTROLUJE = Tx_("v tejto inštalácii sa zatiaľ nekontroluje")   # veta sekcie, ktorá nemá čím kontrolovať (meta nekontroluje_sa)
META_NEKONTROLUJE = "nekontroluje_sa"
MODES = ("off", "daily", "weekly")

SETTING_ENABLED = "report.enabled"
SETTING_TIME = "report.time"
SETTING_WEEKLY_DAY = "report.weekly_day"
SETTING_LAST_DAY = "report.last_day"
SETTING_LAST_TRY = "report.last_try"
SETTING_FAIL_N = "report.fail_n"

SCHEMA = """CREATE TABLE IF NOT EXISTS reports_log (     -- F1 (6. 11. 2026): každá zostavená/odoslaná správa ranného súhrnu
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT,                                            -- YYYY-MM-DD (lokálne)
    kind TEXT,                                           -- daily | weekly
    text TEXT,                                           -- odoslaný HTML text
    sent_ok INTEGER DEFAULT 0,                           -- 1 = Telegram prijal
    ts INTEGER                                           -- epoch odoslania
)"""


# ── zoznam sekcií (všeobecné + z nastavení inštalácie) ────────────────────────
_ohlasene = set()


def _ohlas(chyby):
    for veta in chyby:
        if veta not in _ohlasene:      # každú chybu nastavenia do logu len raz za beh služby
            _ohlasene.add(veta)
            print(f"⚠️ reports: {veta}")


def zoznam():
    """Sekcie v poradí zobrazenia. → {"sekcie": [(kluc, ikona, nazov)], "rezim": {kluc: predvolený režim},
    "z_nastaveni": {kľúče sekcií doplnených nastavením}, "chyby": [vety]}. Nikdy nevyhodí výnimku."""
    sekcie = [list(m) for m in CORE]
    rezim = dict(CORE_MODE)
    z_nastaveni, chyby = set(), []
    raw = db.LOCAL_DEFAULTS.get(SEKCIE_KEY)
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        chyby.append(Tx("nastavenie {SEKCIE_KEY} musí byť zoznam sekcií – teraz sa nepoužije", SEKCIE_KEY=SEKCIE_KEY))
        raw = []
    core = {m[0] for m in CORE}
    for i, p in enumerate(raw, 1):
        kde = Tx("{SEKCIE_KEY}, položka {i}", SEKCIE_KEY=SEKCIE_KEY, i=i)
        if not isinstance(p, dict):
            chyby.append(Tx("{kde}: musí byť objekt s kľúčmi kluc a nazov – preskočená", kde=kde))
            continue
        kluc = str(p.get("kluc") or "").strip()
        nazov = str(p.get("nazov") or "").strip()
        ikona = str(p.get("ikona") or "").strip()
        if not SLUG_RE.match(kluc) or kluc == GROUPS_SLUG:
            chyby.append(Tx("{kde}: neplatný kluc {kluc} (malé písmená, číslice, - a _, najviac 40 znakov) – preskočená", kde=kde, kluc=repr(kluc)))
            continue
        if len(nazov) > 60 or len(ikona) > 8:
            chyby.append(Tx("{kde} ({kluc}): nazov najviac 60 znakov, ikona najviac 8 – preskočená", kde=kde, kluc=kluc))
            continue
        if kluc in core:               # všeobecná sekcia: inštalácia jej smie zmeniť len názov a ikonu
            for m in sekcie:
                if m[0] == kluc:
                    m[1], m[2] = ikona or m[1], nazov or m[2]
            continue
        if kluc in z_nastaveni:
            chyby.append(Tx("{kde}: kluc {kluc} je v zozname dvakrát – druhý výskyt preskočený", kde=kde, kluc=repr(kluc)))
            continue
        if not nazov:
            chyby.append(Tx("{kde} ({kluc}): chýba nazov – preskočená", kde=kde, kluc=kluc))
            continue
        r = str(p.get("rezim") or "off").strip()
        if r not in MODES:
            chyby.append(Tx("{kde} ({kluc}): rezim {r} nie je off, daily ani weekly – použije sa off", kde=kde, kluc=kluc, r=repr(r)))
            r = "off"
        za = str(p.get("za") or "").strip()
        poradie = [m[0] for m in sekcie]
        if za and za not in poradie:
            chyby.append(Tx("{kde} ({kluc}): sekcia za={za} v zozname nie je – zaradená na koniec", kde=kde, kluc=kluc, za=repr(za)))
            za = ""
        polozka = [kluc, ikona or IKONA_DEFAULT, nazov]
        if za:
            sekcie.insert(poradie.index(za) + 1, polozka)
        else:
            sekcie.append(polozka)
        z_nastaveni.add(kluc)
        rezim[kluc] = r
    _ohlas(chyby)
    return {"sekcie": [tuple(m) for m in sekcie], "rezim": rezim, "z_nastaveni": z_nastaveni, "chyby": chyby}


# ── schéma JSON stavu producenta ──────────────────────────────────────────────
def base_dir():
    d = os.environ.get("HLASENIA_DIR") or HLASENIA_DIR_DEFAULT
    os.makedirs(d, exist_ok=True)
    return d


def now_iso(ts=None):
    """ISO lokálny čas s posunom (schéma: ts)."""
    return datetime.fromtimestamp(ts if ts is not None else time.time()).astimezone().isoformat(timespec="seconds")


def validate(obj):
    """Overí objekt podľa docs/HLASENIA-schema-v1.md → normalizovaný dict; chyba → ValueError s dôvodom."""
    if not isinstance(obj, dict):
        raise ValueError(Tx("stav musí byť objekt"))
    modul = str(obj.get("modul") or "").strip()
    if not SLUG_RE.match(modul):
        raise ValueError(Tx("modul: neplatný slug {modul} (a-z0-9_-, max 40)", modul=repr(modul)))
    ts = str(obj.get("ts") or "").strip()
    if parse_ts(ts) is None:
        raise ValueError(Tx("ts: neplatný ISO čas {ts}", ts=repr(ts)))
    period = str(obj.get("period") or "daily")
    if period not in PERIODS:
        raise ValueError(f"period: {period!r} (daily|weekly)")
    status = str(obj.get("status") or "")
    if status not in STATUSES:
        raise ValueError(f"status: {status!r} (ok|warn|alarm)")
    title = str(obj.get("title") or "").strip()
    if not title or len(title) > 120:
        raise ValueError(Tx("title: povinný, max 120 znakov"))
    lines = obj.get("lines")
    if not isinstance(lines, list) or not all(isinstance(x, str) for x in lines):
        raise ValueError(Tx("lines: zoznam reťazcov"))
    if len(lines) > 40:
        raise ValueError(Tx("lines: max 40 riadkov"))
    url = obj.get("detail_url")
    if url is not None and (not isinstance(url, str) or not url.startswith(("http://", "https://"))):
        raise ValueError("detail_url: null alebo http(s) URL")
    meta = obj.get("meta")
    if meta is None:
        meta = {}
    if not isinstance(meta, dict):
        raise ValueError(Tx("meta: objekt"))
    return {"modul": modul, "ts": ts, "period": period, "status": status, "title": title,
            "lines": [x.strip() for x in lines], "detail_url": url, "meta": meta}


def write_status(modul, status, title, lines, period="daily", detail_url=None, meta=None, ts=None):
    """Zapíše <HLASENIA_DIR>/<modul>.json (atomicky cez .tmp). → cesta súboru. Chybný vstup → ValueError (nič sa nezapíše).
    Použitie z externého skriptu: sys.path.insert(0, '<v6>'); from src.modules import reports; reports.write_status('zalohy', 'ok', 'Zálohy', [...])"""
    obj = validate({"modul": modul, "ts": ts or now_iso(), "period": period, "status": status, "title": title,
                    "lines": list(lines) if isinstance(lines, (list, tuple)) else ([] if lines is None else lines),
                    "detail_url": detail_url, "meta": meta or {}})
    path = os.path.join(base_dir(), f"{obj['modul']}.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def read_status(modul):
    """JSON stavu modulu → dict (validovaný) | None (chýba / nečitateľný / neplatný — zaloguje)."""
    path = os.path.join(base_dir(), f"{modul}.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return validate(json.load(f))
    except (OSError, ValueError) as e:
        print(f"⚠️ reports: {os.path.basename(path)}: {type(e).__name__}: {str(e)[:120]}")
        return None


def list_status():
    """{modul: stav} zo všetkých *.json v adresári (neplatné preskočí)."""
    out = {}
    try:
        names = sorted(os.listdir(base_dir()))
    except OSError:
        return out
    for n in names:
        if n.endswith(".json"):
            obj = read_status(n[:-5])
            if obj:
                out[obj["modul"]] = obj
    return out


def parse_ts(s):
    """ISO reťazec → epoch | None. Bez posunu = lokálny čas."""
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.astimezone()
    return d.timestamp()


def fmt_ts(ts):
    if ts is None:
        return Txi("nikdy")
    lt = time.localtime(ts)
    return f"{_datum(ts)} {lt.tm_hour:02d}:{lt.tm_min:02d}"


def _datum(ts):
    """Deň a mesiac v jazyku inštalácie (text súhrnu odchádza a ukladá sa): slovensky „6. 11.“ ako doteraz, anglicky „6 Nov“."""
    d = datetime.fromtimestamp(ts)
    return instalacne(lambda: _den_kratko(d, f"{d.day}. {d.month}."))


_NAZVY_PROGRAMU = None


def _nazov_sekcie(nazov, fn=Tx):
    """Názov všeobecnej sekcie z programu sa prekladá (fn = Tx pre obrazovku, Txi pre súhrn a stavový súbor); názov z nastavení inštalácie je údaj."""
    global _NAZVY_PROGRAMU
    if _NAZVY_PROGRAMU is None:
        _NAZVY_PROGRAMU = {m[2] for m in CORE}
    return fn(nazov) if nazov in _NAZVY_PROGRAMU else nazov


# ── nastavenia ────────────────────────────────────────────────────────────────
def mode(conn, user_id, modul):
    v = str(db.get_setting(conn, f"report.{modul}", user_id) or "").strip()
    if v in MODES:
        return v
    return zoznam()["rezim"].get(modul, "daily")   # voľný slug s JSON = denne, kým ho admin nevypne


def enabled(conn, user_id):
    return str(db.get_setting(conn, SETTING_ENABLED, user_id) or "0") == "1"


def report_time(conn, user_id):
    """(hh, mm) z report.time; chybný formát → 07:00."""
    raw = str(db.get_setting(conn, SETTING_TIME, user_id) or "07:00")
    m = re.match(r"^(\d{1,2}):(\d{2})$", raw.strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return 7, 0
    return int(m.group(1)), int(m.group(2))


def weekly_day(conn, user_id):
    try:
        d = int(db.get_setting(conn, SETTING_WEEKLY_DAY, user_id) or 1)
    except ValueError:
        d = 1
    return d if 1 <= d <= 7 else 1


def admin_uid(conn):
    r = conn.execute("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1").fetchone()
    return int(r[0]) if r else 1


# ── agregátor ─────────────────────────────────────────────────────────────────
def _known():
    return {m[0]: (m[1], m[2]) for m in zoznam()["sekcie"]}


def _nekontroluje(obj):
    return bool(obj and (obj.get("meta") or {}).get(META_NEKONTROLUJE))


def sections(conn, user_id, now=None, weekly=False):
    """Sekcie správy v poradí zoznamu() + voľné slugy (abecedne). Každá: {modul, emoji, name, title, status, lines, detail_url, ts, missing, weekly, unchecked}."""
    now = time.time() if now is None else now
    statuses = list_status()
    known = _known()
    order = list(known) + sorted(k for k in statuses if k not in known and k != GROUPS_SLUG)
    out = []
    for modul in order:
        m = mode(conn, user_id, modul)
        if m == "off":
            continue
        obj = statuses.get(modul)
        eff_weekly = m == "weekly" or bool(obj and obj["period"] == "weekly")
        if eff_weekly and not weekly:
            continue
        emoji, name = known.get(modul, (IKONA_DEFAULT, modul))
        name = _nazov_sekcie(name, Txi)
        ts = parse_ts(obj["ts"]) if obj else None
        limit = STALE_WEEKLY if eff_weekly else STALE_DAILY
        if obj is None or ts is None or now - ts > limit:
            out.append({"modul": modul, "emoji": emoji, "name": name, "title": name, "status": "warn", "missing": True,
                        "lines": [Txi("⚠️ {modul}: bez hlásenia od {fmt_ts(ts)}", modul=modul, **{"fmt_ts(ts)": fmt_ts(ts)})], "detail_url": None, "ts": ts, "weekly": eff_weekly})
            continue
        lines = list(obj["lines"])
        if modul == "posta":
            g = statuses.get(GROUPS_SLUG)
            gts = parse_ts(g["ts"]) if g else None
            if g and gts is not None and now - gts <= STALE_DAILY:
                lines += g["lines"]
        out.append({"modul": modul, "emoji": emoji, "name": name, "title": obj["title"], "status": obj["status"], "missing": False,
                    "lines": lines, "detail_url": obj["detail_url"], "ts": ts, "weekly": eff_weekly, "unchecked": _nekontroluje(obj)})
    return out


def header(secs, now, weekly=False):
    lt = time.localtime(now)
    chk = [s for s in secs if not s.get("unchecked")]      # sekcia, ktorá nič nekontrolovala, sa nepočíta ani ako OK, ani ako upozornenie
    n_bez = len(secs) - len(chk)
    n_ok = sum(1 for s in chk if s["status"] == "ok")
    n_warn = sum(1 for s in chk if s["status"] == "warn")
    n_alarm = sum(1 for s in chk if s["status"] == "alarm")
    kind = Txi("Ranný súhrn (týždenný)") if weekly else Txi("Ranný súhrn")
    pocty = (Txi("🟢 {n_ok}/{len(chk)} kontrolovaných v poriadku", n_ok=n_ok, **{"len(chk)": len(chk)}) if n_bez
             else Txi("🟢 {n_ok}/{len(secs)} modulov OK", n_ok=n_ok, **{"len(secs)": len(secs)}))
    # krok 4c (23. 11. 2026): deň a dátum ako hodnoty vety (anglicky „Monday 6 Nov 2026“); slovenské znenie znak po znaku ako doteraz
    return (Txi("🌅 {kind} · {den} {datum} · {pocty} | 🟠 {n_warn} upozornení | 🔴 {n_alarm} alarmov", kind=kind, den=Txi(DAYS[lt.tm_wday]),
                datum=f"{_datum(now)} {lt.tm_year}", pocty=pocty, n_warn=n_warn, n_alarm=n_alarm)
            + (Txi(" | ⚪ {n_bez} bez kontroly", n_bez=n_bez) if n_bez else ""))


def _render(head, secs):
    parts = [f"<b>{html.escape(head)}</b>"]
    for s in secs:
        ikona = ICON_NEKONTROLUJE if s.get("unchecked") else STATUS_ICON.get(s["status"], "")
        block = [f"<b>{s['emoji']} {html.escape(s['title'])}</b> {ikona}".rstrip()]
        block += [html.escape(x) for x in s["lines"] if x]
        if s.get("detail_url"):
            block.append(f'<a href="{html.escape(s["detail_url"], quote=True)}">detail</a>')
        parts.append("\n".join(block))
    if PAGE_URL:
        parts.append(Txi("<a href=\"{html.escape(PAGE_URL, quote=True)}\">Hlásenia · detail a história</a>", **{"html.escape(PAGE_URL, quote=True)": html.escape(PAGE_URL, quote=True)}))
    return "\n\n".join(parts)


def _shrink(secs):
    """Skráti najdlhší riadok sekcií (nikdy nie hlavičku/odkaz); True = niečo sa zmenilo."""
    best = None
    for si, s in enumerate(secs):
        for li, line in enumerate(s["lines"]):
            if best is None or len(line) > len(secs[best[0]]["lines"][best[1]]):
                best = (si, li)
    if best is None:
        return False
    si, li = best
    line = secs[si]["lines"][li]
    if len(line) > 40:
        secs[si]["lines"][li] = line[: max(40, int(len(line) * 0.6))].rstrip() + "…"
        return True
    if len(secs[si]["lines"]) > 1:      # všetky riadky krátke → odober posledný riadok najdlhšej sekcie
        longest = max(range(len(secs)), key=lambda i: sum(len(x) for x in secs[i]["lines"]))
        if len(secs[longest]["lines"]) > 1:
            secs[longest]["lines"].pop()
            return True
    return False


def compose(conn, user_id, now=None, weekly=False):
    """Text správy (Telegram HTML: <b>, <i>, <a>; obsah escapovaný). ≤ LIMIT znakov — skracuje riadky sekcií (najdlhšie prvé)."""
    now = time.time() if now is None else now
    secs = sections(conn, user_id, now, weekly)
    text = _render(header(secs, now, weekly), secs)
    while len(text) > LIMIT:
        if not _shrink(secs):
            break
        text = _render(header(secs, now, weekly), secs)
    return text


# ── interní producenti (F1): posta, zalohy, infra ─────────────────────────────
def _midnight(now):
    lt = time.localtime(now)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def produce_posta(conn, user_id, now=None):
    """📬 nové prípady 24 h, otvorené akcie, AUTO odpovede včera (audit_log actor claude-auto), úlohy po termíne, 🤖 AI-auto dnes."""
    from src.modules import case_auto, tasks_bulk
    now = time.time() if now is None else now
    uid = int(user_id)
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    m0 = _midnight(now)
    iso24 = datetime.fromtimestamp(now - 86400, timezone.utc).isoformat()    # cases.created_at = ISO UTC s posunom
    new_cases = conn.execute("SELECT COUNT(*) FROM cases WHERE user_id=? AND created_at>=?", (uid, iso24)).fetchone()[0]
    open_actions = conn.execute("SELECT COUNT(*) FROM case_actions WHERE user_id=? AND status='pending'", (uid,)).fetchone()[0]
    auto = conn.execute("SELECT target, COUNT(*) FROM audit_log WHERE user_id=? AND actor IN " + case_auto._IN_ACTORS + " AND ts>=? AND ts<? AND action IN "
                        + case_auto._IN_ACTIONS + " AND NOT (action='auto_reply' AND detail LIKE 'telegram %') GROUP BY target ORDER BY 2 DESC",
                        (uid, *case_auto.ACTORS, int(m0 - 86400), int(m0), *case_auto.REPLY_ACTIONS)).fetchall()
    n_auto = sum(int(r[1]) for r in auto)
    limit = case_auto.daily_limit(conn, uid)
    overdue = conn.execute("SELECT COUNT(*) FROM tasks WHERE user_id=? AND status='open' AND due IS NOT NULL AND due!='' AND due<?",
                           (uid, today)).fetchone()[0]
    pref = tasks_bulk.AI_AUTO_PREFIX + "%"
    ai_today = conn.execute("SELECT COUNT(*) FROM tasks WHERE user_id=? AND status='open' AND title LIKE ? AND due=?", (uid, pref, today)).fetchone()[0]
    ai_over = conn.execute("SELECT COUNT(*) FROM tasks WHERE user_id=? AND status='open' AND title LIKE ? AND due IS NOT NULL AND due!='' AND due<?",
                           (uid, pref, today)).fetchone()[0]
    nc = len(auto)   # id prípadu môže byť e-mail/meno → do správy len počet prípadov (žiadne osobné údaje v TG/logoch)
    per = instalacne(lambda: Txn(nc, "{nc} prípad" if nc == 1 else ("{nc} prípady" if 2 <= nc <= 4 else "{nc} prípadov"), nc=nc))
    lines = [Txi("Nové prípady za 24 h: {new_cases} · otvorené akcie: {open_actions}", new_cases=new_cases, open_actions=open_actions),
             Txi("AUTO odpovede včera: {n_auto}/{limit}", n_auto=n_auto, limit=limit) + (f" ({per})" if nc else ""),
             Txi("Úlohy po termíne: {overdue} · 🤖 AI-auto dnes: {ai_today}", overdue=overdue, ai_today=ai_today) + (Txi(" · ⚠️ AI-auto po termíne: {ai_over}", ai_over=ai_over) if ai_over else "")]
    try:   # A3 denné kontroly (9. 11. 2026, plán Q5): riadok „Úlohy: N dnes · M po termíne“ – fail-open, súhrn nikdy nezhodí
        from src.modules import denne_kontroly
        lines.append(denne_kontroly.riadok_suhrn(conn, uid, now))
    except Exception as e:   # noqa: BLE001
        print(f"⚠️ reports posta: denne_kontroly: {type(e).__name__}: {str(e)[:100]}")
    status = "warn" if ai_over else "ok"
    return write_status("posta", status, Txi("Pošta a prípady"), lines, ts=now_iso(now),
                        meta={"new_cases": new_cases, "open_actions": open_actions, "auto_yesterday": n_auto, "limit": limit,
                              "overdue": overdue, "ai_auto_today": ai_today, "ai_auto_overdue": ai_over})


def _tail_lines(path, n=400):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 64 * 1024))
            return f.read().decode("utf-8", "replace").splitlines()[-n:]
    except OSError:
        return None


def _local_dt(s, fmt):
    try:
        return time.mktime(time.strptime(s, fmt))
    except ValueError:
        return None


def _worst(items):
    st = [i for i, _ in items]
    return "alarm" if "alarm" in st else ("warn" if "warn" in st else "ok")


def _local():
    """Kontroly záloh a strojov sú údaj inštalácie (názvy strojov, cesty logov, susedné projekty) – žijú v súkromnom module
    src/modules/reports_local.py, ktorý do verejnej kópie nejde. Bez neho sekcie číta všeobecná kontrola zo skenu stroja (hlasenia_sken)."""
    try:
        from src.modules import reports_local
        return reports_local
    except ImportError:
        return None


def _nazov(kluc):
    return _nazov_sekcie(_known()[kluc][1], Txi)     # názov ide do stavového súboru sekcie → jazyk inštalácie


def _bez_kontroly(kluc, now):
    """Sekcia bez vlastných kontrol: stav nie je „ok“ (nič sa neoverilo) a hlavička súhrnu ju medzi skontrolované nepočíta."""
    now = time.time() if now is None else now
    return write_status(kluc, "warn", _nazov(kluc), [Txi(NEKONTROLUJE)], ts=now_iso(now), meta={META_NEKONTROLUJE: True})


def _sekcia_stroja(kluc, now):
    """Sekcia Zálohy / Stav počítača (19. 11. 2026, krok 2): kde má inštalácia vlastné kontroly (reports_local), ostávajú zdrojom riadkov ony
    a všeobecná kontrola nad skenom modulu „Hardvér a systém“ sa vykoná popri nich (výsledok mimo textu správy – hlasenia_sken.popri).
    Inak sekciu zapíše všeobecná kontrola nad skenom; keď sken nie je nastavený, riadok „zatiaľ sa nekontroluje“."""
    from src.modules import hlasenia_sken
    m = _local()
    if m:
        try:
            return getattr(m, "produce_" + kluc)(now)
        finally:
            hlasenia_sken.popri(kluc, now)       # nikdy nevyhodí výnimku
    return hlasenia_sken.produce(kluc, now) or _bez_kontroly(kluc, now)


def produce_zalohy(now=None):
    """💾 Zálohy — vlastné kontroly inštalácie, inak posledná záloha databázy zo skenu stroja, inak „zatiaľ sa nekontroluje“."""
    return _sekcia_stroja("zalohy", now)


def produce_infra(now=None):
    """🖥 Stav počítača — vlastné kontroly inštalácie, inak miesto, pamäť, služba a časovače zo skenu stroja, inak „zatiaľ sa nekontroluje“."""
    return _sekcia_stroja("infra", now)


def run_producers(conn, user_id, now=None):
    """Interní producenti tesne pred compose. Chyba jedného nezastaví ostatných. → {modul: 'ok' | 'chyba: …'}"""
    now = time.time() if now is None else now
    out = {}
    for modul, fn in (("posta", lambda: produce_posta(conn, user_id, now)), ("zalohy", lambda: produce_zalohy(now)),
                      ("infra", lambda: produce_infra(now))):
        try:
            fn()
            out[modul] = "ok"
        except Exception as e:   # noqa: BLE001 — fail-open, chýbajúci JSON = riadok „bez hlásenia"
            out[modul] = Tx("chyba: {type(e).__name__}: {str(e)[:100]}", **{"type(e).__name__": type(e).__name__, "str(e)[:100]": str(e)[:100]})
            print(f"⚠️ reports producent {modul}: {out[modul]}")
    return out


# ── história (reports_log) ────────────────────────────────────────────────────
def ensure(conn):
    conn.execute(SCHEMA)


def log_report(conn, day, kind, text, sent_ok, ts=None):
    ensure(conn)
    conn.execute("INSERT INTO reports_log(day, kind, text, sent_ok, ts) VALUES (?,?,?,?,?)",
                 (day, kind, text, 1 if sent_ok else 0, int(ts or time.time())))
    conn.commit()


def history(conn, days=30, limit=60):
    ensure(conn)
    since = int(time.time() - int(days) * 86400)
    return [dict(r) for r in conn.execute("SELECT id, day, kind, text, sent_ok, ts FROM reports_log WHERE ts>=? ORDER BY id DESC LIMIT ?",
                                          (since, int(limit)))]


# ── odoslanie + plánovač ──────────────────────────────────────────────────────
def build(conn, user_id, now=None, weekly=None):
    """Producenti + compose. → (text, kind). weekly None = podľa report.weekly_day."""
    now = time.time() if now is None else now
    if weekly is None:
        weekly = (time.localtime(now).tm_wday + 1) == weekly_day(conn, user_id)
    run_producers(conn, user_id, now)
    return compose(conn, user_id, now, weekly), ("weekly" if weekly else "daily")


def send_now(conn, user_id, now=None, weekly=None):
    """Zostaví a pošle súhrn (HTML) cez notify.send_telegram; zapíše reports_log. OFFICE_AI_NOTIFY=0 → nič neodošle (text vráti).
    → {ok, sent, kind, text, reason}"""
    from src.modules import notify
    now = time.time() if now is None else now
    text, kind = build(conn, user_id, now, weekly)
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0":
        return {"ok": False, "sent": False, "kind": kind, "text": text, "reason": "OFFICE_AI_NOTIFY=0"}
    if not notify.enabled(conn, user_id):
        return {"ok": False, "sent": False, "kind": kind, "text": text, "reason": "notify.enabled=0"}
    ok = bool(notify.send_telegram(text, user_id, conn, parse_mode="HTML"))
    log_report(conn, day, kind, text, ok, now)
    return {"ok": ok, "sent": ok, "kind": kind, "text": text, "reason": "" if ok else Tx("Telegram neprijal (pozri log servera)")}


def due(conn, user_id, now=None):
    """Má sa teraz poslať? → (bool, dôvod). Čas report.time dosiahnutý, dnes ešte neposlané (report.last_day), backoff po chybe."""
    now = time.time() if now is None else now
    if not enabled(conn, user_id):
        return False, "report.enabled=0"
    lt = time.localtime(now)
    day = time.strftime("%Y-%m-%d", lt)
    if str(db.get_setting(conn, SETTING_LAST_DAY, user_id) or "") == day:
        return False, Tx("dnes už poslané")
    hh, mm = report_time(conn, user_id)
    if (lt.tm_hour, lt.tm_min) < (hh, mm):
        return False, Tx("pred {hh}:{mm}", hh=format(hh, "02d"), mm=format(mm, "02d"))
    try:
        last_try = float(db.get_setting(conn, SETTING_LAST_TRY, user_id) or 0)
    except ValueError:
        last_try = 0
    if now - last_try < RETRY_SEC:
        return False, Tx("čaká na ďalší pokus")
    return True, ""


def daily_tick(now=None):
    """Volané zo scheduler slučky app.py (každých 30 s). Pošle raz denne po report.time (lokálny čas) adminovi;
    report.enabled (default 0), notify.enabled a OFFICE_AI_NOTIFY=0 rešpektuje. Po 3 neúspechoch deň uzavrie (last_day)."""
    now = time.time() if now is None else now
    if os.environ.get("OFFICE_AI_NOTIFY", "1") == "0":
        return None
    conn = db.get_conn()
    try:
        uid = admin_uid(conn)
        ok, _why = due(conn, uid, now)
        if not ok:
            return None
        from src.modules import notify
        if not notify.enabled(conn, uid):
            return None
        lt = time.localtime(now)
        day = time.strftime("%Y-%m-%d", lt)
        weekly = (lt.tm_wday + 1) == weekly_day(conn, uid)
        res = send_now(conn, uid, now, weekly=weekly)
        try:
            fails = int(db.get_setting(conn, SETTING_FAIL_N, uid) or 0)
        except ValueError:
            fails = 0
        if res["sent"]:
            db.set_settings(conn, {SETTING_LAST_DAY: day, SETTING_LAST_TRY: str(int(now)), SETTING_FAIL_N: "0"}, uid)
            print(f"⏱ ranný súhrn {res['kind']} {day}: odoslaný ({len(res['text'])} zn.)")
        else:
            fails += 1
            upd = {SETTING_LAST_TRY: str(int(now)), SETTING_FAIL_N: str(fails)}
            if fails >= MAX_FAILS:
                upd[SETTING_LAST_DAY] = day
                upd[SETTING_FAIL_N] = "0"
            db.set_settings(conn, upd, uid)
            print(f"⚠️ ranný súhrn {day}: neodoslaný ({res['reason']}), pokus {fails}/{MAX_FAILS}")
        return res
    finally:
        conn.close()


# ── stránka Hlásenia ──────────────────────────────────────────────────────────
def overview(conn, user_id, now=None):
    """Pre UI: sekcie (režim, posledný stav, čaká na údaje, nekontroluje sa), nastavenia, odkaz, chyby nastavenia sekcií."""
    now = time.time() if now is None else now
    statuses = list_status()
    z = zoznam()
    known = {m[0]: (m[1], m[2]) for m in z["sekcie"]}
    order = list(known) + sorted(k for k in statuses if k not in known)
    mods = []
    for modul in order:
        obj = statuses.get(modul)
        ts = parse_ts(obj["ts"]) if obj else None
        emoji, name = known.get(modul, (IKONA_DEFAULT, modul))
        fresh = bool(obj and ts is not None and now - ts <= (STALE_WEEKLY if obj["period"] == "weekly" else STALE_DAILY))
        mods.append({"modul": modul, "emoji": emoji, "name": _nazov_sekcie(name), "mode": mode(conn, user_id, modul),
                     "internal": modul in INTERNAL, "pending": bool(obj is None and modul in z["z_nastaveni"]),
                     "unchecked": _nekontroluje(obj),
                     "status": obj["status"] if obj else None, "ts": obj["ts"] if obj else None, "fresh": fresh,
                     "title": obj["title"] if obj else None, "lines": obj["lines"] if obj else [], "period": obj["period"] if obj else None,
                     "detail_url": obj["detail_url"] if obj else None, "merged_into": "posta" if modul == GROUPS_SLUG else None})
    hh, mm = report_time(conn, user_id)
    return {"modules": mods, "modes": list(MODES), "page_url": PAGE_URL, "dir": base_dir(), "errors": list(z["chyby"]),
            "settings": {"enabled": enabled(conn, user_id), "time": f"{hh:02d}:{mm:02d}", "weekly_day": weekly_day(conn, user_id),
                         "last_day": db.get_setting(conn, SETTING_LAST_DAY, user_id) or "", "notify_enabled": db.get_setting(conn, "notify.enabled", user_id) == "1"},
            "days": [Tx(d) for d in DAYS]}
