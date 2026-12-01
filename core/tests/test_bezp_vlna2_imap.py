"""Bezpečnostné opravy – vlna 2 (1. 12. 2026): A3 hromadné akcie hľadajú podľa Message-ID bezpečne, A5 telo správy.

A3: `imap_bulk.bulk_by_message_id` (obnova z Koša / Archívu, trvalé vymazanie) posiela Message-ID do `UID SEARCH` v úvodzovkách a hodnotu
    s úvodzovkou, spätnou lomkou alebo riadiacim znakom vôbec neodošle (rovnaké pravidlo ako `imap_client.find_uid_by_message_id`).
A5: telo sa pred spracovaním oreže na `TELO_MAX_SPRACOVANIE` znakov a výrazy s kvadratickým časom (bloky script/style/head/title,
    komentáre HTML, odkazy, položky zoznamu, značky, vypísané štýly) nahrádza spracovanie v čase úmernom dĺžke (src/connectors/html_bloky.py)
    – výsledok pre bežné správy je znak po znaku rovnaký ako pred zmenou.
Bez siete: spojenie IMAP je náhrada."""
import random
import re
import time
import unittest
from email.message import EmailMessage
from unittest import mock

from src.connectors import html_bloky, imap_bulk, imap_client

HTML_1 = """<html><head><title>Ponuka</title><style>.a{color:red} p{margin:0}</style></head><body>
<!-- sledovanie -->
<p>Dobrý deň,</p><p>posielam <b>ponuku</b> č. 12 &amp; cenník.<br>Odkaz: <a href="https://example.com/ponuka?id=5">cenová ponuka</a></p>
<script type="text/javascript">var x = "<p>nie</p>";</script>
<table><tr><th>Položka</th><th>Cena</th></tr><tr><td>Batéria</td><td>12&nbsp;€</td></tr></table>
<ul><li>prvý</li><li>druhý</li></ul><!-- koniec --><div>S pozdravom<br/>Ján</div></body></html>"""
HTML_2 = ("<HEAD><TITLE>x</TITLE></HEAD><BODY><H1>Nadpis</H1><p>Text s <a href='mailto:niekto@example.com'>adresou</a> a <header>hlavičkou</header>.</p>"
          "<STYLE>\nb{font:1}\n</STYLE><p>Koniec <!-- a --> vety -->.</p>")
PLAIN_1 = "Dobrý deň,\r\n\r\n   posielam podklady.\r\n\r\n\r\n\r\nS pozdravom\r\nJán\r\n"
PLAIN_ZLY = ".hlavicka { color: red; }\n.pata { margin: 0 }\n" + " \n" * 300 + "Text"

# výsledky zachytené PRED zmenou (1. 12. 2026, stav 0.19.1) tým istým kódom nad tými istými vzorkami
PRED_HTML_1 = ("Dobrý deň,\nposielam ponuku č. 12 & cenník.\nOdkaz: [cenová ponuka](https://example.com/ponuka?id=5)\nPoložka | Cena\nBatéria | 12 €\n\n"
               "- prvý\n\n- druhý\n\nS pozdravom\nJán")
PRED_HTML_2 = "Nadpis\nText s [adresou](mailto:niekto@example.com) a hlavičkou .\nKoniec vety -->."
PRED_PLAIN_1 = "Dobrý deň,\n\nposielam podklady.\n\nS pozdravom\nJán"


def _sprava(text=None, html=None):
    m = EmailMessage()
    m["Subject"] = "skúška"
    if text is not None:
        m.set_content(text)
        if html is not None:
            m.add_alternative(html, subtype="html")
    else:
        m.set_content(html, subtype="html")
    return m


def _stare_bloky(text):
    """Dva pôvodné výrazy (pred zmenou) – vzor, s ktorým sa nový prechod porovnáva."""
    text = re.sub(r"(?is)<(script|style|head|title).*?</\1>", " ", text)
    return re.sub(r"(?s)<!--.*?-->", " ", text)


class TeloBezneSpravy(unittest.TestCase):
    def test_01_bezne_spravy_maju_rovnaky_vysledok_ako_pred_zmenou(self):
        self.assertEqual(imap_client._extract_body(_sprava(text=PLAIN_1), 4000), PRED_PLAIN_1)
        self.assertEqual(imap_client._extract_body(_sprava(html=HTML_1), 4000), PRED_HTML_1)
        self.assertEqual(imap_client._extract_body(_sprava(text=PLAIN_1, html=HTML_1), 4000), PRED_PLAIN_1)
        self.assertEqual(imap_client._extract_body(_sprava(text=PLAIN_ZLY, html=HTML_2), 4000), PRED_HTML_2)
        self.assertEqual(imap_client._extract_body(_sprava(html=HTML_2), 4000), PRED_HTML_2)
        self.assertEqual(imap_client._html_to_text(HTML_1), PRED_HTML_1)
        self.assertEqual(imap_client._html_to_text(HTML_2), PRED_HTML_2)

    def test_02_jeden_prechod_dava_to_iste_co_povodne_vyrazy(self):
        """Náhodné skladačky zo značiek (aj neukončených, vnorených, s veľkými písmenami a zvláštnymi znakmi) – 20 000 vstupov, pevné semienko."""
        rnd = random.Random(20261201)
        kusy = ["<script", "<SCRIPT>", "</script>", "</SCRIPT>", "<style>", "</style>", "<head", "<header>", "</head>", "</header>", "<title>",
                "</title>", "</TiTle>", "<!--", "-->", "<!-->", "--", ">", "<", "a", " ", "\n", "x<b>y</b>", "<ſcript>", "</ſcript>", "<Style",
                "</STYLE>", "<tıtle>", "</tıtle>", "<tİtle>", "</tİtle>", "</title >"]
        for _ in range(20000):
            s = "".join(rnd.choice(kusy) for _ in range(rnd.randint(0, 14)))
            self.assertEqual(html_bloky.bez_komentarov(html_bloky.bez_blokov(s)), _stare_bloky(s), repr(s))
        for s in (HTML_1, HTML_2, "", "bez značiek", "<script>a</script><script>b", "<!-- a --><!-- b", "<style><!-- x</style> y -->"):
            self.assertEqual(html_bloky.bez_komentarov(html_bloky.bez_blokov(s)), _stare_bloky(s), repr(s))


class TeloVelkeSpravy(unittest.TestCase):
    def test_03_telo_sa_pred_spracovanim_oreze(self):
        self.assertEqual(imap_client.TELO_MAX_SPRACOVANIE, 500_000)
        videne = []
        with mock.patch.object(imap_client, "_tidy_text", side_effect=lambda s: (videne.append(len(s or "")), ("", False))[1]), \
                mock.patch.object(imap_client, "_html_to_text", side_effect=lambda h: (videne.append(len(h or "")), "x")[1]):
            imap_client._extract_body(_sprava(text="a" * 700_000, html="<p>" + "b" * 900_000 + "</p>"), 4000)
        self.assertTrue(videne and max(videne) <= imap_client.TELO_MAX_SPRACOVANIE, videne)

    def test_04_koniec_dlheho_tela_sa_nespracuje_zaciatok_ano(self):
        telo = imap_client._extract_body(_sprava(html="<p>ZACIATOK</p>" + "<p>x</p>" * 100_000 + "<p>KONIEC</p>"), 2_000_000)
        self.assertTrue(telo.startswith("ZACIATOK"))
        self.assertNotIn("KONIEC", telo)

    def test_05_neukoncene_bloky_a_komentare_su_rychle(self):
        """Pred zmenou: 64 kB opakovaného „<script “ = 1,5 s (rast s druhou mocninou). Teraz 500 kB pod sekundu."""
        for nazov, s in (("script", "<script " * 62_500), ("style", "<STYLE " * 71_000), ("komentar", "<!--" * 125_000),
                         ("mix", "<Script <sCript <STYLE <head <title " * 14_000)):
            t = time.monotonic()
            von = html_bloky.bez_komentarov(html_bloky.bez_blokov(s))
            self.assertLess(time.monotonic() - t, 1.0, nazov)
            self.assertEqual(von, s, nazov)   # nič ukončené → nič sa neodstráni (ako pôvodné výrazy)


class ZvysneVyrazy(unittest.TestCase):
    """A5, druhá časť: odkazy, položky zoznamu, značky, vypísané štýly a ich komentáre – rovnaký výsledok ako pôvodné výrazy, čas úmerný dĺžke."""
    CSS = re.compile(r"(?s)@media[^{}]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}|[.#*\w][^{}\n;]{0,160}\{[^{}]*?[\w-]+\s*:[^{}]*\}")
    ODKAZ = re.compile(r"(?is)<a\b[^>]*?href\s*=\s*[\"']([^\"']*)[\"'][^>]*>(.*?)</a>")

    @staticmethod
    def _spoj(adresa, popis):
        return "[" + adresa + "|" + popis + "]"

    def test_09_rovnaky_vysledok_ako_povodne_vyrazy(self):
        """20 000 náhodných skladačiek pre štýly a 20 000 pre značky, pevné semienko (mimo testu 200 000 a 200 000, 0 rozdielov)."""
        rnd = random.Random(7)
        kc = ["@media", "{", "}", "{", "}", "a", ":", " ", "\n", ";", ".", "-", "#x", "b:c", "@media screen ", "é", "x" * 170, "/*", "*/", "*"]
        ka = ["<a", "<A ", "<a\n", "href", "HREF", "=", " ", "'", '"', ">", "</a>", "</A>", "x", "<", "<ab", "href=", 'href="u"', "<li", "<li>",
              "<LI x>", "<>", "\n"]
        for _ in range(20000):
            s = "".join(rnd.choice(kc) for _ in range(rnd.randint(0, 16)))
            self.assertEqual(html_bloky.bez_stylov(s), self.CSS.subn(" ", s), repr(s))
            self.assertEqual(html_bloky.bez_css_komentarov(s), re.sub(r"(?s)/\*.*?\*/", " ", s), repr(s))
            t = "".join(rnd.choice(ka) for _ in range(rnd.randint(0, 18)))
            self.assertEqual(html_bloky.odkazy(t, self._spoj), self.ODKAZ.sub(lambda m: self._spoj(m.group(1), m.group(2)), t), repr(t))
            self.assertEqual(html_bloky.bez_znaciek(t), re.sub(r"(?s)<[^>]+>", " ", t), repr(t))
            self.assertEqual(html_bloky.polozky_zoznamu(t), re.sub(r"(?i)<li\b[^>]*>", "\n- ", t), repr(t))

    def test_10_skutocne_styly_a_odkazy(self):
        css = "@media screen and (max-width: 600px) {\n .a { color: red }\n #b{margin:0}\n}\nText pred.\n.hlavicka { font-size: 12px; }\n/* poznámka */ p{a:b}\nText po: 12 {nie štýl}"
        self.assertEqual(html_bloky.bez_stylov(css), self.CSS.subn(" ", css))
        self.assertEqual(html_bloky.bez_stylov("bez zátvoriek"), ("bez zátvoriek", 0))
        html = 'x <a class="c" href="https://example.com/a?b=1" target="_blank">Prvý <b>odkaz</b></a> y <A HREF=\'mailto:niekto@example.com\'>druhý</A> <a name="k">bez adresy</a> <a href="z">neukončený'
        self.assertEqual(html_bloky.odkazy(html, self._spoj), self.ODKAZ.sub(lambda m: self._spoj(m.group(1), m.group(2)), html))
        self.assertIn("[https://example.com/a?b=1|Prvý <b>odkaz</b>]", html_bloky.odkazy(html, self._spoj))

    def test_11_najhorsie_spravy_do_limitu_su_rychle(self):
        """Pred zmenou pri 500 000 znakoch: opakované <a href="x"> 68 s, samé „<“ 77 s, „<li “ 39 s, „x{“ + samé písmená by nedobehlo.
        Teraz každá vzorka okolo 0,2 s na stroji vývoja; hranica 5 s je rezerva pre pomalší alebo zaťažený stroj."""
        n = imap_client.TELO_MAX_SPRACOVANIE

        def opakuj(kus):
            return (kus * (n // len(kus) + 1))[:n]
        vzorky = {"a href": opakuj('<a href="x">'), "a bez href": opakuj("<a "), "a bez úvodzovky": opakuj('<a href="'), "a a >": opakuj("<a ")[:n - 1] + ">",
                  "<": opakuj("<"), "li": opakuj("<li "), "script": opakuj("<script "), "x{ písmená": "x{" + "a" * (n - 2), "x{ slová": "x{" + opakuj("a "),
                  "@media": opakuj("@media "), "@media{": opakuj("@media{"), "@media dvojice": opakuj("@media ")[:n // 2] + "{" + opakuj("a{b}")[:n // 2 - 1],
                  "{": opakuj("{"), "x{}": opakuj("x{}"), "x{a:b}": opakuj("x{a:b}"), "/*": "x{a:b}" + opakuj("/*"), "zmes": opakuj('<a href="x"><li <br </td @media x{a ')}
        for nazov, s in vzorky.items():
            for meno, fn in (("html", lambda: imap_client._extract_body(_sprava(html=s), 4000)), ("text", lambda: imap_client._tidy_text(s))):
                t = time.monotonic()
                fn()
                self.assertLess(time.monotonic() - t, 5.0, (nazov, meno))


class _Spojenie:
    """Náhrada spojenia IMAP: pamätá si príkazy; SEARCH nájde UID podľa hodnoty v úvodzovkách."""
    def __init__(self, kde):
        self.kde, self.prikazy = kde, []

    def select(self, *a, **kw):
        return "OK", [b"1"]

    def uid(self, cmd, *args):
        self.prikazy.append((cmd,) + tuple(args))
        if cmd == "SEARCH":
            u = self.kde.get(str(args[-1]))
            return "OK", [str(u).encode() if u else b""]
        return "OK", [b""]

    def expunge(self):
        self.prikazy.append(("EXPUNGE",))
        return "OK", [b""]


class HromadneHladanie(unittest.TestCase):
    def _spusti(self, items, kde, op="restore", source="trash"):
        sp = _Spojenie(kde)
        with mock.patch.object(imap_client, "connect", lambda acc: sp), mock.patch.object(imap_client, "_trash_folder", lambda c: "Trash"), \
                mock.patch.object(imap_client, "_archive_folder", lambda c, **kw: ("Archive", False)), \
                mock.patch.object(imap_client, "_safe_logout", lambda c: None):
            applied, failed = imap_bulk.bulk_by_message_id({"id": "ucet-1"}, items, source, op)
        return sp, applied, failed

    def test_06_bezne_message_id_ide_v_uvodzovkach(self):
        mid = "<abc.123@example.com>"
        sp, applied, failed = self._spusti([("k1", mid)], {'"%s"' % mid: 7})
        hladania = [p for p in sp.prikazy if p[0] == "SEARCH"]
        self.assertEqual(len(hladania), 2)   # v Koši a potom nový UID v Doručených
        for p in hladania:
            self.assertEqual(p[1:], (None, "HEADER", "Message-ID", '"%s"' % mid))
        self.assertEqual((applied, failed), ({"k1": 7}, {}))
        self.assertIn(("MOVE", "7", '"INBOX"'), sp.prikazy)

    def test_07_nebezpecne_message_id_sa_neodosle(self):
        zle = ['<a"b@example.com>', "<a\\b@example.com>", "<a@example.com>\r\nA1 DELETE INBOX", "<a\x00@example.com>", ""]
        sp, applied, failed = self._spusti([("k%d" % i, z) for i, z in enumerate(zle)], {}, op="purge")
        self.assertEqual([p for p in sp.prikazy if p[0] == "SEARCH"], [], "nebezpečná hodnota nesmie odísť na server")
        self.assertEqual(applied, {})
        self.assertEqual(sorted(failed), sorted("k%d" % i for i in range(len(zle))))
        self.assertTrue(all(str(v).startswith("permanent:") for v in failed.values()), failed)
        self.assertNotIn(("EXPUNGE",), sp.prikazy)

    def test_08_hodnota_s_podmienkou_navyse_ostava_jednym_retazcom(self):
        mid = "<a@example.com> OR ALL"
        sp, applied, failed = self._spusti([("k1", mid)], {}, op="purge")
        self.assertEqual([p for p in sp.prikazy if p[0] == "SEARCH"], [("SEARCH", None, "HEADER", "Message-ID", '"%s"' % mid)])
        self.assertEqual(applied, {})
        self.assertIn("k1", failed)
        self.assertFalse([p for p in sp.prikazy if p[0] == "STORE"], "nič sa nesmie označiť na vymazanie")


if __name__ == "__main__":
    unittest.main()
