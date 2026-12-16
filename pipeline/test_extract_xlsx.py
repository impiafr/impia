"""Seam: extract_xlsx.extract_from_bytes(data, name) -> Document (bank_statement), through extract_csv.extract_from_rows.
Run from impia/: python -m unittest discover -s pipeline -t .

Workbooks are built in memory with openpyxl. The point is what Excel does to a bank export (real date cells,
numbers without separators, a summary sheet before the operations, formulas without cached values) and what a
hostile file looks like (not a zip, an OLE container, a zip that announces gigabytes), not any bank's exact layout."""
import io, unittest, zipfile
from datetime import date, datetime
from openpyxl import Workbook
from pipeline import extract_xlsx


def book(*sheets) -> bytes:
    """(title, rows) pairs -> the bytes of an .xlsx"""
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets:
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def read(data: bytes, name="export.xlsx"):
    return extract_xlsx.extract_from_bytes(data, name)


def pairs(doc):
    return [(l.date, l.amount) for l in doc.bank.lines]


class Cells(unittest.TestCase):
    def test_dates_numbers_and_blanks_become_the_strings_the_csv_reader_parses(self):
        self.assertEqual(extract_xlsx._text(datetime(2026, 3, 28, 14, 5)), "2026-03-28")
        self.assertEqual(extract_xlsx._text(date(2026, 3, 28)), "2026-03-28")
        self.assertEqual(extract_xlsx._text(702.0), "702.0")
        self.assertEqual(extract_xlsx._text(-1234.56), "-1234.56")
        self.assertEqual(extract_xlsx._text(12), "12")
        self.assertEqual(extract_xlsx._text(None), "")
        self.assertEqual(extract_xlsx._text(True), "")
        self.assertEqual(extract_xlsx._text(" VIR ACME "), " VIR ACME ")


class Layouts(unittest.TestCase):
    def test_qonto_style_sheet_with_real_date_cells_numbers_status_and_reference(self):
        data = book(("Transactions", [
            ["Date de l'opération", "Nom de la contrepartie", "Montant total (TTC)", "Statut", "Référence"],
            [datetime(2026, 7, 15), "ACME SAS", 1200.0, "Exécuté", "F-2026-07"],
            [datetime(2026, 8, 3), "Loyer bureau", -450.5, "Exécuté", None],
            [datetime(2026, 8, 20), "Client X", 300.0, "Rejeté", "F-2026-08"],
        ]))
        doc = read(data)
        self.assertEqual(pairs(doc), [("2026-07-15", 1200.0), ("2026-08-03", -450.5)])
        self.assertEqual(doc.bank.year, 2026)
        self.assertIn("F-2026-07", doc.bank.lines[0].label)
        self.assertTrue(any("1 ligne ignorée (statut" in n for n in doc.notes), doc.notes)

    def test_debit_credit_columns_text_dates_preamble_and_solde_row(self):
        data = book(("Feuil1", [
            ["Compte", "FR76 0000 0000 0000 0000 0000 000"],
            ["Période", "01/01/2026 - 31/12/2026"],
            [],
            ["Date", "Libellé", "Débit", "Crédit"],
            ["28/03/2026", "VIR BOUTIQUE C26-01", None, "702,00"],
            ["31/03/2026", "VIR SORTANT AV26-01", "72,00", None],
            ["31/03/2026", "Solde au 31/03/2026", None, "630,00"],
        ]))
        doc = read(data)
        self.assertEqual(pairs(doc), [("2026-03-28", 702.0), ("2026-03-31", -72.0)])
        self.assertTrue(any("2 lignes ignorées avant l'en-tête" in n for n in doc.notes), doc.notes)

    def test_the_sheet_with_the_most_rows_wins_over_a_summary_sheet(self):
        summary = [["Relevé 2026"], ["Solde", 1000.0]]
        ops = [["Date", "Libellé", "Montant"]] + [[date(2026, m, 1), f"VIR CLIENT {m}", 100.0 * m] for m in range(1, 7)]
        doc = read(book(("Résumé", summary), ("Opérations", ops)))
        self.assertEqual(len(doc.bank.lines), 6)
        self.assertTrue(any("« Opérations »" in n for n in doc.notes), doc.notes)

    def test_single_sheet_gets_no_workbook_note(self):
        doc = read(book(("Feuil1", [["Date", "Libellé", "Montant"], [date(2026, 1, 5), "VIR CLIENT A", 500.0]])))
        self.assertFalse(any("Classeur" in n for n in doc.notes), doc.notes)

    def test_headerless_sheet_is_inferred_from_the_values(self):
        rows = [[date(2026, 1, 5), "VIR CLIENT A", 500.0], [date(2026, 2, 5), "PRLV ASSURANCE", -80.0], [date(2026, 3, 5), "VIR CLIENT B", 250.0]]
        doc = read(book(("Feuil1", rows)))
        self.assertEqual(pairs(doc), [("2026-01-05", 500.0), ("2026-02-05", -80.0), ("2026-03-05", 250.0)])

    def test_recognised_header_without_readable_dates_leaves_bank_empty(self):
        doc = read(book(("Feuil1", [["Date", "Libellé", "Montant"], ["semaine 1", "VIR ACME", 100.0]])))
        self.assertIsNone(doc.bank)
        self.assertTrue(any(n.startswith("aucune ligne datée") for n in doc.notes), doc.notes)

    def test_formulas_without_cached_values_read_as_empty_cells(self):
        wb = Workbook()
        ws = wb.active
        ws.append(["Date", "Libellé", "Montant"])
        ws.append([date(2026, 1, 5), "VIR CLIENT A", "=500*1"])
        buf = io.BytesIO()
        wb.save(buf)
        self.assertIsNone(read(buf.getvalue()).bank)      # no amount value anywhere: refused like any export without amounts

    def test_empty_workbook(self):
        doc = read(book(("Feuil1", [])))
        self.assertIsNone(doc.bank)
        self.assertIn("Fichier Excel vide", doc.notes)


class Guards(unittest.TestCase):
    def test_not_a_zip_is_unreadable(self):
        doc = read(b"%PDF-1.4 not a workbook")
        self.assertIsNone(doc.bank)
        self.assertTrue(doc.notes[0].startswith(extract_xlsx.UNREADABLE), doc.notes)

    def test_ole_container_old_xls_or_password_protected_is_unreadable(self):
        doc = read(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
        self.assertTrue(doc.notes[0].startswith(extract_xlsx.UNREADABLE), doc.notes)

    def test_zip_without_workbook_parts_is_unreadable(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("hello.txt", b"not a workbook")
        self.assertTrue(read(buf.getvalue()).notes[0].startswith(extract_xlsx.UNREADABLE))

    def test_zip_that_announces_too_much_is_refused_before_parsing(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("xl/worksheets/sheet1.xml", b"0" * (2 * 1024 * 1024))
        old = extract_xlsx.MAX_UNZIPPED
        extract_xlsx.MAX_UNZIPPED = 1024 * 1024
        try:
            doc = read(buf.getvalue())
        finally:
            extract_xlsx.MAX_UNZIPPED = old
        self.assertTrue(doc.notes[0].startswith(extract_xlsx.UNREADABLE), doc.notes)
        self.assertIn("décompressé", doc.notes[0])

    def test_rows_beyond_the_cap_are_not_read(self):
        old = extract_xlsx.MAX_ROWS
        extract_xlsx.MAX_ROWS = 3
        try:
            rows = [["Date", "Libellé", "Montant"]] + [[date(2026, 1, d), f"VIR {d}", 10.0] for d in range(1, 10)]
            doc = read(book(("Feuil1", rows)))
        finally:
            extract_xlsx.MAX_ROWS = old
        self.assertEqual(len(doc.bank.lines), 2)     # the header and two movements are the three rows kept

    def test_columns_beyond_the_cap_are_dropped_not_fatal(self):
        wide = ["Date", "Libellé", "Montant"] + [f"c{i}" for i in range(100)]
        doc = read(book(("Feuil1", [wide, [date(2026, 1, 5), "VIR CLIENT A", 500.0] + [1] * 100])))
        self.assertEqual(pairs(doc), [("2026-01-05", 500.0)])


if __name__ == "__main__":
    unittest.main()
