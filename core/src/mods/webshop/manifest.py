"""Modul „Webshop (pošta)“ (A2, 9. 11. 2026, plán §4 R2–R4, recap v2 B1/B6/Q4/Q8/Q9) – handlery pravidiel pošty pre projekt
example-webshop. Bez nav položky, bez vlastných tabuliek, bez AI volaní (vyhodnotenie = agent cez signál, autonómia 1).

  objednavka {rowid, rule, mode}   potvrdenie objednávky (obchod@example-shop.example / eshop@example-store.example / webshop@example-company.example)
                                   → obchod podľa odosielateľa (data/obchody.json → objednavky.maily.odosielatel) → REUSE
                                   skripty/objednavky_maily.spracuj_riadok (číslo, deň, suma; telo z IMAP ak treba) → zlúčenie
                                   do <data_dir>/objednavky/predbezne-z-mailov.json (zapis_vystup). Režim auto = len zápis dát.
  gsc {rowid}                      mail sc-noreply@google.com → typ podľa predmetu (indexacia | problemy | vykon | overenie | opravy |
                                   milnik | info) → súhrn (predmet bez adries, dátum, typ, web, účet) do settings
                                   `signal.payload.example-webshop.gsc-mail` (JSON zoznam, max 20) → signál
                                   `signal.example-webshop.gsc-mail` = ISO čas (presne ako office-control/scripts/signal.py:
                                   db.set_settings(conn, {key: now.isoformat(timespec="seconds")}, 1)). Typ `info` (marketingové
                                   „Začnite s webom…“) → skipped bez signálu (šetrí behy agenta).
  ads {rowid}                      prehľad Google Ads (ads-account-noreply@google.com) → prílohy (attachments tabuľka alebo IMAP
                                   fetch_full_with_heal + db.save_attachments) → CSV do
                                   /opt/office/example-webshop/data/ads-maily/<RRRR-MM>/<rowid>-<názov>.csv
                                   → payload + signál `ads-mail`. Bez CSV (prehľad len odkazom) → warn bez signálu.
  platba {rowid}                   10. 11. 2026 P1 (plán platby-shoptetpay v1 §2 pravidlo 6, v2 §2.1): potvrdenie Shoptet Pay „Úspešná platba za
                                   objednávku č. <číslo> v obchode <web>“ → obchod (default_config.weby_obchodov), suma z tela (IMAP ak v DB chýba)
                                   → predbezne-z-mailov.json obchodu: `platba = {den, suma, sposob: karta-shoptetpay, mail}` (len doplnenie,
                                   nikdy prepis; dedup rovnaký mail alebo deň+suma → skipped). Bez signálu.
  vypis {rowid}                    pravidlo 7: „Výpis kartových transakcií v EUR zo dňa …“ → prílohy (DB/IMAP) → PDF (`pdftotext -layout`,
                                   vždy) + XML (ak je) → shoptetpay.zluc_vypis → archív <platby_dir>/<RRRR-MM>/<deň>-<číslo výpisu>.pdf|xlsx|xml,
                                   vypisy.json (1 záznam na číslo výpisu, dedup → skipped), párovanie `vyuctovanie = {den, poplatok, netto,
                                   cislo_vypisu}` k objednávkam (obchod podľa radu čísla – default_config.rady_objednavok). Kontrola súčtov
                                   alebo transakcia bez obchodu → warn. Karty/IBAN/párovacie číslo sa nikdy nezapisujú. Bez signálu.

Signál sa zapíše len ak slug a rutina SÚ v registri office-control/config/projekty.json (rovnaká kontrola ako signal.py; inak
beh error – žiadny tichý fallback). signal.py sa neimportuje (robí os.chdir a sys.path zásah, nevhodné v procese služby).
"""
from src.store import db   # P1b: predvolené nastavenie modulu z údajov inštalácie
import datetime as dt
import json
import os
import re
import sys
import time
from src.i18n import Tx, Txi, Tx_

MANIFEST = {
    "key": "webshop",
    "name": Tx_("Webshop (pošta)"),
    "description": Tx_("Pravidlá pošty pre webshop: objednávky → štatistika, Google Search Console a Google Ads maily → signál agentovi."),
    "version": "1",
    "mail_actions": [],
    # P1b krok 4 (17. 11. 2026): cesty, projekty, domény obchodov a rady objednávok sú údaje inštalácie → config/local-defaults.json
    # (kľúč webshop.default_config); tu len prázdna kostra — bez nastavenia modul hlási, že nie je nastavený.
    "default_config": {**{
        "projekt_dir": "", "slug": "", "register": "", "ads_dir": "", "payload_max": 20,
        "web_projekty": {},        # doména webu (bez www) → projekt, ktorému patrí signál z Google Search Console
        "weby_obchodov": {},       # web z predmetu potvrdenia platby → id obchodu
        "rady_objednavok": {},     # rad čísla objednávky („RRRR“ = ľubovoľný rok) → id obchodu
        "platby_dir": "", "pdftotext": "pdftotext",
    }, **(db.LOCAL_DEFAULTS.get("webshop.default_config") or {})},
}

SIGNAL_PREFIX = "signal."
PAYLOAD_PREFIX = "signal.payload."
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_URL_RE = re.compile(r"https?://([^\s/]+)")
GSC_TYPY = (   # poradie = priorita (prvá zhoda vyhráva)
    ("opravy", re.compile(r"opravy\s+neúspešné|neúspešn", re.I)),
    ("overenie", re.compile(r"overujú\s+sa\s+vaše\s+opravy", re.I)),
    ("indexacia", re.compile(r"brániace\s+indexovaniu|indexovani|indexácia|nezobrazujú\s+sa\s+na\s+karte", re.I)),
    ("problemy", re.compile(r"zistené\s+nové\s+problémy|nové\s+problémy", re.I)),
    ("vykon", re.compile(r"výkon\s+vášho\s+vlastníctva|pokles|klesol", re.I)),
    ("milnik", re.compile(r"gratulujeme", re.I)),
    ("info", re.compile(r"začnite\s+s\s+webom|sledujte\s+návštevnosť|vylepšenie\s+prítomnosti|tipy", re.I)),
)
ADS_REPORT_RE = re.compile(r"prehľad.*pripraven", re.I)


def init_schema(conn):
    return None


def _config(conn):
    cfg = dict(MANIFEST["default_config"])
    row = conn.execute("SELECT config FROM modules WHERE key=?", (MANIFEST["key"],)).fetchone()
    if row and row[0]:
        try:
            cfg.update(json.loads(row[0]) or {})
        except (TypeError, ValueError):
            pass
    return cfg


def _scrub(s, limit=160):
    return _EMAIL_RE.sub("<adresa>", re.sub(r"\s+", " ", str(s or ""))).strip()[:limit]


def _den(mail):
    try:
        import email.utils
        d = email.utils.parsedate_to_datetime(mail.get("date")) if mail.get("date") else None
        return d.date().isoformat() if d else dt.date.fromtimestamp(int(mail.get("ts") or time.time())).isoformat()
    except (TypeError, ValueError, OverflowError):
        return dt.date.today().isoformat()


def _mail(conn, uid, rowid):
    r = conn.execute("SELECT rowid, * FROM emails WHERE rowid=? AND user_id=?", (int(rowid), int(uid))).fetchone()
    return dict(r) if r else None


# ── signál (presný kľúč a formát ako office-control/scripts/signal.py riadky 73–77) ───────────────────────────────
def over_rutinu(register_path, slug, rutina):
    """slug musí byť v registri a rutina v jeho `rutiny` (alebo stop/start/test) – inak ValueError (ako signal.py exit 2)."""
    if not os.path.exists(register_path):
        raise ValueError(Txi("register neexistuje: {register_path}", register_path=register_path))
    with open(register_path, encoding="utf-8") as f:
        reg = json.load(f)
    p = next((x for x in reg.get("projekty", []) if x.get("slug") == slug), None)
    if not p:
        raise ValueError(Txi("slug '{slug}' nie je v registri", slug=slug))
    rutiny = [r.get("nazov") for r in p.get("rutiny", [])]
    if rutina not in rutiny and rutina not in ("stop", "start", "test"):
        raise ValueError(Txi("rutina '{rutina}' nie je v registri projektu {slug} (rutiny: {rutiny})", rutina=rutina, slug=slug, rutiny=rutiny))
    if any(ch in slug + rutina for ch in " ./;"):
        raise ValueError(Txi("slug a rutina bez medzier, bodiek a lomítok"))
    return True


def zapis_signal(conn, cfg, rutina, zaznam):
    """Pridá záznam do `signal.payload.<slug>.<rutina>` (JSON zoznam, max payload_max, najnovší prvý) a zapíše
    `signal.<slug>.<rutina>` = ISO čas (user 1). → kľúč signálu."""
    from src.store import db
    slug = cfg["slug"]
    over_rutinu(cfg["register"], slug, rutina)
    pkey = f"{PAYLOAD_PREFIX}{slug}.{rutina}"
    try:
        lst = json.loads(db.get_setting(conn, pkey, 1) or "[]")
        if not isinstance(lst, list):
            lst = []
    except ValueError:
        lst = []
    lst = [x for x in lst if not (isinstance(x, dict) and x.get("rowid") == zaznam.get("rowid"))]
    lst.insert(0, zaznam)
    lst = lst[: int(cfg.get("payload_max") or 20)]
    key = f"{SIGNAL_PREFIX}{slug}.{rutina}"
    db.set_settings(conn, {pkey: json.dumps(lst, ensure_ascii=False), key: dt.datetime.now().isoformat(timespec="seconds")}, 1)
    return key


# ── objednavka (R2) ───────────────────────────────────────────────────────────
def _objednavky_modul(cfg):
    """Import skripty/objednavky_maily.py (+ obchod.py) z projektu webshopu cez sys.path – rovnako ako skript importuje v6."""
    skripty = os.path.join(cfg["projekt_dir"], "skripty")
    if not os.path.isdir(skripty):
        raise FileNotFoundError(Txi("chýba {skripty}", skripty=skripty))
    if skripty not in sys.path:
        sys.path.insert(0, skripty)
    import importlib
    om = importlib.import_module("objednavky_maily")
    if not hasattr(om, "spracuj_riadok") or not hasattr(om, "zapis_vystup"):
        raise ImportError(Txi("objednavky_maily.py bez spracuj_riadok/zapis_vystup (refaktor A2 chýba)"))
    return om


def _obchod_pre(om, from_addr):
    obch = om.obchod.load()["obchody"]
    fa = (from_addr or "").strip().lower()
    for sid, s in obch.items():
        m = (s.get("objednavky") or {}).get("maily") or {}
        if (m.get("odosielatel") or "").lower() == fa and "objednavky_maily" in (s.get("aktivne_zdroje") or []):
            return s
    return None


def _objednavka(payload, ctx):
    from src.store import db
    conn, uid = ctx["conn"], int(ctx["user_id"])
    krok = ctx.get("krok") or (lambda *a, **k: None)
    cfg = _config(conn)
    mail = _mail(conn, uid, payload["rowid"])
    if not mail:
        return {"ok": False, "status": "error", "chyba": Txi("správa nenájdená")}
    t0 = time.monotonic()
    om = _objednavky_modul(cfg)
    shop = _obchod_pre(om, mail.get("from_addr"))
    if not shop:
        return {"ok": True, "status": "skipped", "vysledok": Txi("odosielateľ nie je v registri obchodov (objednavky.maily)")}
    try:
        om.nastav_obchod(shop)
    except SystemExit as e:   # obchod.chyba → exit 2
        return {"ok": False, "status": "error", "chyba": Txi("register obchodov: exit {e.code}", **{"e.code": e.code})}
    krok(Txi("rozpoznať obchod"), "ok", ms=int((time.monotonic() - t0) * 1000), detail=shop["id"])
    t1 = time.monotonic()
    import copy
    st = copy.deepcopy(db.load_settings())
    st["sync"]["fetch_body_max_chars"] = 200000
    out_path = om.OUT
    prev = {}
    if out_path.exists():
        try:
            prev = json.loads(out_path.read_text(encoding="utf-8"))
        except ValueError:
            prev = {}
    objs = list(prev.get("objednavky") or [])
    cache = {o["cislo"]: o for o in objs if isinstance(o, dict) and o.get("cislo")}
    r = {"id": mail["id"], "account_id": mail["account_id"], "raw_uid": mail["raw_uid"], "subject": mail["subject"], "date": mail["date"], "body": mail["body"]}
    o = om.spracuj_riadok(conn, r, cache, st)
    if not o:
        krok(Txi("číslo + suma"), "skipped", ms=int((time.monotonic() - t1) * 1000))
        return {"ok": True, "status": "skipped", "vysledok": Txi("{1}: predmet nie je potvrdenie objednávky", **{"1": shop['id']})}
    krok(Txi("číslo + suma"), "ok" if o.get("suma") is not None else "warn", ms=int((time.monotonic() - t1) * 1000),
         detail=f"{o['cislo']} {o['den']} {o['suma'] if o['suma'] is not None else '?'} €")
    t2 = time.monotonic()
    objs = [x for x in objs if not (isinstance(x, dict) and x.get("cislo") == o["cislo"])] + [o]
    objs = sorted(objs, key=lambda x: (x.get("den") or "", x.get("cislo") or ""))
    od = prev.get("od") or (dt.date.today() - dt.timedelta(days=60)).isoformat()
    path = om.zapis_vystup(objs, od)
    krok(Txi("zápis JSON"), "ok", ms=int((time.monotonic() - t2) * 1000), detail=Txi("{len(objs)} objednávok", **{"len(objs)": len(objs)}))
    return {"ok": True, "status": "ok" if o.get("suma") is not None else "warn",
            "vysledok": Txi("{1}: objednávka {2} ({3}) {4} € → predbezne-z-mailov.json", **{"1": shop['id'], "2": o['cislo'], "3": o['den'], "4": o['suma'] if o['suma'] is not None else Txi('bez sumy')}),
            "odkaz": str(path), "chyba": None if o.get("suma") is not None else Txi("suma sa nenašla (telo DB ani IMAP)")}


# ── gsc (R3) ──────────────────────────────────────────────────────────────────
def gsc_typ(subject):
    s = re.sub(r"\s+", " ", subject or "")
    for typ, rx in GSC_TYPY:
        if rx.search(s):
            return typ
    return "ine"


def gsc_web(subject):
    m = _URL_RE.search(subject or "")
    if m:
        return m.group(1).lower()
    m = re.search(r"\b([a-z0-9-]+\.(?:sk|cz|com|eu))\b", (subject or "").lower())
    return m.group(1) if m else None


def _gsc(payload, ctx):
    conn, uid = ctx["conn"], int(ctx["user_id"])
    krok = ctx.get("krok") or (lambda *a, **k: None)
    cfg = _config(conn)
    mail = _mail(conn, uid, payload["rowid"])
    if not mail:
        return {"ok": False, "status": "error", "chyba": Txi("správa nenájdená")}
    t0 = time.monotonic()
    typ = gsc_typ(mail.get("subject"))
    web = gsc_web(mail.get("subject"))
    krok(Txi("typ podľa predmetu"), "ok", ms=int((time.monotonic() - t0) * 1000), detail=f"{typ} {web or ''}".strip())
    if typ == "info":
        return {"ok": True, "status": "skipped", "vysledok": Txi("GSC {typ} ({1}): informačný mail – bez signálu", typ=typ, **{"1": web or '?'})}
    slug = web_projekt(cfg, web)   # 9. 11. 2026: projekt podľa webu (nie vždy webshop)
    if not slug:
        krok(Txi("projekt podľa webu"), "skipped", detail=Txi("{1} nie je v mape web_projekty", **{"1": web or '?'}))
        return {"ok": True, "status": "skipped", "vysledok": Txi("GSC {typ} ({1}): web bez projektu v mape – bez signálu", typ=typ, **{"1": web or '?'}), "odkaz": f"#mail/{mail['rowid']}"}
    krok(Txi("projekt podľa webu"), "ok", detail=slug)
    t1 = time.monotonic()
    zaznam = {"rowid": int(mail["rowid"]), "den": _den(mail), "typ": typ, "web": web, "predmet": _scrub(mail.get("subject")),
              "ucet": mail.get("account_id"), "mail": f"#mail/{mail['rowid']}", "zapisane": dt.datetime.now().isoformat(timespec="seconds")}
    key = zapis_signal(conn, dict(cfg, slug=slug), "gsc-mail", zaznam)
    krok(Txi("signál"), "ok", ms=int((time.monotonic() - t1) * 1000), detail=key)
    return {"ok": True, "status": "ok", "vysledok": Txi("GSC {typ} ({1}) → signál gsc-mail (projekt {slug})", typ=typ, slug=slug, **{"1": web or '?'}), "odkaz": f"#mail/{mail['rowid']}"}


def web_projekt(cfg, web):
    """Slug projektu pre doménu z predmetu GSC mailu (bez www; zhoda aj na subdoménu). None = web bez projektu."""
    if not web:
        return None
    w = web.lower().strip().rstrip("/")
    if w.startswith("www."):
        w = w[4:]
    mapa = cfg.get("web_projekty") or {}
    for dom, slug in mapa.items():
        if w == dom or w.endswith("." + dom):
            return slug
    return None


# ── ads (R4) ──────────────────────────────────────────────────────────────────
def _safe(name):
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "priloha")).strip("._") or "priloha"
    return name[:80]


def _csv_items(items):
    out = []
    for it in items or []:
        fn = (it.get("filename") or "").lower()
        mt = (it.get("mime_type") or "").lower()
        if fn.endswith(".csv") or mt in ("text/csv", "application/csv"):
            out.append(it)
    return out


def _ads(payload, ctx):
    from src.store import db
    from src.modules import actions
    conn, uid = ctx["conn"], int(ctx["user_id"])
    krok = ctx.get("krok") or (lambda *a, **k: None)
    cfg = _config(conn)
    mail = _mail(conn, uid, payload["rowid"])
    if not mail:
        return {"ok": False, "status": "error", "chyba": Txi("správa nenájdená")}
    if not ADS_REPORT_RE.search(mail.get("subject") or ""):
        return {"ok": True, "status": "skipped", "vysledok": Txi("Ads mail nie je prehľad (bez CSV)")}
    t0 = time.monotonic()
    items = []
    if int(mail.get("attachments_fetched") or 0):
        base = db.BASE_DIR
        for a in conn.execute("SELECT filename, mime_type, file_path FROM attachments WHERE email_id=? AND user_id=? AND is_inline=0", (mail["id"], uid)).fetchall():
            fp = a["file_path"] if os.path.isabs(a["file_path"] or "") else os.path.join(base, a["file_path"] or "")
            if a["file_path"] and os.path.isfile(fp):
                with open(fp, "rb") as f:
                    items.append({"filename": a["filename"], "mime_type": a["mime_type"], "payload": f.read(), "is_inline": 0})
        zdroj = "DB"
    else:
        res = actions.fetch_full_with_heal(conn, uid, {"id": mail["id"], "account_id": mail["account_id"], "raw_uid": mail["raw_uid"]})
        items = list((res or {}).get("attachments") or [])
        db.save_attachments(conn, mail["id"], uid, items, account_id=mail["account_id"])
        conn.commit()
        zdroj = "IMAP"
    csvs = _csv_items(items)
    krok(Txi("prílohy"), "ok" if csvs else "warn", ms=int((time.monotonic() - t0) * 1000), detail=Txi("{zdroj}: {len(items)} príloh, {len(csvs)} CSV", zdroj=zdroj, **{"len(items)": len(items), "len(csvs)": len(csvs)}))
    if not csvs:
        return {"ok": True, "status": "warn", "vysledok": Txi("Ads prehľad bez CSV prílohy (len odkaz) – v Google Ads zapnúť prílohu CSV k naplánovanému prehľadu"),
                "chyba": Txi("bez CSV prílohy"), "odkaz": f"#mail/{mail['rowid']}"}
    t1 = time.monotonic()
    den = _den(mail)
    folder = os.path.join(cfg["ads_dir"], den[:7])
    os.makedirs(folder, exist_ok=True)
    paths = []
    for it in csvs:
        nm = _safe(it.get("filename"))
        if not nm.lower().endswith(".csv"):
            nm += ".csv"
        p = os.path.join(folder, f"{int(mail['rowid'])}-{nm}")
        with open(p, "wb") as f:
            f.write(it.get("payload") or b"")
        paths.append(p)
    krok(Txi("CSV uložené"), "ok", ms=int((time.monotonic() - t1) * 1000), detail=Txi("{len(paths)} súborov → {folder}", folder=folder, **{"len(paths)": len(paths)}))
    t2 = time.monotonic()
    zaznam = {"rowid": int(mail["rowid"]), "den": den, "predmet": _scrub(mail.get("subject")), "ucet": mail.get("account_id"),
              "subory": paths, "mail": f"#mail/{mail['rowid']}", "zapisane": dt.datetime.now().isoformat(timespec="seconds")}
    key = zapis_signal(conn, cfg, "ads-mail", zaznam)
    krok(Txi("signál"), "ok", ms=int((time.monotonic() - t2) * 1000), detail=key)
    return {"ok": True, "status": "ok", "vysledok": Txi("Ads prehľad: {len(paths)} CSV → data/ads-maily/{den[:7]}/ → signál ads-mail", **{"len(paths)": len(paths), "den[:7]": den[:7]}), "odkaz": paths[0]}


# ── Shoptet Pay (pravidlá 6–7, 10. 11. 2026) ──────────────────────────────────
from src.mods.webshop import shoptetpay  # noqa: E402  (čisté funkcie: parse_platba_mail, parse_vypis_pdf_text, parse_vypis_xml, zluc_vypis, …)

parse_platba_mail = shoptetpay.parse_platba_mail
parse_vypis_pdf_text = shoptetpay.parse_vypis_pdf_text
parse_vypis_xml = shoptetpay.parse_vypis_xml
obchod_podla_webu = shoptetpay.obchod_podla_webu
obchod_podla_cisla = shoptetpay.obchod_podla_cisla
SPOSOB_PLATBY = "karta-shoptetpay"
VYPISY_JSON = "vypisy.json"


def _platba(payload, ctx):
    from src.modules import actions
    conn, uid = ctx["conn"], int(ctx["user_id"])
    krok = ctx.get("krok") or (lambda *a, **k: None)
    cfg = _config(conn)
    mail = _mail(conn, uid, payload["rowid"])
    if not mail:
        return {"ok": False, "status": "error", "chyba": Txi("správa nenájdená")}
    rowid = int(mail["rowid"])
    t0 = time.monotonic()
    p = parse_platba_mail(mail.get("subject"), mail.get("body"))
    if not p:
        return {"ok": True, "status": "skipped", "vysledok": Txi("predmet nie je potvrdenie platby Shoptet Pay"), "odkaz": f"#mail/{rowid}"}
    obchod = obchod_podla_webu(cfg, p["web"])
    if not obchod:
        krok(Txi("rozpoznať obchod"), "skipped", ms=int((time.monotonic() - t0) * 1000), detail=Txi("{1} nie je v mape weby_obchodov", **{"1": p['web']}))
        return {"ok": True, "status": "skipped", "vysledok": Txi("platba {1}: web {2} bez obchodu v mape – bez zápisu", **{"1": p['cislo'], "2": p['web']}), "odkaz": f"#mail/{rowid}"}
    krok(Txi("rozpoznať obchod"), "ok", ms=int((time.monotonic() - t0) * 1000), detail=f"{obchod} {p['cislo']}")
    t1 = time.monotonic()
    if p["suma"] is None:   # telo v DB skrátené/prázdne → plné telo z IMAP (len čítanie), rovnako ako objednavka
        res = actions.fetch_full_with_heal(conn, uid, {"id": mail["id"], "account_id": mail["account_id"], "raw_uid": mail["raw_uid"]})
        p2 = parse_platba_mail(mail.get("subject"), (res or {}).get("body") or "")
        if p2 and p2.get("suma") is not None:
            p["suma"] = p2["suma"]
    krok(Txi("suma z tela"), "ok" if p["suma"] is not None else "warn", ms=int((time.monotonic() - t1) * 1000),
         detail=f"{p['suma'] if p['suma'] is not None else '?'} €")
    t2 = time.monotonic()
    den = _den(mail)
    platba = {"den": den, "suma": p["suma"], "sposob": SPOSOB_PLATBY, "mail": f"#mail/{rowid}"}
    path = shoptetpay.cesta_objednavok(cfg, obchod)
    stav, _rec = shoptetpay.doplnit_zaznam(path, p["cislo"], "platba", platba,
                                           {"cislo": p["cislo"], "den": den, "suma": None, "ucet": mail.get("account_id")},
                                           uz=lambda v: v.get("mail") == platba["mail"] or (v.get("den") == den and v.get("suma") == p["suma"]))
    rel = os.path.relpath(path, cfg["projekt_dir"])
    if stav == "uz":
        krok(Txi("zápis JSON"), "skipped", ms=int((time.monotonic() - t2) * 1000), detail=Txi("už zapísané (2. schránka)"))
        return {"ok": True, "status": "skipped", "vysledok": Txi("{obchod}: platba {1} už zapísaná ({rel})", obchod=obchod, rel=rel, **{"1": p['cislo']}), "odkaz": f"#mail/{rowid}"}
    if stav == "ine":
        krok(Txi("zápis JSON"), "warn", ms=int((time.monotonic() - t2) * 1000), detail=Txi("objednávka už má inú platbu – bez prepisu"))
        return {"ok": True, "status": "warn", "vysledok": Txi("{obchod}: objednávka {1} už má zapísanú inú platbu (iný deň/suma) – nič neprepísané", obchod=obchod, **{"1": p['cislo']}),
                "chyba": Txi("platba s iným dňom/sumou už existuje"), "odkaz": f"#mail/{rowid}"}
    krok(Txi("zápis JSON"), "ok", ms=int((time.monotonic() - t2) * 1000), detail=f"{stav}: {rel}")
    ok_suma = p["suma"] is not None
    return {"ok": True, "status": "ok" if ok_suma else "warn",
            "vysledok": Txi("{obchod}: objednávka {1} zaplatená kartou {den} {2} € → {rel}", obchod=obchod, den=den, rel=rel, **{"1": p['cislo'], "2": p['suma'] if ok_suma else '?'}) + (Txi(" (záznam objednávky vytvorený, suma objednávky doplní pravidlo 3)") if stav == "nove" else ""),
            "odkaz": f"#mail/{rowid}", "chyba": None if ok_suma else Txi("suma sa nenašla (telo DB ani IMAP)")}


def _prilohy(conn, uid, mail):
    """Prílohy mailu (bez inline): z DB ak už sú stiahnuté, inak IMAP + db.save_attachments (vzor _ads). → (items, zdroj)."""
    from src.store import db
    from src.modules import actions
    items = []
    if int(mail.get("attachments_fetched") or 0):
        base = db.BASE_DIR
        for a in conn.execute("SELECT filename, mime_type, file_path FROM attachments WHERE email_id=? AND user_id=? AND is_inline=0", (mail["id"], uid)).fetchall():
            fp = a["file_path"] if os.path.isabs(a["file_path"] or "") else os.path.join(base, a["file_path"] or "")
            if a["file_path"] and os.path.isfile(fp):
                with open(fp, "rb") as f:
                    items.append({"filename": a["filename"], "mime_type": a["mime_type"], "payload": f.read(), "is_inline": 0})
        return items, "DB"
    res = actions.fetch_full_with_heal(conn, uid, {"id": mail["id"], "account_id": mail["account_id"], "raw_uid": mail["raw_uid"]})
    items = [it for it in ((res or {}).get("attachments") or []) if not int(it.get("is_inline") or 0)]
    db.save_attachments(conn, mail["id"], uid, list((res or {}).get("attachments") or []), account_id=mail["account_id"])
    conn.commit()
    return items, "IMAP"


def _pdf_text(cfg, payload):
    """`pdftotext -layout - -` nad bajtmi PDF (stdin/stdout, bez dočasného súboru). Chýbajúci binár / chyba → RuntimeError."""
    import subprocess
    try:
        r = subprocess.run([cfg.get("pdftotext") or "pdftotext", "-layout", "-", "-"], input=payload, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"pdftotext: {type(e).__name__}: {e}") from e
    if r.returncode != 0:
        raise RuntimeError(f"pdftotext exit {r.returncode}: {(r.stderr or b'')[:120].decode('utf-8', 'replace')}")
    return r.stdout.decode("utf-8", "replace")


def _ext(it):
    return os.path.splitext((it.get("filename") or "").lower())[1].lstrip(".")


def _vypis(payload, ctx):
    conn, uid = ctx["conn"], int(ctx["user_id"])
    krok = ctx.get("krok") or (lambda *a, **k: None)
    cfg = _config(conn)
    mail = _mail(conn, uid, payload["rowid"])
    if not mail:
        return {"ok": False, "status": "error", "chyba": Txi("správa nenájdená")}
    rowid = int(mail["rowid"])
    if not re.search(r"Výpis kartových transakcií", mail.get("subject") or "", re.I):
        return {"ok": True, "status": "skipped", "vysledok": Txi("predmet nie je výpis kartových transakcií"), "odkaz": f"#mail/{rowid}"}
    t0 = time.monotonic()
    items, zdroj = _prilohy(conn, uid, mail)
    pdfs = [it for it in items if _ext(it) == "pdf"]
    xmls = [it for it in items if _ext(it) == "xml"]
    krok(Txi("prílohy"), "ok" if pdfs or xmls else "error", ms=int((time.monotonic() - t0) * 1000),
         detail=Txi("{zdroj}: {len(items)} príloh ({1})", zdroj=zdroj, **{"len(items)": len(items), "1": ', '.join(sorted({_ext(i) for i in items}) or ['-'])}))
    if not pdfs and not xmls:
        return {"ok": False, "status": "error", "chyba": Txi("výpis bez PDF/XML prílohy"), "vysledok": Txi("výpis: {len(items)} príloh, žiadne PDF ani XML", **{"len(items)": len(items)}), "odkaz": f"#mail/{rowid}"}
    t1 = time.monotonic()
    pdf = parse_vypis_pdf_text(_pdf_text(cfg, pdfs[0]["payload"])) if pdfs else None
    xml = parse_vypis_xml(xmls[0]["payload"]) if xmls else None
    v = shoptetpay.zluc_vypis(pdf, xml, shoptetpay.den_z_predmetu_vypisu(mail.get("subject")))
    cislo = v["cislo_vypisu"]
    den = v["den"] or _den(mail)
    krok("parsovanie", "ok" if v["kontrola"] == "ok" else "warn", ms=int((time.monotonic() - t1) * 1000),
         detail=Txi("{1}: výpis {cislo} ({den}) {2} transakcií, prichádzajúce {3} €, vyplatené {4} €", cislo=cislo, den=den, **{"1": v['zdroj_parsovania'], "2": v['pocet_transakcii'], "3": v['prichadzajuce'], "4": v['vyplatene']})
                + ("" if v["kontrola"] == "ok" else Txi("; kontrola: {1}", **{"1": v['kontrola']})))
    vyp_path = os.path.join(cfg["platby_dir"], VYPISY_JSON)
    vypisy = []
    if os.path.isfile(vyp_path):
        with open(vyp_path, encoding="utf-8") as f:
            vypisy = json.load(f)
        if not isinstance(vypisy, list):
            return {"ok": False, "status": "error", "chyba": Txi("{VYPISY_JSON} nie je zoznam", VYPISY_JSON=VYPISY_JSON)}
    if any(str(x.get("cislo_vypisu")) == str(cislo) for x in vypisy if isinstance(x, dict)):
        krok("dedup", "skipped", detail=Txi("výpis {cislo} už je vo {VYPISY_JSON}", cislo=cislo, VYPISY_JSON=VYPISY_JSON))
        return {"ok": True, "status": "skipped", "vysledok": Txi("výpis {cislo} ({den}) už spracovaný (2. schránka)", cislo=cislo, den=den), "odkaz": f"#mail/{rowid}"}
    t2 = time.monotonic()
    folder = os.path.join(cfg["platby_dir"], den[:7])
    os.makedirs(folder, exist_ok=True)
    subory = []
    for it in items:
        ext = _ext(it) or "bin"
        p = os.path.join(folder, f"{den}-{_safe(cislo)}.{ext}")
        with open(p, "wb") as f:
            f.write(it.get("payload") or b"")
        subory.append(p)
    krok(Txi("archív príloh"), "ok", ms=int((time.monotonic() - t2) * 1000), detail=Txi("{len(subory)} súborov → {1}", **{"len(subory)": len(subory), "1": os.path.relpath(folder, cfg['projekt_dir'])}))
    t3 = time.monotonic()
    doplnene = uz = bez_obchodu = nove = 0
    for tx in v["transakcie"]:
        obchod = obchod_podla_cisla(cfg, tx["cislo_objednavky"])
        tx["obchod"] = obchod
        if not obchod:
            bez_obchodu += 1
            continue
        path = shoptetpay.cesta_objednavok(cfg, obchod)
        vyuct = {"den": den, "poplatok": tx["poplatok"], "netto": tx["netto"], "cislo_vypisu": cislo}
        stav, _r = shoptetpay.doplnit_zaznam(path, tx["cislo_objednavky"], "vyuctovanie", vyuct,
                                             {"cislo": tx["cislo_objednavky"], "den": tx.get("den") or den, "suma": None, "ucet": mail.get("account_id")},
                                             uz=lambda x, c=cislo: str(x.get("cislo_vypisu")) == str(c))
        if stav == "nove":
            nove += 1
        elif stav == "doplnene":
            doplnene += 1
        else:
            uz += 1
    krok(Txi("párovanie objednávok"), "ok" if not bez_obchodu else "warn", ms=int((time.monotonic() - t3) * 1000),
         detail=Txi("{doplnene} doplnené, {nove} nové záznamy, {uz} už mali vyúčtovanie, {bez_obchodu} bez obchodu", doplnene=doplnene, nove=nove, uz=uz, bez_obchodu=bez_obchodu))
    zaznam = {"cislo_vypisu": cislo, "den": den, "datum_vypisu": v["datum_vypisu"], "vyplatene": v["vyplatene"], "poplatky_zmluvne": v["poplatky_zmluvne"],
              "poplatky_shoptetpay": v["poplatky_shoptetpay"], "prichadzajuce": v["prichadzajuce"], "pocet_transakcii": v["pocet_transakcii"],
              "subory": subory, "transakcie": [{"cislo_objednavky": t["cislo_objednavky"], "obchod": t.get("obchod"), "den": t.get("den"),
                                               "hruba": t["hruba"], "poplatok": t["poplatok"], "netto": t["netto"]} for t in v["transakcie"]],
              "zdroj_parsovania": v["zdroj_parsovania"], "kontrola": v["kontrola"], "ucet": mail.get("account_id"), "mail": f"#mail/{rowid}",
              "zapisane": dt.datetime.now().isoformat(timespec="seconds")}
    vypisy.append(zaznam)
    vypisy.sort(key=lambda x: (x.get("den") or "", str(x.get("cislo_vypisu") or "")))
    shoptetpay.zapis_json_atomicky(vyp_path, vypisy)
    krok(VYPISY_JSON, "ok", detail=Txi("{len(vypisy)} výpisov", **{"len(vypisy)": len(vypisy)}))
    problemy = []
    if v["kontrola"] != "ok":
        problemy.append(v["kontrola"])
    if bez_obchodu:
        problemy.append(Txi("{bez_obchodu} transakcií bez obchodu (rad čísla mimo rady_objednavok)", bez_obchodu=bez_obchodu))
    return {"ok": True, "status": "ok" if not problemy else "warn",
            "vysledok": Txi("výpis {cislo} ({den}): {1} transakcií, prichádzajúce {2} €, poplatky {3} €, vyplatené {4} € → {5} + {VYPISY_JSON}; vyúčtovanie doplnené {doplnene + nove}", cislo=cislo, den=den, VYPISY_JSON=VYPISY_JSON, **{"1": v['pocet_transakcii'], "2": v['prichadzajuce'], "3": v['poplatky_zmluvne'], "4": v['vyplatene'], "5": os.path.relpath(folder, cfg['projekt_dir']), "doplnene + nove": doplnene + nove}),
            "odkaz": subory[0] if subory else f"#mail/{rowid}", "chyba": "; ".join(problemy) or None}


def handle(action, payload, ctx):
    p = payload or {}
    if "rowid" not in p:
        return {"ok": False, "error": Tx("chýba rowid")}
    if action == "objednavka":
        return _objednavka(p, ctx)
    if action == "gsc":
        return _gsc(p, ctx)
    if action == "ads":
        return _ads(p, ctx)
    if action == "platba":
        return _platba(p, ctx)
    if action == "vypis":
        return _vypis(p, ctx)
    return {"ok": False, "error": Tx("modul webshop nemá akciu '{action}'", action=action)}
