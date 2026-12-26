"""Seam: the HTTP API (FastAPI TestClient). Run from impia/: python -m unittest app.test_api
Extraction is exercised with the deterministic test extractor (IMPIA_EXTRACTOR=baseline) so the tests need no model.
Needs httpx and reportlab (requirements-dev.txt)."""
import asyncio, contextlib, importlib, io, json, os, re, tempfile, threading, time, unittest, urllib.error, zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote, urlsplit

os.environ["IMPIA_EXTRACTOR"] = "baseline"
os.environ.pop("MISTRAL_API_KEY", None)        # the OCR path is exercised with a mock, never against the real endpoint
os.environ["IMPIA_INVITES"] = "suite-de-tests"        # these tests are an invited visitor; who else is read: class Door of app/test_security.py
from fastapi.testclient import TestClient
from app import demo, smoke
from app.api import index
from app.api.index import app
from pipeline import extract_baseline, invoice_reader, statement_reader, urssaf_reader
from pipeline.extract_mistral import ModelUnavailable, NotRead, SeveralInvoices
from pipeline.schema import DOUBTFUL, Document

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "testset" / "cases"
client = TestClient(app, headers={"X-Impia-Invite": "suite-de-tests"})


def upload(path=None, name=None, mime="application/pdf", data=None):
    """What the page does: the raw file as the body, its name percent-encoded in X-Impia-Filename."""
    data = Path(path).read_bytes() if data is None else data
    return client.post("/api/extract", content=data, headers={"Content-Type": mime, "X-Impia-Filename": quote(name or Path(path).name)})


def textless_pdf() -> bytes:
    """A valid PDF with a drawing and no text: what a phone scan looks like to pypdf."""
    from reportlab.pdfgen import canvas
    buf = io.BytesIO(); c = canvas.Canvas(buf); c.rect(40, 40, 300, 400, fill=1); c.save()
    return buf.getvalue()


def case_08_documents():
    return [upload(p).json()["document"] for p in sorted((CASES / "08_urssaf_ecart").glob("*.pdf"))]


class Base(unittest.TestCase):
    def setUp(self):
        index.LIMITER.clear()


class Health(Base):
    def test_health_says_which_extractor_runs_and_never_caches(self):
        r = client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["extractor"], "baseline")
        self.assertEqual(r.json()["limits"], {"files": 40, "bytes": index.MAX_BYTES})
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")


class Deploy(Base):
    def test_vercel_finds_the_app_and_its_requests_keep_their_path(self):
        """https://vercel.com/docs/frameworks/backend/fastapi: `app` in one of these files, the same file as the key of `functions`. A
        rewrite would change the path the app receives: the page would open and every API call answer 404."""
        config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
        (entrypoint,) = config["functions"]
        self.assertIn(entrypoint, [f"{folder}{name}.py" for folder in ("", "src/", "app/") for name in ("app", "index", "server", "main", "wsgi", "asgi")])
        self.assertIs(importlib.import_module(entrypoint.removesuffix(".py").replace("/", ".")).app, app)
        self.assertEqual((config["framework"], config["regions"], config.get("rewrites")), ("fastapi", ["fra1"], None))

    def test_the_page_and_the_server_have_the_same_limits(self):
        limits = re.search(r"MAX=(\d+), MAXB=(\d+)\*(\d+)\*(\d+)", (ROOT / "public" / "app.js").read_text(encoding="utf-8"))
        files, *size = map(int, limits.groups())
        self.assertEqual((files, size[0] * size[1] * size[2]), (index.MAX_DOCS, index.MAX_BYTES))


class Extract(Base):
    def test_pdf_invoice_comes_back_as_a_document(self):
        r = upload(CASES / "08_urssaf_ecart" / "facture_K-3.pdf")
        self.assertEqual(r.status_code, 200, r.text)
        doc = r.json()["document"]
        self.assertEqual(doc["doc_type"], "invoice")
        self.assertEqual(doc["invoice"]["number"], "K-3")
        self.assertEqual(doc["invoice"]["total_ht"], 3000.0)

    def test_csv_bank_export_is_read_without_a_model(self):
        r = upload(CASES.parent / "cases_v2" / "14_ventes_avoir_csv" / "export_banque.csv", mime="text/csv")
        self.assertEqual(r.status_code, 200, r.text)
        doc = r.json()["document"]
        self.assertEqual(doc["doc_type"], "bank_statement")
        self.assertEqual(len(doc["bank"]["lines"]), 5)

    def test_csv_from_a_french_bank_cp1252_with_preamble_lines(self):
        text = ("Téléchargement du 09/12/2026;;;\nCompte Courant Pro n° 12345678901;;;\n;;;\n"
                "Date;Libellé;Débit euros;Crédit euros\n02/07/2026;VIR SEPA ACME SARL /F-2026-18;;1 200,00\n03/07/2026;PRLV SEPA URSSAF;310,50;\n")
        r = upload(name="export.csv", mime="text/csv", data=text.encode("cp1252"))
        self.assertEqual(r.status_code, 200, r.text)
        lines = r.json()["document"]["bank"]["lines"]
        self.assertEqual([(l["date"], l["amount"]) for l in lines], [("2026-07-02", 1200.0), ("2026-07-03", -310.5)])
        self.assertEqual(lines[0]["label"], "VIR SEPA ACME SARL /F-2026-18")

    def test_csv_without_recognisable_columns_is_refused_with_a_reason(self):
        r = upload(name="contacts.csv", mime="text/csv", data="Nom;Prénom;Ville\nDupont;Jean;Antony\n".encode("utf-8"))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["reason"], "csv")
        for said in ("« Nom »", "une date, un libellé et un montant"):          # what was found, and what is missing
            self.assertIn(said, r.json()["error"])

    def test_csv_with_unreadable_dates_is_refused_with_its_own_reason(self):
        r = upload(name="export.csv", mime="text/csv", data="Date;Libellé;Montant\nsemaine 1;VIR ACME;100,00\n".encode("utf-8"))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["reason"], "csv_dates")

    def test_xlsx_bank_export_is_read_without_a_model(self):
        import io, datetime
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active
        ws.append(["Date", "Libellé", "Montant"])
        ws.append([datetime.date(2026, 3, 28), "VIR BOUTIQUE C26-01", 702.0])
        ws.append([datetime.date(2026, 3, 31), "VIR SORTANT AV26-01", -72.0])
        buf = io.BytesIO(); wb.save(buf)
        r = upload(name="export.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", data=buf.getvalue())
        self.assertEqual(r.status_code, 200, r.text)
        doc = r.json()["document"]
        self.assertEqual(doc["doc_type"], "bank_statement")
        self.assertEqual([(l["date"], l["amount"]) for l in doc["bank"]["lines"]], [("2026-03-28", 702.0), ("2026-03-31", -72.0)])

    def test_xlsx_without_recognisable_columns_is_refused_like_a_csv(self):
        import io
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active
        ws.append(["Nom", "Prénom", "Ville"]); ws.append(["Dupont", "Jean", "Antony"])
        buf = io.BytesIO(); wb.save(buf)
        r = upload(name="contacts.xlsx", mime="application/octet-stream", data=buf.getvalue())
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["reason"], "csv")
        self.assertIn("Export Excel non reconnu", r.json()["error"])

    def test_corrupt_or_old_xls_named_xlsx_is_unreadable(self):
        r = upload(name="export.xlsx", mime="application/octet-stream", data=b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["reason"], "unreadable")
        self.assertIn(".xls", r.json()["error"])

    def test_old_xls_extension_is_refused_with_the_save_as_hint(self):
        r = upload(name="export.xls", mime="application/vnd.ms-excel", data=b"\xd0\xcf\x11\xe0")
        self.assertEqual(r.status_code, 415)
        self.assertIn("Enregistrez ce tableur en .xlsx ou en CSV", r.json()["error"])

    def test_file_name_with_accents_and_spaces_survives_the_header(self):
        r = upload(CASES / "08_urssaf_ecart" / "facture_K-3.pdf", name="facture n°3 été.pdf")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["document"]["file"], "facture n°3 été.pdf")

    def test_wrong_type_is_refused(self):
        r = upload(name="photo.jpg", mime="image/jpeg", data=b"\xff\xd8\xff")
        self.assertEqual(r.status_code, 415)
        self.assertIn("PDF, CSV ou Excel", r.json()["error"])
        self.assertIn("Une photo se dépose en PDF", r.json()["error"])

    def test_too_big_is_refused_before_processing(self):
        r = upload(name="big.pdf", data=b"%PDF-1.4 " + b"0" * (index.MAX_BYTES + 1))
        self.assertEqual(r.status_code, 413)
        self.assertIn("4 Mo", r.json()["error"])

    def test_pdf_without_text_layer_is_flagged_as_scan(self):
        r = upload(name="scan.pdf", data=textless_pdf())
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["reason"], "scan")

    def test_corrupt_file_is_a_french_one_liner_not_a_crash(self):
        r = upload(name="broken.pdf", data=b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["reason"], "unreadable")
        self.assertNotIn("Error", r.json()["error"])          # no Python exception name shown to the user

    def test_a_file_cut_inside_its_index_is_refused_not_read_for_ever(self):
        """CVE-2026-113794 and CVE-2026-119203: pypdf loops on these two. In a thread, so that a regression fails instead of hanging."""
        head = (b"%PDF-1.4\n1 0 obj\n<</Type/Catalog/Pages 2 0 R>>\nendobj\n2 0 obj\n<</Type/Pages/Kids[3 0 R]/Count 1>>\nendobj\n"
                b"3 0 obj\n<</Type/Page/Parent 2 0 R>>\nendobj\n")
        head += b"startxref\n%d\n%%%%EOF\n" % (len(head) + 20)
        for end in (b"xref\n0 9\n0000000000 65535 f \r\n0000000009 00000 n", b"xref\n0 0\n0 0 0 0 0 0"):
            got = []
            with mock.patch.object(index, "FILE_BUDGET_S", 0.3):
                reading = threading.Thread(target=lambda: got.append(upload(name="coupe.pdf", data=head + end).json()["reason"]), daemon=True)
                reading.start(); reading.join(10)
            self.assertEqual(got, ["unreadable"], end)

    def test_what_a_cut_web_pdf_has_lost_is_said(self):
        """A PDF prepared for the web has an index and an end mark at its beginning: cut after them it still opens, with fewer pages."""
        def page(n):
            text = b"BT /F1 9 Tf 40 800 Td (Page %d du contrat fictif, sans montant ni mouvement a relever) Tj ET" % n
            return (b"%d 0 obj\n<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</Font<</F1 3 0 R>>>>/Contents %d 0 R>>\nendobj\n"
                    b"%d 0 obj\n<</Length %d>>\nstream\n%b\nendstream\nendobj\n" % (2 * n + 2, 2 * n + 3, 2 * n + 3, len(text), text))
        head = (b"%PDF-1.5\n1 0 obj\n<</Type/Catalog/Pages 2 0 R>>\nendobj\n2 0 obj\n<</Type/Pages/Kids[4 0 R 6 0 R 8 0 R]/Count 3>>\nendobj\n"
                b"3 0 obj\n<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>\nendobj\n"
                b"xref\n0 1\n0000000000 65535 f \ntrailer\n<</Size 10/Root 1 0 R>>\nstartxref\n0\n%%EOF\n")
        whole = head + page(1) + page(2) + page(3)
        self.assertNotIn("Document lu en partie", " ".join(upload(name="contrat.pdf", data=whole).json()["warnings"]))
        self.assertIn("Document lu en partie : il manque 2 pages sur 3 (fichier incomplet).", upload(name="contrat.pdf", data=head + page(1)).json()["warnings"][0])
        r = upload(name="contrat.pdf", data=whole[:-60])
        self.assertEqual((r.status_code, r.json()["reason"]), (422, "unreadable"))
        self.assertIn("Téléchargez-le à nouveau", r.json()["error"])

    def test_a_protected_pdf_is_refused_with_the_way_out(self):
        from pypdf.errors import DependencyError
        from reportlab.lib.pdfencrypt import StandardEncryption
        from reportlab.pdfgen import canvas
        buf = io.BytesIO(); c = canvas.Canvas(buf, encrypt=StandardEncryption("motdepasse", strength=128)); c.drawString(40, 800, "Relevé"); c.save()
        answers = [upload(name="releve.pdf", data=buf.getvalue())]
        with mock.patch("pypdf.PdfReader", side_effect=DependencyError("cryptography")):          # AES, which pypdf alone cannot open
            answers.append(upload(name="releve.pdf", data=buf.getvalue()))
        for r in answers:
            self.assertEqual((r.status_code, r.json()["reason"]), (422, "protected"))
            self.assertIn("Imprimer", r.json()["error"])

    def test_uploads_stay_in_memory_even_above_one_megabyte(self):
        """The privacy promise: no temporary file, whatever the size. Any temp-file creation would blow up this request."""
        two_mb = b"%PDF-1.4 " + b"0" * (2 * 1024 * 1024)
        stub = Document(file="big.pdf", doc_type="other", confidence=0.0)
        with mock.patch.object(tempfile, "SpooledTemporaryFile", side_effect=AssertionError("disk")), \
             mock.patch.object(tempfile, "TemporaryFile", side_effect=AssertionError("disk")), \
             mock.patch.object(tempfile, "NamedTemporaryFile", side_effect=AssertionError("disk")), \
             mock.patch.object(index, "_read_document", return_value=stub) as read:
            r = upload(name="big.pdf", data=two_mb)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(read.call_args[0][0]), len(two_mb))

    def test_model_outage_is_reported_as_such_not_blamed_on_the_file(self):
        with mock.patch.object(index, "EXTRACTOR", "mistral"), \
             mock.patch("pipeline.extract_mistral.extract_from_text", side_effect=ModelUnavailable("down")):
            r = upload(CASES / "08_urssaf_ecart" / "facture_K-3.pdf")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["reason"], "model")

    def test_a_reading_that_fails_is_not_blamed_on_the_file(self):
        """Never the reason « model »: the page stops the whole dossier after two of those."""
        for problem, reason, said in ((NotRead("cut"), "reader", "il n'est pas compté"), (RuntimeError("bug"), "reader", "il n'est pas compté"),
                                      (SeveralInvoices("two"), "several", "plusieurs factures")):
            with mock.patch.object(index, "EXTRACTOR", "mistral"), mock.patch("pipeline.extract_mistral.extract_from_text", side_effect=problem):
                r = upload(CASES / "08_urssaf_ecart" / "facture_K-3.pdf")
            self.assertEqual((r.status_code, r.json()["reason"]), (422, reason))
            self.assertIn(said, r.json()["error"])
            self.assertNotIn("corrompu", r.json()["error"])

    def test_a_server_without_a_model_says_so_instead_of_try_again(self):
        with mock.patch.object(index, "EXTRACTOR", "mistral"), mock.patch.dict(os.environ, {"MISTRAL_API_KEY": ""}), \
             mock.patch("pipeline.extract_mistral.URL", "https://api.eu.mistral.ai/v1/chat/completions"), \
             mock.patch("urllib.request.urlopen", side_effect=AssertionError("no call without a key")):
            r = upload(name="lettre.pdf", data=pages_pdf(1, "Bonjour, voici un courrier sans aucun montant, seulement quelques phrases pour remplir la page."))
        self.assertEqual((r.status_code, r.json()["reason"]), (503, "no_model"))
        self.assertIn("n'est pas activé sur ce serveur", r.json()["error"])


class Limits(Base):
    def test_a_statement_with_columns_is_read_without_any_model_call(self):
        """A paper-style statement: every amount sits under Débit or Crédit and the balances agree, so no text leaves the server."""
        with mock.patch.object(index, "EXTRACTOR", "mistral"), mock.patch("pipeline.extract_mistral._call") as model:
            r = upload(CASES.parent / "cases_v5" / "21_releve_papier_annee" / "releve_2026-01.pdf")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(model.called)
        doc = r.json()["document"]
        self.assertEqual([l["amount"] for l in doc["bank"]["lines"]], [1100.0, -42.9, -350.0, 900.0])
        self.assertEqual(doc["notes"], [])
        self.assertIn("Solde recalculé", doc["verified"][-1])

    def test_a_factur_x_invoice_is_read_without_any_model_call(self):
        from pipeline.test_facturx import facturx_pdf
        with mock.patch.object(index, "EXTRACTOR", "mistral"), mock.patch("pipeline.extract_mistral._call") as model:
            r = upload(name="F-2026-012.pdf", data=facturx_pdf())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(model.called)
        inv = r.json()["document"]["invoice"]
        self.assertEqual((inv["number"], inv["total_ht"], inv["total_ttc"]), ("F-2026-012", 1200.0, 1440.0))

    def test_a_second_invoice_behind_a_factur_x_is_not_lost(self):
        from pypdf import PdfWriter
        from pipeline.test_facturx import cii
        writer, out = PdfWriter(clone_from=io.BytesIO(mixed_pdf((0, "FACTURE F-2026-012\nTotal HT 1200,00 EUR\nTotal TTC 1440,00 EUR"), (0, "FACTURE F-2026-013\nTotal TTC 600,00 EUR")))), io.BytesIO()
        writer.add_attachment("factur-x.xml", cii()); writer.write(out)
        r = upload(name="factures.pdf", data=out.getvalue())
        self.assertEqual((r.status_code, r.json().get("reason")), (422, "several"))

    def test_too_many_requests_from_one_client_get_429(self):
        self.assertLessEqual(index.RATE_LIMIT, 60)
        with mock.patch.object(index, "RATE_LIMIT", 4):          # same rule, fewer requests to reach it
            got = [client.get("/api/health") for _ in range(5)]
        self.assertEqual([r.status_code for r in got], [200] * 4 + [429])
        self.assertIn("Trop de requêtes", got[-1].json()["error"])

    def test_forwarded_for_is_ignored_unless_behind_a_trusted_proxy(self):
        """Self-hosted behind nothing: a forged X-Forwarded-For must not open a fresh bucket per request."""
        def codes():
            return [client.get("/api/health", headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(5)]
        with mock.patch.object(index, "RATE_LIMIT", 4):
            self.assertEqual(codes(), [200] * 4 + [429])
            index.LIMITER.clear()
            with mock.patch.object(index, "TRUST_PROXY", True):      # on Vercel the header is the real client
                self.assertEqual(codes(), [200] * 5)

    def test_activity_left_to_the_documents_follows_the_issuer(self):
        """The page sends null (or "auto") when the user does not answer: case 08's issuer is a consultant (BNC)."""
        docs = case_08_documents()
        for act in (None, "auto"):
            r = client.post("/api/compute", json={"documents": docs, "activity": act, "vl": False, "year": 2026})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(list(r.json()["result"]["boxes"]), ["5HQ"], act)
            self.assertEqual(r.json()["result"]["activity_source"], "documents")
            self.assertIn("lue dans vos documents", r.json()["html"])
            self.assertIn("Documents lus (", r.json()["html"])

    def test_an_answer_against_the_documents_is_applied_and_flagged(self):
        r = client.post("/api/compute", json={"documents": case_08_documents(), "activity": "prestations", "vl": False, "year": 2026})
        self.assertEqual(list(r.json()["result"]["boxes"]), ["5KP"])
        self.assertTrue(any(f.startswith("Vous avez indiqué") for f in r.json()["result"]["flags"]), r.json()["result"]["flags"])

    def test_health_tells_the_page_whether_a_reader_is_configured(self):
        """The page shows « seul l'exemple fonctionne » instead of letting the user wait for a 503."""
        with mock.patch.object(index, "EXTRACTOR", "mistral"), mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "", "IMPIA_LLM_URL": ""}):
            self.assertFalse(client.get("/api/health").json()["model_ready"])
        with mock.patch.object(index, "EXTRACTOR", "mistral"), mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key"}):
            self.assertTrue(client.get("/api/health").json()["model_ready"])
        with mock.patch.object(index, "EXTRACTOR", "baseline"):
            self.assertTrue(client.get("/api/health").json()["model_ready"])

    def test_health_is_not_ready_with_an_address_and_no_key(self):
        """A deployment sets IMPIA_LLM_URL: a forgotten key, or one made of a line break, still has to show."""
        eu, local = "https://api.eu.mistral.ai/v1/chat/completions", "http://localhost:11434/v1/chat/completions"
        for url, key, host, ready in ((eu, "", "api.eu.mistral.ai", False), (eu, "\n", "api.eu.mistral.ai", False), (eu, "k", "api.eu.mistral.ai", True), (local, "", "localhost", True)):
            with mock.patch.object(index, "EXTRACTOR", "mistral"), mock.patch("pipeline.extract_mistral.URL", url), \
                 mock.patch.dict(os.environ, {"MISTRAL_API_KEY": key, "IMPIA_LLM_URL": url}):
                got = client.get("/api/health").json()
            self.assertEqual((got["model_ready"], got["model_host"], got["ocr_host"]), (ready, host, "api.eu.mistral.ai"), (url, key))

    def test_compute_refuses_an_oversized_body(self):
        fat = [{"doc_type": "other", "file": "x" * 200_000, "issuer": {}, "confidence": 1, "notes": []}] * 12
        r = client.post("/api/compute", json={"documents": fat, "activity": None, "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 413)


class Ocr(Base):
    def test_textless_pdf_goes_through_ocr_when_a_key_exists(self):
        """Scans are OCR'd with Mistral when MISTRAL_API_KEY is set; the HTTP call is mocked here."""
        fake_text = "\n".join(['DOCUMENT SYNTHÉTIQUE - DONNÉES FICTIVES - TEST IMPIA', 'FACTURE K-9', 'Léa EXEMPLE - Développeuse web (BIC prestations)', 'SIRET 000 000 000 00000 (fictif) - EI', 'Date : 2026-03-03', 'Client : Client Zeta', 'Désignation', 'Montant', 'Site vitrine', '1 800,00 €', 'Total', '1 800,00 €', 'TVA non applicable, art. 293 B du CGI', ''])
        with mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key"}), \
             mock.patch("pipeline.extract_mistral.ocr_pages", return_value=[fake_text]) as ocr:
            r = upload(name="scan.pdf", data=textless_pdf())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(ocr.called)
        self.assertEqual(r.json()["document"]["invoice"]["number"], "K-9")
        self.assertIn("OCR", " ".join(r.json()["warnings"]))


def mixed_pdf(*pages: tuple[float, str]) -> bytes:
    """One page per (part of it that a picture covers, text printed on it): (1, "") is a scan, (0.3, "") a photo pasted in a document, (0, "") a blank page.
    Each page has a link to the first; the text is not compressed, so that a test can look for it in the bytes."""
    from PIL import Image
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    buf = io.BytesIO(); c = canvas.Canvas(buf, pagesize=A4, pageCompression=0)
    c.bookmarkPage("first")
    for covered, text in pages:
        c.linkAbsolute("", "first", (0, 0, 20, 20))
        if covered:
            c.drawImage(ImageReader(Image.new("L", (60, 84), 200)), 0, 0, A4[0], A4[1] * covered)
        for n, line in enumerate(text.split("\n")):
            c.drawString(40, 800 - 12 * n, line)
        c.showPage()
    c.save(); return buf.getvalue()


def pdf_objects(*objects: bytes) -> bytes:
    """A PDF written by hand, for what no library writes. The first object is the catalogue."""
    out, at = b"%PDF-1.5\n", []
    for n, content in enumerate(objects, 1):
        at.append(len(out)); out += b"%d 0 obj\n%b\nendobj\n" % (n, content)
    index_at = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(at) + 1) + b"".join(b"%010d 00000 n \n" % a for a in at)
    return out + b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(at) + 1, index_at)


def pdf_stream(content: bytes, entries: bytes = b"") -> bytes:
    packed = zlib.compress(content, 9)
    return b"<<%b/Filter/FlateDecode/Length %d>>\nstream\n%b\nendstream" % (entries, len(packed), packed)


TYPED_FORM = b"BT /F1 9 Tf 14 TL 40 800 Td " + b" ".join(b"(0%d/03/2026 VIR CLIENT %d REF 000%d 100.00 COMPTE 3M02) Tj T*" % (n, n, n) for n in range(1, 6)) + b" ET"


class SomePagesAreScans(Base):
    """A scanned page behind a page of text was dropped without a word: it is read, or named before anything else."""
    TYPED = "Relevé de compte de l'atelier fictif, mars 2026\n" + "\n".join(f"0{n}/03/2026 VIR CLIENT {n} REF 000{n} 100.00" for n in range(1, 6))
    FOOTER = "Scanné avec CamScanner"

    def read(self, *pages, key="", ocr=()):
        lines = [{"date": f"2026-03-0{n}", "label": f"VIR CLIENT {n} REF 000{n}", "amount": 100, "direction": "credit"} for n in range(1, 6 + len(ocr))]
        with mock.patch.object(index, "EXTRACTOR", "mistral"), mock.patch.dict(os.environ, {"MISTRAL_API_KEY": key}), \
             mock.patch("pipeline.extract_mistral.ocr_pages", return_value=list(ocr)) as self.ocr, \
             mock.patch("pipeline.extract_mistral._call", return_value=json.dumps({"doc_type": "bank_statement", "bank": {"year": 2026, "lines": lines}})) as self.model:
            r = upload(name="releve.pdf", data=mixed_pdf(*pages))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["document"]

    def test_they_are_read_by_ocr(self):
        doc = self.read((0, self.TYPED), (1, self.FOOTER), (0, ""), (0.3, ""), key="test-key", ocr=["06/03/2026 VIR CLIENT 6 REF 0006 100.00", "07/03/2026 VIR CLIENT 7 REF 0007 100.00"])
        self.assertIn("CLIENT 7", self.model.call_args[0][0][1]["content"])
        self.assertEqual(doc["notes"], ["Document lu en partie par OCR (les pages 2 et 4) : vérifiez chaque montant avec l'original."])
        self.assertLess(doc["confidence"], 0.6)

    def test_only_they_are_sent_to_the_ocr(self):
        """What has a text layer goes to the model with its account numbers masked; the OCR would receive them as printed."""
        from pypdf import PdfReader
        typed = self.TYPED + "\nIBAN FR14 2004 1010 0505 0001 3M02 606"
        self.assertIn(b"3M02", mixed_pdf((0, typed)))
        self.read((0, typed), (1, self.FOOTER), (0, typed), (1, ""), key="test-key", ocr=["06/03/2026 VIR CLIENT 6 REF 0006 100.00", ""])
        sent, count = self.ocr.call_args[0]
        self.assertEqual((count, [p.extract_text().strip() for p in PdfReader(io.BytesIO(sent)).pages]), (2, [self.FOOTER, ""]))
        self.assertNotIn(b"3M02", sent)

    def test_they_are_named_when_there_is_no_ocr(self):
        doc = self.read((0, self.TYPED), (1, self.FOOTER), (0, ""), (0.3, ""))
        self.assertFalse(self.ocr.called)
        flags = client.post("/api/compute", json={"documents": [doc], "year": 2026}).json()["result"]["flags"]
        self.assertTrue([f for f in flags if f.startswith("Lecture à vérifier : « releve.pdf ». Document lu en partie : il manque les pages 2 et 4 (image sans texte).")], flags)

    def page(self, draw, **options):
        """A page of the statement, then one drawn by `draw(canvas, picture, width, height)`."""
        from PIL import Image
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen import canvas
        from pypdf import PdfWriter
        buf = io.BytesIO(); c = canvas.Canvas(buf, pagesize=A4)
        draw(c, ImageReader(Image.new("L", (60, 84), 200)), *A4); c.save()
        out, whole = io.BytesIO(), PdfWriter(clone_from=io.BytesIO(mixed_pdf((0, self.TYPED))))
        whole.append(buf); whole.write(out)
        with mock.patch(f"{__name__}.mixed_pdf", return_value=out.getvalue()):
            return self.read(**options)

    def test_a_picture_is_seen_wherever_the_page_keeps_it(self):
        def strips(c, picture, w, h):                              # what many scanners write
            for n in range(14):
                c.drawImage(picture, 0, n * h / 14, w, h / 14)

        def in_a_form(c, picture, w, h):
            c.beginForm("scan"); c.drawImage(picture, 0, 0, w, h); c.endForm(); c.doForm("scan")

        def inline(c, picture, w, h):
            c.drawInlineImage(picture._image, 0, 0, w, h)

        def with_a_long_footer(c, picture, w, h):
            c.drawImage(picture, 0, 0, w, h)
            c.drawString(40, 20, "Enveloppe de signature numero 1A2B3C4D-1234-1234-1234-123456789012, page 2 sur 3, numerisee par le service administratif")
        for draw in (strips, in_a_form, inline, with_a_long_footer):
            doc = self.page(draw)
            self.assertIn("il manque la page 2 (image sans texte)", " ".join(doc["notes"]), draw.__name__)
            self.assertEqual(doc["verified"], [])
            doc = self.page(draw, key="test-key", ocr=["06/03/2026 VIR CLIENT 6 REF 0006 100.00"])
            self.assertEqual((self.ocr.call_args[0][1], len(doc["bank"]["lines"])), (1, 6), draw.__name__)

    def test_a_small_logo_drawn_large_then_reduced_is_not_a_scan(self):
        def logo(c, picture, w, h):
            c.beginForm("logo"); c.drawImage(picture, 0, 0, 1000, 1000); c.endForm()
            c.saveState(); c.scale(.08, .08); c.doForm("logo"); c.restoreState(); c.drawString(40, 20, "Page 2 sur 2")
        self.assertEqual(self.page(logo)["notes"], [])

    def test_text_without_its_character_table_is_not_text(self):
        """Some fonts say how each letter is drawn and not which one it is: pypdf returns their numbers, and digits come out as control characters."""
        page = pdf_objects(b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>",
                           b"<</Type/Font/Subtype/Type0/BaseFont/X/Encoding/Identity-H/DescendantFonts[<</Type/Font/Subtype/CIDFontType2/BaseFont/X>>]>>",
                           pdf_stream(b"BT /F1 9 Tf 40 800 Td <" + b"002900240026003700380035002800030014001300130013" * 9 + b"> Tj ET"))
        r = upload(name="police.pdf", data=page)
        self.assertEqual((r.status_code, r.json()["reason"]), (422, "scan"))
        with mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key"}), mock.patch("pipeline.extract_mistral.ocr_pages", return_value=[self.TYPED]) as ocr:
            upload(name="police.pdf", data=page)
        self.assertTrue(ocr.called)

    def test_the_text_a_scanner_added_to_its_picture_is_a_reading_not_a_proof(self):
        """The « searchable » PDF of a telephone: its amounts were read by an OCR, like ours, and are never said to be verified."""
        def invisible_text(c, picture, w, h):
            c.drawImage(picture, 0, 0, w, h); self.write(c, 3)

        def text_under_the_picture(c, picture, w, h):
            self.write(c); c.drawImage(picture, 0, 0, w, h)

        for draw in (invisible_text, text_under_the_picture):
            doc = self.page(draw, key="test-key", ocr=["", "", ""])
            self.assertFalse(self.ocr.called)                          # it has text: it does not leave as a picture
            self.assertEqual(doc["notes"], ["Document lu en partie par OCR (la page 2) : vérifiez chaque montant avec l'original."], draw.__name__)
            self.assertEqual((doc["verified"], doc["confidence"]), ([], 0.5))

    def write(self, c, mode=0):
        t = c.beginText(40, 800); t.setTextRenderMode(mode)
        for n in range(6, 9):
            t.textLine(f"0{n}/03/2026 VIR CLIENT {n} OPERATION ENREGISTREE PAR VOTRE AGENCE DE PARIS REF 000{n} 100.00")
        c.drawText(t)

    def test_a_picture_behind_the_text_or_a_watermark_over_it_hides_nothing(self):
        def background_and_a_hidden_mark(c, picture, w, h):
            c.drawImage(picture, 0, 0, w, h)
            c.saveState(); t = c.beginText(40, 20); t.setTextRenderMode(3); t.textLine("archive 12"); c.drawText(t); c.restoreState()
            self.write(c)

        def watermark(c, picture, w, h):
            from PIL import Image
            from reportlab.lib.utils import ImageReader
            self.write(c); c.drawImage(ImageReader(Image.new("RGBA", (60, 84), (0, 0, 0, 20))), 0, 0, w, h, mask="auto")
        for draw in (background_and_a_hidden_mark, watermark):
            doc = self.page(draw, ocr=["", "", ""])
            self.assertEqual((doc["notes"], len(doc["bank"]["lines"])), ([], 8), draw.__name__)

    def test_a_page_that_does_not_say_its_size_is_read(self):
        """Damaged, and shown by every viewer: the size only serves to tell a scan, it must not make the file unreadable."""
        logo = b"<</Type/XObject/Subtype/Image/Width 1/Height 1/ColorSpace/DeviceGray/BitsPerComponent 8/Length 1>>\nstream\n\x80\nendstream"
        for size in (b"", b"/MediaBox[0 0 595]", b"/MediaBox[0 0 0 0]", b"/MediaBox[595 842 0 0]"):
            page = b"<</Type/Page/Parent 2 0 R" + size + b"/Resources<</Font<</F1 4 0 R>>/XObject<</Logo 6 0 R>>>>/Contents 5 0 R>>"
            whole = pdf_objects(b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", page, b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
                                pdf_stream(b"q 60 0 0 60 0 700 cm /Logo Do Q BT /F1 9 Tf 40 600 Td (01/03/2026 VIR CLIENT 1 REF 0001 100.00 et la suite) Tj ET"), logo)
            with mock.patch(f"{__name__}.mixed_pdf", return_value=whole):
                self.assertNotIn("sans texte", " ".join(self.read()["notes"]), size)

    def test_the_drawings_of_the_other_pages_stay_here(self):
        """A file may list the drawings of every page on each page: a typed page kept in one would leave with the scan."""
        shared = b"/Resources<</Font<</F1 5 0 R>>/XObject<</Typed 6 0 R/Scan 7 0 R>>>>"
        whole = pdf_objects(b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R 4 0 R]/Count 2" + shared + b"/MediaBox[0 0 595 842]>>",
                            b"<</Type/Page/Parent 2 0 R/Contents 8 0 R>>", b"<</Type/Page/Parent 2 0 R/Contents 9 0 R>>", b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
                            b"<</Type/XObject/Subtype/Form/BBox[0 0 595 842]/Resources<</Font<</F1 5 0 R>>>>/Length %d>>\nstream\n%b\nendstream" % (len(TYPED_FORM), TYPED_FORM),
                            b"<</Type/XObject/Subtype/Image/Width 1/Height 1/ColorSpace/DeviceGray/BitsPerComponent 8/Length 1>>\nstream\n\x80\nendstream",
                            pdf_stream(b"/Typed Do"), pdf_stream(b"q 595 0 0 842 0 0 cm /Scan Do Q"))
        self.assertIn(b"3M02", whole)
        with mock.patch(f"{__name__}.mixed_pdf", return_value=whole):
            self.read(key="test-key", ocr=["06/03/2026 VIR CLIENT 6 REF 0006 100.00"])
        sent, count = self.ocr.call_args[0]
        self.assertEqual((count, b"3M02" in sent, b"/Width 1" in sent), (1, False, True))

    def test_the_pages_nobody_had_time_to_look_at_do_not_leave(self):
        with mock.patch.object(index, "PAGES_BUDGET_S", 0):
            self.read((1, ""), (0, self.TYPED + "\nIBAN FR14 2004 1010 0505 0001 3M02 606"), key="test-key", ocr=[self.TYPED])
        self.assertNotIn(b"3M02", self.ocr.call_args[0][0])

    def test_a_page_whose_letters_are_drawn_leaves_with_its_drawing(self):
        """No text and no picture either: some software draws the outline of every letter."""
        outline = b"40 800 m 45 812 l 50 800 l S"
        whole = pdf_objects(b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R 3 0 R]/Count 2/MediaBox[0 0 595 842]>>", b"<</Type/Page/Parent 2 0 R/Resources<</XObject<</Drawn 4 0 R>>>>/Contents 5 0 R>>",
                            b"<</Type/XObject/Subtype/Form/BBox[0 0 595 842]/Length %d>>\nstream\n%b\nendstream" % (len(outline), outline), pdf_stream(b"/Drawn Do"))
        with mock.patch.object(index, "PAGES_BUDGET_S", 0), mock.patch(f"{__name__}.mixed_pdf", return_value=whole):
            self.read(key="test-key", ocr=[self.TYPED])
        self.assertIn(outline, self.ocr.call_args[0][0])

    def test_a_blank_page_and_a_logo_are_not_scans(self):
        doc = self.read((0.2, self.TYPED), (0, ""), (0.1, ""), key="test-key")
        self.assertFalse(self.ocr.called)
        self.assertEqual(doc["notes"], [])


class Compute(Base):
    def test_case_08_through_the_api_gives_the_expected_box_and_gap(self):
        r = client.post("/api/compute", json={"documents": case_08_documents(), "activity": None, "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["result"]["boxes"], {"5HQ": 7500.0})
        self.assertTrue(any("URSSAF T3" in f for f in body["result"]["flags"]))
        self.assertIn("case par case.", body["html"])
        self.assertEqual(r.headers.get("cache-control"), "no-store")

    def test_files_that_could_not_be_read_are_named_in_the_recap(self):
        """The PDF the user keeps must not say « pas de factures » without saying which files were never read."""
        r = client.post("/api/compute", json={"documents": case_08_documents(), "vl": False, "year": 2026, "unread": ["scan août.pdf", "x" * 500]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["result"]["documents"][-2]["kind"], "Non lu")
        self.assertIn("2 documents non pris en compte : scan août.pdf (non lu)", " ".join(r.json()["result"]["flags"]))
        self.assertIn("scan août.pdf", r.json()["html"])
        self.assertLess(len(r.json()["result"]["documents"][-1]["file"]), 201)

    def test_forty_documents_are_accepted_and_a_folder_of_refused_photos_does_not_block(self):
        docs = case_08_documents()
        r = client.post("/api/compute", json={"documents": docs, "year": 2026, "unread": [f"photo {n}.jpg" for n in range(3000)]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["result"]["boxes"], {"5HQ": 7500.0})
        self.assertIn("et 2500 autres fichiers", r.json()["html"])
        full = (docs * 10)[:40]
        self.assertEqual(client.post("/api/compute", json={"documents": full, "year": 2026}).status_code, 200)
        too_many = client.post("/api/compute", json={"documents": full + docs[:1], "year": 2026})
        self.assertEqual((too_many.status_code, too_many.json()["reason"]), (422, "count"))

    def test_user_answers_override_the_documents(self):
        r = client.post("/api/compute", json={"documents": case_08_documents(), "activity": "BNC", "vl": True, "year": 2026})
        self.assertEqual(r.json()["result"]["boxes"], {"5TE": 7500.0})

    def test_empty_document_list_is_a_clean_422(self):
        r = client.post("/api/compute", json={"documents": [], "activity": None, "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["reason"], "empty")

    def test_malformed_request_and_malformed_document_are_422_in_french_never_500(self):
        r = client.post("/api/compute", content=b'{"documents": "nope"', headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["reason"], "invalid")
        bad = {"doc_type": "invoice", "file": "f.pdf", "issuer": {}, "confidence": 1, "notes": [],
               "invoice": {"number": "1", "date": "2026-01-01", "client": "c", "lines": [], "total_ht": "abc", "vat_rate": 0}}
        r = client.post("/api/compute", json={"documents": [bad], "activity": None, "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertNotIn("abc", r.text)                       # the document's content never comes back or gets logged
        r = client.post("/api/compute", json={"documents": [bad], "activity": None, "vl": None, "year": -5})
        self.assertEqual(r.status_code, 422)


class Page(Base):
    def test_the_recap_frame_is_sandboxed_and_the_page_cannot_be_framed(self):
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn('sandbox="allow-same-origin allow-modals"', r.text)
        self.assertNotIn("allow-scripts", r.text)
        self.assertEqual(r.headers.get("x-frame-options"), "DENY")

    def test_the_example_dossier_is_served_and_computes_without_a_model(self):
        r = client.get("/demo/dossier.json")
        self.assertEqual(r.status_code, 200)
        dossier = r.json()
        self.assertEqual(len(dossier["documents"]), 8)
        self.assertTrue(all("/" not in d["file"] and "\\" not in d["file"] for d in dossier["documents"]))   # names, not paths
        c = client.post("/api/compute", json={"documents": dossier["documents"], "activity": dossier["activity"],
                                              "vl": dossier["vl"], "year": dossier["year"]})
        self.assertEqual(c.status_code, 200, c.text)
        self.assertEqual(c.json()["result"]["boxes"], {"5HQ": 7500.0})
        self.assertIn('id="demo"', client.get("/").text)
        self.assertNotIn("votre réponse", c.json()["html"])      # nobody answered anything
        self.assertIn("d'après vos documents URSSAF", c.json()["result"]["info"][0])
        self.assertEqual([(a["date"], a["amount"]) for a in c.json()["result"]["aside"]], [("2027-01-12", 1200), ("2026-06-15", 500), ("2026-09-18", 49)])
        self.assertEqual({r["period"]: (r["declared"], r["cashed"], r["gap"]) for r in c.json()["result"]["comparison"]["rows"]},
                         {"T1": (2000, 2000, 0), "T2": (1500, 1500, 0), "T3": (2000, 3000, 1000), "T4": (1000, 1000, 0)})
        self.assertEqual(dossier, demo.build())                  # the file is what the generator and the readers give today

    def test_fonts_are_the_only_cacheable_thing(self):
        font = next((ROOT / "public" / "fonts").glob("*.woff2"), None)
        if font is None:
            self.skipTest("no font shipped")
        r = client.get(f"/fonts/{font.name}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("immutable", r.headers.get("cache-control", ""))


if __name__ == "__main__":
    unittest.main()

def pages_pdf(n: int, text_per_page: str = "") -> bytes:
    """n pages; textless (a drawn rectangle) unless text_per_page is given."""
    from reportlab.pdfgen import canvas
    buf = io.BytesIO(); c = canvas.Canvas(buf)
    for i in range(n):
        if text_per_page:
            y = 800
            for line in text_per_page.split("\n"):
                c.drawString(40, y, f"{line} {i + 1}"); y -= 12
        else:
            c.rect(40, 40, 300, 400, fill=1)
        c.showPage()
    c.save(); return buf.getvalue()


class Hardening(Base):
    """Findings of the 2026-12-10 security review: cost and CPU bounds, no surprise 500."""

    def test_openapi_schema_is_not_served(self):
        self.assertEqual(client.get("/openapi.json").status_code, 404)

    def test_pdf_above_the_page_cap_is_refused_before_any_reading(self):
        r = upload(name="annee.pdf", data=pages_pdf(index.MAX_PAGES + 1))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["reason"], "pages")

    def test_thick_scan_is_refused_before_ocr_is_called(self):
        with mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key"}), \
             mock.patch("pipeline.extract_mistral.ocr_pages") as ocr:
            r = upload(name="scan.pdf", data=pages_pdf(index.MAX_OCR_PAGES + 1))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["reason"], "scan_pages")
        self.assertFalse(ocr.called)

    def test_ocr_request_asks_only_for_the_first_pages(self):
        from pipeline import extract_mistral
        sent = {}
        class FakeResp:
            def __enter__(self): return io.BytesIO(json.dumps({"pages": [{"index": n, "markdown": "FACTURE 1"} for n in sent["pages"]]}).encode())
            def __exit__(self, *a): return False
        def fake_open(req, timeout):
            sent.update(json.loads(req.data)); return FakeResp()
        with mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key"}), mock.patch("urllib.request.urlopen", fake_open):
            extract_mistral.ocr_pdf(pages_pdf(3), 3)
            self.assertEqual(sent["pages"], [0, 1, 2])
            extract_mistral.ocr_pdf(pages_pdf(3))                     # page count unknown to the caller: counted here
            self.assertEqual(sent["pages"], [0, 1, 2])
            sent.clear(); extract_mistral.ocr_pdf(b"%PDF-1.4 broken", 500)
            self.assertEqual(len(sent["pages"]), extract_mistral.MAX_OCR_PAGES)

    def test_a_slow_long_pdf_stops_at_the_time_budget_and_says_so(self):
        pdf = pages_pdf(40, "Ligne de texte de remplissage pour un document très long, montant 12,34 €")
        with mock.patch.object(index, "PAGES_BUDGET_S", 0):
            doc = index._read_document(pdf, "long.pdf")
        self.assertIn("Document lu en partie : il manque les pages 2 à 40.", doc.notes[0])

    def test_a_page_of_five_kilobytes_cannot_hold_the_server(self):
        text = b"BT /F1 9 Tf 40 800 Td (x) Tj ET\n" * 60_000                       # 1.9 MB, 5 KB in the file
        font = b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
        def one_page(contents, *more, drawings=b""):
            page = b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</Font<</F1 4 0 R>>%b>>/Contents %b>>" % (drawings, contents)
            return pdf_objects(b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", page, font, *more)
        listed = one_page(b"[" + b"5 0 R " * 30 + b"]", pdf_stream(text))
        drawn = one_page(b"5 0 R", pdf_stream(b"/X Do\n" * 40), pdf_stream(text, b"/Type/XObject/Subtype/Form/BBox[0 0 595 842]/Resources<</Font<</F1 4 0 R>>>>"),
                         drawings=b"/XObject<</X 6 0 R>>")
        for data in (listed, drawn):
            t0 = time.monotonic()
            with mock.patch.object(index, "PAGE_BUDGET_S", 0.2):
                r = upload(name="page.pdf", data=data)
            self.assertEqual((r.status_code, r.json()["reason"]), (422, "unreadable"))
            self.assertLess(time.monotonic() - t0, 6)

    def test_the_pages_before_a_page_that_takes_too_long_are_kept(self):
        def slow(self, *_):
            if len(seen) > 3:
                raise index.TooSlow
        seen, sight = [], index.Sight.__init__
        with mock.patch.object(index.Sight, "__init__", lambda self, page: seen.append(sight(self, page))), mock.patch.object(index.Sight, "_after", slow):
            doc = index._read_document(pages_pdf(6, "Ligne de texte de remplissage pour un document fictif, sans aucun montant"), "long.pdf")
        self.assertIn("Document lu en partie : il manque les pages 4 à 6.", doc.notes[0])

    def test_a_document_longer_than_the_prompt_says_how_much_the_model_read(self):
        text = "Texte sans mouvement ni montant. " * 1000
        with mock.patch("pipeline.extract_mistral._call", return_value='{"doc_type": "other"}'):
            doc = index.extract_mistral.extract_from_text(text, "long.pdf")
        self.assertIn("Document long : seul le début a été lu (36 %)", doc.notes[0])

    def test_nan_and_infinity_amounts_are_a_422_not_a_500(self):
        docs = case_08_documents()
        raw = json.dumps({"documents": docs, "activity": None, "vl": None, "year": 2026})
        bad = raw.replace('"total_ht": 2000.0', '"total_ht": NaN', 1)
        self.assertNotEqual(bad, raw)
        r = client.post("/api/compute", content=bad.encode(), headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 422, r.text)
        bad = raw.replace('"total_ht": 2000.0', '"total_ht": 1e400', 1)
        r = client.post("/api/compute", content=bad.encode(), headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 422, r.text)

    def test_what_json_allows_and_the_answer_cannot_carry_is_never_a_bare_500(self):
        """Half an emoji in the model's answer, three amounts whose sum is infinite: both used to break while the answer was being written."""
        answer = '{"doc_type": "invoice", "invoice": {"number": "F-1 \\ud800", "date": "2026-03-03", "client": "Atelier", "lines": [], "total_ht": 100}}'
        with mock.patch.object(index, "EXTRACTOR", "mistral"), mock.patch("pipeline.extract_mistral._call", return_value=answer):
            r = upload(name="facture.pdf", data=pages_pdf(1, "FACTURE F-1 du 03/03/2026 pour Atelier Fictif, total 100,00 euros, merci"))
        self.assertEqual((r.status_code, r.json()["document"]["invoice"]["number"]), (200, "F-1 ?"))
        huge = {"doc_type": "invoice", "file": "f.pdf", "invoice": {"number": "1", "date": "2026-01-01", "client": "c", "total_ht": 1e308, "vat_rate": 0, "lines": []}}
        r = client.post("/api/compute", json={"documents": [huge] * 3, "year": 2026})
        self.assertEqual((r.status_code, r.json()["reason"]), (422, "invalid"))

    def test_absurd_line_counts_are_refused(self):
        inv = {"doc_type": "invoice", "file": "f.pdf", "issuer": {}, "confidence": 1, "notes": [],
               "invoice": {"number": "1", "date": "2026-01-01", "client": "c", "total_ht": 1, "vat_rate": 0,
                           "lines": [{"label": "l", "amount_ht": 1, "category": "BNC"}] * 2001}}
        r = client.post("/api/compute", json={"documents": [inv], "activity": "mixte", "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 422, r.text)

    def test_a_huge_bank_label_does_not_pin_the_cpu(self):
        docs = case_08_documents()
        bank = next(d for d in docs if d["doc_type"] == "bank_statement")
        bank["bank"]["lines"].append({"date": "2026-06-01", "label": "Ecart" * 20000, "amount": 999.0})
        t0 = time.time()
        r = client.post("/api/compute", json={"documents": docs, "activity": None, "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertLess(time.time() - t0, 5)

    def test_urssaf_quarter_without_category_in_a_mixed_dossier_does_not_crash(self):
        docs = case_08_documents()
        ur = next(d for d in docs if d["doc_type"] == "urssaf_recap")
        for q in ur["urssaf"]["quarters"]:
            q.pop("category", None)
        r = client.post("/api/compute", json={"documents": docs, "activity": "mixte", "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 200, r.text)


BY_HAND = {   # what no reader of ours can say in place of the model
    "FACTURE n° S-2026-7": {"doc_type": "invoice", "invoice": {"number": "S-2026-7", "date": "2026-03-03", "client": "Atelier Fictif", "total_ht": 1640}},
    "Facture n° C26-02": {"doc_type": "invoice", "invoice": {"number": "C26-02", "date": "2026-06-15", "client": "Marché des créateurs", "total_ht": 1380, "lines": [
        {"description": "Ventes du week-end", "quantity": 1, "unit_price": 1380, "amount_ht": 1380, "nature": "goods"}]}},
    "AVOIR n° AV26-01": {"doc_type": "invoice", "invoice": {"number": "AV26-01", "date": "2026-03-20", "client": "Boutique Terre & Feu", "total_ht": -72, "lines": [
        {"description": "4 bols cassés à la livraison, remboursés", "quantity": 1, "unit_price": -72, "amount_ht": -72, "nature": "goods"}]}}}
READERS = {m: m.read for m in (statement_reader, invoice_reader, urssaf_reader)}


class SimulatedModel:
    """The endpoint of the reader model: it answers with what the readers without a model find in the text it receives."""
    def __init__(self):
        self.asked = 0

    def __call__(self, req, timeout=None):
        if req.full_url.endswith("/ocr"):
            return contextlib.nullcontext(io.BytesIO(json.dumps({"pages": [{"index": 0, "markdown": smoke.SCANNED}]}).encode()))
        self.asked += 1
        text = json.loads(req.data)["messages"][-1]["content"].split("TEXTE DU DOCUMENT :\n", 1)[1]
        said = next((answer for title, answer in BY_HAND.items() if title in text), None)
        if not said:
            doc = next((doc for read in READERS.values() if (doc := read(text, ""))), None)
            said = (doc or extract_baseline.extract_from_text(text.replace(".00 EUR", ",00 €"), "")).to_dict()
            for line in (said["bank"] or {}).get("lines", []):
                line.update(amount=abs(line["amount"]), direction="debit" if line["amount"] < 0 else "credit")
        said = {**said, "notes": ["Paiement par virement."], "verified": []}
        return contextlib.nullcontext(io.BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps(said)}, "finish_reason": "stop"}]}).encode()))


class TheWholeWay(Base):
    """Every synthetic dossier through the two requests of the page, with the extractor of the deployment."""

    def setUp(self):
        super().setUp()
        self.model = SimulatedModel()
        for patch in (mock.patch.object(index, "EXTRACTOR", "mistral"), mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key"}), mock.patch.object(index, "RATE_LIMIT", 10**6)):
            patch.start(); self.addCleanup(patch.stop)

    def boxes_of_every_dossier(self):
        for name, (folder, boxes, _) in smoke.expected().items():
            docs = [upload(f).json()["document"] for f in smoke.files(folder)]
            self.assertEqual([n for d in docs for n in d["notes"] if d["confidence"] < DOUBTFUL], [], name)
            for activity, vl in (smoke.ANSWERS[name], (None, None)):
                got = client.post("/api/compute", json={"documents": docs, "activity": activity, "vl": vl, "year": 2026}).json()["result"]["boxes"]
                self.assertEqual({k: round(v) for k, v in got.items() if v}, boxes, (name, activity))

    def test_the_boxes_when_code_reads_what_it_can(self):
        with mock.patch("urllib.request.urlopen", self.model):
            self.boxes_of_every_dossier()
        self.assertLessEqual(self.model.asked, 5)                          # of 116 documents

    def test_the_boxes_when_the_model_reads_every_pdf(self):
        with mock.patch("urllib.request.urlopen", self.model), contextlib.ExitStack() as off:
            for reader in READERS:
                off.enter_context(mock.patch.object(reader, "read", return_value=None))
            self.boxes_of_every_dossier()
        self.assertGreater(self.model.asked, 100)


class Smoke(Base):
    """app/smoke.py, the check made after a deployment, on the app of this process."""

    def setUp(self):
        super().setUp()
        self.model, self.sent, self.refuse = SimulatedModel(), [], []
        for patch in (mock.patch.object(index, "EXTRACTOR", "mistral"), mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key"}), mock.patch.object(index, "RATE_LIMIT", 10**6),
                      mock.patch("urllib.request.urlopen", self.urlopen), mock.patch("time.sleep")):
            patch.start(); self.addCleanup(patch.stop)

    def urlopen(self, req, timeout=None):
        to = urlsplit(req.full_url)
        if to.hostname == "api.eu.mistral.ai":
            return self.model(req)
        self.sent.append(to.path)
        r = client.request(req.get_method(), to.path, content=req.data, headers=dict(req.header_items()))
        status = self.refuse.pop() if self.refuse and to.path == "/api/extract" else r.status_code
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "", r.headers, io.BytesIO(r.content))
        return contextlib.nullcontext(SimpleNamespace(status=status, headers=r.headers, read=lambda: r.content))

    def run_on(self, base, *options):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = smoke.main([base, *options])
        return code, [line for line in out.getvalue().splitlines() if line.startswith("FAIL")], out.getvalue()

    def test_a_site_that_works(self):
        code, failed, said = self.run_on("http://localhost:8765", "--cases", "01_services_simple", "08_urssaf_ecart")
        self.assertEqual((code, failed), (0, []))
        self.assertIn("All good", said)

    def test_a_deployment_that_works(self):
        with mock.patch.object(index, "VERSION", "0123abc"), mock.patch.dict(os.environ, {"UPSTASH_REDIS_REST_URL": "https://counters.example.test", "UPSTASH_REDIS_REST_TOKEN": "t"}):
            code, failed, said = self.run_on("https://impia.example.test", "--cases", "01_services_simple")
        self.assertEqual((code, failed), (0, []))
        self.assertIn("PASS a scanned page is read, and says so", said)

    def test_a_deployment_without_its_key_and_its_system_variables(self):
        with mock.patch.dict(os.environ, {"MISTRAL_API_KEY": ""}):
            code, failed, _ = self.run_on("https://impia.example.test", "--cases", "01_services_simple")
        self.assertEqual(code, 1)
        for what in ("the reader model is configured", "the system variables of Vercel reach the function", "the usage counters are connected", "a scanned page is read"):
            self.assertIn(what, " ".join(failed))

    def test_nothing_is_sent_to_a_site_whose_model_is_elsewhere(self):
        with mock.patch("pipeline.extract_mistral.URL", "https://models.example.test/v1/chat"):
            code, failed, said = self.run_on("https://impia.example.test")
        self.assertEqual((code, self.sent.count("/api/extract"), self.sent.count("/api/compute")), (1, 0, 0))
        self.assertIn("documents go to api.eu.mistral.ai", " ".join(failed))

    def test_a_reader_by_invitation(self):
        with mock.patch.dict(os.environ, {"IMPIA_INVITES": "essai-2027"}):
            code, _, said = self.run_on("http://localhost:8765", "--cases", "01_services_simple")
            self.assertEqual((code, self.sent.count("/api/extract")), (1, 0), said)
            self.assertEqual(self.run_on("http://localhost:8765", "--cases", "01_services_simple", "--invite", "essai-2027")[:2], (0, []))

    def test_a_refusal_is_waited_out_and_a_lost_file_is_a_failure(self):
        self.refuse = [429]
        self.assertEqual(self.run_on("http://localhost:8765", "--cases", "01_services_simple")[:2], (0, []))
        self.refuse = [503]
        code, failed, _ = self.run_on("http://localhost:8765", "--cases", "01_services_simple")
        self.assertEqual((code, len(failed)), (1, 1))
        self.assertIn("1 files not read", failed[0])


class Counters(Base):
    """Anonymous monthly counters through Upstash's REST pipeline; nothing is sent without the env vars."""

    def test_nothing_is_sent_without_the_env_vars(self):
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch("urllib.request.urlopen") as uo:
            for k in ("UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN", "KV_REST_API_URL", "KV_REST_API_TOKEN"):
                os.environ.pop(k, None)
            r = client.post("/api/compute", json={"documents": case_08_documents(), "activity": None, "vl": None, "year": 2026})
            self.assertEqual(r.status_code, 200)
            self.assertFalse(uo.called)
            self.assertFalse(client.get("/api/health").json()["counters"])

    def test_counters_carry_only_key_names_never_content(self):
        sent = []
        class Resp:
            def __enter__(self): return io.BytesIO(b"[]")
            def __exit__(self, *a): return False
        def fake_open(req, timeout):
            sent.append((req.full_url, json.loads(req.data))); return Resp()
        env = {"UPSTASH_REDIS_REST_URL": "https://counters.example.test/", "UPSTASH_REDIS_REST_TOKEN": "t"}
        with mock.patch.dict(os.environ, env), mock.patch("urllib.request.urlopen", fake_open):
            self.assertTrue(client.get("/api/health").json()["counters"])
            r = upload(name="facture.pdf", data=pages_pdf(1, "FACTURE K-1 Clara EXEMPLAIRE 2000,00"))
            self.assertIn(r.status_code, (200, 422))
            r = client.post("/api/compute", json={"documents": case_08_documents(), "activity": None, "vl": None, "year": 2026})
            self.assertEqual(r.status_code, 200)
            r = upload(name="scan.pdf", data=pages_pdf(1))
            self.assertEqual(r.json()["reason"], "scan")
        urls = {u for u, _ in sent}
        self.assertEqual(urls, {"https://counters.example.test/pipeline"})
        cmds = [c for _, body in sent for c in body]
        keys = {c[1] for c in cmds}
        self.assertTrue(all(c[0] == "INCRBY" and c[1].startswith("impia:") and isinstance(c[2], int) for c in cmds), cmds)
        self.assertTrue(any(k.startswith("impia:analyses:") for k in keys), keys)
        self.assertTrue(any(k.startswith("impia:refused:scan:") for k in keys), keys)
        blob = json.dumps(cmds)
        for forbidden in ("Clara", "EXEMPLAIRE", "K-1", "facture.pdf", "scan.pdf", "2000"):
            self.assertNotIn(forbidden, blob)

    def test_a_silent_counter_server_holds_nobody(self):
        """One request for one visit, and never in the event loop, where every other visitor waits behind it."""
        calls = []

        def fake_open(req, timeout):
            with self.assertRaises(RuntimeError):
                asyncio.get_running_loop()
            calls.append([c[1].rsplit(":", 1)[0] for c in json.loads(req.data)])
            raise TimeoutError
        with mock.patch.dict(os.environ, {"UPSTASH_REDIS_REST_URL": "https://counters.example.test", "UPSTASH_REDIS_REST_TOKEN": "t"}), mock.patch("urllib.request.urlopen", fake_open):
            self.assertEqual(upload(CASES / "08_urssaf_ecart" / "facture_K-3.pdf").status_code, 200)
            self.assertEqual(upload(name="scan.pdf", data=pages_pdf(1)).status_code, 422)
            self.assertEqual(client.post("/api/compute", json={"documents": [{"doc_type": "other"}]}).status_code, 200)
            with mock.patch("pipeline.report.render", side_effect=RuntimeError):
                self.assertEqual(client.post("/api/compute", json={"documents": [{"doc_type": "other"}]}).status_code, 500)
            self.assertEqual(client.post("/api/compute", json={"documents": [{"doc_type": "other"}]}, headers={"X-Impia-Test": "1"}).status_code, 200)       # app/smoke.py
        self.assertEqual(calls, [["impia:documents", "impia:documents:pdf", "impia:read_seconds"], ["impia:refused:scan"], ["impia:analyses", "impia:analysis_documents"], ["impia:refused:server"]])

    def test_counter_failure_never_breaks_a_response(self):
        env = {"UPSTASH_REDIS_REST_URL": "https://counters.example.test", "UPSTASH_REDIS_REST_TOKEN": "t"}
        with mock.patch.dict(os.environ, env), mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            r = client.post("/api/compute", json={"documents": case_08_documents(), "activity": None, "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 200)
