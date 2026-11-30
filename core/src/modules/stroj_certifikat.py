"""Hardvér a systém – platnosť bezpečnostného certifikátu webu (20. 11. 2026, krok 13 plánu v2, časť D doplnok 6).

LEN keď má inštalácia verejnú adresu s https (nastavenie inštalácie "server.public_base"): raz denne sa modul spojí na VLASTNÚ adresu
inštalácie a z certifikátu, ktorý web ponúkne, prečíta dátum konca platnosti. Bez takej adresy sa nič nedeje a riadok sa neukáže.
Je to súčasť denného overenia cez internet: beží len po skene z DENNÉHO ČASOVAČA (zdroj „casovac“), až po uložení skenu, a len pri
zapnutom vypínači "stroj.overenie_verzii" (src/modules/stroj_verzie.py); vypnuté alebo nenastavené = žiadne spojenie.

Čo sa deje pri spojení: nadviaže sa šifrované spojenie na meno a port z vlastnej adresy a hneď sa zavrie – NIČ sa neposiela (žiadna
požiadavka, žiadne údaje). Jediné miesto, ktoré sa spája, je funkcia spoj(). Dôveryhodnosť certifikátu sa neposudzuje (číta sa len
dátum – aj z certifikátu, ktorý už vypršal alebo ho nevydala verejná autorita); súbory certifikátu na disku sa nečítajú.

Výsledok s časom overenia je v súbore certifikat.json v priečinku skenov; ďalší sken ho prečíta (citaj) a vyhodnotenie z dátumu
spraví riadok „Certifikát webu: platí do … (ešte N dní)“. Prah [oranžová, červená] = `certifikat_dni` v PRAHY (src/modules/stroj_stav.py):
do 14 dní oranžová, do 3 dní červená; prepísateľný nastavením inštalácie "stroj.prahy". Červený riadok ide do upozornení ako každý iný.

  nastavenie(local)                 → {host, port, rezim} | None (inštalácia nemá verejnú adresu s https)
  over(local, priecinok, zdroj, …)  spojí sa a zapíše certifikat.json; NIKDY nevyhodí výnimku (spojenie nesmie zhodiť sken)
  citaj(cert, priecinok)            pre zber skenu: nastavenie + posledný výsledok pre tú istú adresu | None
  riadok(sken, prahy, teraz, r, neviem)   riadok skupiny „Služby a časovače“; sken bez údaja (starší, bez adresy) riadok nemá"""
import calendar
import json
import os
import re
import time

from src.modules import stroj_jazyk, stroj_verzie
from src.i18n import Tx, Tx_

KLUC_ADRESA = "server.public_base"
SUBOR = "certifikat.json"
ZDROJ = "casovac"        # spojenie len po skene z denného časovača
PRAH = "certifikat_dni"
PORT = 443               # HARDCODED: port https, keď ho adresa neuvádza
LIMIT_S = 5              # HARDCODED (plán v2, časť B3 – limit na jeden zdroj): najviac sekúnd na spojenie
PLATNOST_DNI = 3         # HARDCODED (plán v2, časť B3): starší výsledok už neplatí
DER_MAX = 64 * 1024      # HARDCODED: väčší certifikát sa nečíta
MENO_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
# HARDCODED: mená vyhradené pre príklady a skúšky (vzor nastavení ich používa) – nie sú adresou inštalácie, nespája sa na ne
VZOROVE_RE = re.compile(r"(^|\.)(example\.(com|org|net)|example|invalid|test|localhost)$")
S, NAZOV = Tx_("Služby a časovače"), Tx_("Certifikát webu")


def _ss():
    from src.modules import stroj_stav   # až pri volaní – stroj_stav tento modul sám dováža
    return stroj_stav


def _cislo(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


def nastavenie(local):
    """Vlastná adresa z nastavení inštalácie. → {host, port, rezim vypínača overenia} | None, keď adresa nie je, nie je https,
    nemá platné meno alebo je to vzorové meno z príkladu nastavení."""
    from urllib.parse import urlsplit
    try:
        u = urlsplit(str((local or {}).get(KLUC_ADRESA) or "").strip())
        schema, host, port = u.scheme.lower(), (u.hostname or "").lower(), u.port or PORT
    except ValueError:
        return None
    if schema != "https" or not MENO_RE.match(host) or VZOROVE_RE.search(host):
        return None
    return {"host": host, "port": port, "rezim": stroj_verzie.nastavenie(local)["rezim"]}


def spoj(host, port, limit):
    """JEDINÉ miesto modulu, ktoré sa spája: šifrované spojenie na vlastnú adresu, prečítanie ponúknutého certifikátu a koniec.
    Nič sa neposiela. → certifikát v tvare DER (bajty)."""
    import socket
    import ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE   # číta sa len dátum – aj z certifikátu, ktorý už vypršal
    with socket.create_connection((host, port), timeout=limit) as s:
        with ctx.wrap_socket(s, server_hostname=host) as t:
            return t.getpeercert(binary_form=True)


def _prvok(d, i):
    """Jeden prvok zápisu DER od pozície i. → (značka, začiatok obsahu, koniec obsahu)."""
    znacka, n = d[i], d[i + 1]
    i += 2
    if n & 0x80:
        k = n & 0x7F
        if not 1 <= k <= 4:
            raise ValueError(Tx_("dĺžka"))
        n, i = int.from_bytes(d[i:i + k], "big"), i + k
    if i + n > len(d):
        raise ValueError(Tx_("koniec"))
    return znacka, i, i + n


def koniec_platnosti(der):
    """Dátum konca platnosti (pole notAfter) z certifikátu v tvare DER. → čas v sekundách; ValueError pri inom tvare."""
    if not isinstance(der, (bytes, bytearray)) or not 0 < len(der) <= DER_MAX:
        raise ValueError(Tx_("certifikát"))
    try:
        _z, a, _b = _prvok(der, 0)              # certifikát
        _z, i, _b = _prvok(der, a)              # jeho podpísaná časť
        z, _a, b = _prvok(der, i)
        if z == 0xA0:                           # verzia (nepovinná)
            i = b
        for _ in range(3):                      # poradové číslo, spôsob podpisu, vydavateľ
            _z, _a, i = _prvok(der, i)
        z, a, _b = _prvok(der, i)               # platnosť: od, do
        _z, _a, b = _prvok(der, a)
        z, a, b = _prvok(der, b)
        text = bytes(der[a:b]).decode("ascii")
    except (IndexError, UnicodeDecodeError):
        raise ValueError(Tx_("tvar")) from None
    m = re.match(r"^(\d{2}|\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})Z$", text)
    if not m or (z, len(m.group(1))) not in ((0x17, 2), (0x18, 4)):
        raise ValueError(Tx_("dátum"))
    rok = int(m.group(1))
    if z == 0x17:                               # dvojciferný rok: 50–99 = 19xx, inak 20xx
        rok += 1900 if rok >= 50 else 2000
    cas = (rok,) + tuple(int(x) for x in m.groups()[1:])
    ts = calendar.timegm(cas + (0, 0, 0))
    if time.gmtime(ts)[:6] != cas:
        raise ValueError(Tx_("dátum"))
    return int(ts)


def _dovod(e):
    import ssl
    if isinstance(e, TimeoutError):
        return Tx_("web na vlastnej adrese neodpovedal do %d s") % LIMIT_S
    if isinstance(e, ssl.SSLError):
        return Tx_("web na vlastnej adrese neponúkol šifrované spojenie s certifikátom")
    if isinstance(e, OSError):                  # meno sa nedá preložiť, odmietnuté spojenie, bez siete
        return Tx_("na vlastnú adresu sa nepodarilo spojiť")
    if isinstance(e, ValueError):
        return Tx_("certifikát nemá očakávaný tvar")
    return Tx_("overenie zlyhalo (%s)") % e.__class__.__name__


def _over(local, priecinok, zdroj, teraz, spoj_fn):
    if zdroj != ZDROJ:
        return {"overene": 0, "dovod": Tx_("sken nespustil denný časovač")}
    n = nastavenie(local)
    if n is None:
        return {"overene": 0, "dovod": Tx_("inštalácia nemá verejnú adresu s https")}
    if n["rezim"] != "zapnute":
        return {"overene": 0, "dovod": stroj_verzie.DOVOD_REZIMU[n["rezim"]]}
    if not priecinok or not os.path.isdir(priecinok):
        return {"overene": 0, "dovod": Tx_("sken nie je nastavený")}
    zac = time.monotonic()
    try:
        v = {"ok": True, "plati_do_ts": koniec_platnosti(stroj_verzie._s_limitom(lambda: spoj_fn(n["host"], n["port"], LIMIT_S), LIMIT_S))}
    except Exception as e:   # noqa: BLE001 – zlyhanie spojenia je len veta na obrazovke
        v = {"ok": False, "dovod": _dovod(e)}
    teraz = time.time() if teraz is None else teraz
    cas, ss = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(teraz)), _ss()
    ss._zapis(os.path.join(priecinok, SUBOR), json.dumps(dict(v, cas=cas, cas_ts=int(teraz), host=n["host"], port=n["port"], trvanie_s=round(time.monotonic() - zac, 2)),
                                                         ensure_ascii=False, indent=1))
    ss._log(priecinok, "%s certifikat overeny=%d%s" % (cas, 1 if v["ok"] else 0, "" if v["ok"] else " dovod=" + v["dovod"]))
    return {"overene": 1 if v["ok"] else 0, "dovod": v.get("dovod") or ""}


def over(local, priecinok, zdroj, teraz=None, spoj=None):
    """Po skene z časovača: dátum konca platnosti certifikátu vlastného webu → certifikat.json. `spoj(host, port, limit)` → bajty DER
    nahrádza spojenie v testoch. → {overene: 0 | 1, dovod}. Nikdy nevyhodí výnimku."""
    try:
        return _over(local, priecinok, zdroj, teraz, spoj or globals()["spoj"])
    except Exception as e:   # noqa: BLE001 – overenie je doplnok skenu; sken ostáva platný
        return {"overene": 0, "dovod": Tx_("overenie zlyhalo (%s: %s)") % (e.__class__.__name__, str(e)[:120])}


def citaj(cert, priecinok):
    """Pre zber skenu: `cert` = nastavenie(local) | None. → {host, port, rezim, vysledok: posledný výsledok pre tú istú adresu | None}
    | None bez verejnej adresy. Len číta súbor v priečinku skenov; nikam sa nespája; nikdy nevyhodí výnimku."""
    if not isinstance(cert, dict) or not cert.get("host"):
        return None
    o = {"host": cert["host"], "port": cert.get("port") or PORT, "rezim": cert.get("rezim") or "nenastavene", "vysledok": None}
    try:
        d = _ss()._json(os.path.join(priecinok, SUBOR)) if priecinok else None
        if isinstance(d, dict) and (d.get("host"), d.get("port")) == (o["host"], o["port"]) and _cislo(d.get("cas_ts")):
            o["vysledok"] = {"ok": d.get("ok") is True and _cislo(d.get("plati_do_ts")) is not None, "plati_do_ts": _cislo(d.get("plati_do_ts")),
                             "dovod": str(d.get("dovod") or "")[:160], "cas_ts": int(d["cas_ts"])}
    except Exception:   # noqa: BLE001 – nečitateľný výsledok = „overenie zatiaľ neprebehlo“
        pass
    return o


def riadok(sken, prahy, teraz, r, neviem):
    """Riadok „Certifikát webu“. Sken bez tohto údaja (starší sken, inštalácia bez verejnej adresy s https) riadok nemá."""
    c = sken.get("certifikat")
    if not isinstance(c, dict):
        return
    from src.modules import stroj_ukony
    v, adresa = c.get("vysledok"), "%s%s" % (c.get("host"), "" if c.get("port") in (None, PORT) else ":%s" % c.get("port"))
    kedy = stroj_ukony.datum(v["cas_ts"], True) if isinstance(v, dict) and _cislo(v.get("cas_ts")) else ""
    if c.get("rezim") != "zapnute":
        dovod = Tx("certifikát sa overuje spojením na vlastnú adresu v rámci denného overenia cez internet a %s (kľúč \"%s\")") % (
            stroj_jazyk.ulozeny(stroj_verzie.DOVOD_REZIMU.get(c.get("rezim"), Tx("overenie nie je nastavené"))), stroj_verzie.KLUC)
    elif not kedy:
        dovod = Tx("overenie zatiaľ neprebehlo – beží raz denne po dennom skene (výsledok ukáže až ďalší sken)")
    elif teraz - v["cas_ts"] > PLATNOST_DNI * 86400:
        dovod = Tx("posledné overenie %s je staršie než %d dni") % (kedy, PLATNOST_DNI)
    elif not v.get("ok"):
        dovod = Tx("overenie %s sa nepodarilo: %s") % (kedy, stroj_jazyk.ulozeny(v.get("dovod")) or Tx("dôvod nie je známy"))
    else:
        ss = _ss()
        st, hodnota = stroj_ukony._platnost(v["plati_do_ts"], teraz, (prahy or {}).get(PRAH) or list(ss.PRAHY[PRAH][1]))
        return r(S, Tx(NAZOV), hodnota, st, {"ok": Tx("Certifikát je platný."), "pozor": Tx("Certifikát čoskoro vyprší – skontroluj, či sa obnovuje sám, inak ho obnov."),
                                          "zle": Tx("Certifikát vyprší o chvíľu alebo už vypršal – prehliadače potom web odmietnu otvoriť.")}[st]
                 + Tx(" Dátum je z certifikátu, ktorý web ponúka na adrese %s (zistené %s spojením na vlastnú adresu; nič sa pri tom neposiela).") % (adresa, kedy))
    neviem(S, Tx(NAZOV), "certifikat", dovod)
