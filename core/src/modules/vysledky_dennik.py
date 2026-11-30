"""Výsledky – Denník automatizácií (27. 11. 2026, pokyn správcu Telegram 8903/8906; návrh docs/navrhy/navrh-dennik-automatizacii-vo-vysledkoch-v3).

Čísla Výsledkov hovoria KOĽKO; denník hovorí ČO PRESNE ktorá automatizácia kedy urobila – celý systém, všetky moduly, po dňoch.
Krok 1: skladá sa z toho, čo sa už zapisuje – nič nové neukladá, len číta:
  behy       automation_runs (evidencia behov všetkých automatizácií registra `automations`)
  úkony      audit_log (každá zmena nad mailom, prípadom, správou; pôvodca = človek alebo automat)

  dni(conn, uid, pohlad, pocet=14, pred=None) → {ok, pohlad, dni: [{den, behy, chyby, ukony_automat, ukony_clovek}], dalsie, bez_zaznamu}
      zbalené riadky dní (najnovší prvý); `pred` = deň, pred ktorým sa pokračuje (rolovanie do minulosti)
      bez_zaznamu = automatizácie registra, ktoré nemajú ani jeden záznam behu (len pohľad system) – denník o nich mlčí, preto to povie
  den(conn, uid, pohlad, den) → {ok, den, behy: [skupina], automaty: [skupina], ludia: [skupina]}
      skupina behov   {kluc, nazov, zdroj, pocty: {ok, warn, error, skipped, running}, polozky: [{cas, stav, text, ms, odkaz, predmet}], dalsie}
      skupina úkonov  {kto, akcia, popis, pocet, chyby, polozky: [{cas, ok, predmet, dovod}], dalsie}

Súkromie (rozhodnutie správcu 27. 11. 2026): predmet mailu sa ukáže LEN pri vlastnom maile prihláseného. V pohľade „system“ sú riadky
iných používateľov bez predmetu (čas, čo sa stalo, kto). Text `detail` záznamu udalostí sa pri úspešnom úkone von nedáva (môže niesť adresy); pri NEÚSPEŠNOM sa vydá ako príčina chyby s adresami
nahradenými „…@…“ (27. 11. 2026, pripomienka správcu: samotné slovo „chyba“ nestačí).
Pohľad „moje“ = len riadky prihláseného; „system“ = celá inštalácia, len správca (inak vysledky.BezOpravnenia).
"""
import re
from collections import Counter
from datetime import datetime

from src.modules import vysledky as V, vysledky_ukazovatele as U, vysledky_suhrn as S
from src.i18n import Tx, Tx_

POCET_DNI = 14          # koľko dní vráti jedno volanie dni() (ďalšie rolovaním)
MAX_DNI = 60            # strop jedného volania
MAX_POLOZIEK = 50       # položiek v jednej skupine; zvyšok ako počet „dalsie“
STAVY = ("ok", "warn", "error", "skipped", "running")
MAX_DOVOD = 200         # dĺžka textu príčiny chyby
_ADRESA = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _dovod(detail):
    """Príčina NEÚSPEŠNÉHO úkonu zo záznamu udalostí – bez adries (nahradí ich „…@…“), skrátená. Pri úspešnom úkone sa text detail von nedáva."""
    return _ADRESA.sub("…@…", str(detail or "")).strip()[:MAX_DOVOD]
_SEK = "CAST(strftime('%s', started) AS INTEGER)"

# technický názov úkonu → zrozumiteľný text (neznámy úkon sa ukáže svojím názvom – nič sa neskrýva)
POPIS = {
    "mark_read": Tx_("prečítané"), "mark_unread": Tx_("označené ako neprečítané"), "archive": Tx_("archivované"), "delete": Tx_("presunuté do Koša"),
    "restore": Tx_("obnovené z Koša alebo Archívu"), "done": Tx_("označené ako vybavené"), "undone": Tx_("vrátené medzi otvorené"),
    "bulk_mark_read": Tx_("hromadne prečítané"), "bulk_delete": Tx_("hromadne presunuté do Koša"), "bulk_done": Tx_("hromadne vybavené"),
    "bulk_restore": Tx_("hromadne obnovené"), "empty_trash": Tx_("vyprázdnený Kôš"), "send_reply": Tx_("odoslaná odpoveď"),
    "forward": Tx_("preposlaný e-mail"), "review_reply_sent": Tx_("odoslaný návrh odpovede na recenziu"),
    "review_reply_proposed": Tx_("pripravený návrh odpovede na recenziu"), "mail_rule": Tx_("pravidlo pošty spracovalo e-mail"),
    "auto_reply": Tx_("automatická odpoveď osobe"), "auto_draft": Tx_("návrh automatickej odpovede"), "sync_sent": Tx_("synchronizácia odoslanej pošty"),
    "resync_flags": Tx_("zosúladenie stavu e-mailov so schránkou"), "reply_match": Tx_("spárovaná odpoveď z odoslanej pošty"),
    "case_resolve": Tx_("vyriešený prípad"), "case_create": Tx_("založený prípad"), "task_done": Tx_("úloha označená ako hotová"),
    "msg_send": Tx_("odoslaná správa"), "tg_send": Tx_("odoslaná správa na Telegram"), "comm_allow": Tx_("poistka povolila odoslanie"),
    "comm_deny": Tx_("poistka zamietla odoslanie"), "comm_system": Tx_("systémová správa"), "group_process": Tx_("spracovaná skupina e-mailov"),
    "task_create": Tx_("vytvorená úloha"), "task_update": Tx_("upravená úloha"), "task_status": Tx_("zmenený stav úlohy"),
    "group_automation_set": Tx_("zmenená automatika skupiny"), "policy_proposal_confirm": Tx_("potvrdené pravidlo odosielateľa"),
}


def _vstup(conn, uid, pohlad):
    if isinstance(uid, bool) or not isinstance(uid, int) or uid <= 0:
        raise ValueError(Tx("výsledky: chýba prihlásený používateľ"))
    pohlad = str(pohlad or V.MOJE)
    if pohlad not in (V.MOJE, V.SYSTEM):
        raise ValueError(Tx("pohlad: moje alebo system"))
    if pohlad == V.SYSTEM and not V._spravca(conn, uid):
        raise V.BezOpravnenia(Tx("výsledky systému vidí len správca"))
    return pohlad


def _kto(pohlad, uid):
    """(doplnok WHERE, parametre) – pohľad moje = len riadky prihláseného."""
    return ("", ()) if pohlad == V.SYSTEM else (" AND user_id = ?", (uid,))


def _clovek(actor):
    return str(actor or "").strip().lower() in U.LUDIA


def dni(conn, uid, pohlad=V.MOJE, pocet=POCET_DNI, pred=None, teraz=None):
    pohlad = _vstup(conn, uid, pohlad)
    try:
        pocet = max(1, min(MAX_DNI, int(pocet)))
    except (TypeError, ValueError):
        raise ValueError(Tx("pocet: celé číslo"))
    posledny = S.posun(str(pred), -1) if pred else S.dnes(int(teraz) if teraz is not None else None)
    U.hranice(posledny)                                        # zlý tvar dňa → ValueError
    prvy = S.posun(posledny, -(pocet - 1))
    od, do = U.hranice(prvy)[0], U.hranice(posledny)[1]
    w, p = _kto(pohlad, uid)
    r = {S.posun(posledny, -i): {"behy": 0, "chyby": 0, "ukony_automat": 0, "ukony_clovek": 0} for i in range(pocet)}
    for x in conn.execute(f"SELECT {_SEK} AS s, status FROM automation_runs WHERE {_SEK} >= ? AND {_SEK} < ?{w}", (od, do, *p)):
        d = r.get(U.den_z_ts(x["s"]))
        if d is not None:
            d["behy"] += 1
            d["chyby"] += 1 if x["status"] == "error" else 0
    for x in conn.execute(f"SELECT ts, actor FROM audit_log WHERE ts >= ? AND ts < ?{w}", (od, do, *p)):
        d = r.get(U.den_z_ts(x["ts"]))
        if d is not None:
            d["ukony_clovek" if _clovek(x["actor"]) else "ukony_automat"] += 1
    najstarsi_beh = conn.execute(f"SELECT MIN({_SEK}) FROM automation_runs WHERE 1=1{w}", p).fetchone()[0]
    najstarsi_ukon = conn.execute(f"SELECT MIN(ts) FROM audit_log WHERE 1=1{w}", p).fetchone()[0]
    zaciatok = min([x for x in (najstarsi_beh, najstarsi_ukon) if x] or [do])
    out = {"ok": True, "pohlad": pohlad, "dni": [{"den": d, **r[d]} for d in sorted(r, reverse=True)], "dalsie": zaciatok < od}
    if pohlad == V.SYSTEM:
        out["bez_zaznamu"] = [{"kluc": x["key"], "nazov": x["nazov"] or x["key"]} for x in conn.execute(
            "SELECT a.key, a.nazov FROM automations a WHERE NOT EXISTS (SELECT 1 FROM automation_runs r WHERE r.key = a.key) ORDER BY a.poradie, a.key")]
        out["automatizacii"] = conn.execute("SELECT COUNT(*) FROM automations").fetchone()[0]
    return out


def _predmety(conn, uid, ciele):
    """{cieľ: predmet} – len VLASTNÉ maily prihláseného (cieľ = emails.id alebo číslo riadku)."""
    ciele = {str(c) for c in ciele if c not in (None, "")}
    if not ciele:
        return {}
    out, cisla = {}, sorted(int(c) for c in ciele if c.isdigit())
    zoz = sorted(ciele)
    for i in range(0, len(zoz), 400):
        q = ",".join("?" * len(zoz[i:i + 400]))
        for r in conn.execute(f"SELECT id, subject FROM emails WHERE user_id = ? AND id IN ({q})", (uid, *zoz[i:i + 400])):
            out[r["id"]] = r["subject"] or ""
    for i in range(0, len(cisla), 400):
        q = ",".join("?" * len(cisla[i:i + 400]))
        for r in conn.execute(f"SELECT rowid, subject FROM emails WHERE user_id = ? AND rowid IN ({q})", (uid, *cisla[i:i + 400])):
            out.setdefault(str(r["rowid"]), r["subject"] or "")
    return out


def _cas(sek):
    return datetime.fromtimestamp(int(sek)).strftime("%H:%M")


def _mail_z_ref(ref):
    """`mail:123` / `reviews:123` → „123“; iný spúšťač → None."""
    cast = str(ref or "").split(":")
    return cast[1] if len(cast) == 2 and cast[0] in ("mail", "reviews") and cast[1].isdigit() else None


def den(conn, uid, pohlad=V.MOJE, den=None, teraz=None):
    pohlad = _vstup(conn, uid, pohlad)
    den = str(den or S.dnes(int(teraz) if teraz is not None else None))
    od, do = U.hranice(den)
    w, p = _kto(pohlad, uid)
    system = pohlad == V.SYSTEM

    behy_r = conn.execute(f"SELECT key, user_id, {_SEK} AS s, status, trigger_ref, vysledok, odkaz, chyba, ms FROM automation_runs "
                          f"WHERE {_SEK} >= ? AND {_SEK} < ?{w} ORDER BY s DESC, id DESC", (od, do, *p)).fetchall()
    ukony_r = conn.execute(f"SELECT ts, user_id, actor, action, target, ok, detail FROM audit_log WHERE ts >= ? AND ts < ?{w} ORDER BY ts DESC, id DESC",
                           (od, do, *p)).fetchall()
    predmety = _predmety(conn, uid, [_mail_z_ref(x["trigger_ref"]) for x in behy_r if x["user_id"] == uid]
                         + [x["target"] for x in ukony_r if x["user_id"] == uid])
    nazvy = {x["key"]: (x["nazov"] or x["key"], x["zdroj"] or "") for x in conn.execute("SELECT key, nazov, zdroj FROM automations")}

    behy = {}
    for x in behy_r:
        g = behy.setdefault(x["key"], {"kluc": x["key"], "nazov": nazvy.get(x["key"], (x["key"], ""))[0], "zdroj": nazvy.get(x["key"], ("", ""))[1],
                                       "pocty": dict.fromkeys(STAVY, 0), "polozky": [], "dalsie": 0})
        g["pocty"][x["status"] if x["status"] in STAVY else "warn"] += 1
        if len(g["polozky"]) >= MAX_POLOZIEK:
            g["dalsie"] += 1
            continue
        mail = _mail_z_ref(x["trigger_ref"])
        odkaz = x["odkaz"] if x["odkaz"] and (system or str(x["odkaz"]).startswith("#")) else None
        g["polozky"].append({"cas": _cas(x["s"]), "stav": x["status"], "text": (x["chyba"] if x["status"] == "error" and x["chyba"] else x["vysledok"]) or "",
                             "ms": x["ms"], "odkaz": odkaz, "predmet": predmety.get(mail) if mail and x["user_id"] == uid else None})

    skupiny = {True: {}, False: {}}                              # človek? → (pôvodca, úkon) → skupina
    for x in ukony_r:
        clovek = _clovek(x["actor"])
        kto, akcia = str(x["actor"] or "?"), str(x["action"] or "?")
        g = skupiny[clovek].setdefault((kto, akcia), {"kto": kto, "akcia": akcia, "popis": Tx(POPIS[akcia]) if akcia in POPIS else akcia,
                                                      "pocet": 0, "chyby": 0, "polozky": [], "dalsie": 0})
        g["pocet"] += 1
        g["chyby"] += 0 if x["ok"] else 1
        if len(g["polozky"]) >= MAX_POLOZIEK:
            g["dalsie"] += 1
            continue
        g["polozky"].append({"cas": _cas(x["ts"]), "ok": bool(x["ok"]), "predmet": predmety.get(str(x["target"])) if x["user_id"] == uid else None,
                             "dovod": None if x["ok"] else _dovod(x["detail"])})   # príčina len pri chybe, bez adries
    radene = lambda s: sorted(s.values(), key=lambda g: (-g["pocet"], g["kto"], g["akcia"]))   # noqa: E731
    return {"ok": True, "pohlad": pohlad, "den": den,
            "behy": sorted(behy.values(), key=lambda g: (-g["pocty"]["error"], -sum(g["pocty"].values()), g["nazov"])),
            "automaty": radene(skupiny[False]), "ludia": radene(skupiny[True]),
            "sucty": {"behy": len(behy_r), "chyby": sum(1 for x in behy_r if x["status"] == "error"),
                      "ukony_automat": sum(1 for x in ukony_r if not _clovek(x["actor"])), "ukony_clovek": sum(1 for x in ukony_r if _clovek(x["actor"])),
                      "druhy": Counter(x["status"] for x in behy_r)}}
