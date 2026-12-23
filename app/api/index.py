"""Impia app API: two endpoints, nothing stored.

POST /api/extract   one file (PDF, CSV or XLSX) as the raw request body, its name percent-encoded in X-Impia-Filename
                    -> one Document (JSON). The bytes are read into memory by this module, capped at MAX_BYTES,
                    and dropped with the request.
POST /api/compute   documents + the user's answers -> Result (JSON) + the récapitulatif (HTML).
GET  /api/health

Run locally from impia/:  uvicorn app.api.index:app   (Ollama: set IMPIA_LLM_URL / IMPIA_MISTRAL_MODEL)
Deployed on Vercel (Python runtime, region fra1) with MISTRAL_API_KEY as a secret.

Why the body is read by hand: a multipart upload goes through Starlette's UploadFile, which spools anything above
1 MB to a temporary file on disk. Reading request.stream() keeps "no file is ever written" true and checkable here.
"""
from __future__ import annotations
import base64, hashlib, hmac, io, os, sys, time
from collections import defaultdict, deque
from pathlib import Path
from typing import Optional
import json
import urllib.request
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from pipeline import rules, report, extract_csv, extract_xlsx, extract_mistral, facturx        # noqa: E402
from pipeline.checks import LOW_CONFIDENCE, check                                       # noqa: E402
from pipeline.extract_mistral import ModelNotConfigured, ModelUnavailable, MIN_TEXT_CHARS, MAX_OCR_PAGES   # noqa: E402
import logging, pypdf.filters   # noqa: E402
logging.getLogger("pypdf").setLevel(logging.ERROR)        # pypdf warnings name fonts and objects, never content; the logs stay ours
pypdf.filters.ZLIB_MAX_OUTPUT_LENGTH = 2_000_000           # one content stream above 2 MB decompressed is not an invoice: refuse instead of chewing CPU
from pipeline.statement_columns import StatementReader                  # noqa: E402
from pipeline.schema import Document, document_from_dict                          # noqa: E402

MAX_BYTES = 4 * 1024 * 1024          # Vercel refuses request bodies above 4.5 MB; the page promises the same limit
MAX_DOCS = 20
MAX_COMPUTE_BYTES = 2 * 1024 * 1024
MAX_PAGES = 100                      # per PDF; a year of monthly statements fits, a 45,000-page file does not
PAGES_BUDGET_S = 20                  # text extraction is pure Python: stop there and say how many pages were read
EXTRACTOR = os.environ.get("IMPIA_EXTRACTOR", "mistral")   # "baseline" is for tests only
ON_VERCEL = bool(os.environ.get("VERCEL"))
VERSION = os.environ.get("VERCEL_GIT_COMMIT_SHA", "")[:7] or "local"       # printed on the page: a tester can say which one they used
TRUST_PROXY = ON_VERCEL or os.environ.get("IMPIA_TRUST_PROXY") == "1"      # when X-Forwarded-For can be believed
REQUEST_BUDGET_S = float(os.environ.get("IMPIA_REQUEST_BUDGET_S", "50" if ON_VERCEL else "900"))  # model calls stop before Vercel's 60 s
ACTIVITY_TEXT = {   # what the form sends -> what rules._activity_category understands
    "ventes": "Vente de marchandises (BIC ventes)",
    "prestations": "Prestations de services (BIC prestations)",
    "bnc": "Activité libérale (BNC)",
    "mixte": "Ventes + prestations de services (activité mixte)",
    "auto": None,                                    # "d'après mes documents": the rules read the activity on the documents
}
# Everything is refused, then the page gets back exactly what it uses: its own script, styles, fonts and API. The hash is
# the <style> of the récapitulatif, whose frame inherits this policy. vercel.json repeats these headers for the files the
# CDN serves; test_security.py compares the two.
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'sha256-" + base64.b64encode(hashlib.sha256(report.CSS.encode()).digest()).decode() + "'; "
       "img-src 'self'; font-src 'self'; connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
       "require-trusted-types-for 'script'; trusted-types recap")
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), browsing-topics=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}

app = FastAPI(title="Impia", docs_url=None, redoc_url=None, openapi_url=None)


def _err(status: int, message: str, reason: str) -> JSONResponse:
    """Every refusal is one French line plus a stable machine-readable reason."""
    return JSONResponse({"error": message, "reason": reason}, status_code=status)


def _counter_env() -> tuple[str, str]:
    """Upstash Redis REST credentials set by the Vercel Marketplace integration (KV_* names are the older aliases)."""
    url = os.environ.get("UPSTASH_REDIS_REST_URL") or os.environ.get("KV_REST_API_URL") or ""
    token = os.environ.get("UPSTASH_REDIS_REST_TOKEN") or os.environ.get("KV_REST_API_TOKEN") or ""
    return url.rstrip("/"), token


def _count(*keys: str, by: int = 1) -> None:
    """Anonymous usage counters (decision D12, 2026-12-12): one INCRBY per key, suffixed by month. No content, no file
    name, no IP, no identifier ever goes in; without the env vars nothing is sent. Never raises, 2 s at most."""
    url, token = _counter_env()
    if not url or not token or not keys:
        return
    month = time.strftime("%Y-%m", time.gmtime())
    cmds = [["INCRBY", f"impia:{k}:{month}", int(by)] for k in keys]
    try:
        req = urllib.request.Request(url + "/pipeline", data=json.dumps(cmds).encode(),
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=2) as r:
            r.read()
    except Exception as ex:
        _note(ex)


def _note(ex: Exception) -> None:
    """The only thing that ever reaches the logs about a failure: the exception's type, never its message."""
    print(f"[impia] {type(ex).__name__}", file=sys.stderr)


# --- abuse protection: per-client request rate (in memory, per instance) ---
RATE_LIMIT = 60            # requests per RATE_WINDOW per client, all /api/* routes
RATE_WINDOW = 60.0         # seconds
MAX_CLIENTS = 5000         # above this, idle clients are forgotten so the map cannot grow without bound
LIMITER: dict[str, deque] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for") if TRUST_PROXY else None   # Vercel puts the real client first
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")


def _rate_limited(ip: str) -> bool:
    now = time.monotonic()
    q = LIMITER[ip]
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        return True
    q.append(now)
    if len(LIMITER) > MAX_CLIENTS:
        for k in [k for k, v in LIMITER.items() if not v or now - v[-1] > RATE_WINDOW]:
            del LIMITER[k]
    return False


def _invites() -> list[str]:
    """Codes that open the reader during the closed test (IMPIA_INVITES, comma-separated). None set: open to everyone."""
    return [c.strip() for c in os.environ.get("IMPIA_INVITES", "").split(",") if c.strip()]


def _invited(code: str) -> bool:
    codes = _invites()
    return not codes or any([hmac.compare_digest(code.encode(), c.encode()) for c in codes])     # a list, not a generator: same time whichever matches


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        response = _err(403, "Requête refusée : ouvrez Impia directement dans votre navigateur.", "origin")
    elif path.startswith("/api/") and _rate_limited(_client_ip(request)):
        response = _err(429, "Trop de requêtes, réessayez dans une minute.", "rate")
    elif path == "/api/extract" and not _invited(request.headers.get("x-impia-invite", "")):
        response = _err(401, "Impia est en développement : la lecture de documents est ouverte sur invitation. Écrivez à contact@impia.fr pour recevoir un lien.", "invite")
    else:
        response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if path.startswith("/fonts/") else "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def _invalid(request: Request, exc: RequestValidationError):
    return _err(422, "Requête invalide.", "invalid")


async def _body(request: Request, limit: int) -> bytes | None:
    """The request body, in memory only; None as soon as it exceeds `limit` (reading stops there)."""
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            return None
    return bytes(buf)


class Refused(Exception):
    """A document we answer with a French one-liner instead of processing."""
    def __init__(self, status: int, message: str, reason: str):
        super().__init__(reason)
        self.status, self.message, self.reason = status, message, reason


def _read_document(data: bytes, name: str):
    """Worker thread: CSV reader, or PDF: embedded Factur-X data, else its text layer (OCR for scans) then the extractor.
    Raises Refused / ModelUnavailable."""
    extract_mistral.set_deadline(REQUEST_BUDGET_S)
    if name.lower().endswith((".csv", ".xlsx")):
        excel = name.lower().endswith(".xlsx")
        doc = (extract_xlsx if excel else extract_csv).extract_from_bytes(data, name)
        if doc.bank is None:        # a table, but not a bank export we can read: say so now, not in the récapitulatif
            what = "Export Excel" if excel else "Export CSV"
            if any(n.startswith(extract_xlsx.UNREADABLE) for n in doc.notes):
                raise Refused(422, "Fichier Excel illisible : corrompu, protégé par mot de passe ou ancien format .xls (enregistrez-le en .xlsx ou en CSV).", "unreadable")
            if any(n.startswith("aucune ligne datée") for n in doc.notes):
                raise Refused(422, f"{what} reconnu, mais aucune date lisible : format attendu JJ/MM/AAAA ou AAAA-MM-JJ.", "csv_dates")
            raise Refused(422, f"{what} non reconnu : il faut une colonne date, une colonne libellé et une colonne montant (ou débit / crédit).", "csv")
        return doc
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(data))
        n_pages = len(reader.pages)
    except Exception as ex:
        raise Refused(422, "Document illisible (fichier corrompu ou protégé).", "unreadable") from ex
    if n_pages > MAX_PAGES:
        raise Refused(422, f"Document de {n_pages} pages : {MAX_PAGES} pages au maximum par fichier. Découpez-le, ou préférez l'export CSV de votre banque.", "pages")
    parts, started = [], time.monotonic()
    columns = StatementReader()
    # the baseline extractor (tests only) parses pypdf's plain text
    page_text = (lambda p: p.extract_text() or "") if EXTRACTOR == "baseline" else columns.page_text
    try:
        for page in reader.pages:
            parts.append(page_text(page))
            if time.monotonic() - started > PAGES_BUDGET_S:
                break
    except Exception as ex:
        raise Refused(422, "Document illisible (fichier corrompu ou protégé).", "unreadable") from ex
    text = "\n".join(parts)
    invoice = facturx.read(reader, name)
    if invoice:                              # the invoice carries its own figures: compared with the printed text, no model
        return check(invoice, extract_mistral.normalise_amounts(text))
    ocr_used = False
    if len(text.strip()) < MIN_TEXT_CHARS:
        # scan or photo: OCR through Mistral when a key exists, otherwise tell the user
        if n_pages > MAX_OCR_PAGES and os.environ.get("MISTRAL_API_KEY"):     # OCR is billed per page: never send a thick scan
            raise Refused(422, f"Scan de {n_pages} pages : {MAX_OCR_PAGES} pages au maximum pour la lecture optique. Découpez-le.", "scan_pages")
        text = extract_mistral.ocr_pdf(data, n_pages) if os.environ.get("MISTRAL_API_KEY") else ""
        if len(text.strip()) < MIN_TEXT_CHARS:
            raise Refused(422, "Ce PDF ne contient pas de texte (scan ou photo). Exportez-le depuis votre logiciel ou votre banque, ou saisissez-le plus tard.", "scan")
        ocr_used = True
    if EXTRACTOR == "baseline":
        from pipeline import extract_baseline
        doc = extract_baseline.extract_from_text(text, name)
    else:
        doc = extract_mistral.extract_from_text(extract_mistral.normalise_amounts(text), name)
    if ocr_used:
        doc.notes.append("Document lu par OCR (scan ou photo) : vérifiez chaque montant avec l'original.")
        doc.confidence = min(doc.confidence, LOW_CONFIDENCE)       # the text itself is a reading: matching it proves nothing
    if len(parts) < n_pages:
        doc.notes.append(f"Document long : {len(parts)} page{'s' if len(parts) > 1 else ''} sur {n_pages} lue{'s' if len(parts) > 1 else ''}. Découpez-le, ou préférez l'export CSV de votre banque.")
    return doc


@app.get("/api/health")
def health():
    model = "baseline" if EXTRACTOR == "baseline" else os.environ.get("IMPIA_MISTRAL_MODEL", "mistral-small-latest")
    url, token = _counter_env()
    ready = EXTRACTOR == "baseline" or bool(os.environ.get("MISTRAL_API_KEY") or os.environ.get("IMPIA_LLM_URL"))
    return {"status": "ok", "extractor": EXTRACTOR, "model": model, "model_ready": ready, "stores_documents": False,
            "counters": bool(url and token), "invite_only": bool(_invites()), "version": VERSION, "limits": {"files": MAX_DOCS, "bytes": MAX_BYTES}}


@app.post("/api/extract")
async def extract(request: Request):
    name = (unquote(request.headers.get("x-impia-filename", "")).replace("\\", "/").rsplit("/", 1)[-1] or "document")[:200]
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if ext not in ("pdf", "csv", "xlsx"):
        if ext in ("xls", "xlsm", "ods", "numbers"):
            return _err(415, "Formats acceptés : PDF, CSV ou Excel (.xlsx). Enregistrez ce tableur en .xlsx ou en CSV.", "type")
        return _err(415, "Formats acceptés : PDF, CSV ou Excel (.xlsx).", "type")
    data = await _body(request, MAX_BYTES)
    if data is None:
        return _err(413, f"Fichier trop volumineux ({MAX_BYTES // (1024 * 1024)} Mo maximum).", "size")
    t0 = time.monotonic()
    try:
        doc = await run_in_threadpool(_read_document, data, name)
    except Refused as r:
        _count(f"refused:{r.reason}")
        return _err(r.status, r.message, r.reason)
    except ModelNotConfigured:
        _count("refused:no_model")
        return _err(503, "Non lu : ce document demande le modèle de lecture, qui n'est pas activé sur ce serveur. "
                         "Pour un relevé, déposez l'export CSV ou Excel de votre banque.", "no_model")
    except ModelUnavailable as ex:
        _note(ex); _count("refused:model")
        return _err(503, "Le modèle de lecture n'a pas répondu. Réessayez dans un instant.", "model")
    except Exception as ex:      # the file stays unreadable, the rest of the dossier continues; no traceback in the logs
        _note(ex); _count("refused:unreadable")
        return _err(422, "Document illisible (fichier corrompu ou protégé).", "unreadable")
    finally:
        del data
    _count("documents", f"documents:{ext}"); _count("read_seconds", by=round(time.monotonic() - t0))
    return {"document": doc.to_dict(), "warnings": doc.notes}


class ComputeIn(BaseModel):
    documents: list[dict]
    activity: Optional[str] = None
    vl: Optional[bool] = None
    year: int = Field(2026, ge=2000, le=2100)
    unread: list[str] = []         # names of the files /api/extract refused: the récapitulatif says it was computed without them


@app.post("/api/compute")
async def compute(request: Request):
    raw = await _body(request, MAX_COMPUTE_BYTES)
    if raw is None:
        return _err(413, "Dossier trop volumineux pour une seule analyse.", "size")
    try:
        body = ComputeIn.model_validate_json(raw)
    except ValidationError:
        return _err(422, "Requête invalide.", "invalid")
    if not body.documents:
        return _err(422, "Aucun document lisible.", "empty")
    if len(body.documents) > MAX_DOCS or len(body.unread) > MAX_DOCS:
        return _err(422, f"{MAX_DOCS} documents maximum par analyse.", "count")
    try:
        docs = [document_from_dict(d, str(d.get("file", ""))) for d in body.documents]
    except Exception as ex:      # a malformed document is a 422, never a 500 whose traceback would quote it
        _note(ex)
        return _err(422, "Données de document invalides.", "invalid")
    docs += [Document(file=name[:200], doc_type="unread", confidence=0.0) for name in body.unread]
    activity = ACTIVITY_TEXT.get((body.activity or "").lower(), body.activity) or None
    try:
        res = rules.compute(docs, body.year, activity=activity, vl=body.vl).to_dict()
        _count("analyses"); _count("analysis_documents", by=len(docs))
        return {"result": res, "html": report.render(res)}
    except Exception as ex:
        _note(ex)
        return _err(500, "Erreur pendant le calcul. Réessayez ; si cela persiste, écrivez à contact@impia.fr.", "server")


# Static page and fonts live in public/ at the repo root: Vercel serves that folder from its CDN before any rewrite
# reaches the function; this mount is the same thing for local runs and self-hosting.
PUBLIC = ROOT / "public"
if PUBLIC.is_dir():
    app.mount("/", StaticFiles(directory=str(PUBLIC), html=True), name="public")
