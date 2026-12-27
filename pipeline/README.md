# Impia pipeline v0

Two layers, on purpose:

1. **Extraction** (`extract_*.py`): turns one PDF into a `schema.Document` (invoice, credit note, bank statement, URSSAF recap, expense). This is the only part that uses an LLM.
2. **Rules** (`rules.py`): plain Python. Cashed-not-invoiced, HT, credit notes, deposits, category → box, versement libératoire, URSSAF comparison, 5HY never. Every euro in the output carries its source document and date.

## Run

From the `impia/` folder:

```bash
python -m pipeline.run
```

Baseline extractor (deterministic, only for our synthetic PDFs) → scores the rules engine against `testset/expected.csv`. Current score: 10/10 (2026-10-11).

```bash
set MISTRAL_API_KEY=...        # PowerShell: $env:MISTRAL_API_KEY="..."
python -m pipeline.run --extractor mistral --verbose
```

Mistral extractor (production path). Model: `mistral-small-latest` by default, override with `IMPIA_MISTRAL_MODEL`. One call per document, JSON mode, temperature 0, one retry on invalid JSON. Cost on the 10-case set: about 50 documents, a few cents.

`--case 08_urssaf_ecart` to run one case, `--verbose` to print the audit trail (receipts, exclusions, flags).

### No API key? Run a Mistral model locally with Ollama

The extractor talks to any OpenAI-compatible endpoint. On this PC (RTX 4050, 6 GB) a 7B model at 4-bit fits on the GPU.

```powershell
# once: install Ollama from https://ollama.com/download (Windows), then
ollama pull mistral          # Mistral 7B Instruct, ~4.4 GB
$env:IMPIA_LLM_URL="http://localhost:11434/v1/chat/completions"
$env:IMPIA_MISTRAL_MODEL="mistral"
python -m pipeline.run --extractor mistral --verbose
```

Expect it to be slower (a few seconds per document) and less accurate than `mistral-small` in the cloud; that's fine for a first measurement. Ministral 8B is not in the Ollama library at the time of writing; `mistral` (7B) is the closest.

## What to look at after the first Mistral run

- Score X/10 → write it in `impia-state.md` (metrics table).
- For each FAIL, is it extraction (wrong number/date/category in the Document) or rules (right Document, wrong box)? Rules failures are bugs in `rules.py`; extraction failures go into the prompt in `extract_mistral.py` or into the test set as a known hard case.
- Category errors are the most likely: the prompt leans on the issuer's activity line. Real invoices often don't have one; the user will have to confirm their activity once (a setting), which is also the honest product behaviour.

## Also in the box (2026-10-12)

- `--activity "..."` and `--vl oui|non`: what the user tells us at the start of the call. They override what the documents suggest. Beta rule: always ask, never guess.
- `extract_csv.py`: bank CSV exports, recognised by column names (2026-12-09 rewrite, reviewed and fixed 2026-12-10, 30 tests in `test_extract_csv.py`): one amount column or débit/crédit columns or amount + "Sens"/"side"; French and English number formats; Windows-1252 or UTF-8; `;` `,` or tab; preamble lines before the header, repeated headers and total lines skipped; headerless files (LCL style) inferred from the values; pending/declined/reverted rows dropped when a status column exists; reference/detail columns appended to the label (where clients write the invoice number); fee, balance, VAT, foreign-currency and original-amount columns never taken for the amount. Layouts checked against public help pages for Qonto, Revolut Business, N26, Boursorama, and Crédit-Agricole / Société-Générale / LCL shapes. Any `.csv` in a case folder is picked up automatically.
- `extract_xlsx.py`: the same exports saved as Excel workbooks (2026-12-16): openpyxl read-only, sheet with the most rows, cells turned into the strings the CSV reader expects, then `extract_csv.extract_from_rows`. Zip size, sheet and row caps; defusedxml for the XML. Tests in `test_extract_xlsx.py`.
- `report.py`: the récapitulatif the user receives, as HTML (print to PDF from the browser):
  `python -m pipeline.report testset/predictions_baseline.json 08_urssaf_ecart out/recap_08.html`
- `extract_mistral.py` normalises French amounts (`2 250,00 €` → `2250.00 EUR`) before the model sees them; small models misread thousands separators.
- Rules: goods and labour billed on separate lines go to separate boxes when each makes a real share of the turnover (5 %), even if the Urssaf papers show only one activity: one question then gives both amounts. Two exceptions: the activity chosen on the page wins, and small sales beside a liberal activity declared alone stay in its box. Below 5 %, everything follows the main activity.

- Extraction cache: every model answer is stored in `pipeline/.cache/` keyed by file + model + prompt. Re-running the rules costs nothing; change the prompt or the model and the cache misses. `IMPIA_NO_CACHE=1` to force.
- Bank lines come only from documents typed `bank_statement`; a `bank` block hallucinated on an invoice is dropped. Bank line signs: the printed Débit / Crédit column when there is one, else the model's `direction` field plus a keyword safety net (CB, PRLV, VIR SORTANT… are debits).

- Harder test set `testset/cases_v2` (generate_v2.py): multi-line invoices with VAT and `1.234,56 €` amounts, notes d'honoraires, monthly URSSAF history with VL = OUI, bank tables with Débit/Crédit columns in either order, a bank CSV export, instalments, a deposit/balance split across years, personal and own-name transfers. The baseline extractor does not read these layouts (by design); run them with Mistral:
  `python -m pipeline.run --extractor mistral --cases testset/cases_v2 --expected testset/expected_v2.csv --verbose`
- Rules added for them: several bank movements paying one invoice are summed (instalments, flagged); a credit from the issuer's own surname is treated as personal (excluded, flagged); monthly URSSAF periods (M1..M12, "Février", "2026-02") are folded into quarters; "Solde / Total / Report" lines of a statement are never movements; the issuer's activity is the majority across documents, and for a single-activity issuer it also overrides the recap's category wording; invoice↔bank fallback matching ignores accents ("Marché" vs "MARCHE").
- Real-tool layouts `testset/cases_v3` (generate_v3.py): a neobank statement (signed amounts, category tags, running balance, payments carrying a client reference instead of the invoice number), invoicing-tool invoices (20 % VAT, PAYÉE stamp, deposit invoice), the URSSAF "attestation fiscale" wording, a VL dossier with a December invoice paid in January. Mistral only. Rule added for them: for a *mixed* activity, when the year's receipts add up to the URSSAF total but the split between ventes and prestations differs, and a consistent re-labelling of the receipts exists, the boxes follow the URSSAF split (the user's own categorisation) and the flag names the invoices that moved; otherwise the boxes stay and the user is asked to check each invoice.
- Bank CSV layouts `testset/cases_v4` (generate_v4.py, 2026-12-10): invoicing-tool invoices next to a Qonto-style French full export (Sens, Statut with a rejected row, invoice number in Référence), a Crédit-Agricole-style Windows-1252 file with preamble lines and Débit/Crédit columns, a Revolut-Business-style file (State with a REVERTED row, Orig amount next to Amount, Reference). The CSV is read without a model; the invoices by Mistral:
  `python -m pipeline.run --extractor mistral --cases testset/cases_v4 --expected testset/expected_v4.csv --verbose`
- Paper-style bank PDFs `testset/cases_v5` (generate_v5.py, 2026-12-23): unsigned amounts under Débit / Crédit, « 05.01 » dates under a period header that straddles New Year, two-line labels, outgoing and incoming transfers with the same wording. `statement_columns.py` reads the column positions (pypdf layout mode), writes each movement on one line with its side and its full date for the model, and settles the direction again after the model's answer. Amounts it cannot place stay untagged; pages without a Débit / Crédit header are not touched. Tested without a model (`test_statement_columns.py`); no model run on this set yet, no real bank statement either:
  `python -m pipeline.run --extractor mistral --cases testset/cases_v5 --expected testset/expected_v5.csv --verbose`
- Real-dossier traps (2026-12-19): the activity is read on the documents when the user does not answer, and the result says where it came from (`activity_source`); every file is accounted for (`documents`, shown as « Documents lus »); duplicate invoices and overlapping statements count once; one transfer naming several invoices is split per invoice (never more than the bank received); a line matched by amount is never given to two invoices; all URSSAF documents of a dossier are merged (four quarterly PDFs = one annual); dates are normalised at the schema boundary (`pipeline/dates.py`) and an unreadable date is said, not turned into « hors année »; a bare « VIR » label is never forced to credit; URSSAF / DGFIP / CAF credits are refunds, not turnover; negative invoice lines (remise, acompte déjà versé) subtract; one receipt per invoice and category. Flags and exclusions use French amounts and dates.
- Report hardening (2026-10-14, after a worst-case pass): counts per box, non-ISO dates shown raw and marked, negative year totals never become a box (rules flag them), long bank labels wrap, boxes stack under 480 px, empty year and unknown box/category states, excluded movements in their own collapsed section, warnings sorted by écart (largest first), `render(result, generated=...)`. Tests: `python -m unittest discover -s pipeline -t .` (seams: `report.render`, `rules.compute`).
- Scores (2026-10-12, Mistral 7B local): v1 10/10, v2 4/4. The model still misreads multi-line invoice totals sometimes; the cash-basis rule (bank amount wins when matched) makes that harmless whenever a statement is present.

- Whole invented years (`testset/years.py`): invoices and statements of eight trades with their right answer, given straight to `rules.py`. The tests run the first ones; `python testset/years.py 50` runs 50 years of each trade and names the ones that are wrong.

## Not done yet

- Scanned PDFs / photos: the CLI flags them; the app sends them through Mistral OCR (`extract_mistral.ocr_pdf`, cloud key needed) and marks the document "lu par OCR". Not yet exercised against the live OCR endpoint.
- Real bank exports: the CSV reader covers the public layouts; the first real files from testers will tell what is still missing (no real export has been run through it yet). `.xlsx` exports are not read.
- Several declarants (5LO/5MO columns): out of scope for the beta.
