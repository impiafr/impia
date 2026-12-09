"""Seam: the HTTP API (FastAPI TestClient). Run from impia/: python -m unittest app.test_api
Extraction is exercised with the deterministic test extractor (IMPIA_EXTRACTOR=baseline) so the tests need no model.
Needs httpx and reportlab (requirements-dev.txt)."""
import io, os, tempfile, unittest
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

    def test_file_name_with_accents_and_spaces_survives_the_header(self):
        r = upload(CASES / "08_urssaf_ecart" / "facture_K-3.pdf", name="facture n°3 été.pdf")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["document"]["file"], "facture n°3 été.pdf")

    def test_wrong_type_is_refused(self):
        r = upload(name="photo.jpg", mime="image/jpeg", data=b"\xff\xd8\xff")
        self.assertEqual(r.status_code, 415)
        self.assertIn("PDF ou CSV", r.json()["error"])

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


class Limits(Base):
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
        self.assertIn("Votre 2042-C-PRO, case par case.", body["html"])
        self.assertEqual(r.headers.get("cache-control"), "no-store")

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
