"""Prevod tela mailu na text (18. 11. 2026, src/connectors/imap_client.py: _tidy_text, _html_to_text, _extract_body).
Vymyslené správy – bez siete a bez databázy."""
import os
import sys
import unittest
from email.message import EmailMessage

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.connectors import imap_client as ic  # noqa: E402

HTML = ('<html><head><style>.a{color:red}</style></head><body><p>Vážený zákazník,</p>'
        '<table><tr><th>Tovar</th><th>Počet</th><th>Cena</th></tr>'
        '<tr><td>  Batéria &amp; nabíjačka </td><td>1 ks</td><td>119&nbsp;€</td></tr><tr><td></td></tr></table>'
        '<p>Podrobnosti <a href="https://example.com/x?a=1&amp;b=2"><b>tu</b></a>'
        '<a href="https://example.com/obrazok"><img src="x"></a></p><ul><li>jedna<li>dva</ul></body></html>')


def sprava(text, html=None):
    m = EmailMessage()
    m.set_content(text)
    if html is not None:
        m.add_alternative(html, subtype="html")
    return m


class TeloMailu(unittest.TestCase):
    def test_html_tabulka_odkaz_zoznam(self):
        t = ic._html_to_text(HTML)
        self.assertIn("Tovar | Počet | Cena", t)
        self.assertIn("Batéria & nabíjačka | 1 ks | 119 €", t)
        self.assertIn("[tu](https://example.com/x?a=1&b=2)", t)
        self.assertIn("- jedna\n- dva", t)
        self.assertNotIn("color:red", t)
        self.assertNotIn("obrazok", t)            # odkaz bez textu (obrázok) sa nevkladá

    def test_dlhy_odkaz_ostane_len_popis(self):
        t = ic._html_to_text('<a href="https://example.com/' + "x" * 900 + '">Otvoriť</a>')
        self.assertEqual(t, "Otvoriť")

    def test_dobry_text_ma_prednost_pred_html(self):
        b = ic._extract_body(sprava("Dobrý deň,\r\n\r\n    odsadený text\r\n\r\n\r\n\r\ns pozdravom\r\n> citát", "<p>INE</p>"), 4000)
        self.assertEqual(b, "Dobrý deň,\n\nodsadený text\n\ns pozdravom\n> citát")

    def test_text_zo_samych_medzier_pouzije_html(self):
        b = ic._extract_body(sprava("Objednávka\r\n" + "            \r\n" * 80 + "   119 €\r\n", HTML), 4000)
        self.assertIn("Batéria & nabíjačka | 1 ks | 119 €", b)

    def test_vypisane_styly_sa_odstrania(self):
        text = ("Ahoj\n\n    @media only screen and (max-width:600px){\n .a{width:100% !important;}\n /* x */\n"
                " .b td{display:block}\n }\n .c{color:red}\nKoniec {nie štýl}")
        self.assertEqual(ic._extract_body(sprava(text), 4000), "Ahoj\n\nKoniec {nie štýl}")
        self.assertIn("Vážený zákazník", ic._extract_body(sprava(text, HTML), 4000))   # so štýlmi v texte → HTML časť

    def test_limit_znakov(self):
        self.assertEqual(len(ic._extract_body(sprava("a " * 5000), 4000)), 4000)


if __name__ == "__main__":
    unittest.main()
