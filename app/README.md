# Impia app (v1)

One page, two endpoints, nothing stored. In short: the browser sends each document to `/api/extract`, keeps the extracted JSON in memory, then sends everything to `/api/compute` and shows the récapitulatif. The server never writes a file and never logs content.

## Who reads a document

1. Code alone, without any model: CSV and Excel exports, statements whose columns or running balance prove every movement, invoices whose amounts confirm each other, Factur-X invoices, the usual papers of the URSSAF. All but 5 of the 116 documents of the test set are read this way.
2. The model (`MISTRAL_API_KEY`), for the text of the other PDFs. Account, card, social security and phone numbers and e-mail addresses are masked first.
3. The OCR (same key), for the pages that hold a picture and next to no text. Only these pages are sent, never the whole file when some of its pages have text. A page with the text layer of a scanner is not sent: its text is read, and flagged like any OCR.

Whoever reads, `pipeline/checks.py` compares the answer with the text. What is in doubt comes back with a confidence below 0.6 and a sentence in `notes`; the page shows « à vérifier ». Photos (JPG, PNG, HEIC) are not accepted: the page says how to save one as a PDF, which then goes through the OCR.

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
python -m unittest app.test_api app.test_security      # the HTTP API, no key and no network (httpx + reportlab from requirements-dev.txt)
python -m app.smoke http://localhost:8765              # a running instance
```

`app.test_api` also sends the 22 synthetic dossiers through both endpoints with a simulated model, once as deployed and once with every PDF read by the model.

## Deploy (Vercel)

Project from this repo, **root directory = the repo root** (the function imports `pipeline/`), region `fra1` (Frankfurt). `vercel.json` names the [FastAPI preset](https://vercel.com/docs/frameworks/backend/fastapi): Vercel loads `app` from `app/main.py`, one of the few places it looks at, and sends it every request that is not a file of `public/`, with its path unchanged. No rewrite: one would change the path and every API call would answer 404. The page and its fonts live in `public/`, served by the CDN with the headers of `vercel.json` (locally the app serves the same folder with the same headers).

`maxDuration` is 90 s per call. The page calls the API once per document, and model calls stop at `IMPIA_REQUEST_BUDGET_S`, so a slow model gives a clean 503 instead of a platform timeout.

After a deployment:

```bash
python -m app.smoke https://app.impia.fr --pause 2 --invite <code>
```

It checks the configuration, the headers and what must not be served, and sends nothing when the model is not Mistral's European endpoint. Then the example, a scanned page and the 22 synthetic dossiers. One line per check, exit code 1 when one fails.

## Environment variables

| Name | Needed for | Default |
| --- | --- | --- |
| `MISTRAL_API_KEY` | the model and the OCR | none: what code reads alone still works |
| `IMPIA_LLM_URL`, `IMPIA_MISTRAL_MODEL` | another chat endpoint (OpenAI-compatible) or model | `https://api.eu.mistral.ai/v1/chat/completions`, `mistral-small-latest` |
| `IMPIA_OCR_URL`, `IMPIA_OCR_MODEL` | another OCR endpoint or model | `https://api.eu.mistral.ai/v1/ocr`, `mistral-ocr-latest` |
| `IMPIA_INVITES` | reading by invitation: codes separated by commas, each 6 to 64 letters, digits, `-` or `_` | none: a server online reads nobody |
| `IMPIA_OPEN` | `1` opens the reader to everyone, when `IMPIA_INVITES` is not set | closed |
| `IMPIA_REQUEST_BUDGET_S` | seconds after which no model call starts | 50 on Vercel, 900 elsewhere |
| `IMPIA_TRUST_PROXY` | `1` behind a proxy that sets `X-Forwarded-For` | on for Vercel, off elsewhere |
| `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` (or `KV_REST_API_URL`, `KV_REST_API_TOKEN`) | the anonymous counters | none: nothing is counted |
| `IMPIA_EXTRACTOR` | `baseline`: the test extractor, for synthetic PDFs only | `mistral` |

`VERCEL` and `VERCEL_GIT_COMMIT_SHA` are set by Vercel (« Automatically expose System Environment Variables » must stay on): without them the version reads `local`, the budget is not the one of the platform and every visitor shares one address.

An invitation is a link: `https://app.impia.fr/#invitation=<code>`. Browsers do not send what follows the `#`; the page keeps the code for its tab and sends it in the header `X-Impia-Invite` of `/api/extract`. The example and `/api/compute` stay open.

## Example dossier

`public/demo/dossier.json` is a synthetic 8-document dossier (case 08 of the test set, plus a transfer from savings, a refund and an invoice paid in January; drawn by `testset/generate.py`, read by the app's readers that use no model). The page's "Voir un exemple" link posts it to `/api/compute`, so a visitor sees a récapitulatif in a second without uploading anything, and it is the first check after a deployment (no model involved). Rebuild it with `python -m app.demo`.

## Bank CSV exports

`pipeline/extract_csv.py` reads the exports of French banks and neobanks by column names (Qonto, Revolut Business, N26, Boursorama, Crédit-Agricole / Société-Générale / LCL shapes): Windows-1252 or UTF-8, preamble lines, headerless files, status columns, reference columns appended to the label. No model call. Tests in `pipeline/test_extract_csv.py`; no real export has been run through it yet.

The same exports saved as Excel (`.xlsx`) go through `pipeline/extract_xlsx.py`: the workbook is opened read-only, every visible sheet that holds movements is converted cell by cell into the strings the CSV reader parses, sheets that repeat others or hold something else (recap, quotes, savings) are left out, and the rest is shared. Unreadable workbooks (corrupt, password-protected, old `.xls`) are refused with reason `unreadable`; a zip that declares more than 20 MB of XML is refused before parsing.

## What the API promises

- `POST /api/extract`: the file (PDF, CSV or XLSX) is the raw request body, its name percent-encoded in the `X-Impia-Filename` header. ≤ 4 MB (Vercel refuses larger bodies anyway; the page says the same). The body is read into memory by `index.py` itself, never through a temporary file, and dropped with the request. Answer: `{document, warnings}`.
- `POST /api/compute`: `{documents, activity, vl, person, year, unread}` → `{result, html}`. `activity` is one of `ventes`, `prestations`, `bnc`, `mixte`, or null for the one printed on the documents; `vl` true, false or null (the option printed on the URSSAF documents of the year); `person` 1, 2 or 3 (declarant 1, declarant 2, dependant); `year` 2000–2100; `unread` the names of the files that were refused, so that the récapitulatif says it was made without them. Up to 40 documents, 2 MB. Malformed input is a 422, never a 500 that would put the content in a traceback.
- `GET /api/health`: what this server can do (`model_ready`, `model_host`, `ocr_host`, `invite_only`, `counters`, `limits`) and its `version`, the first 7 characters of the commit.
- Every error is `{"error": "<one French line>", "reason": "<stable code>"}`.
- Every response carries the headers of `SECURITY_HEADERS` in `index.py` (a strict Content-Security-Policy, HSTS, `nosniff`, no framing, no referrer) and `Cache-Control: no-store`, fonts excepted. The récapitulatif is shown in an iframe sandboxed without scripts.
- Abuse protection: 60 requests per minute per client on `/api/*` (429 beyond). `X-Forwarded-For` is only trusted on Vercel or with `IMPIA_TRUST_PROXY=1`. The limiter is in memory, per instance; it is a first line, not a guarantee.

| Reason | Status | When |
| --- | --- | --- |
| `invite` | 401 | reading is by invitation and the code is missing or wrong |
| `origin` | 403 | the call comes from another site |
| `rate` | 429 | more than 60 requests in a minute |
| `type`, `size` | 415, 413 | not a PDF, CSV or XLSX; above 4 MB (2 MB for `/api/compute`) |
| `unreadable`, `protected` | 422 | damaged, cut or impossible to lay out; password or restrictions |
| `pages`, `scan_pages` | 422 | more than 100 pages; more than 20 pages to send to the OCR |
| `scan` | 422 | no text at all and no OCR on this server |
| `csv`, `csv_dates` | 422 | no date, label and amount columns; dates that cannot be read |
| `several` | 422 | several invoices in one PDF |
| `reader` | 422 | the answer of the reader is unusable, or it refused this document |
| `no_model`, `model` | 503 | no model on this server (no key, wrong key, no credit, unknown model); it did not answer |
| `invalid`, `empty`, `count` | 422 | `/api/compute`: malformed, no document, more than 40 |
| `server` | 500 | `/api/compute` failed |

The logs say only `[impia] <exception type>`, and for a model or an OCR that fails the endpoint and its HTTP code, for example `[impia] ModelNotConfigured: model HTTP 402` (401 key, 402 credit, 404 model, 429 rate).

## Limits and hardening (security review of 2026-12-10)

What the code enforces:

- PDF: 100 pages at most (`pages`), 20 s of text extraction and 10 s inside one page, 2 MB decompressed per page. What was not read is named in the first note of the document, which is then in doubt.
- OCR: never called for more than 20 pages (`scan_pages`); the request names the pages explicitly, so a mis-declared file cannot be billed beyond 20 pages.
- Model: a document is read 12,000 characters or 60 movements at a time, in 12 calls at most, each with `max_tokens` 4000.
- `/api/compute`: amounts must be finite (NaN, ±inf → 422), strings are cut at 300 characters, 2,000 invoice lines / 10,000 bank lines / 48 URSSAF periods at most per document, the mixed-activity subset search gives up above 200 receipts, the récapitulatif's "Écart" regex is bounded.
- CSV: a headerless file with more than 64 columns is refused; column roles are decided on the first 200 rows.
- Page: Content-Security-Policy (script-src 'self', no inline script: the page script lives in `public/app.js`), set both in `vercel.json` and by the API middleware; `/openapi.json` is not served; dependencies pinned in `requirements*.txt`.
- Still a click at deploy time: a Vercel WAF rate-limit rule on `/api/extract`. The in-process limiter is per instance and per IP only.

## Anonymous counters

Impia stores no document and no result. The only thing it keeps is monthly counters: analyses, documents read (by extension), refusals by reason, read seconds. They are plain `INCRBY` commands, one request per document or analysis, sent to an Upstash Redis through its REST pipeline (`UPSTASH_REDIS_REST_URL` / `UPSTASH_REDIS_REST_TOKEN`, set by the Vercel Marketplace integration; the older `KV_*` names also work). No content, no file name, no IP, no identifier is ever sent; without the env vars nothing is sent at all; a counter failure never changes a response. `app/smoke.py` is not counted (header `X-Impia-Test`). `/api/health` reports `counters: true` when the env vars are present. Read the numbers in the Upstash console; there is no public endpoint.
