"""A2 – pravidlá pošty (9. 11. 2026, plán plans/plan-automatizacia-v1-2026-11-09.md §2 bod 3, §4 R1–R4, §5 fáza A2).

Engine: tabuľka `mail_rules` (per user, poradie) → pre každé zapnuté pravidlo vyberie kandidátov z `emails` (okno
`max_age_days`, bez mailov, ktoré už majú beh = dedup cez automation_runs UNIQUE(key, trigger_ref)), overí podmienky
(JSON `podmienky`) a pre každú zhodu zavolá handler `<modul>.<akcia>` = `src/mods/<modul>/manifest.py:handle(akcia,
{rowid, rule, mode, run_id, mail}, ctx)`. Každé spracovanie mailu = beh (`beh_start` → kroky handlera → `beh_koniec`),
audit actor `automation`, fail-open per pravidlo aj per mail. Režim `navrh`|`auto` sa len odovzdá handleru (handler
rozhodne, čo smie). Volané z pipeline `run._run_mail_rules` po `_run_reviews` (fetch aj sync).

Podmienky (všetky zadané musia platiť; reťazec alebo zoznam = ktorákoľvek hodnota):
  from_like           SQL LIKE na from_addr (bez ohľadu na veľkosť písmen); bez % a _ = presná zhoda
  domain              emails.domain = doména alebo jej subdoména
  subject_re          regulárny výraz (re.I, search) na predmet
  ai_kind             do | wait | info (z triage)
  account_id          id účtu (accounts.id)
  has_attachment_ext  prípona prílohy (csv, pdf …): prílohy už stiahnuté → musí existovať príloha s príponou;
                      ešte nestiahnuté (attachments_fetched=0) → neznáme = ZHODA (overí handler, prípadne vráti skipped)
  max_age_days        okno kandidátov (predvolene settings mail_rules.max_age_days = 3)
  trigger_prefix      prefix trigger_ref (predvolene `mail` → `mail:<rowid>`; `reviews` = zdieľaný dedup s adaptérom reviews)

Handler vracia dict: {ok, status? (ok|warn|error|skipped), vysledok?, odkaz?, chyba?, odlozit?}. `odlozit=True` = beh sa
NEZAPÍŠE (riadok sa zmaže) a mail sa skúsi v ďalšom behu (napr. reviews.py ho ešte neodoslal). Kroky handler zapisuje
cez ctx["krok"](nazov, stav, ms, detail). Vstavaný handler `reviews.google` (bez modulu): reviews.py ostáva v pipeline
(_run_reviews, režim auto nezmenený), engine len ZAPÍŠE beh pre maily, ktoré reviews odoslal (settings reviews.sent.<rowid>).

Nikdy sa do behov/auditu nezapisuje obsah mailov ani adresy (automatizacia._bez_adries). Zásady: žiadne tiché fallbacky
pri neznámom handleri (beh error), krátke transakcie (commit po každom maili), settings `mail_rules.last_run/last_ms`.
"""
import json
import re
import time
from datetime import datetime

from src.store import db
from src.modules import audit, automatizacia
from src.i18n import Tx, Txi, Tx_

ACTOR = "automation"
AUDIT_ACTION = "mail_rule"
DEFAULTS = {
    "mail_rules.enabled": "1",        # kill-switch engine (per user; chýba = zapnuté)
    "mail_rules.max_age_days": "3",   # okno kandidátov, ak pravidlo nemá vlastné max_age_days
    "mail_rules.max_per_run": "20",   # strop mailov na pravidlo a beh (ochrana trvania fetchu, B5)
}
WARN_MS = 2000
TRIGGER_DEFAULT = "mail"
KROK_STAVY = automatizacia.KROK_STAVY

# ── predvolené pravidlá (R1–R4, plán §4 + Shoptet Pay 6–7 10. 11. 2026; seed idempotentný podľa (user 1, nazov)) ───────
# Fakty z produkčnej DB 9. 11. 2026 (len agregáty): Heureka posiela „Výsledky dotazníka z Heureky – <obchod>“ a „Súhrn výsledkov
# hodnotení z Heureky“ (účet example-org-gmail); Shoptet žiadne recenzie neposiela (shoptet.sk = doklady/platby) → podmienka R1b
# je doména heureka + predmet; GSC (sc-noreply) 86 mailov, účty example-org-gmail 76 / b.sablon 10; Ads prehľady (ads-account-noreply)
# 30 mailov v účtoch example-org-gmail 26 / b.sablon 4 (v účte example-org-example-shop ŽIADNY) → R4 má account_id ako zoznam.
TO_ADDR_RECENZIE = db.APP_DEFAULTS.get("reviews.to_addr") or ""
# 22. 11. 2026 (nález 3 čistej inštalácie 0.18.3): pravidlá recenzií majú kam poslať návrh len v inštalácii, ktorá má nastavenú adresu
# pre recenzie. Pravidlo s kľúčom „vyzaduje“ sa do registra pri PRVOM zápise zapíše vypnuté, kým je toto nastavenie prázdne
# (správca ho zapne na obrazovke Automatizácia); existujúci záznam registra sa nemení nikdy.
KLUC_ADRESY_RECENZII = "reviews.to_addr"
POCET_NOVYCH_V_REGISTRI = None   # dopočíta sa pod DEFAULT_RULES (počet závisí od pravidiel inštalácie) —  # pravidlá z DEFAULT_RULES s vlastným kľúčom v registri automations (recenzia-google = existujúci adaptér reviews, nie je nový); test_mail_rules to overuje; 10. 11. 2026 P1: +2 (shoptetpay-platba, shoptetpay-vypis)
# 10. 11. 2026 (plán plans/plan-automatizacia-platby-shoptetpay-v1-2026-11-10.md §2, v2 §2.1): pravidlá 6–7 Shoptet Pay (info@shoptetpay.com, maily
# chodia do 2 schránok b.sablon + example-org-gmail → dedup v handleri: platba podľa čísla objednávky/dňa+sumy, výpis podľa čísla výpisu). Režim auto = len zápis dát.
SHOPTETPAY_FROM = "info@shoptetpay.com"
SHOPTETPAY_PLATBA_RE = r"Úspešná platba za objednávku č\.\s*(\d{6,}) v obchode ([\w.-]+)"
SHOPTETPAY_VYPIS_RE = r"Výpis kartových transakcií"
def _local_rules():
    """P1b krok 4/6 (17. 11. 2026): pravidlá s údajmi inštalácie (adresy obchodov, účty, projekty) nie sú v kóde — sú v nastaveniach
    inštalácie (config/local-defaults.json, kľúč „mail_rules“). Bez nich platia len dve všeobecné pravidlá nižšie."""
    return list(db.LOCAL_DEFAULTS.get("mail_rules") or [])


DEFAULT_RULES = [
    {"nazov": "recenzia-google", "poradie": 10, "rezim": "auto", "handler": "reviews.google", "vyzaduje": KLUC_ADRESY_RECENZII,
     "podmienky": {"from_like": "businessprofile-noreply@google.com", "subject_re": r"napísal[a]?\s+recenziu|wrote a review",
                   "max_age_days": 30, "trigger_prefix": "reviews"},
     "register": {"nazov": Tx_("Google recenzie → návrh odpovede"), "spustac": Tx_("mail businessprofile-noreply@google.com „napísal(a) recenziu“"),
                  "kde": Tx_("služba v6 reviews.py (_run_reviews) + mail_rules zápis behu"), "vlastnik": "v6/reviews",
                  "kroky": [Tx_("rozpoznať recenziu"), Tx_("návrh odpovede (šablóna/AI)"), Tx_("e-mail na adresu pre recenzie (Cc účet)"), Tx_("záznam + TG")],
                  "vystup": Tx_("mail „návrh odpovede“ na adrese pre recenzie (nastavenie reviews.to_addr) do 30 min")}},
    {"nazov": "recenzia-heureka-shoptet", "poradie": 20, "rezim": "navrh", "handler": "recenzie.navrh", "vyzaduje": KLUC_ADRESY_RECENZII,
     "podmienky": {"domain": ["heureka.sk", "heureka.cz", "shoptet.sk", "shoptet.cz"],
                   "subject_re": r"recenz|hodnoten|dotazn[ií]k", "max_age_days": 7},
     "register": {"nazov": Tx_("Recenzie Heureka/Shoptet → návrh odpovede"), "spustac": Tx_("mail heureka.*/shoptet.* s predmetom recenz/hodnoten/dotazník"),
                  "kde": Tx_("služba v6 mail_rules → mods/recenzie"), "vlastnik": "v6/recenzie",
                  "kroky": [Tx_("rozpoznať (hviezdičky, text)"), Tx_("návrh odpovede (reviews.compose)"), Tx_("uložiť do Navrhnuté odpovede + TG")],
                  "vystup": Tx_("návrh odpovede v priečinku Navrhnuté odpovede (režim návrh)")}},
] + _local_rules()
NAZVY_VSEOBECNYCH = ("recenzia-google", "recenzia-heureka-shoptet")   # pravidlá z kódu: texty ich registra majú preklad (krok 4d)
POCET_NOVYCH_V_REGISTRI = len(DEFAULT_RULES) - 1   # všetky okrem recenzia-google (existujúci adaptér reviews)


def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def setting(conn, key, user_id=1):
    v = db.get_setting(conn, key, user_id)
    return v if v not in (None, "") else DEFAULTS.get(key, "")


def enabled(conn, user_id=1):
    return setting(conn, "mail_rules.enabled", user_id) != "0"


def ensure(conn):
    automatizacia.ensure(conn)


def rule_key(rule):
    """Kľúč automatizácie v registri = slug názvu pravidla."""
    return automatizacia.slug(rule.get("nazov") or f"pravidlo-{rule.get('id')}")


def _lst(v):
    if v is None or v == "":
        return []
    return [str(x) for x in v] if isinstance(v, (list, tuple)) else [str(v)]


# ── pravidlá ────────────────────────────────────────────────────────────────
def list_rules(conn, user_id, only_enabled=True):
    ensure(conn)
    sql = "SELECT * FROM mail_rules WHERE user_id=?" + (" AND zapnute=1" if only_enabled else "") + " ORDER BY poradie, id"
    out = []
    for r in conn.execute(sql, (int(user_id),)).fetchall():
        d = dict(r)
        try:
            d["podmienky"] = json.loads(d.get("podmienky") or "{}") or {}
        except ValueError:
            d["podmienky"] = {}
        out.append(d)
    return out


def add_rule(conn, user_id, nazov, handler, podmienky, rezim="navrh", poradie=0, zapnute=1):
    """Vloží pravidlo (bez registra). → id. Validuje handler tvar `<modul>.<akcia>` a režim."""
    ensure(conn)
    if rezim not in ("navrh", "auto"):
        raise ValueError(Tx("rezim: {rezim} (povolené navrh|auto)", rezim=repr(rezim)))
    if not re.match(r"^[a-z0-9_]+\.[a-z0-9_]+$", str(handler or "")):
        raise ValueError(Tx("handler: {handler} (tvar <modul>.<akcia>)", handler=repr(handler)))
    now = _now_iso()
    cur = conn.execute(
        "INSERT INTO mail_rules(user_id, nazov, podmienky, handler, rezim, zapnute, poradie, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (int(user_id), str(nazov)[:120], json.dumps(podmienky or {}, ensure_ascii=False), handler, rezim, 1 if zapnute else 0, int(poradie or 0), now, now))
    return cur.lastrowid


def seed_default_rules(conn, user_id=1, rules=None):
    """Idempotentný seed R1–R4 (5 pravidiel) + Shoptet Pay 6–7 (10. 11. 2026) pre user 1: pravidlo sa vloží len ak (user, nazov) chýba; register
    `automations` sa doplní len ak kľúč chýba (existujúci záznam adaptéra `recenzia-google` sa nemení – iba rezim info → auto,
    aby dlaždica ukazovala skutočný režim reviews.py). → počet nových pravidiel."""
    ensure(conn)
    n = 0
    for spec in (rules or DEFAULT_RULES):
        key = automatizacia.slug(spec["nazov"])
        if not conn.execute("SELECT 1 FROM mail_rules WHERE user_id=? AND nazov=?", (int(user_id), spec["nazov"])).fetchone():
            add_rule(conn, user_id, spec["nazov"], spec["handler"], spec["podmienky"], rezim=spec["rezim"], poradie=spec.get("poradie", 0))
            n += 1
        reg = spec.get("register") or {}
        if spec["nazov"] in NAZVY_VSEOBECNYCH:   # krok 4d (23. 11. 2026): register pravidiel z kódu sa ukladá v jazyku inštalácie; pravidlá inštalácie majú vlastné texty
            reg = {k: v if k == "vlastnik" else [Txi(x) for x in v] if isinstance(v, list) else Txi(v) for k, v in reg.items()}
        existing = automatizacia.get_automation(conn, key)
        if not existing:
            vyzaduje = spec.get("vyzaduje")   # nastavenie, bez ktorého pravidlo nemá čo robiť → nový záznam registra vypnutý
            zapnuta = 0 if vyzaduje and not str(db.get_setting(conn, vyzaduje, int(user_id)) or "").strip() else 1
            automatizacia.register_upsert(conn, {"key": key, "zdroj": "mail", "rezim": spec["rezim"], "zapnuta": zapnuta,
                                                 "nazov": reg.get("nazov") or spec["nazov"], "spustac": reg.get("spustac"), "kde": reg.get("kde"),
                                                 "kroky": reg.get("kroky"), "vystup": reg.get("vystup"), "vlastnik": reg.get("vlastnik"),
                                                 "log_zdroj": "automation_runs (mail_rules)", "poradie": 100 + int(spec.get("poradie") or 0)})
        elif existing.get("rezim") == "info":
            conn.execute("UPDATE automations SET rezim=?, updated_at=? WHERE key=?", (spec["rezim"], _now_iso(), key))
    conn.commit()
    return n


# ── zhoda podmienok ─────────────────────────────────────────────────────────
def _like_to_re(pat):
    out = ""
    for ch in pat:
        out += ".*" if ch == "%" else "." if ch == "_" else re.escape(ch)
    return re.compile("^" + out + "$", re.I | re.S)


def _attachment_ext_ok(conn, mail, exts):
    """Prílohy stiahnuté → aspoň jedna s príponou; nestiahnuté → neznáme = True (overí handler)."""
    if not int(mail.get("attachments_fetched") or 0):
        return True
    rows = conn.execute("SELECT filename, mime_type FROM attachments WHERE email_id=? AND user_id=?", (mail["id"], mail["user_id"])).fetchall()
    want = {e.lower().lstrip(".") for e in exts}
    for r in rows:
        fn = (r["filename"] or "").lower()
        if any(fn.endswith("." + e) for e in want):
            return True
        if "csv" in want and (r["mime_type"] or "").lower() in ("text/csv", "application/csv"):
            return True
    return False


def match(conn, cond, mail):
    """True, ak mail spĺňa VŠETKY zadané podmienky (zoznam = ktorákoľvek hodnota). Zlý regex → False (bez výnimky)."""
    cond = cond or {}
    fa = (mail.get("from_addr") or "").strip().lower()
    fl = _lst(cond.get("from_like"))
    if fl and not any(_like_to_re(p.lower()).match(fa) if ("%" in p or "_" in p) else fa == p.lower() for p in fl):
        return False
    dl = [d.lower().lstrip("@") for d in _lst(cond.get("domain"))]
    if dl:
        dom = (mail.get("domain") or fa.rsplit("@", 1)[-1] or "").lower()
        if not any(dom == d or dom.endswith("." + d) for d in dl):
            return False
    sre = cond.get("subject_re")
    if sre:
        try:
            if not re.search(str(sre), mail.get("subject") or "", re.I):
                return False
        except re.error:
            return False
    ak = _lst(cond.get("ai_kind"))
    if ak and (mail.get("ai_kind") or "") not in ak:
        return False
    ac = _lst(cond.get("account_id"))
    if ac and (mail.get("account_id") or "") not in ac:
        return False
    ext = _lst(cond.get("has_attachment_ext"))
    if ext and not _attachment_ext_ok(conn, mail, ext):
        return False
    return True


def candidates(conn, rule, now=None, limit=None, dedup=True):
    """Maily usera v okne max_age_days (najnovšie prvé), bez mailov s existujúcim behom (dedup), filtrované podmienkami."""
    cond = rule.get("podmienky") or {}
    uid = int(rule["user_id"])
    try:
        days = int(cond.get("max_age_days") or setting(conn, "mail_rules.max_age_days", uid) or 3)
    except (TypeError, ValueError):
        days = 3
    since = int(now or time.time()) - days * 86400
    key = rule_key(rule)
    prefix = str(cond.get("trigger_prefix") or TRIGGER_DEFAULT)
    sql = ("SELECT rowid, * FROM emails e WHERE e.user_id=? AND e.ts>=? AND COALESCE(e.folder,'') <> 'trash'")
    args = [uid, since]
    fl = _lst(cond.get("from_like"))
    if fl:
        sql += " AND (" + " OR ".join("LOWER(e.from_addr) LIKE ?" for _ in fl) + ")"
        args += [p.lower() for p in fl]
    ac = _lst(cond.get("account_id"))
    if ac:
        sql += " AND e.account_id IN (" + ",".join("?" * len(ac)) + ")"
        args += ac
    if dedup:
        sql += " AND NOT EXISTS (SELECT 1 FROM automation_runs ar WHERE ar.key=? AND ar.trigger_ref = ? || e.rowid)"
        args += [key, prefix + ":"]
    sql += " ORDER BY e.ts DESC"
    if limit:
        sql += f" LIMIT {int(limit) * 5}"      # rezerva: ďalšie filtre v Pythone (domain, subject_re, prílohy)
    out = []
    for r in conn.execute(sql, args).fetchall():
        m = dict(r)
        if match(conn, cond, m):
            out.append(m)
            if limit and len(out) >= int(limit):
                break
    return out


# ── handlery ────────────────────────────────────────────────────────────────
def _handler_reviews_google(action, payload, ctx):
    """Vstavaný handler R1a: reviews.py (režim auto) odosiela sám v _run_reviews; tu sa len zapíše beh pre odoslané maily
    (settings reviews.sent.<rowid>) – rovnaký trigger_ref `reviews:<rowid>` ako adaptér → bez duplicít. Neodoslané → odložiť."""
    conn, uid, rowid = ctx["conn"], int(ctx["user_id"]), int(payload["rowid"])
    from src.modules import reviews
    mail = payload.get("mail") or {}
    if not reviews.is_review(mail.get("from_addr"), mail.get("subject")):
        return {"ok": True, "status": "skipped", "vysledok": Txi("nie je upozornenie na recenziu")}
    sent = db.get_setting(conn, f"reviews.sent.{rowid}", uid)
    if not sent:
        return {"ok": True, "odlozit": True, "vysledok": Txi("reviews.py zatiaľ neodoslal (režim návrh alebo čaká)")}
    ctx["krok"](Txi("rozpoznať recenziu"), "ok")
    ctx["krok"](Txi("odoslané reviews.py"), "ok", detail=Txi("návrh odpovede odoslaný na adresu pre recenzie (reviews.sent)"))
    return {"ok": True, "status": "ok", "vysledok": Txi("návrh odpovede odoslaný (reviews.py, režim auto)"), "odkaz": f"#mail/{rowid}"}


BUILTIN_HANDLERS = {"reviews.google": _handler_reviews_google}


def resolve_handler(handler):
    """`<modul>.<akcia>` → (callable(action, payload, ctx), akcia). Neznámy modul/handler → ValueError (žiadny tichý fallback)."""
    h = str(handler or "")
    if h in BUILTIN_HANDLERS:
        return BUILTIN_HANDLERS[h], h.split(".", 1)[1]
    if "." not in h:
        raise ValueError(Tx("handler bez modulu: {h}", h=repr(h)))
    modul, akcia = h.split(".", 1)
    from src import mods
    m = mods.get(modul)
    if not m or not hasattr(m, "handle"):
        raise ValueError(Tx("modul '{modul}' pre handler {h} neexistuje", modul=modul, h=repr(h)))
    return m.handle, akcia


# ── beh ─────────────────────────────────────────────────────────────────────
def process_mail(conn, rule, mail, now=None):
    """Jeden mail × jedno pravidlo = jeden beh. → {rowid, run_id, status, vysledok, chyba, odlozene}. Nikdy nevyhodí výnimku."""
    uid = int(rule["user_id"])
    key = rule_key(rule)
    prefix = str((rule.get("podmienky") or {}).get("trigger_prefix") or TRIGGER_DEFAULT)
    rowid = int(mail["rowid"])
    trigger = f"{prefix}:{rowid}"
    res = {"rowid": rowid, "key": key, "run_id": None, "status": None, "vysledok": None, "chyba": None, "odlozene": False}
    exists = conn.execute("SELECT id FROM automation_runs WHERE key=? AND trigger_ref=?", (key, trigger)).fetchone()
    if exists:
        res.update(run_id=exists["id"], status="dedup")
        return res
    try:
        run_id = automatizacia.beh_start(conn, key, trigger_ref=trigger, actor=ACTOR, user_id=uid)
    except Exception as e:   # noqa: BLE001 – napr. kľúč chýba v registri
        res.update(status="error", chyba=f"{type(e).__name__}: {str(e)[:160]}")
        return res
    conn.commit()
    res["run_id"] = run_id

    def krok(nazov, stav, ms=None, detail=None):
        automatizacia.beh_krok(conn, run_id, nazov, stav if stav in KROK_STAVY else "ok", ms=ms, detail=detail)
        conn.commit()   # krátka transakcia: handler môže volať funkcie s vlastným spojením (save_reply_draft, send_reply) – inak „database is locked“

    ctx = {"user_id": uid, "conn": conn, "settings": db.get_settings(conn, uid), "run_id": run_id, "krok": krok, "actor": ACTOR}
    payload = {"rowid": rowid, "rule": {k: v for k, v in rule.items()}, "mode": rule.get("rezim") or "navrh", "run_id": run_id, "mail": mail}
    t0 = time.monotonic()
    try:
        fn, akcia = resolve_handler(rule.get("handler"))
        out = fn(akcia, payload, ctx) or {}
        if not isinstance(out, dict):
            out = {"ok": bool(out)}
    except Exception as e:   # noqa: BLE001 – fail-open per mail
        out = {"ok": False, "status": "error", "chyba": f"{type(e).__name__}: {str(e)[:200]}"}
    ms = int((time.monotonic() - t0) * 1000)
    if out.get("odlozit"):
        conn.execute("DELETE FROM automation_runs WHERE id=?", (run_id,))
        conn.commit()
        res.update(run_id=None, status="odlozene", odlozene=True, vysledok=out.get("vysledok"))
        return res
    status = out.get("status") or ("ok" if out.get("ok") else "error")
    if status not in automatizacia.STATUSY or status == "running":
        status = "ok" if out.get("ok") else "error"
    chyba = out.get("chyba") or out.get("error")
    detail = f"{key} → {rule.get('handler')} {status} {ms} ms" + (f": {str(chyba)[:120]}" if chyba else "")
    audit.log(conn, uid, ACTOR, AUDIT_ACTION, str(rowid), mail.get("account_id"), ok=(status in ("ok", "skipped")), detail=detail)
    aid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    try:
        automatizacia.beh_koniec(conn, run_id, status, vysledok=out.get("vysledok"), odkaz=out.get("odkaz") or f"#mail/{rowid}",
                                 chyba=chyba, audit_ids=[aid])
    except Exception as e:   # noqa: BLE001
        res["chyba"] = f"beh_koniec: {type(e).__name__}: {e}"
    conn.commit()
    res.update(status=status, vysledok=out.get("vysledok"), chyba=chyba)
    return res


def run_rule(conn, rule, now=None):
    """Všetci kandidáti jedného pravidla (strop mail_rules.max_per_run). Register `zapnuta=0` → pravidlo preskočené."""
    uid = int(rule["user_id"])
    key = rule_key(rule)
    reg = automatizacia.get_automation(conn, key)
    if reg and not int(reg.get("zapnuta") or 0):
        return []
    try:
        limit = int(setting(conn, "mail_rules.max_per_run", uid) or 20)
    except (TypeError, ValueError):
        limit = 20
    out = []
    for mail in candidates(conn, rule, now=now, limit=limit):
        out.append(process_mail(conn, rule, mail, now=now))
    conn.execute("UPDATE mail_rules SET posledny_beh=? WHERE id=?", (_now_iso(), int(rule["id"])))
    conn.commit()
    return out


def run_user(user_id, now=None):
    """Všetky zapnuté pravidlá usera v poradí; fail-open per pravidlo. → [výsledky process_mail] (len skutočné behy, bez dedup)."""
    conn = db.get_conn()
    try:
        ensure(conn)
        if not enabled(conn, user_id):
            return []
        rules = list_rules(conn, user_id)
        out = []
        for rule in rules:
            try:
                res = run_rule(conn, rule, now=now)
            except Exception as e:   # noqa: BLE001 – pravidlo nezhodí ostatné
                print(f"  ⚠️ mail_rules {rule.get('nazov')} (user {user_id}): {type(e).__name__}: {e}")
                try:
                    conn.rollback()
                except Exception:   # noqa: BLE001
                    pass
                res = []
            out += [r for r in res if r.get("status") not in ("dedup",)]
        return out
    finally:
        conn.close()


def run_all(user_id=None, now=None):
    """Hook z pipeline (vzor groups_auto.run_all). Nikdy nezhodí beh. Meria trvanie → settings mail_rules.last_run/last_ms (user 1).
    → {user_id: [výsledky]}."""
    t0 = time.monotonic()
    conn = db.get_conn()
    try:
        uids = [user_id] if user_id is not None else [r[0] for r in conn.execute("SELECT id FROM users")]
    finally:
        conn.close()
    out = {}
    for uid in uids:
        try:
            res = run_user(uid, now=now)
        except Exception as e:   # noqa: BLE001
            print(f"  ⚠️ mail_rules (user {uid}): {type(e).__name__}: {e}")
            res = []
        out[uid] = res
        for r in res:
            if r.get("odlozene"):
                continue
            ikona = {"ok": "✅", "skipped": "◐", "warn": "⚠️", "error": "❌"}.get(r.get("status"), "·")
            print(f"  {ikona} pravidlo {r['key']} mail #{r['rowid']} (user {uid}): {r.get('status')}" + (f" – {str(r.get('chyba'))[:100]}" if r.get("chyba") else ""))
    ms = int((time.monotonic() - t0) * 1000)
    try:
        conn = db.get_conn()
        try:
            db.set_settings(conn, {"mail_rules.last_run": _now_iso(), "mail_rules.last_ms": str(ms)}, 1)
        finally:
            conn.close()
    except Exception as e:   # noqa: BLE001
        print(f"  ⚠️ mail_rules: zápis last_ms zlyhal: {type(e).__name__}: {e}")
    if ms > WARN_MS:
        print(f"⚠️ mail_rules: beh trval {ms} ms (> {WARN_MS})")
    return out


def dry_run(conn, user_id, dni=30):
    """„Otestovať na posledných N dňoch“ (plán §3): koľko mailov by sedelo per pravidlo – BEZ akcie a bez zápisu behov.
    → [{id, nazov, handler, rezim, zapnute, zhoda, uz_spracovane, okno_dni}]."""
    ensure(conn)
    out = []
    now = int(time.time())
    for rule in list_rules(conn, user_id, only_enabled=False):
        cond = dict(rule.get("podmienky") or {})
        cond["max_age_days"] = int(dni)
        r2 = dict(rule, podmienky=cond)
        vsetky = candidates(conn, r2, now=now, dedup=False)
        nove = candidates(conn, r2, now=now, dedup=True)
        out.append({"id": rule["id"], "nazov": rule["nazov"], "handler": rule["handler"], "rezim": rule["rezim"], "zapnute": rule["zapnute"],
                    "zhoda": len(vsetky), "uz_spracovane": len(vsetky) - len(nove), "okno_dni": int(dni)})
    return out
