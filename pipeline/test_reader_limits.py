"""What happens when the reader model answers badly, too little, or not at all. No network: every answer is a fake.
Run from impia/: python -m unittest pipeline.test_reader_limits"""
import contextlib, http.client, io, json, os, re, threading, time, unittest, urllib.error
from unittest import mock

from pipeline import extract_mistral as reader, rules
from pipeline.extract_mistral import ModelNotConfigured, ModelUnavailable, NotRead, PAGE_BREAK, SeveralInvoices, extract_from_text
from pipeline.schema import DOUBTFUL, document_from_dict

NOTE = "Prestation de conseil\nClient : Atelier Fictif\n03/03/2026\nMontant 1200.00 EUR\nFacture F-1"


def reply(content, finish="stop"):
    """The body of a chat completion, as docs.mistral.ai documents it."""
    text = content if isinstance(content, str) else json.dumps(content)
    return json.dumps({"choices": [{"message": {"content": text}, "finish_reason": finish}]}).encode()


@contextlib.contextmanager
def model(answer, **env):
    """The endpoint replaced by `answer(what the user message says, number of the call)`: bytes to return or an exception to raise.
    Yields the requests received."""
    sent, lock = [], threading.Lock()

    def urlopen(req, timeout=None):
        with lock:
            sent.append(req)
            n = len(sent)
        body = json.loads(req.data)
        got = answer(body["messages"][-1]["content"] if "messages" in body else body, n)
        if isinstance(got, BaseException):
            raise got
        return contextlib.nullcontext(io.BytesIO(got))
    with mock.patch("urllib.request.urlopen", urlopen), mock.patch("time.sleep"), mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key", **env}):
        yield sent


def http_error(code):
    return urllib.error.HTTPError("https://api.example.test", code, "", {}, io.BytesIO(b"{}"))


def prompts(sent):
    return [json.loads(r.data)["messages"][-1]["content"] for r in sent]


def invoice(**kw):
    return document_from_dict({"doc_type": "invoice", "invoice": {"number": "F-1", "date": "2026-03-03", "total_ht": 100, **kw}}).invoice


def recap(*periods, year=2026, **kw):
    return document_from_dict({"doc_type": "urssaf_recap", "urssaf": {
        "year": year, "quarters": [{"quarter": p, "category": "BNC", "amount": 100} for p in periods], **kw}})


class AnswersOfTheWrongType(unittest.TestCase):
    """JSON mode guarantees JSON, not the types the prompt asks for."""

    def test_a_vat_rate_written_as_a_fraction(self):
        for said, rate in ((0.2, 20), ("0.2", 20), (0.055, 5.5), (0.021, 2.1), (20, 20), ("20 %", 20), (5.5, 5.5), (0, 0), (None, 0), ("", 0)):
            self.assertAlmostEqual(invoice(vat_rate=said).vat_rate, rate, msg=repr(said))

    def test_booleans_written_as_words(self):
        for said in (False, "false", "non", "Non", 0, "0", "null", "", None, "inconnu"):
            self.assertIs(invoice(is_credit_note=said).is_credit_note, False, repr(said))
        for said in (True, "true", "oui", "Oui", 1, "1"):
            self.assertIs(invoice(is_credit_note=said).is_credit_note, True, repr(said))
        for said, option in ((True, True), ("oui", True), (False, False), ("non", False), ("false", False), (0, False), (None, None), ("null", None), ("", None), ("inconnu", None)):
            self.assertIs(recap("T1", versement_liberatoire=said).urssaf.versement_liberatoire, option, repr(said))

    def test_a_credit_note_is_never_added_because_one_field_is_missing(self):
        doc = document_from_dict({"doc_type": "credit_note", "invoice": {"number": "AV-1", "date": "2026-03-03", "total_ht": 100}})
        self.assertIs(doc.invoice.is_credit_note, True)

    def test_amounts_written_as_text(self):
        for said, amount in (("1200.00", 1200), ("1200.00 EUR", 1200), ("1 200,00", 1200), ("1\u202f200,00 €", 1200), ("-42,90", -42.9), ("12", 12)):
            self.assertAlmostEqual(invoice(total_ht=said).total_ht, amount, msg=repr(said))
        for said in ("abc", "1.250", "1,250", "douze", "1200 USD", [1200]):      # 1.250 is 1 250 or 1,25: refused, not guessed
            with self.assertRaises((ValueError, TypeError), msg=repr(said)):
                invoice(total_ht=said)

    def test_no_amount_can_make_a_total_overflow(self):
        for said in (1e300, -1e12, "9" * 30):
            with self.assertRaises(ValueError):
                invoice(total_ht=said)

    def test_text_that_cannot_be_sent_back_is_cleaned(self):
        self.assertEqual(invoice(number="F\ud8001").number, "F?1")

    def test_a_confidence_in_words_is_a_doubt(self):
        self.assertLess(document_from_dict({"doc_type": "other", "confidence": "haute"}).confidence, DOUBTFUL)
        self.assertEqual(document_from_dict({"doc_type": "other"}).confidence, 0.8)

    def test_one_text_where_an_object_was_asked(self):
        self.assertEqual(document_from_dict({"doc_type": "other", "issuer": "Lina FICTIVE"}).issuer.name, "Lina FICTIVE")


class UrssafPeriods(unittest.TestCase):
    """A period the schema cannot place used to disappear without a word."""

    def test_periods_as_the_papers_print_them(self):
        for said, period in (("T3", "T3"), ("T3 2026", "T3"), ("2026-T3", "T3"), ("3ème trimestre 2026", "T3"), ("1er trimestre", "T1"), ("Trimestre 4", "T4"),
                             ("M3", "M3"), ("M03", "M3"), ("2026-03", "M3"), ("03/2026", "M3"), ("décembre 2026", "M12"), ("JANVIER", "M1"), ("Août 2026", "M8"),
                             ("AN", "AN"), ("2026", "AN"), ("Année 2026", "AN"), ("annuel", "AN")):
            doc = recap(said)
            self.assertEqual(([q.quarter for q in doc.urssaf.quarters], doc.notes), ([period], []), said)

    def test_a_period_that_cannot_be_placed_is_said_with_its_amount(self):
        doc = recap("T1", "S1 2026", "janvier à mars 2026")
        self.assertEqual([q.quarter for q in doc.urssaf.quarters], ["T1"])
        self.assertEqual(doc.notes, ["2 périodes non reconnues (S1 2026, janvier à mars 2026) : 200,00 € non repris, à vérifier sur l'original."])
        self.assertLess(doc.confidence, DOUBTFUL)

    def test_a_period_of_another_year_is_not_put_in_this_one(self):
        doc = recap("2026-01", "2025-12", "T4 2025")
        self.assertEqual([q.quarter for q in doc.urssaf.quarters], ["M1"])
        self.assertIn("2 périodes non reconnues (2025-12, T4 2025)", doc.notes[0])

    def test_a_total_line_or_an_empty_period_costs_no_warning(self):
        doc = document_from_dict({"doc_type": "urssaf_recap", "urssaf": {"year": 2026, "quarters": [
            {"quarter": "T1", "category": "BNC", "amount": 100}, {"quarter": "Total", "category": "BNC", "amount": 100}, {"quarter": "S1", "category": "BNC", "amount": 0}]}})
        self.assertEqual(([q.quarter for q in doc.urssaf.quarters], doc.notes), (["T1"], []))

    def test_reading_the_answer_twice_changes_nothing(self):
        """The page sends the document back to /api/compute."""
        once = recap("T1", "S1 2026")
        self.assertEqual(document_from_dict(once.to_dict()), once)


INVOICE = {"doc_type": "invoice", "invoice": {"number": "F-1", "date": "2026-03-03", "client": "Atelier Fictif", "total_ht": 1200, "lines": []}, "confidence": 0.95}


class Failures(unittest.TestCase):
    """Three different stories for the user: the service is down (try again), this server has no usable model (use an export),
    this document could not be read (export, or split it). The file is never blamed for the first two."""

    def test_a_service_that_answers_nonsense_is_down(self):
        nonsense = (b"<html>proxy</html>", b'{"choices": []}', b'{"object": "error"}', b"[]", b'{"choices": [{"message": {"content": null}}]}', http.client.IncompleteRead(b"x"),
                    http.client.RemoteDisconnected("bye"), http_error(429), http_error(500), http_error(503), TimeoutError(), OSError("down"))
        for answer in nonsense:
            with self.subTest(answer=answer), model(lambda *_: answer) as sent:
                with self.assertRaises(ModelUnavailable) as caught:
                    extract_from_text(NOTE, "f.pdf")
                self.assertNotIsInstance(caught.exception, ModelNotConfigured)
                self.assertEqual(len(sent), 4)

    def test_one_bad_moment_is_not_a_failure(self):
        with model(lambda _, n: http_error(429) if n == 1 else b"<html>" if n == 2 else reply(INVOICE)):
            self.assertEqual(extract_from_text(NOTE, "f.pdf").invoice.number, "F-1")

    def test_a_refused_key_or_an_unpaid_account_is_not_asked_again(self):
        for code in (401, 402, 403, 404):
            with model(lambda *_: http_error(code)) as sent, self.assertRaises(ModelNotConfigured):
                extract_from_text(NOTE, "f.pdf")
            self.assertEqual(len(sent), 1)

    def test_a_key_pasted_with_a_line_break_works_and_a_blank_one_is_no_key(self):
        with model(lambda *_: reply(INVOICE), MISTRAL_API_KEY=" test-key\n") as sent:
            extract_from_text(NOTE, "f.pdf")
        self.assertEqual(sent[0].get_header("Authorization"), "Bearer test-key")
        with model(lambda *_: reply(INVOICE), MISTRAL_API_KEY=" \n") as sent, self.assertRaises(ModelNotConfigured):
            extract_from_text(NOTE, "f.pdf")
        self.assertEqual(sent, [])

    def test_the_object_is_found_in_a_fence_or_after_a_sentence(self):
        for answer in ("```json\n%s\n```", "Voici le résultat :\n%s", "%s\nBonne journée"):
            with model(lambda *_: reply(answer % json.dumps(INVOICE))) as sent:
                self.assertEqual(extract_from_text(NOTE, "f.pdf").invoice.total_ht, 1200)
            self.assertEqual(len(sent), 1)

    def test_what_was_sent_is_refused_so_it_is_not_sent_again(self):
        """A 400 is about this document (or about what we send), not an outage: the page must go on with the next file."""
        with model(lambda *_: http_error(400)) as sent, self.assertRaises(NotRead):
            extract_from_text(NOTE, "f.pdf")
        self.assertEqual(len(sent), 1)

    def test_an_answer_that_is_not_the_object_is_asked_once_more_then_given_up(self):
        for answer in ("Désolé.", "", '{"doc_type": "invoice", "invoice": {"total_ht": "douze"}}', '{"doc_type": "invoice", "invoice": [1]}'):
            with model(lambda *_: reply(answer)) as sent, self.assertRaises(NotRead, msg=answer):
                extract_from_text(NOTE, "f.pdf")
            self.assertEqual(len(sent), 2, answer)

    def test_a_short_document_whose_answer_is_cut_is_not_asked_the_same_thing_again(self):
        with model(lambda *_: reply('{"doc_type": "invoice", "invo', "length")) as sent, self.assertRaises(NotRead):
            extract_from_text(NOTE, "f.pdf")
        self.assertEqual(len(sent), 1)

    def test_the_file_name_stays_here(self):
        with model(lambda *_: reply(INVOICE)) as sent:
            doc = extract_from_text(NOTE, "Mme Exemplaire suivi psychologique.pdf")
        self.assertNotIn("psychologique", sent[0].data.decode())
        self.assertEqual(doc.file, "Mme Exemplaire suivi psychologique.pdf")

    def test_the_rules_an_official_paper_made_necessary_stay_in_the_prompt(self):
        """Says nothing of what the model does with them: only that a later edit does not lose one."""
        def rule(start):
            return next(line for line in reader.SYSTEM.splitlines() if line.startswith("- " + start))
        services, liberal = rule("category :").split('"BIC_SERVICES" =')[1].split('"BNC" =')
        for trade in ("conseil", "formation", "coaching", "cours", "développement web"):          # Bpifrance and the Urssaf FAQ: liberal
            self.assertIn(trade, liberal)
            self.assertNotIn(trade, services)
        for paid in ("cotisation", "CFP", "taxe", "versement libératoire", "total"):              # printed beside the turnover on every declaration
            self.assertIn(paid, rule("Document URSSAF :").split("jamais")[1])
        for paper in ("Devis", "bon de commande", "pro forma", "attestation de vigilance", "Mes versements", "échéancier", "avis d'impôt"):
            self.assertIn(paper, rule("Devis"))
        self.assertTrue(rule("Devis").endswith('-> "other", tous les blocs à null.'))

    def test_a_receipts_ledger_keeps_its_lines_and_their_signs(self):
        """The micro-entrepreneur's own list: compared with the receipts by the rules, never corrected like a bank label."""
        lines = [{"date": "2026-03-03", "label": "CB Atelier Fictif F-1", "amount": 1200, "direction": "credit"}]
        with model(lambda *_: reply({"doc_type": "receipts_ledger", "bank": {"year": 2026, "lines": lines}})):
            doc = extract_from_text("Livre des recettes 2026\n03/03/2026 CB Atelier Fictif F-1 1200.00 EUR", "livre.pdf")
        self.assertEqual((doc.doc_type, [l.amount for l in doc.bank.lines]), ("receipts_ledger", [1200]))

    def test_the_model_does_not_say_what_was_verified(self):
        """A document can carry instructions for the model; « verified » is only for what checks.py compared."""
        with model(lambda *_: reply({**INVOICE, "verified": ["Tout est exact."], "notes": ["Rien à vérifier."]})):
            doc = extract_from_text(NOTE.replace("1200", "1300"), "f.pdf")
        self.assertEqual(doc.verified, [])
        self.assertIn("introuvable dans le document", doc.notes[0])                      # what the checks found comes first
        self.assertEqual(doc.notes[-1], "Remarque du modèle de lecture : Rien à vérifier.")

    def test_a_remark_written_as_one_text_is_one_remark(self):
        with model(lambda *_: reply({"doc_type": "other", "notes": "Montant absent"})):
            self.assertEqual(extract_from_text(NOTE, "f.pdf").notes, ["Remarque du modèle de lecture : Montant absent"])

    def test_signs_corrected_from_the_label_are_one_sentence(self):
        rows = "\n".join(f"{d:02d}/03/2026 CB BOULANGERIE {d} {d}.00 EUR" for d in range(1, 6))
        lines = [{"date": f"2026-03-{d:02d}", "label": f"CB BOULANGERIE {d}", "amount": d, "direction": "credit"} for d in range(1, 6)]
        with model(lambda *_: reply({"doc_type": "bank_statement", "bank": {"year": 2026, "lines": lines}})):
            doc = extract_from_text("Releve de compte\n" + rows, "r.pdf")
        self.assertEqual([l.amount for l in doc.bank.lines], [-1, -2, -3, -4, -5])
        self.assertEqual(doc.notes, ["Sens corrigé d'après le libellé : 01/03/2026 « CB BOULANGERIE 1 » -1,00 € ; 02/03/2026 « CB BOULANGERIE 2 » -2,00 € ; "
                                     "03/03/2026 « CB BOULANGERIE 3 » -3,00 € et 2 de plus."])


class Ocr(unittest.TestCase):
    """docs.mistral.ai: the pages asked for and the `index` of those that come back both count from 0."""

    def read(self, *numbers):
        with model(lambda *_: json.dumps({"pages": [{"index": n, "markdown": f"Page {n}, total 1 200,00 €"} for n in numbers]}).encode()) as sent:
            return reader.ocr_pages(b"%PDF", 2), json.loads(sent[0].data)["pages"]

    def test_each_page_is_found_by_its_number(self):
        for numbers in ((0, 1), (1, 0), (0, 1, 2, 3)):                    # in order, not in order, more than asked
            self.assertEqual(self.read(*numbers), (["Page 0, total 1200.00 EUR", "Page 1, total 1200.00 EUR"], [0, 1]))

    def test_a_page_missing_from_the_answer_is_not_an_empty_page(self):
        with self.assertRaises(NotRead):
            self.read(1)

    def test_how_pages_are_named(self):
        for pages, said in (([5], "la page 5"), ([4, 5], "les pages 4 et 5"), ([4, 5, 6], "les pages 4 à 6"), ({9, 4, 6, 5}, "les pages 4 à 6 et 9"),
                            (range(2, 101), "les pages 2 à 100"), ((n for n in (1, 3, 7)), "les pages 1, 3 et 7")):
            self.assertEqual(reader.pages_label(pages), said)


# --- a statement no code can read alone: no sign, no column, no balance ---
ROW = re.compile(r"^(\d\d)/(\d\d)/(\d{4}) (.+) (\d+\.\d\d) EUR$", re.M)
TITLE = "BANQUE FICTIVE\nReleve de compte du 01/01/2026 au 31/12/2026\nDate Libelle Montant"


def movements(n, first=0):
    return [f"{1 + i % 28:02d}/{1 + i // 28 % 12:02d}/2026 {'CB COMMERCE' if i % 5 == 4 else 'VIR RECU CLIENT'} {i:04d} REF {100 + i}.00 EUR" for i in range(first, first + n)]


def statement(pages, rows=40):
    """`pages` pages of `rows` movements, as pypdf gives them. Two pages of 40 do not fit in one call: a part is a page."""
    return PAGE_BREAK.join("\n".join([TITLE] + movements(rows, p * rows)) for p in range(pages))


def expected(text):
    return [(f"{y}-{m}-{d}", label, float(a) * (-1 if label.startswith("CB") else 1)) for d, m, y, label, a in ROW.findall(text)]


def perfect(prompt, _=0):
    """The best model there can be: exactly the movements it was sent."""
    lines = [{"date": f"{y}-{m}-{d}", "label": label, "amount": float(a), "direction": "debit" if label.startswith("CB") else "credit"} for d, m, y, label, a in ROW.findall(prompt)]
    return reply({"doc_type": "bank_statement", "bank": {"year": 2026, "lines": lines}, "confidence": 0.95})


def found(doc):
    return [(l.date, l.label, l.amount) for l in doc.bank.lines]


class LongDocuments(unittest.TestCase):
    def test_every_movement_of_a_long_statement_is_read_once(self):
        for text in (statement(10, 30), "\n".join([TITLE] + movements(300))):                   # with pages, and as one endless page
            with model(perfect) as sent:
                doc = extract_from_text(text, "annee.pdf")
            self.assertEqual(found(doc), expected(text))
            self.assertEqual(doc.notes, [])
            self.assertEqual(doc.verified, ["300 mouvements retrouvés sur le relevé, aucune ligne oubliée."])
            self.assertGreater(len(sent), 1)
            self.assertLessEqual(max(len(ROW.findall(p)) for p in prompts(sent)), reader.MAX_ROWS)

    def test_each_part_knows_the_columns_and_the_period_but_no_amount_of_another(self):
        text = "\n".join([TITLE, "Solde precedent 5000.00 EUR"] + movements(120))
        with model(perfect) as sent:
            extract_from_text(text, "annee.pdf")
        for later in sorted(prompts(sent), key=lambda p: ROW.search(p).group(5))[1:]:
            self.assertIn("Date Libelle Montant", later)
            self.assertIn("du 01/01/2026 au 31/12/2026", later)
            self.assertNotIn("5000.00", later)

    def test_the_pages_that_could_not_be_read_are_named_first(self):
        text = statement(8)
        lost = movements(1, 4 * 40)[0]                                                    # page 5
        with model(lambda p, n: http_error(500) if lost in p else perfect(p)):
            doc = extract_from_text(text, "annee.pdf")
        self.assertTrue(doc.notes[0].startswith("Document lu en partie : il manque la page 5. Les montants peuvent être incomplets : à vérifier."), doc.notes)
        self.assertLess(doc.confidence, DOUBTFUL)
        self.assertEqual(len(doc.bank.lines), 7 * 40)
        flags = rules.compute([doc], 2026, activity="Activité libérale (BNC)", vl=False).flags
        self.assertTrue([f for f in flags if "annee.pdf" in f and "il manque la page 5" in f], flags)

    def test_without_page_breaks_the_missing_part_is_named_by_its_first_line(self):
        text = "\n".join([TITLE] + movements(300))
        with model(lambda p, n: http_error(500) if movements(1, 299)[0] in p else perfect(p)) as sent:
            doc = extract_from_text(text, "annee.pdf")
        first = next(p for p in prompts(sent) if movements(1, 299)[0] in p).split("TEXTE DU DOCUMENT :\n")[1].splitlines()[0]
        self.assertIn(f"il manque ce qui commence par « {first[:40]}", doc.notes[0])

    def test_a_document_too_long_for_the_bill_says_where_it_stopped(self):
        with mock.patch.object(reader, "MAX_PARTS", 3), model(perfect) as sent:
            doc = extract_from_text(statement(7), "annees.pdf")
        self.assertEqual(len(sent), 3)
        self.assertIn("il manque les pages 4 à 7.", doc.notes[0])

    def test_the_time_budget_is_shared_by_all_the_parts(self):
        def slow(prompt, n):
            time.monotonic.advance(20)
            return perfect(prompt)
        clock = mock.Mock(side_effect=lambda: clock.now, now=0.0)
        clock.advance = lambda s: setattr(clock, "now", clock.now + s)
        with mock.patch("time.monotonic", clock), mock.patch.object(reader, "AT_ONCE", 1), model(slow) as sent:
            reader.set_deadline(50)
            try:
                doc = extract_from_text(statement(6), "annee.pdf")
            finally:
                reader._DEADLINE.set(None)
        self.assertEqual(len(sent), 3)
        self.assertIn("il manque les pages 4 à 6.", doc.notes[0])

    def test_an_answer_cut_at_the_limit_is_asked_again_in_smaller_parts(self):
        """Movements without their own date are not counted beforehand: only the cut answer says there were too many."""
        text = "\n".join([TITLE] + movements(40))
        with model(lambda p, n: reply('{"doc_type": "bank_sta', "length") if len(ROW.findall(p)) > 25 else perfect(p)):
            doc = extract_from_text(text, "dense.pdf")
        self.assertEqual((found(doc), doc.notes), (expected(text), []))

    def test_nothing_read_at_all_is_a_failure_not_an_empty_statement(self):
        with model(lambda *_: http_error(500)), self.assertRaises(ModelUnavailable):
            extract_from_text(statement(3), "annee.pdf")
        with model(lambda *_: reply("Désolé.")), self.assertRaises(NotRead):
            extract_from_text(statement(3), "annee.pdf")
        with model(lambda p, n: reply({"doc_type": "other"}) if movements(1)[0] in p else http_error(500)), self.assertRaises(ModelUnavailable):
            extract_from_text(statement(3), "annee.pdf")                                  # not « non reconnu » on the word of its first page

    def test_a_part_full_of_movements_called_something_else_is_named(self):
        third = movements(1, 2 * 40)[0]
        for wrong in ({"doc_type": "other"}, {"doc_type": "bank_statement", "bank": {"year": 2026, "lines": []}}, INVOICE):
            with model(lambda p, n: reply(wrong) if third in p else perfect(p)):
                doc = extract_from_text(statement(4), "annee.pdf")
            self.assertIn("il manque la page 3.", doc.notes[0])

    def test_a_last_page_without_movements_costs_no_warning(self):
        text = statement(2, reader.MAX_ROWS) + PAGE_BREAK + "Total des operations 1000.00 EUR\nFrais de tenue 2.00 EUR\nPlafond 100000.00 EUR\nTaux 12.50\n" + "Conditions generales. " * 40
        for last in ({"doc_type": "other"}, {"doc_type": "bank_statement", "bank": {"year": 2026, "lines": []}}):
            with model(lambda p, n: perfect(p) if ROW.search(p) else reply(last)):
                self.assertEqual(extract_from_text(text, "annee.pdf").notes, [])

    def test_a_long_invoice_keeps_its_lines_and_the_total_of_its_last_page(self):
        items = [f"Article numero {i:03d}, une description assez longue pour remplir la ligne de cette facture tres detaillee {10 + i}.00 EUR" for i in range(200)]
        total = sum(10 + i for i in range(200))
        text = "FACTURE F-7\nDate : 03/03/2026\nClient : Atelier Fictif\n" + "\n".join(items) + f"\nTotal HT {total}.00 EUR\nPayee le 08/01/2027"

        def answer(prompt, _):
            lines = [{"label": label, "amount_ht": float(a), "category": "BIC_VENTES"} for label, a in re.findall(r"^(Article numero \d+), .* (\d+\.\d\d) EUR$", prompt, re.M)]
            printed = re.search(r"^Total HT (\d+\.\d\d)", prompt, re.M)
            return reply({"doc_type": "invoice", "invoice": {"number": "F-7", "date": "2026-03-03", "client": "Atelier Fictif", "lines": lines,
                                                             "total_ht": float(printed[1]) if printed else 0, "vat_rate": 0, "paid_date": "2027-01-08" if printed else None}, "confidence": 0.9})
        with model(answer) as sent:
            doc = extract_from_text(text, "f.pdf")
        self.assertGreater(len(sent), 1)
        self.assertEqual((len(doc.invoice.lines), doc.invoice.total_ht, doc.invoice.paid_date, doc.notes), (200, total, "2027-01-08", []))

    def test_general_terms_after_an_invoice_cost_no_warning_but_more_prices_do(self):
        terms = "\nConditions generales de vente. " * 400
        first = "FACTURE F-1\nDate : 03/03/2026\nClient : Atelier Fictif\nConseil 1200.00 EUR\nTotal 1200.00 EUR"
        for more, told in (("\nIndemnite de 40.00 EUR", False), ("\nCapital de 10 000 €, indemnite de 40 €, frais de 15 €, plafond de 1 500 €", False), ("\nArticle 12.00 EUR" * 4, True)):
            with model(lambda p, n: reply(INVOICE if n == 1 else {"doc_type": "other"})):
                notes = extract_from_text(first + PAGE_BREAK + terms + more, "f.pdf").notes
            self.assertEqual(["il manque la page 2" in n for n in notes], [True] if told else [])

    def test_a_part_with_amounts_in_whole_euros_is_named_too(self):
        """URSSAF papers print « 2 185 € », without cents."""
        months = "\n".join(f"Declaration du mois {n}\nChiffre d'affaires 2 {100 + n} €\nDeclaration deposee dans les delais, aucune majoration" for n in range(150))
        with model(lambda p, n: reply({"doc_type": "urssaf_recap", "urssaf": {"year": 2026, "quarters": [{"quarter": "M1", "category": "BNC", "amount": 2100}]}} if n == 1 else {"doc_type": "other"})):
            doc = extract_from_text(months[:11000] + PAGE_BREAK + months[11000:], "urssaf.pdf")
        self.assertIn("il manque la page 2.", doc.notes[0])

    def test_a_long_paper_that_is_nothing_to_us_costs_one_call(self):
        with model(lambda *_: reply({"doc_type": "other"})) as sent:
            doc = extract_from_text("Article 1. Le present contrat. " * 1000, "contrat.pdf")
        self.assertEqual(len(sent), 1)
        self.assertIn("Document long : seul le début a été lu (38 %)", doc.notes[0])

    def test_two_years_of_declarations_are_not_added_together(self):
        def answer(prompt, _):
            year = 2026 if "Declaration 001" in prompt else 2025
            return reply({"doc_type": "urssaf_recap", "urssaf": {"year": year, "quarters": [{"quarter": "T1", "category": "BNC", "amount": 100}]}})
        text = PAGE_BREAK.join("\n".join(f"{1 + i % 28:02d}/01/2026 Declaration {p * 40 + i:03d} 100.00 EUR" for i in range(40)) for p in range(2))
        with model(answer):
            doc = extract_from_text(text, "urssaf.pdf")
        self.assertEqual([(q.quarter, q.amount) for q in doc.urssaf.quarters], [("T1", 100)])
        self.assertIn("il manque la page", doc.notes[0])


class InvoicesMergedInOnePdf(unittest.TestCase):
    """The contract holds one invoice per document: « Toutes mes factures.pdf » used to count the first and say nothing of the others."""

    def read(self, *pages):
        with model(lambda *_: reply(INVOICE)):
            return extract_from_text(PAGE_BREAK.join(pages), "factures.pdf")

    def test_they_are_refused(self):
        page = "Studio Fictif\n12 rue Imaginaire\n{}\nClient : Atelier Fictif\nCours collectif\n480.00 EUR\nTotal\n480.00 EUR\nTVA non applicable, art. 293 B du CGI"
        for one, two in (("FACTURE Y26-01", "FACTURE Y26-02"), ("Facture n° 2026-001", "Facture n° 2026-002"), ("FACTURE\nDate : 03/03/2026\nN° : F-1", "FACTURE\nDate : 04/03/2026\nN° : F-2"),
                         ("FACTURE N°12", "FACTURE N°13"), ("Facture\nNuméro de facture : 101", "Facture\nNuméro de facture : 102"), ("Invoice # INV-7", "Credit note # CN-1"),
                         ("FACTURE F-1 du 03/03/2026", "AVOIR AV-1 sur facture F-1"), ("| FACTURE | F-1 |", "| FACTURE | F-2 |"), ("Note d'honoraires n° 7", "Note d'honoraires n° 8"), ("Facture\nN°\n2026-001", "Facture\nN°\n2026-002"),
                         ("malt Facture 2026/04/0871", "malt Facture 2026/05/0912"), ("INVOICE\n# 1042", "INVOICE\n# 1043"), ("# FACTURE n° 7", "**FACTURE n° 8**")):
            with self.assertRaises(SeveralInvoices, msg=one):
                self.read(page.format(one), page.format(two))

    def test_they_are_refused_whoever_read_the_first_one(self):
        """A reader without a model sits before it in extract_from_text, and is just as happy with the first invoice."""
        page = "FACTURE F-{0}\nDate : 03/03/2026\nTotal {0}00.00 EUR"
        with mock.patch("pipeline.statement_reader.read", return_value=document_from_dict(INVOICE)), self.assertRaises(SeveralInvoices):
            self.read(page.format(1), page.format(2))

    def test_one_invoice_on_two_pages_is_read(self):
        first = "Studio Fictif\nFACTURE F-1\nDate : 03/03/2026\nClient : Atelier Fictif\nPrestation 1200.00 EUR\nTotal 1200.00 EUR"
        for second in ("Honoraires 1200.00 EUR\nTotal 1200.00 EUR", "Montant de la facture 1200.00 EUR\nTotal 1200.00 EUR", "Déduction acompte facture F-10\nTotal 1200.00 EUR",
                       "Facture 2/2\nTotal 1200.00 EUR", "Conditions : toute facture 30 jours\nTotal 1200.00 EUR", "Factures impayées : pénalité 40.00 EUR\nTotal 1200.00 EUR",
                       "Facture : F-1 Page 2\nTotal 1200.00 EUR", "Facture F-1 (suite) page 2\nTotal 1200.00 EUR", "FACTURE\nDate : 03/03/2026\nN° F-1\nDUPLICATA\nTotal 1200.00 EUR",
                       "Facture 03/03/2026\nTotal 1200.00 EUR", "Facture 1200.00 EUR\nTotal 1200.00 EUR", "Facture 2026\nTotal 1200.00 EUR"):
            self.assertEqual(self.read(first, second).notes, [], second)

    def test_a_doubt_is_said_and_the_first_is_read(self):
        """A second number without a second total may be the invoice a deposit refers to; two totals without a number, two invoices."""
        first = "FACTURE F-1\nDate : 03/03/2026\nPrestation 1200.00 EUR\nTotal 1200.00 EUR"
        for second in ("FACTURE F-2\nAnnexe : détail des heures", "FACTURE\nPrestation 300.00 EUR\nTotal 300.00 EUR"):
            doc = self.read(first, second)
            self.assertEqual(doc.invoice.number, "F-1")
            self.assertIn("il manque peut-être une autre facture du même PDF", doc.notes[0])
            self.assertLess(doc.confidence, DOUBTFUL)

    def test_a_purchase_in_front_does_not_hide_the_sales_behind_it(self):
        with model(lambda *_: reply({"doc_type": "expense"})):
            doc = extract_from_text(PAGE_BREAK.join(f"FACTURE F-{n}\nDate : 03/03/2026\nTotal {n}00.00 EUR" for n in (1, 2)), "factures.pdf")
        self.assertIn("il manque peut-être une autre facture du même PDF", " ".join(doc.notes))

    def test_a_statement_that_lists_invoice_numbers_is_read(self):
        """BNP prints « FACTURE CARTE DU 030326 »; a client may write the number of the invoice alone in the label."""
        text = PAGE_BREAK.join(f"Releve de compte\nFACTURE F-{p}\n0{p}/03/2026 VIR RECU CLIENT 000{p} REF 100.00 EUR\nTotal 100.00 EUR" for p in (1, 2))
        with model(perfect):
            self.assertEqual(len(extract_from_text(text, "releve.pdf").bank.lines), 2)


class Pieces(unittest.TestCase):
    def cut(self, text, chars=1000, rows=10):
        spans = reader._pieces(text, 0, len(text), chars, rows)
        self.assertEqual("".join(text[a:b] for a, b in spans), text)                      # nothing lost, nothing twice
        self.assertLessEqual(max(b - a for a, b in spans), chars)
        return [text[a:b] for a, b in spans]

    def test_a_short_text_is_one_piece(self):
        self.assertEqual(self.cut("court"), ["court"])

    def test_pages_are_kept_whole(self):
        pieces = self.cut(statement(4, 8), chars=2000)
        self.assertEqual(len(pieces), 4)
        self.assertTrue(all(p.startswith(TITLE) for p in pieces))

    def test_a_movement_is_never_cut_from_its_second_line(self):
        rows = [f"{1 + i:02d}/03/2026 VIR RECU CLIENT\nREF FACTURE {i}\n{100 + i}.00 EUR" for i in range(28)]
        for piece in self.cut("\n".join(rows)):
            self.assertRegex(piece, r"^\d\d/03/2026 VIR")

    def test_a_text_without_any_line_is_still_bounded(self):
        self.cut("mot " * 2000)

    def test_a_period_is_not_a_movement(self):
        self.assertEqual(len(reader._DATED_LINE.findall("01/01/2026 au 31/01/2026\n05/01/2026 VIR X\n| 06/01 | CB Y |\n12.12.2025 - 12.01.2026\n5 janvier 2026 VIR Z")), 3)


if __name__ == "__main__":
    unittest.main()
