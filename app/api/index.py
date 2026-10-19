"""Impia app API: two endpoints, nothing stored.

POST /api/extract   one file (PDF or CSV) -> one Document (JSON). The bytes live in memory for the request only.
POST /api/compute   documents + the user's answers -> Result (JSON) + the récapitulatif (HTML).
GET  /api/health

Run locally from impia/:  uvicorn app.api.index:app --reload   (Ollama: set IMPIA_LLM_URL / IMPIA_MISTRAL_MODEL)
Deployed on Vercel (Python runtime, region fra1) with MISTRAL_API_KEY as a secret.
"""
from __future__ import annotations
import io, os, sys
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from pipeline import rules, report                      # noqa: E402
from pipeline.schema import document_from_dict          # noqa: E402
from pipeline import extract_csv                        # noqa: E402

MAX_BYTES = 10 * 1024 * 1024
MAX_DOCS = 20
EXTRACTOR = os.environ.get("IMPIA_EXTRACTOR", "mistral")   # "baseline" is for tests only
ACTIVITY_TEXT = {   # what the form sends -> what rules._activity_category understands
    "ventes": "Vente de marchandises (BIC ventes)",
    "prestations": "Prestations de services (BIC prestations)",
    "bnc": "Activité libérale (BNC)",
    "mixte": "Ventes + prestations de services (activité mixte)",
}

app = FastAPI(title="Impia", docs_url=None, redoc_url=None)

# --- abuse protection: per-client request rate (in memory, per instance) and a cap on the compute body ---
import time
from collections import defaultdict, deque

RATE_LIMIT = 60            # requests per RATE_WINDOW per client, all /api/* routes
RATE_WINDOW = 60.0         # seconds
MAX_COMPUTE_BYTES = 2 * 1024 * 1024
LIMITER: dict[str, deque] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")     # Vercel puts the real client first
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?"))


def _rate_limited(ip: str) -> bool:
    now = time.monotonic()
    q = LIMITER[ip]
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        return True
    q.append(now)
    return False


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        if _rate_limited(_client_ip(request)):
            response = JSONResponse({"error": "Trop de requêtes, réessayez dans une minute.", "reason": "rate"}, status_code=429)
        elif request.url.path == "/api/compute" and int(request.headers.get("content-length") or 0) > MAX_COMPUTE_BYTES:
            response = JSONResponse({"error": "Dossier trop volumineux pour une seule analyse.", "reason": "size"}, status_code=413)
        else:
            response = await call_next(request)
    else:
        response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


MIN_TEXT_CHARS = 40   # below this, the PDF has no usable text layer (scan, photo)


def _extract_pdf(data: bytes, name: str):
    """Text layer first (the same for every extractor); None when there is none to read."""
    from pypdf import PdfReader
    text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    ocr_used = False
    if len(text.strip()) < MIN_TEXT_CHARS:
        # scan or photo: OCR through Mistral when a key exists, otherwise tell the user
        from pipeline import extract_mistral
        text = extract_mistral.ocr_pdf(data) if os.environ.get("MISTRAL_API_KEY") else ""
        if len(text.strip()) < MIN_TEXT_CHARS:
            return None
        ocr_used = True
    if EXTRACTOR == "baseline":
        from pipeline import extract_baseline
        doc = extract_baseline.extract_from_text(text, name)
    else:
        from pipeline import extract_mistral
        doc = extract_mistral.extract_from_text(extract_mistral.normalise_amounts(text), name)
    if ocr_used:
        doc.notes.append("Document lu par OCR (scan ou photo) : vérifiez chaque montant avec l'original.")
    return doc


@app.get("/api/health")
def health():
    model = "baseline" if EXTRACTOR == "baseline" else os.environ.get("IMPIA_MISTRAL_MODEL", "mistral-small-latest")
    return {"status": "ok", "extractor": EXTRACTOR, "model": model, "stores_documents": False}


@app.post("/api/extract")
async def extract(file: UploadFile = File(...)):
    name = (file.filename or "document").split("/")[-1].split("\\")[-1]
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if ext not in ("pdf", "csv"):
        return JSONResponse({"error": "Formats acceptés : PDF ou CSV.", "reason": "type"}, status_code=415)
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        return JSONResponse({"error": "Fichier trop volumineux (10 Mo maximum).", "reason": "size"}, status_code=413)
    try:
        if ext == "csv":
            doc = extract_csv.extract_from_text(data.decode("utf-8-sig", errors="replace"), name)
        else:
            doc = _extract_pdf(data, name)
            if doc is None:
                return JSONResponse({"error": "Ce PDF ne contient pas de texte (scan ou photo). Exportez-le depuis votre logiciel ou votre banque, ou saisissez-le plus tard.", "reason": "scan"}, status_code=422)
    except Exception as ex:   # the file stays unreadable, the rest of the dossier continues
        return JSONResponse({"error": "Document illisible : " + type(ex).__name__, "reason": "unreadable"}, status_code=422)
    finally:
        del data
    return {"document": doc.to_dict(), "warnings": doc.notes}


class ComputeIn(BaseModel):
    documents: list[dict]
    activity: Optional[str] = None
    vl: Optional[bool] = None
    year: int = 2026


@app.post("/api/compute")
def compute(body: ComputeIn):
    if not body.documents:
        return JSONResponse({"error": "Aucun document lisible.", "reason": "empty"}, status_code=422)
    if len(body.documents) > MAX_DOCS:
        return JSONResponse({"error": f"{MAX_DOCS} documents maximum par analyse.", "reason": "count"}, status_code=422)
    docs = [document_from_dict(d, d.get("file", "")) for d in body.documents]
    activity = ACTIVITY_TEXT.get((body.activity or "").lower(), body.activity) or None
    res = rules.compute(docs, body.year, activity=activity, vl=body.vl).to_dict()
    return {"result": res, "html": report.render(res)}


PUBLIC = ROOT / "app" / "public"
if PUBLIC.is_dir():
    app.mount("/", StaticFiles(directory=str(PUBLIC), html=True), name="public")
