"""Modul „Recenzie (pošta)“ (A2, 9. 11. 2026, plán §4 R1 rozšírenie Heureka/Shoptet, recap v2 B2/Q3) – handler pravidla pošty
`recenzie.navrh` (mail_rules, režim navrh). Bez nav položky a bez vlastných tabuliek.

Zdroje (fakty z pošty 9. 11. 2026, len predmety/štruktúra): Heureka „Výsledky dotazníka z Heureky – <obchod>“ (otázky + „hodnotenie X z 5“
+ voľný text výhod/nevýhod + ID objednávky + odkaz na príspevok) a „Súhrn výsledkov hodnotení z Heureky“ (bez textu); Shoptet recenzie
zatiaľ neposiela → všeobecný parser (hviezdičky „N z 5“ / „N hviezd“, bez textu). Parsovanie mena sa NEROBÍ (dotazník je anonymný).

Tok (kroky behu): rozpoznať → návrh → uložiť. Návrh odpovede = REUSE reviews.compose (šablóna podľa hviezdičiek, pri texte AI motor
služby ak reviews.ai=1) a reviews.build_mail (text mailu pre obchod@; nahradené len slová „Google“/„Firemný profil“ podľa zdroja).
Režim navrh: actions.save_reply_draft (priečinok Navrhnuté odpovede; to_addr user_660bd@example-trade.example; kópia pre kontrolu je uvedená
v tele a v `reason`, lebo reply_drafts nemá stĺpec cc – odoslanie 1 klikom ide cez send_reply bez Cc) + TG správa cez notify.send_telegram.
Režim auto (NEZAPNUTÝ v seede): rovnaká cesta ako reviews._send (e-mail na obchod@ s Cc) – len pripravená cesta kódu.
Do behu/auditu nejde text recenzie ani adresy (len hviezdičky, zdroj, draft_id).
"""
from src.store import db   # P1b: údaje inštalácie v predvolenom nastavení modulu (config/local-defaults.json)
import re
import time
from src.i18n import Tx, Txi, Tx_

MANIFEST = {
    "key": "recenzie",
    "name": Tx_("Recenzie (pošta)"),
    "description": Tx_("Recenzie z Heureky/Shoptetu → návrh odpovede do Navrhnutých odpovedí (handler pravidla pošty, režim návrh)."),
    "version": "1",
    "mail_actions": [],
    "default_config": {"to_addr": db.APP_DEFAULTS.get("reviews.to_addr") or "", "cc": db.APP_DEFAULTS.get("admin.cc_email") or "", "tg": True},
}

ZDROJE = {"heureka": "Heureka", "shoptet": "Shoptet", "ine": Tx_("recenzia")}
_RATING_RE = re.compile(r"hodnotenie\s+(\d(?:[.,]\d)?)\s*z\s*5", re.I)
_OVERALL_RE = re.compile(r"celkov[áa]\s+spokojnos[ťt][^\n]*?\n?\s*hodnotenie\s+(\d(?:[.,]\d)?)\s*z\s*5", re.I | re.S)
_ORDER_RE = re.compile(r"ID\s+objedn[áa]vky:\s*(\d+)", re.I)
_URL_RE = re.compile(r"Pr[íi]spevok n[áa]jdete na adrese\s*<?(https?://[^\s>]+)>?", re.I)
_TEXT_Q = re.compile(r"(?:Aké hlavné výhody|Aké hlavné nevýhody|Čo by ste|V čom by sa|Vaše hodnotenie|Komentár)[^\n]*\n(.+?)(?=\n[^\n]*\?|\nhodnotenie|\nID objedn|\Z)", re.I | re.S)
_GENERIC_STARS = re.compile(r"(\d)\s*(?:z|/|of)\s*5|(\d)\s*[‑\-–]?\s*hviezd", re.I)


def init_schema(conn):
    return None


def _config(conn):
    import json
    cfg = dict(MANIFEST["default_config"])
    row = conn.execute("SELECT config FROM modules WHERE key=?", (MANIFEST["key"],)).fetchone()
    if row and row[0]:
        try:
            cfg.update(json.loads(row[0]) or {})
        except (TypeError, ValueError):
            pass
    return cfg


def zdroj(mail):
    dom = ((mail.get("domain") or (mail.get("from_addr") or "").rsplit("@", 1)[-1]) or "").lower()
    if "heureka" in dom:
        return "heureka"
    if "shoptet" in dom:
        return "shoptet"
    return "ine"


def parse_heureka(subject, body):
    """→ {name:'', stars, text|None, url|None, order_id|None, kind: dotaznik|suhrn}. Hviezdičky = „celková spokojnosť … hodnotenie X z 5“
    (inak priemer všetkých hodnotení); text = odpovede na otázky o výhodách/nevýhodách (riadky bez „?“)."""
    body = body or ""
    kind = "dotaznik" if re.search(r"dotazn[ií]k", subject or "", re.I) or "dotazník" in body.lower() else "suhrn"
    m = _OVERALL_RE.search(body)
    stars = None
    if m:
        stars = int(round(float(m.group(1).replace(",", "."))))
    else:
        vals = [float(x.replace(",", ".")) for x in _RATING_RE.findall(body)]
        if vals:
            stars = int(round(sum(vals) / len(vals)))
    parts = []
    for mq in _TEXT_Q.finditer(body):
        ans = " ".join(ln.strip() for ln in mq.group(1).splitlines() if ln.strip() and "?" not in ln and not _RATING_RE.search(ln))
        if ans and ans.lower() not in ("-", "–", "nič", "nic", "neviem"):
            parts.append(ans)
    text = "; ".join(dict.fromkeys(parts)) or None
    if text and not text.endswith((".", "!", "?", "…")):
        text += "."
    mo = _ORDER_RE.search(body)
    mu = _URL_RE.search(body)
    return {"name": "", "stars": stars, "text": text, "url": mu.group(1) if mu else None, "order_id": mo.group(1) if mo else None, "kind": kind}


def parse_generic(subject, body):
    """Shoptet/iné: hviezdičky z predmetu alebo tela („N z 5“, „N hviezd“), text sa neparsuje (šablóna)."""
    stars = None
    for src in (subject or "", body or ""):
        m = _GENERIC_STARS.search(src)
        if m:
            stars = int(m.group(1) or m.group(2))
            break
    return {"name": "", "stars": stars, "text": None, "url": None, "order_id": None, "kind": "generic"}


def rozpoznat(mail, body=None):
    z = zdroj(mail)
    body = body if body is not None else (mail.get("body") or "")
    p = parse_heureka(mail.get("subject"), body) if z == "heureka" else parse_generic(mail.get("subject"), body)
    p["zdroj"] = z
    return p


def build_mail(parsed, reply, source, cc, z):
    """REUSE reviews.build_mail; len slová zdroja (Google → Heureka/Shoptet) a miesto odpovede.
    Krok 4c (23. 11. 2026): názov zdroja ide parametrom (predtým náhrada kusov hotového slovenského textu – v inom jazyku by sa nenašli)."""
    from src.modules import reviews
    return reviews.build_mail(parsed, reply, source, cc, zdroj=_nazov_zdroja(z) or Txi(ZDROJE["ine"]))


def _nazov_zdroja(z):
    """Názov zdroja recenzie do ukladaného alebo odchádzajúceho textu: vlastné mená ostávajú, všeobecné „recenzia“ v jazyku inštalácie."""
    return Txi(ZDROJE[z]) if z == "ine" else ZDROJE.get(z)


def _navrh(action, payload, ctx):
    from src.store import db
    from src.modules import reviews, notify, actions
    conn, uid = ctx["conn"], int(ctx["user_id"])
    krok = ctx.get("krok") or (lambda *a, **k: None)
    rowid = int(payload["rowid"])
    mode = payload.get("mode") or "navrh"
    cfg = _config(conn)
    r = conn.execute("SELECT rowid, * FROM emails WHERE rowid=? AND user_id=?", (rowid, uid)).fetchone()
    if not r:
        return {"ok": False, "status": "error", "chyba": Txi("správa nenájdená")}
    mail = dict(r)
    # 1) rozpoznať (telo z DB; ak chýba, plné telo z IMAP ako reviews/objednavky_maily – len čítanie)
    t0 = time.monotonic()
    body = mail.get("body") or ""
    if len(body) < 80 and not int(mail.get("body_fetched") or 0):
        try:
            res = actions.fetch_full_with_heal(conn, uid, {"id": mail["id"], "account_id": mail["account_id"], "raw_uid": mail["raw_uid"]})
            body = (res or {}).get("body") or body
        except Exception as e:   # noqa: BLE001
            krok(Txi("telo z IMAP"), "warn", detail=f"{type(e).__name__}")
    parsed = rozpoznat(mail, body)
    z = parsed["zdroj"]
    krok(Txi("rozpoznať"), "ok", ms=int((time.monotonic() - t0) * 1000), detail=f"{_nazov_zdroja(z)} {parsed.get('kind')} {parsed['stars'] if parsed['stars'] is not None else '?'}★" + (" + text" if parsed.get("text") else ""))
    if parsed["stars"] is None and not parsed.get("text"):
        return {"ok": True, "status": "skipped", "vysledok": Txi("{ZDROJE.get(z)}: bez hodnotenia aj textu (napr. súhrn/štatistika) – bez návrhu", **{"ZDROJE.get(z)": _nazov_zdroja(z)})}
    # 2) návrh odpovede (reviews.compose: šablóna / AI podľa reviews.ai)
    t1 = time.monotonic()
    reply, source = reviews.compose(parsed, conn, uid)
    cc = (cfg.get("cc") or "").strip() or None
    to_addr = (cfg.get("to_addr") or reviews.setting(conn, "reviews.to_addr", uid) or "").strip()
    subj, text = build_mail(parsed, reply, source, cc, z)
    krok(Txi("návrh"), "ok", ms=int((time.monotonic() - t1) * 1000), detail=f"{source}, {len(reply)} zn.")
    # 3) uložiť (navrh) / odoslať (auto – v seede nezapnuté)
    t2 = time.monotonic()
    if mode == "auto" and to_addr:
        sent = reviews._send(rowid, uid, text, subj, to_addr, cc)
        if not sent.get("ok"):
            krok(Txi("odoslať"), "error", ms=int((time.monotonic() - t2) * 1000), detail=sent.get("error"))
            return {"ok": False, "status": "error", "chyba": sent.get("error") or Txi("odoslanie zlyhalo")}
        krok(Txi("odoslať"), "ok", ms=int((time.monotonic() - t2) * 1000))
        vysl = Txi("{ZDROJE.get(z)} {1}★ → návrh odpovede odoslaný ({source})", source=source, **{"ZDROJE.get(z)": _nazov_zdroja(z), "1": parsed['stars'] if parsed['stars'] is not None else '?'})
    else:
        reason = Txi("pravidlo pošty {1} ({ZDROJE.get(z)}, {source}); kópia pre kontrolu: {2}", source=source, **{"1": payload.get('rule', {}).get('nazov') or Txi('recenzia'), "ZDROJE.get(z)": _nazov_zdroja(z), "2": cc or '—'})
        d = actions.save_reply_draft(uid, rowid, text, to_addr=to_addr or None, subject=subj, source="automation", reason=reason)
        if not d.get("ok"):
            krok(Txi("uložiť návrh"), "error", ms=int((time.monotonic() - t2) * 1000), detail=d.get("error"))
            return {"ok": False, "status": "error", "chyba": d.get("error") or Txi("uloženie návrhu zlyhalo")}
        krok(Txi("uložiť návrh"), "ok", ms=int((time.monotonic() - t2) * 1000), detail=Txi("draft {1} → Navrhnuté odpovede", **{"1": d['draft_id'][:8]}))
        if cfg.get("tg", True):
            try:
                notify.send_telegram(Txi("🤖 Návrh odpovede na recenziu ({ZDROJE.get(z)}, {1}★) pripravený – Navrhnuté odpovede.", **{"ZDROJE.get(z)": _nazov_zdroja(z), "1": parsed['stars'] if parsed['stars'] is not None else '?'}), uid, conn)
            except Exception as e:   # noqa: BLE001
                krok("TG", "warn", detail=f"{type(e).__name__}")
        vysl = Txi("{ZDROJE.get(z)} {1}★ → návrh odpovede uložený ({source}), draft {2}", source=source, **{"ZDROJE.get(z)": _nazov_zdroja(z), "1": parsed['stars'] if parsed['stars'] is not None else '?', "2": d['draft_id'][:8]})
    return {"ok": True, "status": "ok", "vysledok": vysl, "odkaz": f"#mail/{rowid}"}


def handle(action, payload, ctx):
    if action == "navrh":
        return _navrh(action, payload or {}, ctx)
    return {"ok": False, "error": Tx("modul recenzie nemá akciu '{action}'", action=action)}
