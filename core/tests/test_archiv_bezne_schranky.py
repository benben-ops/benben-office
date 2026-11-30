"""Archív na bežných schránkach (27. 11. 2026): predtým sa hľadal len Gmail priečinok \\All a archivácia inde vždy zlyhala.
Poradie: \\All → special-use \\Archive → bežný názov → založenie priečinka vedľa Koša. Náhradná schránka v pamäti, žiadna sieť."""
import unittest

from tests import helpers
from src.connectors import imap_client as ic


class Schranka(helpers.FakeIMAP):
    """FakeIMAP s vlastným zoznamom priečinkov a so zakladaním priečinka."""
    def __init__(self, riadky, smie_zalozit=True, **kw):
        super().__init__(with_all_folder=False, **kw)
        self.riadky, self.smie_zalozit, self.zalozene = list(riadky), smie_zalozit, []

    def list(self):
        return "OK", [r.encode() for r in self.riadky]

    def create(self, nazov):
        if not self.smie_zalozit:
            return "NO", [b"nie"]
        self.zalozene.append(nazov.strip('"'))
        self.riadky.append('(\\HasNoChildren) "." "%s"' % nazov.strip('"'))
        return "OK", [b"ok"]

    def subscribe(self, nazov):
        return "OK", [b"ok"]


INBOX, KOS = '(\\HasChildren) "." "INBOX"', '(\\HasNoChildren \\Trash) "." "INBOX.Trash"'


class TArchivBezneSchranky(unittest.TestCase):
    def test_gmail_all(self):
        s = Schranka(['(\\HasNoChildren) "/" "INBOX"', '(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"'])
        self.assertEqual(ic._archive_folder(s), ("[Gmail]/All Mail", True))

    def test_special_use_archive_a_nazov(self):
        self.assertEqual(ic._archive_folder(Schranka([INBOX, KOS, '(\\HasNoChildren \\Archive) "." "INBOX.Stare"'])), ("INBOX.Stare", False))
        self.assertEqual(ic._archive_folder(Schranka([INBOX, KOS, '(\\HasNoChildren \\UnMarked) "." "INBOX.Archive"'])), ("INBOX.Archive", False))
        self.assertEqual(ic._archive_folder(Schranka(['(\\HasNoChildren) "/" "INBOX"', '(\\HasNoChildren) "/" "Archív"'])), ("Archív", False))

    def test_bez_archivu_nezaklada_bez_pokynu(self):
        s = Schranka([INBOX, KOS])
        self.assertEqual(ic._archive_folder(s), (None, False))
        self.assertEqual(s.zalozene, [])

    def test_zalozenie_vedla_kosa(self):
        s = Schranka([INBOX, KOS])
        self.assertEqual(ic._archive_folder(s, create=True), ("INBOX.Archive", False))
        self.assertEqual(s.zalozene, ["INBOX.Archive"])
        self.assertEqual(ic._archive_folder(s), ("INBOX.Archive", False))                     # druhý raz sa už nájde
        t = Schranka(['(\\HasNoChildren) "/" "INBOX"', '(\\HasNoChildren \\Trash) "/" "Trash"'])
        self.assertEqual(ic._archive_folder(t, create=True), ("Archive", False))              # Kôš v koreni → archív v koreni

    def test_zalozenie_zlyha(self):
        self.assertEqual(ic._archive_folder(Schranka([INBOX, KOS], smie_zalozit=False), create=True), (None, False))

    def test_hromadny_archiv_na_beznej_schranke(self):
        s = Schranka([INBOX, KOS, '(\\HasNoChildren) "." "INBOX.Archive"'], flags={7: set(), 8: set()})
        with helpers.patched_imap(s):
            applied, failed = ic.bulk_archive_detail({"id": "x"}, [7, 8])
        self.assertEqual((sorted(applied), failed), ([7, 8], {}))
        self.assertEqual(sorted(s.folders.get("INBOX.Archive", {})), [7, 8])


if __name__ == "__main__":
    unittest.main()
