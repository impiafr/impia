# Impia app (v1)

One page, two endpoints, nothing stored. Spec: `strategy/app-spec.md` (private) — in short: the browser sends each document to `/api/extract`, keeps the extracted JSON in memory, then sends everything to `/api/compute` and shows the récapitulatif. The server never writes a file and never logs content.

## Run locally

```powershell
cd impia
pip install -r requirements-dev.txt
# with Ollama (no key):
$env:IMPIA_LLM_URL="http://localhost:11434/v1/chat/completions"; $env:IMPIA_MISTRAL_MODEL="mistral"
# or with Mistral's API:
$env:MISTRAL_API_KEY="..."
python -m uvicorn app.api.index:app --port 8765
```

Open http://localhost:8765. `IMPIA_EXTRACTOR=baseline` uses the deterministic test extractor (synthetic PDFs only).

## Who can have a document read

- On your own computer (Windows, macOS, or Linux with a desktop), opened at `localhost`: you, with nothing to set. Another machine on the network, or a request that went through a relay, is refused.
- Anywhere else, Vercel included: nobody, until a variable says otherwise. `IMPIA_INVITES` holds the codes, comma-separated; the link to send is `https://<host>/#invitation=<code>` (6 to 64 letters, digits, `-` or `_`). `IMPIA_OPEN=1` opens the reader to everyone, and only when `IMPIA_INVITES` is not set.
- The refusal is a 401 `invite`, before the file is read. The page asks `/api/health` first, so the file does not leave the browser. The example works for everyone.

## Tests

```bash
python -m unittest app.test_api              # HTTP seam, no model needed (httpx + reportlab from requirements-dev.txt)
python -m app.smoke http://localhost:8765    # the 22 synthetic cases through a running instance (needs a model)
```

## Deploy (Vercel)

Project from this repo, **root directory = the repo root** (the function imports `pipeline/`), Python runtime, region `fra1` (Frankfurt; `vercel.json` at the root), environment variables `IMPIA_INVITES` (without it the site reads nobody) and `MISTRAL_API_KEY`. The page and fonts live in `public/` at the repo root, which Vercel serves from its CDN before the catch-all rewrite reaches the function (locally the function serves the same folder). Domain: `app.impia.fr`. `maxDuration` is 60 s per call; the page calls the API once per document, and model calls stop at `IMPIA_REQUEST_BUDGET_S` (50 s on Vercel) so a slow model gives a clean 503 instead of a platform timeout.

## Example dossier

`public/demo/dossier.json` is a synthetic 6-document dossier (case 08 of the test set, read by the deterministic extractor). The page's "Voir un exemple" link posts it to `/api/compute`, so a visitor sees a récapitulatif in a second without uploading anything, and it is the first check after a deployment (no model involved). Rebuild it with `python -m app.demo`.

## Bank CSV exports

`pipeline/extract_csv.py` reads the exports of French banks and neobanks by column names (Qonto, Revolut Business, N26, Boursorama, Crédit-Agricole / Société-Générale / LCL shapes): Windows-1252 or UTF-8, preamble lines, headerless files, status columns, reference columns appended to the label. No model call. 30 tests in `pipeline/test_extract_csv.py`; no real export has been run through it yet.

The same exports saved as Excel (`.xlsx`) go through `pipeline/extract_xlsx.py`: the workbook is opened read-only, every visible sheet that holds movements is converted cell by cell into the strings the CSV reader parses, sheets that repeat others or hold something else (recap, quotes, savings) are left out, and the rest is shared. Unreadable workbooks (corrupt, password-protected, old `.xls`) are refused with reason `unreadable`; a zip that declares more than 60 MB of XML is refused before parsing.

## What the API promises

- `POST /api/extract`: the file (PDF, CSV or XLSX) is the raw request body, its name percent-encoded in the `X-Impia-Filename` header. ≤ 4 MB (Vercel refuses larger bodies anyway; the page says the same). The body is read into memory by `index.py` itself, never through a temporary file, and dropped with the request. Answers: 415 other types (`type`), 413 above the limit (`size`), 422 corrupt file (`unreadable`), 422 PDF without a text layer when no OCR key is set (`scan`), 422 CSV that is not a readable bank export, no date / label / amount columns (`csv`), 422 CSV with a recognised header but no readable date (`csv_dates`), 422 PDF above 100 pages (`pages`), 422 scan above 20 pages when OCR is on (`scan_pages`), 503 when the model endpoint cannot be used (`model`). A PDF without a text layer goes through Mistral OCR when `MISTRAL_API_KEY` is set (the document comes back with an "OCR" warning; the OCR call is mocked in the tests).
- `POST /api/compute`: `{documents, activity, vl, year}` → `{result, html}`. `activity` is one of `ventes`, `prestations`, `bnc`, `mixte` (or free text); `vl` true/false/null; `year` 2000–2100. Up to 20 documents, 2 MB. Malformed input is a 422 `invalid`, never a 500 that would put the content in a traceback.
- Every error is `{"error": "<one French line>", "reason": "<stable code>"}`; no exception names reach the user, only exception types reach the logs.
- Every response carries `Cache-Control: no-store` (fonts excepted) and `X-Content-Type-Options: nosniff`; the page carries `X-Frame-Options: DENY`; the récapitulatif is shown in an iframe sandboxed without scripts.
- Abuse protection: 60 requests per minute per client on `/api/*` (429 beyond). `X-Forwarded-For` is only trusted on Vercel or with `IMPIA_TRUST_PROXY=1`; self-hosters behind no proxy are not spoofable. The limiter is in memory, per instance; it is a first line, not a guarantee.

## Limits and hardening (security review of 2026-12-10)

A fresh read-only agent reviewed the app before the first outside testers; report and fix status in the private `strategy/security-review-2026-12-10.md`. What the code enforces since then:

- PDF: 100 pages at most (`pages`), text extraction stops at 20,000 characters (the model reads 12,000), one content stream above 2 MB decompressed is refused as unreadable (pypdf's zlib cap lowered), and a long document gets a note saying how many pages were read.
- OCR: never called for a scan above 20 pages (`scan_pages`); the request names the pages explicitly, so a mis-declared file cannot be billed beyond 20 pages.
- Model call: `max_tokens` 4000.
- `/api/compute`: amounts must be finite (NaN, ±inf → 422), strings are cut at 300 characters, 2,000 invoice lines / 10,000 bank lines / 48 URSSAF periods at most per document, the mixed-activity subset search gives up above 200 receipts, the récapitulatif's "Écart" regex is bounded.
- CSV: a headerless file with more than 64 columns is refused; column roles are decided on the first 200 rows.
- Page: Content-Security-Policy (script-src 'self', no inline script: the page script lives in `public/app.js`), set both in `vercel.json` and by the API middleware; `/openapi.json` is not served; dependencies pinned in `requirements*.txt`.
- Still a click at deploy time: a Vercel WAF rate-limit rule on `/api/extract` (deploy checklist §3). The in-process limiter is per instance and per IP only.

## Anonymous counters (decision D12, 2026-12-12)

Impia stores no document and no result. The only thing it keeps is monthly counters: analyses, documents read (by extension), refusals by reason, read seconds. They are plain `INCRBY` commands sent to an Upstash Redis through its REST pipeline (`UPSTASH_REDIS_REST_URL` / `UPSTASH_REDIS_REST_TOKEN`, set by the Vercel Marketplace integration; the older `KV_*` names also work). No content, no file name, no IP, no identifier is ever sent; without the env vars nothing is sent at all; a counter failure never changes a response. `/api/health` reports `counters: true` when the env vars are present. Read the numbers in the Upstash console; there is no public endpoint.
