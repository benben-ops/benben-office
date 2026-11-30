#!/usr/bin/env python3
"""i18n_kontrola.py – kontrola prevodu textov programu do prekladovej funkcie (jazyková vrstva, krok 0). Len štandardná knižnica.

  (a) každý text obalený prekladovou funkciou – Tx(), Txn(), Txi(), Tx_() v službe; Tx(), Txn() a data-i18n na obrazovke –
      má preklad v slovníku src/i18n/en/ (obrazovka v oblastiach ui_*, služba v ostatných). Text, ktorý má v rôznych oblastiach
      rôzne anglické znenie, musí niesť meno oblasti: Tx('Prihlásenie', null, 'ui_…') / Tx("…", _kontext="sluzba_…").
  (b) v súbore zapísanom ako prevedený (i18n/prevedene.json) nie je žiadny text z registra mimo prekladovej funkcie
      – okrem textov, ktoré sa neprekladajú; tie naopak obalené byť nesmú.
  (c) slovník je aktuálny voči registru (to isté ako scripts/i18n_slovnik.py --kontrola).
  (d) každé zástupné miesto ${meno} v texte Tx()/Txn() na obrazovke vie vrstva dosadiť: v mene nie je zložená zátvorka
      (vrstva hľadá ${…} bez zložených zátvoriek – ${(a||{}).b} by sa ukázalo aj s výrazom) a meno je kľúčom v objekte hodnôt
      toho istého volania (okrúhla zátvorka v mene je v poriadku len vtedy, keď kľúč sedí znak po znaku: {'esc(x)': esc(x)}).
Časti (b) a (c) potrebujú register (i18n/ a scripts/i18n_lib/). V kópii bez registra (produkt) sa preskočia a beží len (a).

Použitie:  python3 scripts/i18n_kontrola.py [--koren PRIEČINOK]      kód 1 pri chybe
"""
import argparse
import ast
import json
import os
import re
import sys

FUNKCIE_PY = ("Tx", "Txn", "Txi", "Tx_")
JS_VOLANIE = re.compile(r"(?<![\w$.])(Txn?)\(")
JS_KOMENTAR = re.compile(r"/\*.*?\*/|^[ \t]*//[^\n]*", re.S | re.M)
HTML_ZNACKA = re.compile(r"<([a-zA-Z][\w-]*)((?:[^<>\"']|\"[^\"]*\"|'[^']*')*)>([^<]*)")
HTML_TEXT = re.compile(r"\sdata-i18n(?:\s*=\s*\"([^\"]*)\")?(?=[\s>/]|$)")
HTML_ATR = re.compile(r"\sdata-i18n-attr\s*=\s*\"([^\"]*)\"")
_ESC = {"n": "\n", "t": "\t", "r": "\r"}


def subory(koren):
    """→ [(cesta od koreňa, typ js|html|py)] – obrazovka bez vendor, služba, skripty; bez záloh."""
    von = []
    for zaklad in ("ui", "src", "scripts"):
        for dp, dn, fn in os.walk(os.path.join(koren, zaklad)):
            dn[:] = sorted(d for d in dn if d not in ("__pycache__", "vendor", "i18n_lib"))
            for f in sorted(fn):
                typ = {".js": "js", ".html": "html", ".py": "py"}.get(os.path.splitext(f)[1])
                if typ and ".bak" not in f and (typ == "py") == (zaklad != "ui"):
                    von.append((os.path.relpath(os.path.join(dp, f), koren).replace(os.sep, "/"), typ))
    return von


def _py_texty(uzol):
    """Texty argumentu: reťazec, vetvy podmienky, prvky zoznamu; None = výraz, ktorý sa nedá prečítať (premenná)."""
    if isinstance(uzol, ast.Constant) and isinstance(uzol.value, str):
        return [uzol.value]
    casti = [uzol.body, uzol.orelse] if isinstance(uzol, ast.IfExp) else list(uzol.elts) if isinstance(uzol, (ast.List, ast.Tuple)) else None
    if casti is None:
        return None
    von = [_py_texty(x) for x in casti]
    return None if any(v is None for v in von) else [t for v in von for t in v]


def z_py(src):
    """→ [(riadok, funkcia, text | None, kontext)]"""
    von = []
    for n in ast.walk(ast.parse(src)):
        meno = getattr(getattr(n, "func", None), "id", "") if isinstance(n, ast.Call) else ""
        if meno not in FUNKCIE_PY:
            continue
        args = list(n.args)[1 if meno == "Txn" else 0:]
        kontext = next((k.value.value for k in n.keywords if k.arg == "_kontext" and isinstance(k.value, ast.Constant)), None)
        if len(args) > 1 and meno != "Txn" and isinstance(args[1], ast.Constant) and isinstance(args[1].value, str):
            kontext = args[1].value
        texty = _py_texty(args[0]) if args else None
        von += [(n.lineno, meno, t, kontext) for t in (texty if texty is not None else [None])]
    return von


def _js_retazec(s, i):
    """Reťazec začínajúci na s[i] (úvodzovka) → (hodnota, pozícia za ním)."""
    q, j, von = s[i], i + 1, []
    while j < len(s) and s[j] != q:
        if s[j] == "\\" and j + 1 < len(s):
            c = s[j + 1]
            if c == "u" and re.match(r"[0-9a-fA-F]{4}", s[j + 2:j + 6]):
                von.append(chr(int(s[j + 2:j + 6], 16)))
                j += 6
                continue
            von.append(_ESC.get(c, c))
            j += 2
            continue
        von.append(s[j])
        j += 1
    return "".join(von), j + 1


def _js_argumenty(s, i):
    """Argumenty volania od pozície za zátvorkou: [(zdroj argumentu, [(text reťazca, znak pred ním)])]."""
    args, zac, hlbka, lit, pred = [], i, 0, [], "("
    while i < len(s):
        c = s[i]
        if c in "'\"":
            text, i = _js_retazec(s, i)
            lit.append((text, pred))
            pred = "x"
            continue
        if c == "`":                                   # šablóna: preskočí sa (text v šablóne sa nedá použiť ako kľúč)
            i = s.find("`", i + 1) + 1 or len(s)
            pred = "`"
            continue
        if c in "([{":
            hlbka += 1
        elif c in ")]}":
            if hlbka == 0:
                args.append((s[zac:i].strip(), lit))
                return args
            hlbka -= 1
        elif c == "," and hlbka == 0:
            args.append((s[zac:i].strip(), lit))
            zac, lit = i + 1, []
        if not c.isspace():
            pred = c
        i += 1
    return args


def z_js(src):
    von, src = [], JS_KOMENTAR.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), src)
    for m in JS_VOLANIE.finditer(src):
        meno, args, riadok = m.group(1), _js_argumenty(src, m.end()), src.count("\n", 0, m.start()) + 1
        a = args[1 if meno == "Txn" else 0] if len(args) > (1 if meno == "Txn" else 0) else ("", [])
        poradie = 2 if meno == "Tx" else 3              # kontext (oblasť alebo variant textu): tretí argument Tx, štvrtý Txn
        kontext = args[poradie][1][0][0] if len(args) > poradie and len(args[poradie][1]) == 1 and args[poradie][0][:1] in "'\"" else None
        if meno == "Tx":
            texty = [a[1][0][0]] if len(a[1]) == 1 and a[0][:1] in "'\"" and a[0][-1:] in "'\"" else None
        else:                                          # Txn: jeden tvar, pole tvarov alebo vetvy podmienky (reťazec za ? : [ ,)
            texty = [t for t, pred in a[1] if pred in "?:[,("] or None
        von += [(riadok, meno, t, kontext) for t in (texty if texty is not None else [None])]
    return von


MIESTO = re.compile(r"\$\{([^{}]+)\}")


def _js_kluce(zdroj):
    """Kľúče objektu hodnôt zapísaného priamo vo volaní ({a, 'b(c)': …, 1: …}) → množina; None = nie je to objekt (premenná, výraz)."""
    zdroj = zdroj.strip()
    if not (zdroj.startswith("{") and zdroj.endswith("}")):
        return None
    kluce, i, hlbka, zac, s = set(), 1, 0, 1, zdroj
    def pridaj(kus):
        kus = kus.strip()
        if not kus:
            return
        if kus[0] in "'\"":
            kluce.add(_js_retazec(kus, 0)[0])
        else:
            m = re.match(r"[\w$]+", kus)                # meno: hodnota · skrátený zápis {meno}
            if m:
                kluce.add(m.group(0))
    while i < len(s) - 1:
        c = s[i]
        if c in "'\"":
            i = _js_retazec(s, i)[1]
            continue
        if c == "`":
            i = s.find("`", i + 1) + 1 or len(s)
            continue
        if c in "([{":
            hlbka += 1
        elif c in ")]}":
            hlbka -= 1
        elif c == "," and hlbka == 0:
            pridaj(s[zac:i])
            zac = i + 1
        i += 1
    pridaj(s[zac:len(s) - 1])
    return kluce


def miesta_js(src):
    """Zástupné miesta, ktoré vrstva nedosadí → [(riadok, funkcia, text, dôvod)]; druhý prvok = počet volaní s hodnotami v premennej (neoverené)."""
    von, neoverene, src = [], 0, JS_KOMENTAR.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), src)
    for m in JS_VOLANIE.finditer(src):
        meno, args, riadok = m.group(1), _js_argumenty(src, m.end()), src.count("\n", 0, m.start()) + 1
        pt, ph = (1, 2) if meno == "Txn" else (0, 1)   # poradie argumentu s textom a s objektom hodnôt
        if len(args) <= pt:
            continue
        texty = [t for t, _ in args[pt][1]] if meno == "Txn" else ([args[pt][1][0][0]] if len(args[pt][1]) == 1 and args[pt][0][:1] in "'\"" and args[pt][0][-1:] in "'\"" else [])
        hodnoty = args[ph][0] if len(args) > ph else ""
        kluce = set() if hodnoty in ("", "null", "undefined") else _js_kluce(hodnoty)
        for t in texty:
            if "${" not in t:
                continue
            if "${" in MIESTO.sub("", t):
                von.append((riadok, meno, t, "zástupné miesto so zloženou zátvorkou v mene vrstva nedosadí – premenuj ho na ${meno}"))
                continue
            if kluce is None:
                neoverene += 1
                continue
            for k in MIESTO.findall(t):
                if k not in kluce:
                    von.append((riadok, meno, t, "zástupné miesto ${%s} nemá kľúč v objekte hodnôt volania – vrstva ho nedosadí" % k))
    return von, neoverene


def kontrola_d(koren):
    """Zástupné miesta textov obrazovky → (chyby, počet volaní s hodnotami v premennej)."""
    chyby, neoverene = [], 0
    for cesta, typ in subory(koren):
        if typ != "js":
            continue
        with open(os.path.join(koren, cesta), encoding="utf-8") as f:
            src = f.read()
        if "Tx" not in src:
            continue
        nalezy, n = miesta_js(src)
        neoverene += n
        chyby += ["%s:%d %s – text „%s“: %s" % (cesta, r, meno, t[:80].replace("\n", "\\n"), d) for r, meno, t, d in nalezy]
    return chyby, neoverene


def z_html(src):
    von = []
    for m in HTML_ZNACKA.finditer(src):
        riadok, t, a = src.count("\n", 0, m.start()) + 1, HTML_TEXT.search(m.group(2)), HTML_ATR.search(m.group(2))
        if t:
            von.append((riadok, "data-i18n", m.group(3), t.group(1) or None))
        for meno in (a.group(1).split() if a else []):
            h = re.search(r"\s%s\s*=\s*\"([^\"]*)\"" % re.escape(meno), m.group(2))
            von.append((riadok, "data-i18n-attr", h.group(1) if h else None, None))
    return von


def nacitaj_slovnik(koren, jazyk="en"):
    """→ {"obrazovka" | "sluzba": {"texty": {sk}, "kontext": {sk: {oblasti}}, "pocet": {sk}}}"""
    von, p = {k: {"texty": set(), "kontext": {}, "pocet": set()} for k in ("obrazovka", "sluzba")}, os.path.join(koren, "src", "i18n", jazyk)
    for f in sorted(os.listdir(p)) if os.path.isdir(p) else []:
        if f.endswith(".json"):
            with open(os.path.join(p, f), encoding="utf-8") as h:
                d = json.load(h)
            s = von["obrazovka" if (d.get("oblast") or f).startswith("ui_") else "sluzba"]
            s["texty"].update(d.get("texty") or {})
            s["pocet"].update(d.get("pocet") or {})
            for sk in d.get("kontext") or {}:
                s["kontext"].setdefault(sk, set()).add(d.get("oblast") or f[:-5])
    return von


def kontrola_a(koren):
    """→ (chyby, počet overených textov, počet volaní s premennou)."""
    slovnik, chyby, n, premenne = nacitaj_slovnik(koren), [], 0, 0
    for cesta, typ in subory(koren):
        with open(os.path.join(koren, cesta), encoding="utf-8") as f:
            src = f.read()
        if "Tx" not in src and "data-i18n" not in src:
            continue
        s = slovnik["sluzba" if typ == "py" else "obrazovka"]
        for riadok, meno, text, kontext in {"py": z_py, "js": z_js, "html": z_html}[typ](src):
            if text is None or not text.strip():
                premenne += 1
                continue
            n, t, kde = n + 1, text.strip(), "%s:%d %s" % (cesta, riadok, meno)
            if kontext and typ != "py" and not kontext.startswith("ui_"):       # variant textu má v slovníku kľúč „text|variant“
                t, kontext = t + "|" + kontext, None
            if meno == "Txn":
                if t not in s["pocet"]:
                    chyby.append("%s – tvar podľa počtu „%s“ nie je v slovníku" % (kde, t[:80]))
            elif t in s["texty"] or (kontext and kontext in s["kontext"].get(t, ())):
                continue
            elif t in s["kontext"]:
                chyby.append("%s – text „%s“ má v rôznych oblastiach rôzne znenie: doplň meno oblasti (%s)" % (kde, t[:80], ", ".join(sorted(s["kontext"][t]))))
            else:
                chyby.append("%s – text „%s“ nemá preklad v slovníku" % (kde, t[:80].replace("\n", "\\n")))
    return chyby, n, premenne


def kontrola_b(koren):
    """Prevedené súbory: text z registra mimo prekladovej funkcie = chyba; obalený text, ktorý sa neprekladá = chyba."""
    sys.path.insert(0, os.path.join(koren, "scripts"))
    from i18n_lib import register, triedenie, zdroje
    with open(os.path.join(koren, "i18n", "prevedene.json"), encoding="utf-8") as f:
        prevedene = json.load(f).get("subory", [])
    nast, pravidla, reg, chyby = zdroje.nacitaj_nastavenie(koren), triedenie.nacitaj_pravidla(koren), register.nacitaj(koren), []
    znamy = dict(zdroje.subory(koren, nast)[0])
    for cesta in prevedene:
        if cesta not in znamy:
            chyby.append("%s – súbor zo zoznamu prevedených register neprechádza (neexistuje alebo je vynechaný)" % cesta)
            continue
        with open(os.path.join(koren, cesta), encoding="utf-8") as f:
            src = f.read()
        hole = zdroje.urcene(nast, cesta)
        znaky = "|".join(v for g, v in nast.get("znaky", []) if zdroje.fnmatch.fnmatch(cesta, g))
        kand = {"js": lambda: zdroje.z_js(src, cesta, 0, None, hole, znaky), "html": lambda: zdroje.z_html(src, cesta, None, hole, znaky),
                "py": lambda: zdroje.z_py(src, cesta, cesta.startswith("scripts/"), None, hole)}[znamy[cesta]]()
        for k in kand:
            zaznam = reg.get(zdroje.oblast(cesta, nast), {}).get(k.sk)
            neprekladat = triedenie.zatried(k, pravidla)[1] == "neprekladat" or (zaznam or {}).get("stav") == "neprekladat"
            kde = "%s:%d „%s“" % (cesta, k.riadok, k.sk[:70].replace("\n", "\\n"))
            if zaznam is None:
                chyby.append(kde + " – text nie je v registri (python3 scripts/i18n_register.py --obnov)")
            elif neprekladat and k.obal:
                chyby.append(kde + " – text sa neprekladá (porovnanie, pokyn pre AI, technická hodnota) a nesmie byť v prekladovej funkcii")
            elif not neprekladat and not k.obal:
                chyby.append(kde + " – slovenský text mimo prekladovej funkcie v prevedenom súbore")
    return chyby, len(prevedene)


def ma_register(koren):
    return all(os.path.exists(os.path.join(koren, *c)) for c in (("i18n", "register"), ("i18n", "prevedene.json"), ("scripts", "i18n_lib", "obal.py")))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Kontrola prevodu textov do prekladovej funkcie.")
    ap.add_argument("--koren", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    koren = os.path.abspath(ap.parse_args(argv).koren)
    chyby, n, premenne = kontrola_a(koren)
    print("(a) texty v prekladovej funkcii: %d overených, %d volaní s premennou (neoverujú sa tu), chýb %d" % (n, premenne, len(chyby)))
    d, d_neoverene = kontrola_d(koren)
    print("(d) zástupné miesta textov obrazovky: chýb %d, %d volaní s hodnotami v premennej (neoverujú sa tu)" % (len(d), d_neoverene))
    chyby += d
    if ma_register(koren):
        b, pocet = kontrola_b(koren)
        print("(b) prevedené súbory: %d, chýb %d" % (pocet, len(b)))
        sys.path.insert(0, os.path.join(koren, "scripts"))
        import i18n_slovnik
        nesedi = i18n_slovnik.rozdiely(koren, i18n_slovnik.zloz(i18n_slovnik.nacitaj_register(koren))[0])[0]
        print("(c) slovník voči registru: %s" % ("sedí" if not nesedi else "NESEDÍ – " + ", ".join(f for f, _ in nesedi)))
        chyby += b + ["slovník nie je aktuálny: src/i18n/en/%s – %s (python3 scripts/i18n_slovnik.py)" % x for x in nesedi]
    else:
        print("(b), (c) preskočené – kópia bez registra (i18n/, scripts/i18n_lib/)")
    for c in chyby:
        print("CHYBA  " + c)
    print("Kontrola prevodu: %s" % ("bez chýb." if not chyby else "%d chýb." % len(chyby)))
    return 1 if chyby else 0


if __name__ == "__main__":
    sys.exit(main())
