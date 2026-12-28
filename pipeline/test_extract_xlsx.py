"""Seam: extract_xlsx.extract_from_bytes(data, name) -> Document (bank_statement or receipts_ledger), through extract_csv.reading.
Run from impia/: python -m unittest discover -s pipeline -t .

Workbooks are built in memory with openpyxl. The point is what Excel does to a bank export (real date cells,
numbers without separators, a summary sheet before the operations, formulas without cached values) and what a
hostile file looks like (not a zip, an OLE container, a zip that announces gigabytes), not any bank's exact layout."""
import io, random, re, struct, unittest, zipfile
from datetime import date, datetime, timedelta
from time import perf_counter
from unittest.mock import patch
from openpyxl import Workbook
from pipeline import extract_xlsx
from pipeline.schema import DOUBTFUL


def book(*sheets, hidden=()) -> bytes:
    """(title, rows) pairs -> the bytes of an .xlsx"""
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets:
        ws = wb.create_sheet(title)
        ws.sheet_state = "hidden" if title in hidden else "visible"
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def rewritten(data: bytes, change, part=r"xl/worksheets/sheet\d+\.xml") -> bytes:
    """The same workbook with `change` applied to the XML of a part: what openpyxl cannot write itself."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as new:
        for i in old.infolist():
            xml = old.read(i)
            new.writestr(i.filename, change(xml.decode()).encode() if re.fullmatch(part, i.filename) else xml)
    return out.getvalue()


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
        self.assertEqual((extract_xlsx._text(True), extract_xlsx._text(False)), ("oui", "non"))
        self.assertEqual(extract_xlsx._text(" VIR ACME "), " VIR ACME ")
        self.assertEqual(extract_xlsx._text(0.1 + 0.2), "0.3")              # what a SUM leaves in the file: 0.30000000000000004


class Layouts(unittest.TestCase):
    def test_a_box_that_is_not_ticked_is_not_paid(self):
        doc = read(book(("2026", [["Date", "Client", "Montant", "Payé"], [date(2026, 1, 5), "ACME", 1000.0, False], [date(2026, 2, 6), "BETA", 500.0, True]])))
        self.assertEqual([l.amount for l in doc.bank.lines], [500.0])
        self.assertIn("1 ligne sans « Payé », non comptée (1 000,00 €).", doc.notes)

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
        self.assertLess(doc.confidence, DOUBTFUL)
        self.assertIn("« Feuil1 »", doc.notes[0])

    def test_columns_beyond_the_cap_are_dropped_not_fatal(self):
        wide = ["Date", "Libellé", "Montant"] + [f"c{i}" for i in range(100)]
        doc = read(book(("Feuil1", [wide, [date(2026, 1, 5), "VIR CLIENT A", 500.0] + [1] * 100])))
        self.assertEqual(pairs(doc), [("2026-01-05", 500.0)])

    def test_the_size_a_program_announces_for_a_sheet_is_not_trusted(self):
        rows = [["Date", "Libellé", "Montant"]] + [[date(2026, m, 5), f"VIR CLIENT {m}", 100.0] for m in range(1, 13)]
        for ref in ("A1", "A1:C7", "A1:XFD1048576"):
            data = rewritten(book(("Feuil1", rows)), lambda xml: re.sub(r'<dimension ref="[^"]*"', f'<dimension ref="{ref}"', xml))
            self.assertEqual(len(read(data).bank.lines), 12, ref)

    def test_the_last_row_libreoffice_writes_is_not_a_long_sheet(self):
        rows = [HEAD, [date(2026, 1, 5), "ACME", "Conseil", 10.0]]
        data = rewritten(book(("Janvier", rows), ("Février", [HEAD, [date(2026, 2, 5), "ACME", "Conseil", 10.0]])), lambda xml: xml.replace("</sheetData>", '<row r="1048576" hidden="false"/></sheetData>'))
        self.assertGreaterEqual(read(data).confidence, DOUBTFUL)

    def test_a_giant_text_repeated_by_reference_stays_small(self):
        rows = [["Date", "Libellé", "Référence", "Montant"]] + [[date(2026, 1, 5), "X" * 30_000, "X" * 30_000, 1.0]] * 50
        self.assertLess(sum(len(l.label) for l in read(book(("Feuil1", rows))).bank.lines), 50 * 1_000)

    def test_a_small_file_that_would_fill_the_memory_is_refused_before_openpyxl_opens_it(self):
        rows = [["Date", "Libellé", "Montant"], [date(2026, 1, 5), "VIR CLIENT A", 500.0]]
        giant_row = rewritten(book(("Feuil1", rows)), lambda xml: xml.replace("</sheetData>", '<row r="3">' + "<c/>" * 600_000 + "</row></sheetData>"))
        styles = rewritten(book(("Feuil1", rows)), lambda xml: xml.replace("</cellXfs>", "<xf/>" * 500_000 + "</cellXfs>"), part=r"xl/styles\.xml")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("xl/workbook.xml", random.Random(1).randbytes(20_000))
        liar = buf.getvalue().replace(struct.pack("<L", 20_000), struct.pack("<L", 10))        # announces 10 bytes, holds as many as it wants
        for data in (giant_row, styles, liar):
            with patch("openpyxl.load_workbook") as opened:
                self.assertTrue(read(data).notes[0].startswith(extract_xlsx.UNREADABLE))
            opened.assert_not_called()

    def test_a_long_sheet_title_does_not_block_the_reader(self):
        rows = [["Date", "Libellé", "Montant"], [date(2026, 1, 5), "VIR CLIENT A", 500.0]]
        for piece in ("2026", "01", "mars", "2e trim ", "trim 1 ", "T1", "20 "):          # short enough for a pattern that hesitates to end, minutes later
            named = rewritten(book(("Janvier", rows), ("Feuil2", rows)), lambda xml: xml.replace('name="Feuil2"', f'name="{piece * (208 // len(piece))}x"'), part=r"xl/workbook\.xml")
            start = perf_counter()
            self.assertIsNotNone(read(named).bank)
            self.assertLess(perf_counter() - start, 1, piece)

    def test_one_workbook_is_one_budget_of_rows(self):
        sheets = [(name, [HEAD] + [[date(2026, m, d), "ACME", "Conseil", 10.0] for d in range(1, 11)]) for m, name in enumerate(MONTHS, 1)]
        with patch.object(extract_xlsx, "MAX_SCANNED", 30):
            doc = read(book(*sheets))
        self.assertEqual(len(doc.bank.lines), 27)            # two sheets of a header and ten movements, then eight rows
        self.assertLess(doc.confidence, DOUBTFUL)
        with patch.object(extract_xlsx, "MAX_SHEETS", 3):
            doc = read(book(*sheets))
        self.assertEqual(len(doc.bank.lines), 30)
        self.assertLess(doc.confidence, DOUBTFUL)
        self.assertIn("9 feuilles", doc.notes[0])


HEAD = ["Date", "Client", "Prestation", "Montant"]
MONTHS = "Janvier Février Mars Avril Mai Juin Juillet Août Septembre Octobre Novembre Décembre".split()
BANK = ["Date", "Libellé", "Débit", "Crédit"]


class Sheets(unittest.TestCase):
    """A register is often a workbook: one sheet per month, receipts and expenses apart, a recap. One sheet read alone is a total too low."""
    RECEIPTS = [HEAD, [date(2026, 2, 3), "ACME", "Site", 900.0], [date(2026, 4, 10), "BETA", "Logo", 2100.0]]

    def assertRead(self, doc, amounts, doubt=()):
        self.assertIsNotNone(doc.bank, doc.notes)
        self.assertEqual(sorted(l.amount for l in doc.bank.lines if l.amount > 0), sorted(amounts))
        self.assertEqual(doc.confidence < DOUBTFUL, bool(doubt), doc.notes)
        for word in doubt:
            self.assertIn(word, doc.notes[0])

    def months(self, head=HEAD):
        return [(name, [head] + [[date(2026, m, 1 + k), "ACME", f"Mission {k}", 100.0] for k in range(m)] + [["Total", None, None, 100.0 * m]]) for m, name in enumerate(MONTHS, 1)]

    def test_the_twelve_months_are_added_and_the_recap_is_not(self):
        for recap in ([["Mois", "Recettes"]] + [[name, 100.0 * m] for m, name in enumerate(MONTHS, 1)],
                      [["Date", "Libellé", "Montant"]] + [[date(2026, m, 28), name, 100.0 * m] for m, name in enumerate(MONTHS, 1)]):
            doc = read(book(*self.months(), ("Récapitulatif", recap)))
            self.assertRead(doc, [100.0] * 78)
            self.assertEqual(doc.doc_type, "receipts_ledger")
            self.assertTrue(any("12 feuilles" in n and "« Récapitulatif »" in n for n in doc.notes), doc.notes)
            self.assertLess(len(doc.notes), 6, "twelve sheets say the same thing once")

    def test_receipts_and_expenses_on_two_sheets(self):
        expenses = ("Dépenses", [["Date", "Fournisseur", "Libellé", "Montant"]] + [[date(2026, 1, d), "Papeterie", "Cahiers", 10.0] for d in range(1, 11)])
        for sheets in ((("Recettes", self.RECEIPTS), expenses), (expenses, ("Recettes", self.RECEIPTS))):
            doc = read(book(*sheets))
            self.assertRead(doc, [900.0, 2100.0])
            self.assertTrue(any("« Dépenses »" in n for n in doc.notes), doc.notes)

    def test_a_hidden_sheet_is_left_out_and_named(self):
        doc = read(book(("2026", self.RECEIPTS), ("brouillon", [HEAD] + [[date(2026, 1, d), "essai", "essai", 9999.0] for d in range(1, 8)]), hidden=("brouillon",)))
        self.assertRead(doc, [900.0, 2100.0])
        self.assertTrue(any("masqué" in n and "« brouillon »" in n for n in doc.notes), doc.notes)

    def test_the_sheet_of_the_year_repeats_the_months(self):
        months = [(name, [HEAD, [date(2026, m, 5), "ACME", "Mission", 500.0]]) for m, name in enumerate(MONTHS, 1)]
        year = ("Année 2026", [HEAD] + [rows[1] for _, rows in months])
        for sheets in ([year, *months], [*months, year]):
            doc = read(book(*sheets))
            self.assertRead(doc, [500.0] * 12)
            self.assertTrue(any("« Année 2026 »" in n and "une seule fois" in n for n in doc.notes), doc.notes)
        other_words = ("Année 2026", [["Date", "Libellé", "Montant"]] + [[rows[1][0], f"Facture {i}", 500.0] for i, (_, rows) in enumerate(months)])
        self.assertRead(read(book(*months, other_words)), [500.0] * 12)
        half = ("2026", [HEAD, *[rows[1] for _, rows in months[:6]], *[[date(2026, m, 20), "BETA", "Mission", 90.0] for m in range(1, 7)]])
        self.assertRead(read(book(*months, half)), [90.0] * 6 + [500.0] * 12, doubt=("6 lignes", "« 2026 »", "une seule fois", "3 000,00 €"))

    def test_a_sheet_that_repeats_the_register_is_counted_once(self):
        paid = [[date(2026, m, 5), who, "Conseil", 400.0] for m, who in enumerate(("ACME", "BETA", "GAMMA", "DELTA", "ACME", "BETA"), 1)]
        doc = read(book(("Suivi", [HEAD] + paid), ("Clients pro", [["Date", "Client", "Montant"]] + [[d, who, amount] for d, who, _, amount in paid[:5]])))
        self.assertRead(doc, [400.0] * 6)
        self.assertTrue(any("5 lignes de « Clients pro » déjà dans « Suivi »" in n for n in doc.notes), doc.notes)
        self.assertRead(read(book(("Recettes", [HEAD] + paid), ("ACME", [HEAD, paid[0], paid[4]]))), [400.0] * 6, doubt=("2 lignes", "« ACME »", "une seule fois", "800,00 €"))

    def test_the_same_price_on_the_same_day_on_two_sheets_is_not_one_receipt(self):
        lessons = [[date(2026, 1, 7) + timedelta(days=7 * k), "", "Cours", 40.0] for k in range(12)]
        self.assertRead(read(book(("Lucas", [HEAD] + lessons), ("Emma", [HEAD] + lessons[:11]))), [40.0] * 23, doubt=("11 lignes", "« Emma »", "440,00 €", "si c'est une copie"))
        online = [HEAD, [date(2026, 1, 5), "", "Bougie", 20.0], [date(2026, 1, 9), "", "Savon", 8.0], [date(2026, 2, 5), "", "Bougie", 21.0]]
        market = [HEAD, [date(2026, 1, 5), "", "Bougie", 20.0], [date(2026, 1, 9), "", "Panier", 45.0], [date(2026, 3, 5), "", "Panier", 46.0]]
        self.assertRead(read(book(("Ventes en ligne", online), ("Marché", market))), [8.0, 20.0, 20.0, 21.0, 45.0, 46.0], doubt=("1 ligne", "20,00 €", "si c'est une copie"))
        lessons = [[date(2026, m, d), "", "", 60.0] for m in (1, 2, 3) for d in (6, 13)]
        a, b = [HEAD] + [[r[0], "Martin", "Séance", 60.0] for r in lessons], [HEAD] + [[date(2026, m, d), "Petit", "Séance", 60.0] for m in (1, 2, 3) for d in (6, 20, 27)]
        self.assertRead(read(book(("Cabinet A", a), ("Cabinet B", b))), [60.0] * 15)      # another patient: nothing to say

    def test_a_row_of_january_copied_in_february_is_counted_once_and_said(self):
        january = [[date(2026, 1, d), "ACME", "Conseil", 90.0] for d in (5, 12, 19)]
        february = [HEAD, january[2], [date(2026, 2, 2), "ACME", "Conseil", 90.0]]
        self.assertRead(read(book(("Janvier", [HEAD] + january), ("Février", february))), [90.0] * 4, doubt=("1 ligne", "« Février »", "une seule fois", "90,00 €"))

    def test_the_sheet_of_one_client_bears_its_name(self):
        paid = [[date(2026, m, 5), "ACME", "Conseil", 400.0] for m in range(1, 5)] + [[date(2026, 5, 5), "BETA", "Conseil", 400.0]]
        head, rows = ["Date", "Prestation", "Montant"], [[d, "Site", amount] for d, _, _, amount in paid[:4]]
        self.assertRead(read(book(("Recettes", [HEAD] + paid), ("ACME", [head] + rows))), [400.0] * 5)
        self.assertRead(read(book(("Recettes", [HEAD] + paid), ("Suivi web", [head] + rows))), [400.0] * 9, doubt=("4 lignes", "« Suivi web »", "1 600,00 €"))      # nothing names the client

    def test_two_accounts_are_added_and_said(self):
        work = [BANK, [date(2026, 2, 3), "VIR ACME", None, 1200.0], [date(2026, 2, 5), "VIR COMPTE PERSO", 1000.0, None]]
        home = [BANK, [date(2026, 2, 5), "VIR COMPTE PRO", None, 1000.0]] + [[date(2026, 2, d), "CB COURSES", 20.0, None] for d in range(6, 12)]
        self.assertRead(read(book(("Compte pro", work), ("Compte perso", home))), [1000.0, 1200.0], doubt=("« Compte pro »", "« Compte perso »", "additionnées"))
        self.assertRead(read(book(("Janvier", [BANK, [date(2026, 1, 3), "VIR ACME", None, 1200.0]]), ("Février", work))), [1200.0, 1200.0])
        self.assertRead(read(book(("Maison", work), ("Mairie", home))), [1000.0, 1200.0], doubt=("« Maison »", "additionnées"))       # « mai » is not in them

    def test_a_savings_account_and_unsold_work_are_left_out(self):
        for title, rows in (("Livret A", [BANK, [date(2026, 2, 5), "VIR COMPTE PRO", None, 1000.0]]), ("Devis", [HEAD, [date(2026, 1, 5), "GAMMA", "Refusé", 7000.0]]),
                            ("Factures émises", [HEAD, [date(2026, 1, 5), "ACME", "Site", 900.0], [date(2026, 1, 9), "GAMMA", "Impayée", 70.0]]), ("Budget 2027", [HEAD, [date(2027, 1, 5), "ACME", "", 7000.0]])):
            doc = read(book(("Encaissements", self.RECEIPTS), (title, rows)))
            self.assertRead(doc, [900.0, 2100.0])
            self.assertTrue(any(f"« {title} »" in n for n in doc.notes), doc.notes)

    def test_a_sheet_not_understood_is_said_only_when_it_holds_dated_amounts(self):
        unknown = [["Jour", "Qui", "Combien"], [date(2026, 3, 1), "GAMMA", 700.0]]
        self.assertRead(read(book(("Recettes", self.RECEIPTS), ("Marché de Noël", unknown))), [900.0, 2100.0], doubt=("« Marché de Noël »", "non lue"))
        for notes in ([["Taux", "21,2 %"], ["Nom", "Camille Fictive"]], [["Mois", "Heures"], ["Janvier", 12]], [["Titulaire", "Camille Fictive"], ["Solde au", date(2026, 3, 31), 1234.56]]):
            self.assertRead(read(book(("Recettes", self.RECEIPTS), ("Paramètres", notes))), [900.0, 2100.0])

    def test_a_sheet_that_nothing_proves_to_be_receipts_is_added_and_said(self):
        other = [["Date", "Libellé", "Montant"], [date(2026, 3, 1), "GAMMA", 700.0]]
        self.assertRead(read(book(("Recettes", self.RECEIPTS), ("Divers", other))), [700.0, 900.0, 2100.0], doubt=("« Divers »", "additionnées"))
        for title in ("Notes de frais", "Charges", "Déplacements", "Cotisations"):
            self.assertRead(read(book(("Recettes", self.RECEIPTS), (title, other))), [900.0, 2100.0])

    def test_an_account_and_a_register_are_not_added(self):
        account = [BANK, [date(2026, 2, 3), "VIR ACME", None, 900.0], [date(2026, 4, 10), "VIR BETA", None, 2100.0]]
        doc = read(book(("Banque", account), ("Recettes", self.RECEIPTS)))
        self.assertRead(doc, [900.0, 2100.0], doubt=("« Recettes »", "espèces", "à vérifier"))
        self.assertEqual((doc.doc_type, doc.bank.lines[0].label), ("bank_statement", "VIR ACME"))

    def test_a_workbook_that_cannot_be_read_says_what_to_change(self):
        doc = read(book(("Accueil", [["Mon activité"], ["Mode d'emploi"]]), ("2026", [["Jour", "Qui", "Combien"]] + [[date(2026, 3, d), "GAMMA", 700.0] for d in (1, 2, 3)])))
        self.assertIsNone(doc.bank)
        self.assertIn("« Combien »", doc.notes[0])

    def test_rows_hidden_by_a_filter_are_said(self):
        hide = lambda xml: xml.replace('<row r="4"', '<row r="4" hidden="1"')
        self.assertRead(read(rewritten(book(("Recettes", self.RECEIPTS + [[date(2026, 5, 2), "PERSO", "masqué", 700.0]])), hide)), [700.0, 900.0, 2100.0], doubt=("1 ligne masquée", "« Recettes »"))
        self.assertRead(read(rewritten(book(("Recettes", self.RECEIPTS + [[date(2025, 5, 2), "ACME", "filtre sur l'année", 700.0]])), hide)), [700.0, 900.0, 2100.0])


if __name__ == "__main__":
    unittest.main()
