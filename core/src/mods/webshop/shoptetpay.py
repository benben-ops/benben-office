"""Shoptet Pay – čisté funkcie (bez DB, bez siete) pre akcie `webshop.platba` a `webshop.vypis` (10. 11. 2026, fáza P1 plánu
plans/plan-automatizacia-platby-shoptetpay-v1-2026-11-10.md §2 a v2 §2.1). Manifest modulu ich len volá (handlery = kroky + DB + IMAP).

  parse_platba_mail(subject, body)   „Úspešná platba za objednávku č. <číslo> v obchode <web>“ + telo „vo výške <suma> EUR“ (bodka aj čiarka)
                                     → {cislo, web, suma} alebo None (predmet nesedí); suma None, ak v tele chýba.
  parse_vypis_pdf_text(text)         text z `pdftotext -layout` výpisu kartových transakcií → {cislo_vypisu, den (Vyúčtovanie za obdobie),
                                     datum_vypisu, prichadzajuce, poplatky_zmluvne, poplatky_shoptetpay, vyplatene, transakcie[], poplatky_riadky[]}.
                                     Stĺpec Protistrana (karta), IBAN a párovacie číslo sa NEPARSUJÚ (nikdy nejdú do JSON ani logov).
  parse_vypis_xml(data)              XML príloha výpisu (report/firmHeader, merchants/merchant/…/transaction, shoptetPayFees, firmSummary).
                                     XML NEMÁ číslo výpisu z PDF (statementOrder = poradie výpisu, payoutReference ≠ číslo výpisu) → identita výpisu
                                     (dedup) je vždy z PDF; XML dopĺňa presné sumy a časy transakcií, ak je priložené.
  zluc_vypis(pdf, xml, den_predmet)  spojenie oboch zdrojov do 1 záznamu pre vypisy.json + kontrola súčtov (→ pole `kontrola`).
  obchod_podla_webu(cfg, web)        weby_obchodov (doména bez www, aj subdoména) → id obchodu | None
  obchod_podla_cisla(cfg, cislo)     rady_objednavok: kľúč „RRRR000“ = ľubovoľný rok + rad 000 (example-shop), „RRRR900“ (example-store);
                                     alebo doslovný prefix („2026000“). Najdlhšia zhoda vyhráva. None = rad bez obchodu.
  cesta_objednavok(cfg, obchod_id)   <projekt_dir>/data/obchody.json → objednavky.export_dir (inak data_dir/objednavky) → predbezne-z-mailov.json
  doplnit_zaznam(path, cislo, pole, hodnota, novy, uz=None)
                                     zlúčenie do predbezne-z-mailov.json: existujúce polia sa NIKDY neprepisujú, len sa doplní `pole`
                                     (platba | vyuctovanie); záznam bez objednávky sa vytvorí z `novy`; `uz(existujuca_hodnota)` = True →
                                     „už zapísané“. Zápis atomicky (tmp + os.replace). → stav: doplnene | nove | uz | ine
  zapis_json_atomicky(path, obj)     tmp súbor v tom istom adresári + os.replace.
"""
import datetime as dt
import json
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
from src.i18n import Txi, Tx_

TZ = ZoneInfo("Europe/Bratislava")
PLATBA_SUBJ_RE = re.compile(r"Úspešná platba za objednávku č\.\s*(\d{6,})\s+v obchode\s+([\w.-]+)", re.I)
PLATBA_SUMA_RE = re.compile(r"vo výške\s+([\d\s\xa0]*\d(?:[.,]\d{1,2})?)\s*EUR", re.I)
VYPIS_SUBJ_DEN_RE = re.compile(r"zo dňa\s+(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})", re.I)
_DATUM = r"(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})"
_SUMA = r"(-?\d{1,3}(?:[ \xa0]\d{3})*(?:,\d{2})?)\s*€"
PDF_CISLO_RE = re.compile(r"Číslo výpisu\s+(\d+)")
PDF_OBDOBIE_RE = re.compile(r"Vyúčtovanie za obdobie\s+" + _DATUM)
PDF_DATUM_RE = re.compile(r"Dátum výpisu\s+" + _DATUM)
PDF_SUHRN = {
    "prichadzajuce": re.compile(r"Prichádzajúce platby celkom\s+" + _SUMA),
    "poplatky_zmluvne": re.compile(r"Zmluvné poplatky\s+" + _SUMA),
    "vyplatene": re.compile(r"Celkom vyplatené\s+" + _SUMA),
}
# riadok tabuľky Transakcie: deň transakcie, deň vyúčtovania, [číslo objednávky], Credit|Debit, typ, hrubá €, poplatok €, netto € [, protistrana – ignorovaná]
PDF_RIADOK_RE = re.compile(r"^\s*" + _DATUM + r"\s+" + _DATUM + r"\s+(?:(\d{6,})\s+)?(Credit|Debit)\s+(.*?)\s+" + _SUMA + r"\s+" + _SUMA + r"\s+" + _SUMA, re.M)
TOLERANCIA = 0.01


def _num(s):
    return round(float(re.sub(r"[\s\xa0]", "", str(s)).replace(",", ".")), 2)


def _iso(d, m, y):
    return dt.date(int(y), int(m), int(d)).isoformat()


# ── potvrdenie platby ─────────────────────────────────────────────────────────
def parse_platba_mail(subject, body):
    m = PLATBA_SUBJ_RE.search(subject or "")
    if not m:
        return None
    s = PLATBA_SUMA_RE.search(body or "")
    return {"cislo": m.group(1), "web": m.group(2).lower().strip("."), "suma": _num(s.group(1)) if s else None}


def den_z_predmetu_vypisu(subject):
    m = VYPIS_SUBJ_DEN_RE.search(subject or "")
    return _iso(m.group(1), m.group(2), m.group(3)) if m else None


# ── výpis: PDF text ───────────────────────────────────────────────────────────
def parse_vypis_pdf_text(text):
    t = text or ""
    out = {"zdroj": "pdf", "cislo_vypisu": None, "den": None, "datum_vypisu": None, "prichadzajuce": None, "poplatky_zmluvne": None,
           "poplatky_shoptetpay": 0.0, "vyplatene": None, "transakcie": [], "poplatky_riadky": []}
    m = PDF_CISLO_RE.search(t)
    if m:
        out["cislo_vypisu"] = m.group(1)
    m = PDF_OBDOBIE_RE.search(t)
    if m:
        out["den"] = _iso(*m.groups())
    m = PDF_DATUM_RE.search(t)
    if m:
        out["datum_vypisu"] = _iso(*m.groups())
    for k, rx in PDF_SUHRN.items():
        m = rx.search(t)
        if m:
            out[k] = _num(m.group(1))
    for m in PDF_RIADOK_RE.finditer(t):
        d1, m1, y1, d2, m2, y2, cislo, kat, typ, hruba, popl, netto = m.groups()
        r = {"den": _iso(d1, m1, y1), "den_vyuctovania": _iso(d2, m2, y2), "kategoria": kat, "typ": re.sub(r"\s+", " ", typ).strip(),
             "hruba": _num(hruba), "poplatok": _num(popl), "netto": _num(netto)}
        if cislo:
            r["cislo_objednavky"] = cislo
            out["transakcie"].append(r)
        else:
            out["poplatky_riadky"].append(r)
    out["poplatky_shoptetpay"] = round(sum(r["hruba"] for r in out["poplatky_riadky"]), 2)
    return out


# ── výpis: XML ────────────────────────────────────────────────────────────────
def _xt(el, path, default=None):
    x = el.find(path) if el is not None else None
    return (x.text or "").strip() if x is not None and x.text is not None else default


def _xnum(el, path):
    v = _xt(el, path)
    try:
        return round(float(v), 2) if v not in (None, "") else None
    except ValueError:
        return None


def _xden(iso_dt):
    if not iso_dt:
        return None
    try:
        d = dt.datetime.fromisoformat(iso_dt.replace("Z", "+00:00"))
        return (d.astimezone(TZ) if d.tzinfo else d).date().isoformat()
    except ValueError:
        return iso_dt[:10]


def parse_vypis_xml(data):
    root = ET.fromstring(data)
    fh = root.find("firmHeader")
    fs = root.find("firmSummary")
    out = {"zdroj": "xml", "statement_date": _xt(fh, "statementDate"), "statement_order": _xt(fh, "statementOrder"), "payout_date": _xt(fh, "payoutDate"),
           "mena": _xt(fh, "currency"), "payout_reference": _xt(fs, "payoutReference"),
           "prichadzajuce": _xnum(fs, "grossAmount"), "poplatky_transakcii": _xnum(fs, "overallFee"), "poplatky_shoptetpay": _xnum(fs, "shoptetPayFees") or 0.0,
           "vyplatene": _xnum(fs, "paidOut"), "obchodnici": [], "transakcie": [], "poplatky_riadky": []}
    for mer in root.findall("merchants/merchant"):
        name = _xt(mer, "merchantHeader/merchantName")
        out["obchodnici"].append(name)
        for tr in mer.findall(".//transaction"):
            out["transakcie"].append({"cislo_objednavky": _xt(tr, "variableSymbol"), "den": _xden(_xt(tr, "dateTime")), "obchodnik": name,
                                      "typ": _xt(tr, "transactionType"), "kategoria": (_xt(tr, "transactionCategory") or "").capitalize(),
                                      "hruba": _xnum(tr, "grossAmount"), "poplatok": _xnum(tr, "overallFee"), "netto": _xnum(tr, "nettoAmount")})
    for f in root.findall("shoptetPayFees/shoptetPayFee"):
        out["poplatky_riadky"].append({"den": _xden(_xt(f, "dateTime")), "typ": Tx_("Shoptet Pay poplatky"), "hruba": _xnum(f, "amount")})
    fee_tx = out["poplatky_transakcii"] or 0.0
    out["poplatky_zmluvne"] = round(-fee_tx + (out["poplatky_shoptetpay"] or 0.0), 2) if out["poplatky_transakcii"] is not None else None
    return out


# ── zlúčenie PDF + XML + kontrola ─────────────────────────────────────────────
def zluc_vypis(pdf, xml, den_predmet=None):
    """1 záznam výpisu. Identita (cislo_vypisu, den) z PDF; bez PDF = `xml-<statementDate>-<statementOrder>`. Transakcie z XML, ak je
    (presné sumy, čas v Europe/Bratislava), inak z PDF. kontrola = "ok" alebo text rozdielov (handler → status warn)."""
    if not pdf and not xml:
        raise ValueError(Txi("výpis bez PDF aj XML"))
    src = pdf or {}
    cislo = src.get("cislo_vypisu") or (f"xml-{xml['statement_date']}-{xml['statement_order']}" if xml else None)
    den = den_predmet or src.get("den") or (xml or {}).get("statement_date")
    tx_src = xml if (xml and xml.get("transakcie")) else src
    transakcie = [{"cislo_objednavky": t.get("cislo_objednavky"), "den": t.get("den"), "hruba": t.get("hruba"), "poplatok": t.get("poplatok"),
                   "netto": t.get("netto"), "kategoria": t.get("kategoria"), "typ": t.get("typ")} for t in (tx_src.get("transakcie") or []) if t.get("cislo_objednavky")]
    prich = src.get("prichadzajuce") if src.get("prichadzajuce") is not None else (xml or {}).get("prichadzajuce")
    zml = src.get("poplatky_zmluvne") if src.get("poplatky_zmluvne") is not None else (xml or {}).get("poplatky_zmluvne")
    spf = src.get("poplatky_shoptetpay") if pdf else (xml or {}).get("poplatky_shoptetpay")
    vypl = src.get("vyplatene") if src.get("vyplatene") is not None else (xml or {}).get("vyplatene")
    problemy = []
    credit = round(sum(t["hruba"] or 0 for t in transakcie if (t.get("kategoria") or "").lower() == "credit"), 2)
    if prich is None:
        problemy.append(Txi("chýba „Prichádzajúce platby celkom“"))
    elif abs(credit - prich) > TOLERANCIA:
        problemy.append(Txi("súčet Credit riadkov {credit} ≠ prichádzajúce {prich}", credit=format(credit, ".2f"), prich=format(prich, ".2f")))
    if None not in (prich, zml, vypl) and abs(round(prich + zml, 2) - vypl) > TOLERANCIA:
        problemy.append(Txi("prichádzajúce {prich} + poplatky {zml} ≠ vyplatené {vypl}", prich=format(prich, ".2f"), zml=format(zml, ".2f"), vypl=format(vypl, ".2f")))
    if pdf and xml:
        for k in ("prichadzajuce", "vyplatene"):
            a, b = pdf.get(k), xml.get(k)
            if a is not None and b is not None and abs(a - b) > TOLERANCIA:
                problemy.append(f"PDF {k} {a:.2f} ≠ XML {b:.2f}")
        if len(pdf.get("transakcie") or []) != len(xml.get("transakcie") or []):
            problemy.append(Txi("PDF {1} transakcií ≠ XML {2}", **{"1": len(pdf.get('transakcie') or []), "2": len(xml.get('transakcie') or [])}))
    if not cislo:
        problemy.append(Txi("chýba číslo výpisu"))
    return {"cislo_vypisu": cislo, "den": den, "datum_vypisu": src.get("datum_vypisu") or (xml or {}).get("statement_date"),
            "prichadzajuce": prich, "poplatky_zmluvne": zml, "poplatky_shoptetpay": spf, "vyplatene": vypl,
            "pocet_transakcii": len(transakcie), "transakcie": transakcie, "zdroj_parsovania": "+".join(k for k, v in (("pdf", pdf), ("xml", xml)) if v),
            "kontrola": "ok" if not problemy else "; ".join(problemy)}


# ── obchody ───────────────────────────────────────────────────────────────────
def obchod_podla_webu(cfg, web):
    if not web:
        return None
    w = str(web).lower().strip().rstrip("/.")
    if w.startswith("www."):
        w = w[4:]
    for dom, sid in (cfg.get("weby_obchodov") or {}).items():
        d = dom.lower()
        if w == d or w.endswith("." + d):
            return sid
    return None


def obchod_podla_cisla(cfg, cislo):
    c = str(cislo or "")
    best = None
    for key, sid in (cfg.get("rady_objednavok") or {}).items():
        k = str(key)
        if k.startswith("RRRR"):
            ok = len(c) >= 4 and c[:4].isdigit() and c[4:].startswith(k[4:])
        else:
            ok = c.startswith(k)
        if ok and (best is None or len(k) > len(best[0])):
            best = (k, sid)
    return best[1] if best else None


def cesta_objednavok(cfg, obchod_id):
    reg = os.path.join(cfg["projekt_dir"], "data", "obchody.json")
    if not os.path.isfile(reg):
        raise FileNotFoundError(Txi("register obchodov chýba: {reg}", reg=reg))
    with open(reg, encoding="utf-8") as f:
        shop = (json.load(f).get("obchody") or {}).get(obchod_id)
    if not shop:
        raise ValueError(Txi("obchod '{obchod_id}' nie je v registri obchodov", obchod_id=obchod_id))
    d = (shop.get("objednavky") or {}).get("export_dir") or (os.path.join(shop["data_dir"], "objednavky") if shop.get("data_dir") else None)
    if not d:
        raise ValueError(Txi("obchod '{obchod_id}': chýba objednavky.export_dir aj data_dir", obchod_id=obchod_id))
    return os.path.join(cfg["projekt_dir"], d, "predbezne-z-mailov.json")


# ── predbezne-z-mailov.json – zlúčenie bez prepisu ────────────────────────────
def zapis_json_atomicky(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False, indent=1))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def nacitaj_objednavky(path, zdroj_popis=None):
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            j = json.load(f)
        if not isinstance(j, dict):
            raise ValueError(Txi("{path}: neočakávaný tvar JSON (nie objekt)", path=path))
        j.setdefault("objednavky", [])
        return j
    return {"vygenerovane": dt.datetime.now().isoformat(timespec="minutes"), "od": (dt.date.today() - dt.timedelta(days=60)).isoformat(),
            "zdroj": zdroj_popis or Tx_("Shoptet Pay maily (office.local pošta, len čítanie)"), "objednavky": []}


def doplnit_zaznam(path, cislo, pole, hodnota, novy, uz=None):
    j = nacitaj_objednavky(path)
    objs = [o for o in j["objednavky"] if isinstance(o, dict)]
    rec = next((o for o in objs if str(o.get("cislo")) == str(cislo)), None)
    if rec is not None:
        if pole in rec and rec[pole] not in (None, {}):
            return ("uz" if (uz is None or uz(rec[pole])) else "ine"), rec
        rec[pole] = hodnota
        stav = "doplnene"
    else:
        rec = dict(novy)
        rec[pole] = hodnota
        objs.append(rec)
        stav = "nove"
    j["objednavky"] = sorted(objs, key=lambda x: (x.get("den") or "", str(x.get("cislo") or "")))
    zapis_json_atomicky(path, j)
    return stav, rec
