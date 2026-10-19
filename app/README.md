# Impia app (v1)

One page, two endpoints, nothing stored. Spec: `strategy/app-spec.md` (private) — in short: the browser sends each document to `/api/extract`, keeps the extracted JSON in memory, then sends everything to `/api/compute` and shows the récapitulatif. The server never writes a file and never logs content.

## Run locally

```powershell
cd impia
pip install -r requirements.txt uvicorn
# with Ollama (no key):
$env:IMPIA_LLM_URL="http://localhost:11434/v1/chat/completions"; $env:IMPIA_MISTRAL_MODEL="mistral"
# or with Mistral's API:
$env:MISTRAL_API_KEY="..."
python -m uvicorn app.api.index:app --port 8765
```

Open http://localhost:8765. `IMPIA_EXTRACTOR=baseline` uses the deterministic test extractor (synthetic PDFs only).

## Tests

```bash
python -m unittest app.test_api        # HTTP seam, no model needed
```

## Deploy (Vercel)

Project from this repo, **root directory = the repo root** (the function imports `pipeline/`), Python runtime, region `fra1` (`vercel.json` at the root), environment variable `MISTRAL_API_KEY`. The function serves the page as well (`/` → `app/api/index`). Domain: `app.impia.fr`. `maxDuration` is 60 s per call; the page calls the API once per document, so a dossier of 20 documents never hits the limit.

## What the API promises

- `POST /api/extract`: PDF or CSV, ≤ 10 MB. 415 for other types, 413 above the limit, 422 `"unreadable"` for a corrupt file. A PDF without a text layer (scan, photo) goes through Mistral OCR when `MISTRAL_API_KEY` is set (the document comes back with an "OCR" warning); without a key it is a 422 with `reason: "scan"`. The bytes are dropped at the end of the request. The OCR call is mocked in the tests and has not yet been exercised against the live endpoint.
- `POST /api/compute`: `{documents, activity, vl, year}` → `{result, html}`. `activity` is one of `ventes`, `prestations`, `bnc`, `mixte` (or free text); `vl` true/false/null. Up to 20 documents.
- Every response carries `Cache-Control: no-store`.
- Abuse protection: 60 requests per minute per client on `/api/*` (429 beyond), compute bodies above 2 MB refused (413). The limiter is in memory, per instance; it is a first line, not a guarantee.
