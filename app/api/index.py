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


@app.middleware("http")
async def no_store(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


MIN_TEXT_CHARS = 40   # below this, the PDF has no usable text layer (scan, photo)


def _extract_pdf(data: bytes, name: str):
    """Text layer first (the same for every extractor); None when there is none to read."""
    from pypdf import PdfReader
    text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    if len(text.strip()) < MIN_TEXT_CHARS:
        return None
    if EXTRACTOR == "baseline":
        from pipeline import extract_baseline
        return extract_baseline.extract_from_text(text, name)
    from pipeline import extract_mistral
    return extract_mistral.extract_from_text(extract_mistral.normalise_amounts(text), name)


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
