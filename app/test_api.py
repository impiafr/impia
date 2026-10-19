"""Seam: the HTTP API (FastAPI TestClient). Run from impia/: python -m unittest app.test_api
Extraction is exercised with the deterministic test extractor (IMPIA_EXTRACTOR=baseline) so the tests need no model."""
import os, unittest
from pathlib import Path

os.environ["IMPIA_EXTRACTOR"] = "baseline"
from fastapi.testclient import TestClient
from app.api.index import app

CASES = Path(__file__).resolve().parents[1] / "testset" / "cases"
client = TestClient(app)


def upload(path: Path, name: str | None = None, mime: str = "application/pdf"):
    with open(path, "rb") as f:
        return client.post("/api/extract", files={"file": (name or path.name, f, mime)})


class Health(unittest.TestCase):
    def test_health_says_which_extractor_runs(self):
        r = client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["extractor"], "baseline")
        self.assertEqual(r.headers.get("cache-control"), "no-store")


class Extract(unittest.TestCase):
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

    def test_wrong_type_is_refused(self):
        r = client.post("/api/extract", files={"file": ("photo.jpg", b"\xff\xd8\xff", "image/jpeg")})
        self.assertEqual(r.status_code, 415)
        self.assertIn("PDF ou CSV", r.json()["error"])

    def test_too_big_is_refused_before_processing(self):
        r = client.post("/api/extract", files={"file": ("big.pdf", b"%PDF-1.4 " + b"0" * (10 * 1024 * 1024 + 1), "application/pdf")})
        self.assertEqual(r.status_code, 413)

    def test_pdf_without_text_layer_is_flagged_as_scan(self):
        # a valid PDF with a drawing and no text: what a phone scan looks like to pypdf
        import io
        from reportlab.pdfgen import canvas
        buf = io.BytesIO(); c = canvas.Canvas(buf); c.rect(40, 40, 300, 400, fill=1); c.save()
        r = client.post("/api/extract", files={"file": ("scan.pdf", buf.getvalue(), "application/pdf")})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["reason"], "scan")

    def test_corrupt_file_is_unreadable_not_a_crash(self):
        r = client.post("/api/extract", files={"file": ("broken.pdf", b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n", "application/pdf")})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["reason"], "unreadable")


class Limits(unittest.TestCase):
    def test_too_many_requests_from_one_client_get_429(self):
        from app.api import index
        index.LIMITER.clear()
        last = None
        for _ in range(index.RATE_LIMIT + 1):
            last = client.get("/api/health")
        self.assertEqual(last.status_code, 429)
        self.assertIn("Trop de requêtes", last.json()["error"])
        index.LIMITER.clear()

    def test_compute_refuses_an_oversized_body(self):
        from app.api import index
        index.LIMITER.clear()
        fat = [{"doc_type": "other", "file": "x" * 200_000, "issuer": {}, "confidence": 1, "notes": []}] * 12
        r = client.post("/api/compute", json={"documents": fat, "activity": None, "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 413)


class Ocr(unittest.TestCase):
    def test_textless_pdf_goes_through_ocr_when_a_key_exists(self):
        """Scans are OCR'd with Mistral when MISTRAL_API_KEY is set; the HTTP call is mocked here."""
        import io, os
        from unittest import mock
        from reportlab.pdfgen import canvas
        from app.api import index
        buf = io.BytesIO(); c = canvas.Canvas(buf); c.rect(40, 40, 300, 400, fill=1); c.save()
        fake_text = "\n".join(['DOCUMENT SYNTHÉTIQUE - DONNÉES FICTIVES - TEST IMPIA', 'FACTURE K-9', 'Léa EXEMPLE - Développeuse web (BIC prestations)', 'SIRET 000 000 000 00000 (fictif) - EI', 'Date : 2026-03-03', 'Client : Client Zeta', 'Désignation', 'Montant', 'Site vitrine', '1 800,00 €', 'Total', '1 800,00 €', 'TVA non applicable, art. 293 B du CGI', ''])
        with mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key"}),              mock.patch("pipeline.extract_mistral.ocr_pdf", return_value=fake_text) as ocr:
            r = client.post("/api/extract", files={"file": ("scan.pdf", buf.getvalue(), "application/pdf")})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(ocr.called)
        self.assertEqual(r.json()["document"]["invoice"]["number"], "K-9")
        self.assertIn("OCR", " ".join(r.json()["warnings"]))


class Compute(unittest.TestCase):
    def test_case_08_through_the_api_gives_the_expected_box_and_gap(self):
        docs = [upload(p).json()["document"] for p in sorted((CASES / "08_urssaf_ecart").glob("*.pdf"))]
        r = client.post("/api/compute", json={"documents": docs, "activity": None, "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["result"]["boxes"], {"5HQ": 7500.0})
        self.assertTrue(any("URSSAF T3" in f for f in body["result"]["flags"]))
        self.assertIn("Votre 2042-C-PRO, case par case.", body["html"])
        self.assertEqual(r.headers.get("cache-control"), "no-store")

    def test_user_answers_override_the_documents(self):
        docs = [upload(p).json()["document"] for p in sorted((CASES / "08_urssaf_ecart").glob("*.pdf"))]
        r = client.post("/api/compute", json={"documents": docs, "activity": "BNC", "vl": True, "year": 2026})
        self.assertEqual(r.json()["result"]["boxes"], {"5TE": 7500.0})

    def test_empty_document_list_is_a_clean_422(self):
        r = client.post("/api/compute", json={"documents": [], "activity": None, "vl": None, "year": 2026})
        self.assertEqual(r.status_code, 422)


if __name__ == "__main__":
    unittest.main()
