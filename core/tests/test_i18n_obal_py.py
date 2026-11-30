"""Jazyková vrstva, krok 4a (22. 11. 2026): nástroj scripts/i18n_obal_py.py – hromadné obalenie textov súboru služby (.py) prekladovou funkciou.

Malé vzorky kódu (bez registra – čo sa prekladá a ktorou funkciou, určujú funkcie testu): obalenie nemení znenie textov, strom programu
je po odstránení obalov zhodný s pôvodným, výraz po obalení dáva v slovenčine ten istý výsledok, nebezpečné miesta ostávajú na ručnú úpravu.
Skutočný projekt: prevedené súbory služby už nástroj nemení a miesta zo zaradenia (i18n/zaradenie) sú obalené určenou funkciou."""
import ast
import os
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))
try:
    import i18n_obal_py
    from i18n_lib.obal_py import doplnit_import, obal_py, rozdiely
    from i18n_lib.py_texty import z_py
    CHYBA = None
except ImportError as e:      # kópia bez nástrojov registra (produkt)
    CHYBA = str(e)

from src import i18n

NEPREKLADAT = {"porovnávaná hodnota", "kľúčové slovo"}
ULOZENE = {"detail auditu", "uložené {n} správ"}


def rozhodni(k):
    return "nie" if k.sk in NEPREKLADAT else "obal"


def zarad(k):
    return "Txi" if k.sk in ULOZENE else "Tx"


def py(src, **kw):
    return obal_py(src, "src/vzorka.py", rozhodni, zarad, **kw)


def texty(src):
    return sorted(k.sk for k in z_py(src, "src/vzorka.py"))


@unittest.skipIf(CHYBA, "nástroj obalenia v tejto kópii nie je: %s" % CHYBA)
class Vzorky(unittest.TestCase):
    def over(self, src, v):
        """Spoločný dôkaz: súbor sa dá preložiť, znenia textov ostali, strom po odstránení obalov = pôvodný."""
        compile(v.novy, "vzorka", "exec")
        self.assertEqual(texty(src), texty(v.novy))
        self.assertEqual(rozdiely(src, v.novy), [])

    def test_01_retazec_sa_len_obali_a_import_sa_doplni(self):
        src = 'import os\n\n\ndef f(x):\n    if x == "porovnávaná hodnota":\n        return {"ok": False, "error": "správa nenájdená"}\n    raise ValueError("zlé číslo %s" % x)\n'
        v = py(src)
        self.assertEqual(v.novy, 'import os\nfrom src.i18n import Tx\n\n\ndef f(x):\n    if x == "porovnávaná hodnota":\n'
                                 '        return {"ok": False, "error": Tx("správa nenájdená")}\n    raise ValueError(Tx("zlé číslo %s") % x)\n')
        self.assertEqual((v.mech, v.sablony, v.mnozne, v.rucne, v.modul, v.podla["Tx"]), (2, 0, 0, [], [], 2))
        self.over(src, v)

    def test_02_f_retazec_na_text_so_zastupnymi_miestami_ako_v_registri(self):
        src = ('def f(cid, a, x, meno):\n    return f"Prípad {cid}: {len(a)} správ, veľkosť {x:.1f} MB, kto {meno!r}, stav {\'áno\' if a else \'nie\'}"\n')
        v = py(src)
        self.assertIn('Tx("Prípad {cid}: {len(a)} správ, veľkosť {x} MB, kto {meno}, stav {1}", cid=cid, x=format(x, ".1f"), meno=repr(meno), '
                      '**{"len(a)": len(a), "1": Tx(\'áno\') if a else Tx(\'nie\')})', v.novy)
        self.assertEqual((v.mech, v.sablony, v.rucne), (2, 1, []))
        self.over(src, v)
        pred, po = {}, {}
        exec(src, pred)
        exec(v.novy, po)
        for args in (("x.sk", [1, 2], 3.14159, "Ján"), ("y", [], 0, None)):
            self.assertEqual(pred["f"](*args), po["f"](*args))        # v slovenčine ten istý výstup

    def test_03_text_ukladany_do_dat_dostane_txi(self):
        src = 'def f(n):\n    audit.log(detail="detail auditu")\n    return f"uložené {n} správ", "odpoveď rozhrania"\n'
        v = py(src)
        self.assertIn('detail=Txi("detail auditu")', v.novy)
        self.assertIn('Txi("uložené {n} správ", n=n), Tx("odpoveď rozhrania")', v.novy)
        self.assertIn("from src.i18n import Tx, Txi\n", v.novy)
        self.assertEqual(v.podla, {"Tx": 1, "Txi": 2, "Tx_": 0, "Txn": 0})
        self.over(src, v)

    def test_04_text_mimo_funkcie_sa_len_oznaci(self):
        src = ('"""Popis modulu so slovenským textom – nemení sa."""\nNAZVY = {"a": "Pošta", "b": "kľúčové slovo"}\nVETA = f"dnes je {1 + 1}. deň"\n\n\n'
               'def f(x, popis="predvolený popis"):\n    return NAZVY.get(x, "neznámy názov")\n\n\nclass T:\n    TEXT = "názov triedy"\n')
        v = py(src)
        self.assertIn('NAZVY = {"a": Tx_("Pošta"), "b": "kľúčové slovo"}', v.novy)
        self.assertIn('def f(x, popis=Tx_("predvolený popis")):\n    return NAZVY.get(x, Tx("neznámy názov"))', v.novy)
        self.assertIn('    TEXT = Tx_("názov triedy")', v.novy)
        self.assertIn('VETA = f"dnes je {1 + 1}. deň"', v.novy)                      # f-reťazec mimo funkcie ostáva na ručnú úpravu
        self.assertEqual(sorted(t for _, t in v.modul), ["Pošta", "názov triedy", "predvolený popis"])
        self.assertEqual([(r, t) for r, _, t in v.rucne], [(3, "dnes je {1 + 1}. deň")])
        self.assertTrue(v.novy.startswith('"""Popis modulu so slovenským textom – nemení sa."""\nfrom src.i18n import Tx, Tx_\n'))
        self.over(src, v)

    def test_05_nebezpecne_miesta_ostanu_na_rucnu_upravu(self):
        src = ('def f(x, it):\n    a = f"zložená zátvorka {{x}} v texte {x}"\n    b = f"dvakrát {next(it)} a {next(it)} správ"\n'
               '    c = f"šírka {x:>{it}} znakov"\n    return a, b, c, "obyčajný text"\n')
        v = py(src)
        self.assertEqual(sorted(r for r, _, _ in v.rucne), [2, 3, 4])
        self.assertEqual((v.mech, v.sablony), (1, 0))
        self.assertIn('return a, b, c, Tx("obyčajný text")', v.novy)
        self.over(src, v)
        v2 = py(src, okrem={5})
        self.assertEqual((v2.novy, len(v2.rucne)), (src, 4))                         # --okrem: riadok ostane bez zmeny

    def test_06_tvary_podla_poctu(self):
        src = 'def f(n):\n    return str(n) + " " + ("správa" if n == 1 else "správy" if n < 5 else "správ")\n'
        v = py(src)
        self.assertIn('(Txn(n, "správa" if n == 1 else "správy" if n < 5 else "správ"))', v.novy)
        self.assertEqual((v.mnozne, v.mech, v.rucne), (1, 0, []))
        self.over(src, v)

    def test_06b_tvar_s_dosadenim_cisla_ostava_na_rucnu_upravu(self):
        """Krok 7 (nález 4b): `"je %d" % n if … else "sú %d" % n` nástroj obalil až PO dosadení čísla – slovník by tvar „je 1“ nenašiel.
        Také miesto necháva na ručnú úpravu (tvar sa obaľuje PRED dosadením: Txn(n, "je %d" if … else "sú %d") % n)."""
        src = 'def f(n):\n    return "je %d balík" % n if n == 1 else "sú %d balíky" % n\n'
        v = py(src)
        self.assertEqual((v.novy, v.mnozne), (src, 0))
        self.assertEqual(len(v.rucne), 2)
        self.assertTrue(all("dosadenie cez %" in dovod for _riadok, dovod, _text in v.rucne), v.rucne)
        ok = 'def f(n):\n    return ("je %d balík" if n % 10 == 1 else "sú %d balíky") % n\n'       # zvyšok po delení v podmienke nie je dosadenie
        self.assertIn('(Txn(n % 10, "je %d balík" if n % 10 == 1 else "sú %d balíky")) % n', py(ok).novy)

    def test_07_uz_obalene_sa_nemeni_a_kontext_oblasti(self):
        src = 'from src.i18n import Tx\n\n\ndef f(n):\n    return Tx("hotovo"), Tx("spolu {n} správ", n=n), "nový text"\n'
        v = obal_py(src, "src/vzorka.py", rozhodni, zarad, lambda sk: "sluzba_x" if sk == "nový text" else None)
        self.assertEqual(v.novy, src.replace('"nový text"', 'Tx("nový text", _kontext="sluzba_x")'))
        self.assertEqual((v.uz, v.mech), (2, 1))
        self.assertEqual(rozdiely(src, v.novy), [])
        self.assertEqual(py(v.novy).novy, v.novy)                                    # druhý beh už nič nezmení

    def test_08_rozdiely_najdu_zmenene_znenie_aj_logiku(self):
        src = 'def f(n):\n    return f"spolu {n} správ"\n\n\ndef g():\n    return "áno"\n'
        self.assertEqual(rozdiely(src, 'from src.i18n import Tx\ndef f(n):\n    return Tx("spolu {n} správ", n=n)\n\n\ndef g():\n    return Tx("áno")\n'), [])
        self.assertEqual([m for _, m in rozdiely(src, 'def f(n):\n    return Tx("spolu {n} sprav", n=n)\n\n\ndef g():\n    return Tx("áno")\n')], ["f"])
        self.assertEqual([m for _, m in rozdiely(src, 'def f(n):\n    return Tx("spolu {n} správ", n=n + 1)\n\n\ndef g():\n    return Tx("áno")\n')], ["f"])
        self.assertEqual([m for _, m in rozdiely(src, 'def f(n):\n    return Tx("spolu {n} správ", n=n)\n\n\ndef g():\n    return Tx("nie")\n')], ["g"])

    def test_09_import_za_poslednym_importom_aj_rozsirenie(self):
        self.assertEqual(doplnit_import('"""Popis."""\nimport os\nimport sys\n\nsys.path.insert(0, "x")\nfrom a import b\n\n\ndef f():\n    pass\n', {"Tx", "Tx_"}),
                         '"""Popis."""\nimport os\nimport sys\n\nsys.path.insert(0, "x")\nfrom a import b\nfrom src.i18n import Tx, Tx_\n\n\ndef f():\n    pass\n')
        self.assertEqual(doplnit_import("from src.i18n import Tx\nX = 1\n", {"Txi", "Txn"}), "from src.i18n import Tx, Txn, Txi\nX = 1\n")
        self.assertEqual(doplnit_import("X = 1\n", {"Tx"}), "from src.i18n import Tx\nX = 1\n")
        skript = 'import os\nimport sys\n\nBASE = os.path.dirname(__file__)\nif BASE not in sys.path:\n    sys.path.insert(0, BASE)\n\n\ndef main():\n    pass\n'
        self.assertEqual(doplnit_import(skript, {"Tx"}), skript.replace("    sys.path.insert(0, BASE)\n", "    sys.path.insert(0, BASE)\nfrom src.i18n import Tx\n"))


@unittest.skipIf(CHYBA, "nástroj obalenia v tejto kópii nie je: %s" % CHYBA)
class SkutocnyProjekt(unittest.TestCase):
    OBLASTI = ("sluzba_rozhranie", "sluzba_posta", "sluzba_pripady_ukony")

    @classmethod
    def setUpClass(cls):
        cls.p = i18n_obal_py.Prostredie(BASE)
        cls.subory = [c for c, t in sorted(cls.p.typy.items()) if t == "py" and i18n_obal_py.zdroje.oblast(c, cls.p.nast) in cls.OBLASTI]

    def test_01_prevedene_subory_nastroj_uz_nemeni(self):
        self.assertGreater(len(self.subory), 60)
        for cesta in self.subory:
            v, src, chyby = i18n_obal_py.spracuj(self.p, cesta)
            self.assertEqual((chyby, v.rucne, v.modul, v.novy == src), ([], [], [], True), cesta)

    def test_02_miesta_zo_zaradenia_su_obalene_urcenou_funkciou(self):
        """Text ukladaný do dát alebo auditu (i18n/zaradenie, ako = Txi) musí byť v kóde vo funkcii Txi – nie v Tx (jazyk požiadavky)."""
        overene = 0
        for cesta in self.subory:
            with open(os.path.join(BASE, cesta), encoding="utf-8") as f:
                src = f.read()
            volania = {}
            for n in ast.walk(ast.parse(src)):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("Tx", "Txi", "Tx_") and n.args \
                        and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
                    volania.setdefault(n.args[0].value.strip(), set()).add(n.func.id)
            zarad = self.p.zarad(cesta)
            for k in self.p.kandidati(cesta, src):
                if k.obal and zarad(k) == "Txi":
                    self.assertIn("Txi", volania.get(k.sk, ()), "%s:%d „%s“ má byť v Txi (i18n/zaradenie)" % (cesta, k.riadok, k.sk[:60]))
                    overene += 1
        self.assertGreater(overene, 55)

    def test_03_kazde_miesto_zaradenia_nieco_urcuje(self):
        """Miesto zaradenia, ktoré nesedí na žiadny text (premenovaná funkcia, zmenený riadok), je chyba – inak by nový text potichu dostal Tx."""
        for oblast in self.OBLASTI:
            for m in self.p.zaradenie.get(oblast, []):
                with open(os.path.join(BASE, m["subor"]), encoding="utf-8") as f:
                    kand = self.p.kandidati(m["subor"], f.read())
                self.assertTrue(any(i18n_obal_py.miesto_sedi(m, k) for k in kand), "%s: miesto zaradenia nesedí na žiadny text: %s" % (oblast, m))
                self.assertIn(m.get("ako"), i18n_obal_py.AKO)
                self.assertTrue((m.get("dovod") or "").strip(), m)


class VrstvaKrok4a(unittest.TestCase):
    """Doplnky vrstvy služby z kroku 4a: meno „text“ ako zástupné miesto, označenie s oblasťou, formáty percent a dátumu."""
    def setUp(self):
        self.addCleanup(i18n.nastav_jazyk, None)

    def test_01_text_je_len_pozicny_argument(self):
        self.assertEqual(i18n.Tx("chyba: {text} ({n})", text="x", n=2), "chyba: x (2)")
        self.assertEqual(i18n.Txi("chyba: {text}", text="x"), "chyba: x")
        self.assertEqual(i18n.Tx_("odpoveď", _kontext="sluzba_posta"), "odpoveď")

    def test_02_formaty(self):
        import datetime
        d = datetime.datetime(2026, 11, 5, 14, 30)
        self.assertEqual((i18n.percent(85), i18n.den(d, d.strftime("%d.%m.")), i18n.den(d, "5.11.")), ("85 %", "05.11.", "5.11."))
        with i18n.v_jazyku("en"):
            self.assertEqual((i18n.percent(85), i18n.den(d, d.strftime("%d.%m."))), ("85%", "5 Nov"))


if __name__ == "__main__":
    unittest.main()
