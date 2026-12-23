"""Seam: the HTTP API (FastAPI TestClient). Run from impia/: python -m unittest app.test_api
Extraction is exercised with the deterministic test extractor (IMPIA_EXTRACTOR=baseline) so the tests need no model.
Needs httpx and reportlab (requirements-dev.txt)."""
import io, json, os, tempfile, time, unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

os.environ["IMPIA_EXTRACTOR"] = "baseline"
os.environ.pop("MISTRAL_API_KEY", None)        # the OCR path is exercised with a mock, never against the real endpoint
from fastapi.testclient import TestClient
from app.api import index
from app.api.index import app
from pipeline.extract_mistral import ModelUnavailable
from pipeline.schema import Document

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "testset" / "cases"
client = TestClient(app)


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
        self.assertEqual(r.json()["limits"], {"files": 20, "bytes": index.MAX_BYTES})
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")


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
        self.assertIn("colonne date", r.json()["error"])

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

    def test_too_many_requests_from_one_client_get_429(self):
        last = None
        for _ in range(index.RATE_LIMIT + 1):
            last = client.get("/api/health")
        self.assertEqual(last.status_code, 429)
        self.assertIn("Trop de requêtes", last.json()["error"])

    def test_forwarded_for_is_ignored_unless_behind_a_trusted_proxy(self):
        """Self-hosted behind nothing: a forged X-Forwarded-For must not open a fresh bucket per request."""
        last = None
        for i in range(index.RATE_LIMIT + 1):
            last = client.get("/api/health", headers={"X-Forwarded-For": f"10.0.0.{i}"})
        self.assertEqual(last.status_code, 429)
        index.LIMITER.clear()
        with mock.patch.object(index, "TRUST_PROXY", True):      # on Vercel the header is the real client
            for i in range(index.RATE_LIMIT + 1):
                last = client.get("/api/health", headers={"X-Forwarded-For": f"10.0.0.{i}"})
        self.assertEqual(last.status_code, 200)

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

    def test_compute_refuses_an_oversized_body(self):
        fat = [{"doc_type": "other", "file": "x" * 200_000, "issuer": {}, "confidence": 1, "notes": []}] * 12
        r = client.post("/api/compute", json={"documents": fat, "activity": None, "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 413)


class Ocr(Base):
    def test_textless_pdf_goes_through_ocr_when_a_key_exists(self):
        """Scans are OCR'd with Mistral when MISTRAL_API_KEY is set; the HTTP call is mocked here."""
        fake_text = "\n".join(['DOCUMENT SYNTHÉTIQUE - DONNÉES FICTIVES - TEST IMPIA', 'FACTURE K-9', 'Léa EXEMPLE - Développeuse web (BIC prestations)', 'SIRET 000 000 000 00000 (fictif) - EI', 'Date : 2026-03-03', 'Client : Client Zeta', 'Désignation', 'Montant', 'Site vitrine', '1 800,00 €', 'Total', '1 800,00 €', 'TVA non applicable, art. 293 B du CGI', ''])
        with mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key"}), \
             mock.patch("pipeline.extract_mistral.ocr_pdf", return_value=fake_text) as ocr:
            r = upload(name="scan.pdf", data=textless_pdf())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(ocr.called)
        self.assertEqual(r.json()["document"]["invoice"]["number"], "K-9")
        self.assertIn("OCR", " ".join(r.json()["warnings"]))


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
        too_many = client.post("/api/compute", json={"documents": case_08_documents(), "unread": ["a.pdf"] * 21})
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
        self.assertEqual(len(dossier["documents"]), 6)
        self.assertTrue(all("/" not in d["file"] and "\\" not in d["file"] for d in dossier["documents"]))   # names, not paths
        c = client.post("/api/compute", json={"documents": dossier["documents"], "activity": dossier["activity"],
                                              "vl": dossier["vl"], "year": dossier["year"]})
        self.assertEqual(c.status_code, 200, c.text)
        self.assertEqual(c.json()["result"]["boxes"], {"5HQ": 7500.0})
        self.assertIn('id="demo"', client.get("/").text)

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
             mock.patch("pipeline.extract_mistral.ocr_pdf", return_value="x" * 100) as ocr:
            r = upload(name="scan.pdf", data=pages_pdf(index.MAX_OCR_PAGES + 1))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["reason"], "scan_pages")
        self.assertFalse(ocr.called)

    def test_ocr_request_asks_only_for_the_first_pages(self):
        from pipeline import extract_mistral
        sent = {}
        class FakeResp:
            def __enter__(self): return io.BytesIO(json.dumps({"pages": [{"markdown": "FACTURE 1"}]}).encode())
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
        self.assertIn("Document long : 1 page sur 40 lue.", " ".join(doc.notes))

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

    def test_security_headers_include_a_csp_and_the_page_has_no_inline_script(self):
        r = client.get("/")
        self.assertIn("default-src 'self'", r.headers.get("content-security-policy", ""))
        self.assertNotIn("<script>", r.text)
        self.assertEqual(client.get("/app.js").status_code, 200)


class Counters(Base):
    """D12: anonymous monthly counters through Upstash's REST pipeline; nothing is sent without the env vars."""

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

    def test_counter_failure_never_breaks_a_response(self):
        env = {"UPSTASH_REDIS_REST_URL": "https://counters.example.test", "UPSTASH_REDIS_REST_TOKEN": "t"}
        with mock.patch.dict(os.environ, env), mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            r = client.post("/api/compute", json={"documents": case_08_documents(), "activity": None, "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 200)
