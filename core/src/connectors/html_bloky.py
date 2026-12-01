"""Odstránenie blokov a komentárov z HTML tela správy jedným prechodom (bezpečnostné opravy – vlna 2, A5, 1. 12. 2026).

Telo je od cudzieho odosielateľa. Pôvodné výrazy v `imap_client._html_to_text` – `<(script|style|head|title).*?</\\1>` a `<!--.*?-->` –
pri neukončenom bloku prehľadali zvyšok textu od každého začiatku znova: čas rástol s druhou mocninou dĺžky (64 kB opakovaného
„<script “ = 1,5 s, 1 MB minúty) a počas toho stálo sťahovanie a triedenie pošty všetkých používateľov.
Výsledok oboch funkcií je znak po znaku rovnaký ako pri pôvodných výrazoch (stráži tests/test_bezp_vlna2_imap.py); vyčlenené mimo
imap_client.py kvôli pravidlu najviac 800 riadkov na súbor."""
import bisect
import re

_BLOK_RE = re.compile(r"(?is)<(script|style|head|title).*?</\1>")
_BLOK_ZAC_RE = re.compile(r"(?i)<(?:script|style|head|title)")


def bez_blokov(text):
    """Nahradí bloky <script|style|head|title … </to isté> medzerou. Začiatok bez ukončenia sa pamätá (`bez_konca`): ukončenie za ním
    neexistuje ani pre žiadny ďalší rovnaký začiatok, takže sa zvyšok textu neprehľadáva znova."""
    out, pos, bez_konca = [], 0, set()
    while True:
        z = _BLOK_ZAC_RE.search(text, pos)
        if not z:
            break
        zac = z.group(0)
        kluc = zac.lower() if zac.isascii() else zac
        m = None if kluc in bez_konca else _BLOK_RE.match(text, z.start())
        if m is None:
            bez_konca.add(kluc)
            out.append(text[pos:z.start() + 1])
            pos = z.start() + 1
            continue
        out.append(text[pos:m.start()])
        out.append(" ")
        pos = m.end()
    out.append(text[pos:])
    return "".join(out)


def bez_komentarov(text):
    """Nahradí komentáre HTML <!-- … --> medzerou; neukončený komentár ostáva (ako pri pôvodnom výraze)."""
    out, pos = [], 0
    while True:
        a = text.find("<!--", pos)
        b = text.find("-->", a + 4) if a >= 0 else -1
        if b < 0:
            break
        out.append(text[pos:a])
        out.append(" ")
        pos = b + 3
    out.append(text[pos:])
    return "".join(out)


# ── A5, druhá časť (1. 12. 2026): zvyšné výrazy nad telom správy ─────────────────────────────────────────────────────────────────────
# Tie isté výsledky ako pôvodné výrazy v imap_client (_html_to_text, _html_link, _tidy_text), čas úmerný dĺžke textu.
_ZNACKA_RE = re.compile(r"(?s)<[^>]+>")
_LI_RE = re.compile(r"(?i)<li\b[^>]*>")
_A_ZAC_RE = re.compile(r"(?i)<a\b")
_A_KON_RE = re.compile(r"(?i)</a>")
_HREF_RE = re.compile(r"(?i)href\s*=\s*[\"']")
_UVODZOVKA_RE = re.compile(r"[\"']")
_STOP_RE = re.compile(r"[{}\n;]")
_SELEKTOR_RE = re.compile(r"[.#*\w]")
_DEKLARACIA_RE = re.compile(r"[\w-]\s*:")


def _po_poslednu_zatvorku(vyraz, nahrada, text):
    """Výraz tvaru `<…[^>]*>` uplatní len po posledný znak „>“. Za ním zhoda byť nemôže a pred ním každý začiatok skončí na najbližšom
    „>“ – pôvodné volanie nad celým textom prehľadávalo koniec bez „>“ od každého „<“ znova."""
    k = text.rfind(">") + 1
    return vyraz.sub(nahrada, text[:k]) + text[k:] if k else text


def bez_znaciek(text):
    """= re.sub(r"(?s)<[^>]+>", " ", text)"""
    return _po_poslednu_zatvorku(_ZNACKA_RE, " ", text)


def polozky_zoznamu(text):
    """= re.sub(r"(?i)<li\\b[^>]*>", "\\n- ", text)"""
    return _po_poslednu_zatvorku(_LI_RE, "\n- ", text)


def _dalsi(zoznam, od):
    """Index prvého prvku zoradeného zoznamu, ktorý je ≥ od (len(zoznam), ak taký nie je)."""
    return bisect.bisect_left(zoznam, od)


def odkazy(text, nahrada):
    """= re.sub(r"(?is)<a\\b[^>]*?href\\s*=\\s*[\\"']([^\\"']*)[\\"'][^>]*>(.*?)</a>", lambda m: nahrada(m.group(1), m.group(2)), text)
    Polohy začiatkov, „href=“, úvodzoviek, „>“ a „</a>“ sa zistia raz; pre každý začiatok sa ďalšia potrebná poloha hľadá v zoradenom
    zozname. Keď za miestom chýba úvodzovka, „>“ alebo „</a>“, chýba aj pre každý ďalší začiatok – hľadanie končí."""
    zac = [m.start() for m in _A_ZAC_RE.finditer(text)]
    gt = [m.start() for m in re.finditer(">", text)] if zac else []
    if not gt:
        return text
    href = [(m.start(), m.end()) for m in _HREF_RE.finditer(text)]
    href_od = [h[0] for h in href]
    uv = [m.start() for m in _UVODZOVKA_RE.finditer(text)]
    kon = [(m.start(), m.end()) for m in _A_KON_RE.finditer(text)]
    kon_od = [k[0] for k in kon]
    out, pos = [], 0
    for p in zac:
        if p < pos:
            continue
        ig = _dalsi(gt, p + 2)
        if ig == len(gt):
            break
        ih = _dalsi(href_od, p + 2)
        if ih == len(href) or href_od[ih] >= gt[ig]:
            continue   # v tejto značke href nie je → na tomto začiatku zhoda nie je
        e = href[ih][1]
        iq = _dalsi(uv, e)
        if iq == len(uv):
            break
        ig2 = _dalsi(gt, uv[iq] + 1)
        if ig2 == len(gt):
            break
        ik = _dalsi(kon_od, gt[ig2] + 1)
        if ik == len(kon):
            break
        out.append(text[pos:p])
        out.append(nahrada(text[e:uv[iq]], text[gt[ig2] + 1:kon[ik][0]]))
        pos = kon[ik][1]
    out.append(text[pos:])
    return "".join(out)


def bez_stylov(s):
    """= re.subn(r"(?s)@media[^{}]*\\{(?:[^{}]*\\{[^{}]*\\})*[^{}]*\\}|[.#*\\w][^{}\\n;]{0,160}\\{[^{}]*?[\\w-]+\\s*:[^{}]*\\}", " ", s) → (text, počet)
    Vypísané štýly sa hľadajú po zložených zátvorkách (ich polohy sa zistia raz):
      • blok @media = „@media“, prvá zátvorka za ním „{“, potom ľubovoľne veľa dvojíc „{ }“ a „}“; výsledok pre danú prvú zátvorku sa pamätá;
      • pravidlo = „{“, za ňou najbližšia zátvorka „}“ a medzi nimi „slovo:“; začiatok = prvý znak selektora najviac 161 znakov pred „{“
        a za posledným znakom { } ; alebo koncom riadka.
    Vyhráva zhoda, ktorá začína skôr – ako pri pôvodnom výraze."""
    if "{" not in s:
        return s, 0
    bp, bt, bpred, pred = [], [], [], -1   # zátvorky: poloha, znak, poloha posledného znaku { } ; \n pred ňou
    for m in _STOP_RE.finditer(s):
        z = m.group()
        if z == "{" or z == "}":
            bp.append(m.start()); bt.append(z); bpred.append(pred)
        pred = m.start()
    nb = len(bp)
    media_koniec, telo_ok, okno = {}, {}, {}

    def media(i):
        """Koniec bloku @media, ktorý začína na i, alebo -1."""
        j = bisect.bisect_left(bp, i + 6)
        if j in media_koniec:
            return media_koniec[j]
        koniec, k = -1, j + 1
        if j < nb and bt[j] == "{":
            while k < nb:
                if bt[k] == "}":
                    koniec = bp[k]
                    break
                if k + 1 < nb and bt[k + 1] == "}":
                    k += 2
                else:
                    break
        media_koniec[j] = koniec
        return koniec

    out, pos, n, mi, kb = [], 0, 0, s.find("@media"), 0
    while True:
        while mi != -1:   # najbližší platný blok @media od pos
            if mi < pos:
                mi = s.find("@media", pos)
            elif media(mi) >= 0:
                break
            else:
                mi = s.find("@media", mi + 1)
        pravidlo = None
        while kb < nb:    # najbližšie platné pravidlo od pos
            b = bp[kb]
            if b > pos and bt[kb] == "{" and kb + 1 < nb and bt[kb + 1] == "}":
                if kb not in telo_ok:
                    telo_ok[kb] = _DEKLARACIA_RE.search(s, b + 1, bp[kb + 1]) is not None
                if telo_ok[kb]:
                    od = max(pos, b - 161, bpred[kb] + 1)
                    if okno.get(kb, (None,))[0] != od:
                        z = _SELEKTOR_RE.search(s, od, b)
                        okno[kb] = (od, z.start() if z else -1)
                    if okno[kb][1] >= 0:
                        pravidlo = (okno[kb][1], bp[kb + 1])
                        break
            kb += 1
        if mi != -1 and (pravidlo is None or mi < pravidlo[0]):
            zaciatok, koniec = mi, media(mi)
        elif pravidlo is not None:
            zaciatok, koniec = pravidlo
        else:
            break
        out.append(s[pos:zaciatok])
        out.append(" ")
        pos, n = koniec + 1, n + 1
    out.append(s[pos:])
    return "".join(out), n


def bez_css_komentarov(s):
    """= re.sub(r"(?s)/\\*.*?\\*/", " ", s)"""
    out, pos = [], 0
    while True:
        a = s.find("/*", pos)
        b = s.find("*/", a + 2) if a >= 0 else -1
        if b < 0:
            break
        out.append(s[pos:a])
        out.append(" ")
        pos = b + 2
    out.append(s[pos:])
    return "".join(out)
