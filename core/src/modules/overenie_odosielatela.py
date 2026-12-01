"""Overenie odosielateľa e-mailu (bezpečnostné opravy – vlna 2, B1, 1. 12. 2026; nález S1 auditu z 30. 11. 2026).

Príslušnosť e-mailu k osobe s režimom Auto a k pravidlu recenzií stála len na adrese z hlavičky From, ktorú si odosielateľ napíše sám.
Služba SPF / DKIM / DMARC sama nepočíta – číta výsledok, ktorý k správe pripísal poštový server príjemcu do hlavičky
`Authentication-Results` (RFC 8601), a ukladá ho k správe (stĺpce `emails.overenie`, `emails.overenie_server`, add-only v
db_schema_v6.COLUMNS_V6).

PRAVIDLO (čo sa berie ako dôkaz):
 1. Berie sa LEN NAJVRCHNEJŠIA hlavička `Authentication-Results` správy. Server príjemcu ju pripisuje nad hlavičky, ktoré prišli
    s textom správy; hlavička, ktorú si do správy vložil odosielateľ, je preto pod ňou a nečíta sa.
 2. Výsledok `pass` = v tejto hlavičke je pre doménu z From aspoň jedno z: `dmarc=pass` (ak uvádza `header.from`, musí sedieť s doménou
    From), `dkim=pass` s `header.d` (alebo `header.i`) zarovnaným s doménou From, `spf=pass` so `smtp.mailfrom` zarovnaným s doménou From.
    Zarovnané = tá istá doména alebo jedna je poddoménou druhej (zoznam verejných prípon služba nemá – dve rôzne poddomény tej istej
    firmy sa za zarovnané neberú, výsledok je vtedy `fail`).
 3. `fail` = hlavička je, ale nič z bodu 2 nesedí. `chyba` = hlavička pri správe chýba.
 4. Pri POUŽITÍ výsledku (stav_mailu) sa navyše overí, KTO hlavičku pripísal (`authserv-id`): musí byť v zozname správcu
    `auto.overenie_server` (názvy oddelené čiarkou; platí aj poddoména), alebo – keď zoznam nie je – musí patriť k poštovému serveru
    schránky (rovnaké posledné dve časti mena ako server IMAP účtu alebo doména adresy účtu; pri schránke na Gmaile `google.com`). Hlavička od
    iného servera sa posudzuje ako `chyba` (dôvod „server overenia nie je dôveryhodný“).
 5. Správa stiahnutá pred zavedením overenia nemá výsledok žiadny (NULL) – neposudzuje sa a nič neblokuje.
OBMEDZENIE: pravidlo stojí na tom, že poskytovateľ schránky hlavičku pripisuje ku KAŽDEJ prijatej správe. Kde ju nepripisuje, je
najvrchnejšou hlavička od odosielateľa a meno servera v nej sa dá uhádnuť – preto sa pred prepnutím na `vynucovat` pozerá prehľad
(prehlad(): podiel `chyba` podľa schránky musí byť blízko nuly).

Nastavenie správcu `auto.overenie_odosielatela` (predpona `auto.` = zapisuje len správca):
  vypnute     výsledok sa pri sťahovaní ukladá, inak sa nepoužíva
  zaznam      výsledok sa ukladá a správa bez `pass`, ktorá by prešla do režimu Auto alebo automatu recenzií, sa zapíše do denníka
              (akcia `overenie_odosielatela`, detail `rezim=zaznam … blokovalo_by=1`); správanie sa NEMENÍ
  vynucovat   režim Auto a automat recenzií odpovedajú len pri `pass`; pri `fail` / `chyba` vznikne eskalácia správcovi s dôvodom
Predvolená hodnota: `vynucovat` (db.APP_DEFAULTS – nová inštalácia). Existujúca inštalácia dostane pri aktualizácii `zaznam`:
keď štart služby pridáva stĺpec `emails.overenie` do databázy, ktorá už má používateľa, a nastavenie v nej nie je, zapíše ho
(db_schema_v6.ensure) – aktualizácia tak nezmení správanie bez vedomia správcu. Inštalácia si predvolenú hodnotu môže určiť aj
v config/local-defaults.json (rovnaký kľúč).
Kým stĺpce v databáze nie sú (skript centrály pred reštartom služby), všetko sa správa ako doteraz.

  z_hlaviciek(msg, domena)          pri sťahovaní: (výsledok, authserv-id) z najvrchnejšej hlavičky
  oznac(conn, e)                    po uložení stiahnutej správy: zápis výsledku (prvý zápis platí)
  rezim(conn)                       platná hodnota nastavenia
  nastav(admin_id, hodnota, actor)  zmena nastavenia + záznam stará → nová
  stav_mailu(conn, uid, email_id)   {vysledok: pass | fail | chyba | None, dovod} po kontrole servera (bod 4)
  posud(conn, uid, cid, email_ids, ucel)   pre režim Auto / recenzie: None = pokračovať, text = dôvod eskalácie (len pri `vynucovat`)
  pre_obrazovku(conn, uid, email_id)       značka pri odosielateľovi v detaile správy (None = nezobrazovať)
  prehlad(conn, dni)                počty pass / fail / chyba po doménach odosielateľov a po schránkach (bez obsahu správ)
"""
import re
import sqlite3
import time

from src.store import db
from src.i18n import Tx, Txi

KEY = "auto.overenie_odosielatela"
KEY_SERVER = "auto.overenie_server"
VYPNUTE, ZAZNAM, VYNUCOVAT = "vypnute", "zaznam", "vynucovat"
REZIMY = (VYPNUTE, ZAZNAM, VYNUCOVAT)
PASS, FAIL, CHYBA = "pass", "fail", "chyba"
AUDIT, AUDIT_ZMENA = "overenie_odosielatela", "overenie_odosielatela_zmena"
HLAVICKA = "Authentication-Results"
HLAVICKA_MAX = 4000        # hlavička je cudzí vstup – dlhšia sa oreže
SERVER_MAX = 120
ZNAMI_POSKYTOVATELIA = {"gmail.com": "google.com", "googlemail.com": "google.com"}   # doména schránky alebo servera IMAP → doména servera, ktorý pripisuje overenie
_METODA = re.compile(r"^\s*([a-z0-9-]+)\s*(?:/\s*\d+\s*)?=\s*([a-z]+)", re.I)
_VLASTNOST = re.compile(r"\b([a-z0-9-]+\.[a-z0-9_-]+)\s*=\s*(\"[^\"]*\"|[^\s;]+)", re.I)
_MENO_SERVERA = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,118}[a-z0-9])?$")


def _bez_komentarov(s):
    """Text hlavičky bez komentárov v zátvorkách (aj vnorených); jeden prechod."""
    von, hlbka = [], 0
    for z in s:
        if z == "(":
            hlbka += 1
        elif z == ")":
            hlbka = max(0, hlbka - 1)
        elif not hlbka:
            von.append(z)
    return "".join(von)


def _domena(v):
    """Hodnota vlastnosti (doména, adresa alebo @doména) → doména malými písmenami."""
    return str(v or "").strip().strip('"').rsplit("@", 1)[-1].strip().strip(".").lower()


def zarovnane(a, b):
    """Tá istá doména alebo jedna je poddoménou druhej."""
    a, b = _domena(a), _domena(b)
    return bool(a and b and "." in a and "." in b and (a == b or a.endswith("." + b) or b.endswith("." + a)))


def rozbor(hodnota):
    """Text jednej hlavičky Authentication-Results → (authserv-id, [(metóda, výsledok, {vlastnosť: hodnota})])."""
    casti = _bez_komentarov(" ".join(str(hodnota or "")[:HLAVICKA_MAX].split())).split(";")
    server = (casti[0].split() or [""])[0].strip().strip(".").lower()[:SERVER_MAX]
    vysledky = []
    for c in casti[1:]:
        m = _METODA.match(c)
        if m:
            vysledky.append((m.group(1).lower(), m.group(2).lower(),
                             {k.lower(): v.strip('"') for k, v in _VLASTNOST.findall(c[m.end():])}))
    return (server if _MENO_SERVERA.match(server) else ""), vysledky


def vysledok_pre(vysledky, domena):
    """Výsledky metód z rozbor() + doména z From → PASS | FAIL (pravidlo bod 2)."""
    d = _domena(domena)
    if not d:
        return FAIL
    for metoda, vysl, vl in vysledky:
        if vysl != "pass":
            continue
        if metoda == "dmarc" and (not vl.get("header.from") or zarovnane(vl["header.from"], d)):
            return PASS
        if metoda == "dkim" and (zarovnane(vl.get("header.d"), d) or zarovnane(vl.get("header.i"), d)):
            return PASS
        if metoda == "spf" and zarovnane(vl.get("smtp.mailfrom"), d):
            return PASS
    return FAIL


def z_hlaviciek(msg, domena):
    """email.message.Message + doména z From → (PASS | FAIL | CHYBA, authserv-id). Číta sa len najvrchnejšia hlavička."""
    vsetky = msg.get_all(HLAVICKA) or []
    if not vsetky:
        return CHYBA, ""
    server, vysledky = rozbor(vsetky[0])
    return vysledok_pre(vysledky, domena), server


def oznac(conn, e):
    """Po uložení stiahnutej správy (pipeline/sync.py): zapíše výsledok overenia. Prvý zápis platí – neskoršia kópia tej istej správy
    (iná schránka, správa s rovnakým Message-ID) ho neprepíše. Bez commitu – commit robí volajúci spolu so správou."""
    if e.get("overenie") not in (PASS, FAIL, CHYBA):
        return
    try:
        conn.execute("UPDATE emails SET overenie=?, overenie_server=? WHERE user_id=? AND id=? AND overenie IS NULL",
                     (e["overenie"], str(e.get("overenie_server") or "")[:SERVER_MAX], e.get("user_id", 1), e["id"]))
    except sqlite3.OperationalError:   # stĺpce ešte nie sú (databáza pred migráciou) – výsledok sa nezapíše, nič iné sa nemení
        pass


def rezim(conn):
    """Platná hodnota nastavenia; neznáma hodnota = `zaznam` (nič neblokuje a nález je vidno v denníku)."""
    v = str(db.get_setting(conn, KEY, 1) or "").strip().lower()
    return v if v in REZIMY else ZAZNAM


def nastav(admin_id, hodnota, actor="ui"):
    """→ {ok, stara, nova} | {ok: False, error}. Zapisuje do nastavení správcu (user 1) a do záznamu; oprávnenie overuje volajúci."""
    from src.modules import audit
    nova = str(hodnota or "").strip().lower()
    if nova not in REZIMY:
        return {"ok": False, "error": Tx("neplatná hodnota – povolené: ") + ", ".join(REZIMY)}
    conn = db.get_conn()
    try:
        stara = rezim(conn)
        db.set_settings(conn, {KEY: nova}, 1)
        audit.log(conn, int(admin_id), actor, AUDIT_ZMENA, KEY, None, ok=True, detail=f"{stara} → {nova}")
        conn.commit()
        return {"ok": True, "stara": stara, "nova": nova}
    finally:
        conn.close()


def _hlavna(meno):
    """Posledné dve časti mena servera alebo domény (zoznam verejných prípon služba nemá)."""
    casti = [c for c in _domena(meno).split(".") if c]
    return ".".join(casti[-2:]) if len(casti) >= 2 else ""


def _ucet(conn, user_id, account_id):
    try:
        return db.get_account(conn, account_id, int(user_id))
    except Exception:   # noqa: BLE001 – bez účtu sa server posúdi len podľa zoznamu správcu
        return None


def doveryhodny_server(conn, user_id, account_id, server):
    """Pravidlo bod 4: pripísal hlavičku poštový server schránky? Zoznam správcu má prednosť pred odhadom podľa účtu."""
    s = _domena(server)
    if not s:
        return False
    zoznam = [_domena(x) for x in str(db.get_setting(conn, KEY_SERVER, 1) or "").split(",") if _domena(x)]
    if zoznam:
        return any(s == z or s.endswith("." + z) for z in zoznam)
    a = _ucet(conn, user_id, account_id)
    if not a:
        return False
    moje = {_hlavna(((a.get("imap") or {}).get("host")) or ""), _hlavna((a.get("email") or "").rsplit("@", 1)[-1])} - {""}
    return _hlavna(s) in (moje | {ZNAMI_POSKYTOVATELIA[m] for m in moje if m in ZNAMI_POSKYTOVATELIA})


def _riadok(conn, user_id, email_id):
    try:
        return conn.execute("SELECT account_id, domain, overenie, overenie_server FROM emails WHERE user_id=? AND id=?",
                            (int(user_id), email_id)).fetchone()
    except sqlite3.OperationalError:
        return None


def stav_mailu(conn, user_id, email_id):
    """{vysledok: PASS | FAIL | CHYBA | None, dovod}. None = správa nemá výsledok (stiahnutá pred zavedením, databáza bez stĺpcov)."""
    r = _riadok(conn, user_id, email_id)
    if not r or r["overenie"] not in (PASS, FAIL, CHYBA):
        return {"vysledok": None, "dovod": ""}
    if r["overenie"] == CHYBA:
        return {"vysledok": CHYBA, "dovod": Txi("hlavička s výsledkom overenia pri správe chýba")}
    if not doveryhodny_server(conn, user_id, r["account_id"], r["overenie_server"]):
        return {"vysledok": CHYBA, "dovod": Txi("server overenia nie je dôveryhodný ({1})", **{"1": r["overenie_server"] or "–"})}
    if r["overenie"] == FAIL:
        return {"vysledok": FAIL, "dovod": Txi("overenie odosielateľa neprešlo (SPF, DKIM ani DMARC pre doménu odosielateľa)")}
    return {"vysledok": PASS, "dovod": ""}


def posud(conn, user_id, case_id, email_ids, ucel):
    """Režim Auto (ucel „auto“) a automat recenzií („recenzie“): smie služba na tieto e-maily odpovedať sama?
    → None = áno (alebo nastavenie nevynucuje) | text dôvodu = nie, eskalácia správcovi. Rozhoduje najhorší výsledok z daných správ.
    Pri `zaznam` vždy None; správa bez `pass` sa zapíše do denníka (bez obsahu – len doména odosielateľa a výsledok)."""
    from src.modules import audit
    r = rezim(conn)
    if r == VYPNUTE:
        return None
    zle = None
    for mid in [i for i in (email_ids or ()) if i]:
        s = stav_mailu(conn, user_id, mid)
        if s["vysledok"] in (FAIL, CHYBA) and (zle is None or s["vysledok"] == FAIL):
            zle = {**s, "id": mid}
    if not zle:
        return None
    riadok = _riadok(conn, user_id, zle["id"])
    audit.log(conn, int(user_id), "system", AUDIT, case_id, riadok["account_id"] if riadok else None, ok=(r != VYNUCOVAT),
              detail=f"rezim={r} ucel={ucel} vysledok={zle['vysledok']} domena={(riadok['domain'] if riadok else '') or '-'} "
                     f"server={(riadok['overenie_server'] if riadok else '') or '-'} blokovalo_by={int(r == ZAZNAM)}")
    if r != VYNUCOVAT:
        return None
    return Txi("odosielateľ e-mailu nie je overený ({1}: {2})", **{"1": zle["vysledok"], "2": zle["dovod"]})


def pre_obrazovku(conn, user_id, email_id):
    """Značka pri odosielateľovi v detaile správy: PASS | FAIL | CHYBA; None = nezobrazovať (vypnuté alebo správa bez výsledku)."""
    try:
        return None if rezim(conn) == VYPNUTE else stav_mailu(conn, user_id, email_id)["vysledok"]
    except Exception:   # noqa: BLE001 – značka nesmie zhodiť detail správy
        return None


def prehlad(conn, dni=7, user_id=None):
    """Počty za posledných `dni` dní (podľa času správy), bez obsahu správ:
    {rezim, dni, spolu{pass, fail, chyba, bez_vysledku}, domeny: [{domena, pass, fail, chyba}], schranky: [{schranka, servery, pass, fail,
    chyba, nedoveryhodny_server}], zasahy: {zaznam: n, vynucovat: n}} – `zasahy` = koľkokrát by režim Auto alebo recenzie boli zastavené."""
    od = int(time.time()) - int(dni) * 86400
    kde, p = ("ts>=?", [od]) if user_id is None else ("ts>=? AND user_id=?", [od, int(user_id)])
    von = {"rezim": rezim(conn), "dni": int(dni), "spolu": {PASS: 0, FAIL: 0, CHYBA: 0, "bez_vysledku": 0}, "domeny": [], "schranky": [],
           "zasahy": {ZAZNAM: 0, VYNUCOVAT: 0}}
    try:
        riadky = conn.execute(f"SELECT user_id, account_id, domain, overenie, overenie_server FROM emails WHERE {kde}", p).fetchall()
    except sqlite3.OperationalError:
        von["chyba"] = Tx("stĺpce overenia v databáze ešte nie sú – vzniknú pri štarte služby (reštart služby)")
        return von
    domeny, schranky = {}, {}
    for r in riadky:
        v = r["overenie"] if r["overenie"] in (PASS, FAIL, CHYBA) else "bez_vysledku"
        von["spolu"][v] += 1
        if v == "bez_vysledku":
            continue
        d = domeny.setdefault((r["domain"] or "-").lower(), {PASS: 0, FAIL: 0, CHYBA: 0})
        d[v] += 1
        s = schranky.setdefault(r["account_id"] or "-", {PASS: 0, FAIL: 0, CHYBA: 0, "nedoveryhodny_server": 0, "servery": {}, "uid": r["user_id"]})
        s[v] += 1
        if r["overenie_server"]:
            s["servery"][r["overenie_server"]] = s["servery"].get(r["overenie_server"], 0) + 1
    for ucet, s in schranky.items():
        uid = s.pop("uid")
        s["nedoveryhodny_server"] = sum(n for srv, n in s["servery"].items() if not doveryhodny_server(conn, uid, ucet, srv))
    von["domeny"] = sorted(({"domena": k, **v} for k, v in domeny.items()), key=lambda x: (-(x[FAIL] + x[CHYBA]), -x[PASS], x["domena"]))
    von["schranky"] = sorted(({"schranka": k, **v} for k, v in schranky.items()), key=lambda x: x["schranka"])
    for r in conn.execute("SELECT detail FROM audit_log WHERE action=? AND ts>=?", (AUDIT, od)):
        m = re.search(r"\brezim=(\w+)", str(r["detail"] or ""))
        if m and m.group(1) in von["zasahy"]:
            von["zasahy"][m.group(1)] += 1
    return von
