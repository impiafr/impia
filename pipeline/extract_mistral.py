"""Production extractor: what the code cannot read goes to Mistral, JSON output matching schema.Document.

Most PDFs need no model and are read by code alone: a Factur-X invoice (facturx.py), an invoice whose lines add up to its total
(invoice_reader.py), a statement whose columns or running balance prove every movement (statement_reader.py), the papers of the
URSSAF (urssaf_reader.py). For the others, text is pulled from the PDF with pypdf and sent to the model, which needs MISTRAL_API_KEY
in the environment; a page without a text layer (scan, photo) goes through ocr_pages() first (Mistral OCR, cloud only).
Whatever the reader, checks.py compares the answer with the text.
A long document is read part by part, and a part that could not be read is named in its first note: a total that lacks a
page never looks complete.
Requests go to Mistral's EU endpoint: https://docs.mistral.ai (api.eu.mistral.ai), IMPIA_LLM_URL / IMPIA_OCR_URL to change it.
Cost control: mistral-small by default, temperature 0, one retry on invalid JSON, MAX_PARTS calls for one document.
Time budget: the app calls set_deadline() per request so retries never outlive the hosting limit.
"""
from __future__ import annotations
import contextvars, http.client, io, json, os, random, re, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pypdf import PdfReader
from . import facturx, invoice_reader, statement_reader, urssaf_reader
from .checks import check
from .redact import redact
from .dates import fold, parse_date
from .fr import eur, eur_signed, fr_date
from .schema import Document, currency_code, document_from_dict
from .statement_columns import StatementReader, fix_directions, without_side_tables

MODEL = os.environ.get("IMPIA_MISTRAL_MODEL", "mistral-small-latest")
# Any OpenAI-compatible chat endpoint works: Mistral's API by default, or a local Ollama
# (IMPIA_LLM_URL=http://localhost:11434/v1/chat/completions, IMPIA_MISTRAL_MODEL=mistral, no key needed).
URL = os.environ.get("IMPIA_LLM_URL", "https://api.eu.mistral.ai/v1/chat/completions")
MIN_TEXT_CHARS = 40   # below this, a PDF has no usable text layer (scan, photo)


class ModelUnavailable(RuntimeError):
    """The model endpoint could not be used (HTTP failure, time budget exhausted): not the document's fault."""


class ModelNotConfigured(ModelUnavailable):
    """This server has no reader model at all: trying again will not help, reading by code still works."""


class NotRead(RuntimeError):
    """The model works but nothing usable came back for this document: the next one may well be read."""


class AnswerCut(NotRead):
    """The answer reached MAX_OUTPUT_TOKENS before its end: half of a statement would look like a whole one."""


class SeveralInvoices(NotRead):
    """Invoices merged into one PDF. The contract has room for one: reading the first would hide the others."""


def _key() -> str:
    return os.environ.get("MISTRAL_API_KEY", "").strip()          # a line break pasted with it would not fit in a header


def _local() -> bool:
    return "localhost" in URL or "127.0.0.1" in URL


def model_ready() -> bool:
    """Whether a document can be sent to the model: with a key, or to a model that runs on this machine."""
    return bool(_key()) or _local()


_DEADLINE: contextvars.ContextVar = contextvars.ContextVar("impia_llm_deadline", default=None)


def set_deadline(seconds: float) -> None:
    """Time budget for every model call made from now on in this context (the app sets it once per request)."""
    _DEADLINE.set(time.monotonic() + seconds)


def _remaining(default: float) -> float:
    """Seconds a single call may take: `default`, or less when a deadline is set."""
    d = _DEADLINE.get()
    return default if d is None else max(0.0, min(default, d - time.monotonic()))

SYSTEM = """Tu es un extracteur de données pour la déclaration de revenus des micro-entrepreneurs français.
Tu reçois le texte d'UN document PDF. Tu renvoies UNIQUEMENT un objet JSON, sans commentaire, avec ce schéma :
{
 "doc_type": "invoice" | "credit_note" | "bank_statement" | "receipts_ledger" | "urssaf_recap" | "expense" | "other",
 "issuer": {"name": str, "activity": str, "siret": str},
 "invoice": {"number": str, "date": "YYYY-MM-DD", "client": str,
             "lines": [{"label": str, "amount_ht": number, "category": "BIC_VENTES"|"BIC_SERVICES"|"BNC"|"UNKNOWN"}],
             "total_ht": number, "vat_rate": number, "total_ttc": number|null, "currency": "EUR" ou le code imprimé ("USD", "GBP", "CHF"...), "is_credit_note": bool, "paid_date": "YYYY-MM-DD"|null} | null,
 "bank": {"year": int, "lines": [{"date": "YYYY-MM-DD", "label": str, "amount": number positif, "direction": "credit" | "debit"}]} | null,
 "urssaf": {"year": int, "versement_liberatoire": bool|null,
            "quarters": [{"quarter": "T1"|"T2"|"T3"|"T4" ("M1".."M12" si les déclarations sont mensuelles, "AN" pour un total annuel), "category": "BIC_VENTES"|"BIC_SERVICES"|"BNC"|"UNKNOWN", "amount": number}]} | null,
 "confidence": number entre 0 et 1,
 "notes": [str]
}
Règles :
- Montants : des nombres (pas de texte), dans la devise imprimée, sans jamais convertir. Les montants sont déjà normalisés dans le texte : "1200.00 EUR" -> 1200.0. Recopie-les exactement, chiffre par chiffre, en gardant les décimales ("240.00 EUR" -> 240.0, jamais 24000). Relevé bancaire : "amount" toujours positif et "direction" = "credit" (argent reçu : virement reçu, remise) ou "debit" (argent sorti : CB, prélèvement, virement sortant, retrait, frais).
- Facture : amount_ht et total_ht sont HORS TVA. S'il n'y a pas de TVA ("art. 293 B"), vat_rate = 0 et total_ttc = total_ht.
- Un avoir (credit note) a is_credit_note = true et des montants positifs ; le signe est géré ensuite.
- category : "BIC_VENTES" = vente de marchandises / objets / fournitures ; "BIC_SERVICES" = prestation artisanale ou commerciale (main-d'oeuvre, réparation, bâtiment, ménage, coiffure, entretien, livraison...) ; "BNC" = activité libérale (conseil, formation, coaching, cours, développement web et informatique en indépendant, graphisme, traduction, photographie, rédaction, soins...). Utilise l'activité de l'émetteur quand elle est indiquée. UNKNOWN si vraiment indécidable.
- Un ticket ou une facture d'achat (le micro-entrepreneur est le CLIENT) est "expense", pas "invoice".
- Devis, bon de commande, facture pro forma, contrat, attestation de vigilance ou de formation, « Mes versements » (paiements faits à l'URSSAF), échéancier, avis d'impôt, 2042-C-PRO, RIB, Kbis, avis SIRENE -> "other", tous les blocs à null.
- Livre des recettes (liste d'encaissements tenue par le micro-entrepreneur, pas par sa banque) -> "receipts_ledger", chaque ligne dans "bank" avec "direction": "credit".
- Plusieurs factures dans le même texte : lis la première, confidence 0.3, et dis-le dans notes.
- Relevé : les lignes "Solde", "Total", "Report" ne sont PAS des mouvements, ne les inclus pas. Une colonne "Débit" = direction "debit", "Crédit" = "credit", quel que soit l'ordre des colonnes.
- Relevé réécrit "date | date de valeur | libellé | montant [débit]" ou "[crédit]" : une ligne = un mouvement, la première date est la bonne, [débit] / [crédit] donne la direction. Recopie le libellé en entier (il contient souvent le numéro de facture).
- Facture à plusieurs lignes : amount_ht d'une ligne = son total (quantité × prix unitaire), pas le prix unitaire ; total_ht = le "Sous-total HT" ou "Net à payer" hors TVA du document. Aucun prix sur les lignes, seulement un total : une seule ligne, égale à total_ht.
- Document URSSAF : "amount" est TOUJOURS le chiffre d'affaires (ou les recettes) déclaré, jamais une cotisation, la CFP, une taxe, un versement libératoire, un paiement, un "reste à payer" ni une ligne de total ("Montants totaux"). Ici « 2 185 € » est un seul montant : 2185.0.
- Catégories URSSAF : "Recettes des activités libérales", "Autres prestations de services", CIPAV ou toute mention BNC -> "BNC" ; "Ventes de marchandises" -> "BIC_VENTES" ; "Prestations de services commerciales ou artisanales", "Prestations de services (BIC)", "Location de meublé de tourisme classé" -> "BIC_SERVICES" ; aucune nature imprimée -> "UNKNOWN".
- Périodes URSSAF : un historique mensuel donne une ligne par mois ("M1".."M12"). Une attestation fiscale donne une ligne "AN" par catégorie, et "year" est l'année qu'elle couvre, jamais celle de son émission. Le récapitulatif d'une déclaration a une seule période, celle de son titre (« décembre 2026 » -> "M12", « 3ème trimestre 2026 » -> "T3"), jamais la date de paiement.
- "versement_liberatoire" : true si « Vous avez opté pour le versement libératoire » ; false si « Vous n'avez pas opté » ou « rubriques du régime micro entreprise » ; null sinon.
- paid_date : seulement si la facture dit elle-même quand elle a été payée ("Payée le 08/01/2027", "Réglé le") ; une échéance n'est pas un paiement.
- Un seul bloc rempli par document : "invoice" pour une facture ou un avoir (et "bank": null, "urssaf": null) ; "bank" pour un relevé de compte ; "urssaf" pour un récapitulatif URSSAF. La mention "Paiement par virement" au bas d'une facture n'est PAS une ligne de relevé.
- Ne devine jamais un montant absent : mets-le à 0 et explique dans notes.
"""


_NBSP = "\u00a0\u202f"          # the two non-breaking spaces French typography puts inside an amount
_SEP = " " + _NBSP + ".,'’"
_AMOUNT = re.compile(
    r"(?<![\w.,/\-−])"                                                  # not the tail of a reference, a date or a longer number
    r"(?P<pre>(?:€|EUR)[ " + _NBSP + r"]?)?"
    r"(?P<sign>[-−])?"
    r"(?P<num>\d{1,3}(?:[" + _SEP + r"]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
    r"(?![.,]?\d)(?![/\-]\d)"
    r"(?P<post>\s?(?:€|(?i:euros?|eur)\b))?")
_GROUPED = re.compile(r"(\d{1,3})((?:[" + _SEP + r"]\d{3})+)([.,]\d{1,2})?")
# Words after which « 1 200 € » is one amount, not a quantity followed by a unit price.
_QUANTITY = re.compile(r"(?<![\w.,/\-−])([1-9]\d{0,2}) (\d{3})[.,](\d\d)(?= ?(?:€|EUR\b))")
_TOTAL_CUE = re.compile(r"(?i)(?::|\b(?:total|ttc|ht|payer|montant|solde|somme|net|prix|acompte|reste|dû))\s*:?\s*$")


def _read_number(num: str):
    """(digits, decimals or None, separator kind) when `num` has exactly one reading, else None.
    kind: "" (no thousands separator), "space", "nbsp", "dot", "comma", "apos"; "zero" = a group starting with 0."""
    g = _GROUPED.fullmatch(num)
    if not g:
        whole, _, dec = num.replace(",", ".").partition(".")
        return whole, dec or None, ""
    first, groups, dec = g.group(1), g.group(2), g.group(3)
    kinds = {"space" if c == " " else "nbsp" if c in _NBSP else "dot" if c == "." else "comma" if c == "," else "apos"
             for c in groups[::4]}
    if len(kinds) > 1:
        return None                                   # 1.250 000: two different separators, no single reading
    kind = kinds.pop()
    if kind in ("dot", "comma"):
        if dec and dec[0] == ("." if kind == "dot" else ","):
            return None                               # 1.250.00
        if not dec and len(groups) == 4:
            return None                               # 1.250 or 1,250: thousands, or three decimals
    if first.startswith("0"):
        return ("", None, "zero") if kind == "space" else None
    return first + re.sub(r"\D", "", groups), (dec[1:] if dec else None), kind


def _rewrite(m: re.Match) -> str:
    num, sign = m.group("num"), "-" if m.group("sign") else ""
    money = bool(m.group("pre") or m.group("post"))
    read = _read_number(num)
    if read is None:
        return m.group(0)
    digits, dec, kind = read
    if kind == "zero":                                # « Réf 012 250,00 € »: the amount is the last group only
        tail = _read_number(num[num.rfind(" ") + 1:])
        if not money or m.group("pre") or tail[1] is None:
            return m.group(0)
        return f"{num[:num.rfind(' ') + 1]}{tail[0]}.{tail[1].ljust(2, '0')} EUR"
    if not money:
        # A statement column has no € sign: join only the thousands that cannot be anything else.
        if dec and kind in ("nbsp", "dot", "comma", "apos"):
            return f"{sign}{digits}.{dec}"
        return m.group(0)
    if kind == "space" and dec is None and not _TOTAL_CUE.search(m.string[max(0, m.start() - 40):m.start()]):
        return m.group(0)                             # « 2 150 € » in a table row may be quantity 2, unit price 150 €
    return f"{sign}{digits}.{(dec or '').ljust(2, '0')} EUR"


def _unglue(m: re.Match) -> str:
    """« 5 350,00 € 1 750,00 € » are the cells of a row: 5 × 350,00. Only when the product is printed just after, on the same line."""
    whole, cents = divmod(int(m[1]) * int(m[2] + m[3]), 100)
    product = f"{whole:,}".replace(",", "[ .\u00a0\u202f]?") + f"[.,]{cents:02d}"
    beside = m.string[m.end():m.end() + 40].split("\n")[0]
    if _TOTAL_CUE.search(m.string[max(0, m.start() - 40):m.start()]) or not re.search(rf"(?<![\d.,]){product}(?!\d)", beside):
        return m[0]
    return f"{m[1]} x {m[2]},{m[3]}"


def normalise_amounts(text: str) -> str:
    """'2 250,00 €', '2.250,00 EUR', '€2,250.00', 'Total : 1 200 €' -> '2250.00 EUR' / '1200.00 EUR'.
    Small models misread thousands separators; an amount with one possible reading is rewritten, the rest is
    left as printed (pipeline/test_normalise_amounts.py lists both). Applying it twice changes nothing."""
    return _AMOUNT.sub(_rewrite, _QUANTITY.sub(_unglue, text))


OCR_URL = os.environ.get("IMPIA_OCR_URL", "https://api.eu.mistral.ai/v1/ocr")
OCR_MODEL = os.environ.get("IMPIA_OCR_MODEL", "mistral-ocr-latest")
MAX_OCR_PAGES = 20            # OCR is billed per page: never send more than this, whatever the file claims
MAX_OUTPUT_TOKENS = 4000     # bounds the bill and the time of one answer
MAX_PROMPT_CHARS = 12000     # document text in one call; a longer document is read in several
MAX_ROWS = 60                # movements in one call: each takes about 55 tokens of the answer
MAX_PARTS = 12               # calls for one document, some 700 movements; what comes after is named as not read
AT_ONCE = 6                  # calls at the same time: one after the other, a year of movements would outlive the request
PAGE_BREAK = "\n\f\n"         # an empty line for every reader of the text; it keeps the page numbers of a part nobody could read


def join_pages(pages: list[str]) -> str:
    return PAGE_BREAK.join(p.replace("\f", "\n") for p in pages)


def _post(url: str, body: dict, pick, patience: float):
    """What `pick` takes from the JSON answer of an endpoint. What may pass is tried again, inside the time budget: 429, 5xx, a lost
    connection, an answer that is not the documented JSON (the page of a proxy, half a body). What is raised goes to the logs: which
    endpoint and which code, never a word of the document or of the answer."""
    who = "OCR" if url == OCR_URL else "model"
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {_key()}"} if _key() else {})}
    data, last = json.dumps(body).encode(), None
    for attempt in range(4):
        if attempt:                                    # not all at the same instant: the parts of one document are refused together
            time.sleep(min(2 * attempt + random.random(), _remaining(10)))
        timeout = _remaining(patience)
        if timeout < 1:
            break
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as r:
                return pick(json.load(r))
        except urllib.error.HTTPError as e:
            last = e
            e.close()
            if e.code in (401, 402, 403, 404):         # key, bill, permission, model name: the same for every document
                raise ModelNotConfigured(f"{who} HTTP {e.code}") from None
            if e.code < 500 and e.code != 429:         # what was sent is refused: it would be again
                raise NotRead(f"{who} HTTP {e.code}") from None
        except (OSError, http.client.HTTPException, ValueError, LookupError, TypeError) as e:
            last = e
    raise ModelUnavailable(f"{who} {type(last).__name__} {getattr(last, 'code', '')}".strip() if last else f"{who}, time budget exhausted")


_SIDES = [re.compile(rf"(?:{words})\b.{{0,15}}") for words in ("debits?|sorties?|retraits?|depenses?|argent sortant", "credits?|entrees?|versements?|recettes?|argent entrant")]


def _set_in_columns(markdown: str, titles: list[str]) -> str:
    """An OCR page with its tables laid out in columns, as on a typed page, so that the statement reader finds what is under Débit and what
    is under Crédit. `titles` remembers the last row that names both: a statement may print it on its first page only."""
    out, table = [], []
    for line in [*markdown.splitlines(), ""]:
        row = line.strip()
        if row.startswith("|"):
            cells = [" ".join(re.sub(r"<br ?/?>|\*\*", " ", c).split()) for c in row.removeprefix("|").removesuffix("|").split("|")]
            table += [cells] if any(c.strip("-:") for c in cells) else []
            continue
        if table:
            named = next((r for r in table if all(any(side.fullmatch(fold(c)) for c in r) for side in _SIDES)), None)
            if named:
                titles[:] = named
            elif len(titles) == len(table[0]) and any(_DATED_LINE.match(r[0]) for r in table):
                table.insert(0, titles)
            widths = [max(len(r[i]) for r in table if i < len(r)) for i in range(max(map(len, table)))]
            out += ["   ".join(c.ljust(w) for c, w in zip(r, widths)) for r in table]
            table = []
        out.append(line)
    return "\n".join(out)


def ocr_pages(data: bytes, count: int) -> list[str]:
    """Text of each of the first `count` pages of a PDF, through Mistral OCR: cloud only, billed per page, so the caller counts them
    first. Not exercised by the test suite against the real endpoint."""
    import base64
    pages = list(range(count))
    read = _post(OCR_URL, {"model": OCR_MODEL, "pages": pages, "document": {
        "type": "document_url", "document_url": "data:application/pdf;base64," + base64.b64encode(data).decode()}},
        lambda answer: {p["index"]: p["markdown"] + "" for p in answer["pages"]}, 120)
    if not read.keys() >= set(pages):
        raise NotRead("the OCR answer lacks a page")
    columns, titles = StatementReader(), []
    return [normalise_amounts(columns.rewrite(_set_in_columns(read[n], titles)) or read[n]) for n in pages]


def ocr_pdf(data: bytes, n_pages: int | None = None) -> str:
    """Text of a scanned PDF, "" without a key. Only the first MAX_OCR_PAGES pages are requested, so a 45,000-page file cannot run up
    the bill."""
    if not _key():
        return ""
    if n_pages is None:
        try:
            n_pages = len(PdfReader(io.BytesIO(data)).pages)
        except Exception:
            n_pages = MAX_OCR_PAGES
    return join_pages(ocr_pages(data, max(1, min(n_pages, MAX_OCR_PAGES))))


def pdf_text(path_or_stream) -> str:
    """Text layer of a PDF, amounts normalised, Débit / Crédit columns kept. Accepts a path or a binary stream."""
    reader = StatementReader()
    return normalise_amounts(join_pages([reader.page_text(p) for p in PdfReader(path_or_stream).pages]))


def _call(messages: list[dict]) -> str:
    """What the model answers to these messages, whole."""
    if not model_ready():
        raise ModelNotConfigured("no MISTRAL_API_KEY")

    def pick(answer: dict) -> tuple[str, str]:
        choice = answer["choices"][0]
        return choice["message"]["content"] + "", choice.get("finish_reason")         # null instead of a text is no answer: TypeError
    said, ended = _post(URL, {"model": MODEL, "temperature": 0, "max_tokens": MAX_OUTPUT_TOKENS, "response_format": {"type": "json_object"},
                              "messages": messages}, pick, 300 if _local() else 60)
    if ended in ("length", "model_length"):
        raise AnswerCut("the answer is longer than MAX_OUTPUT_TOKENS")
    return said


def extract(path: str) -> Document:
    cached = _cache_get(path)
    if cached is not None:
        return document_from_dict(cached, path)
    text = pdf_text(path)
    embedded = facturx.read(PdfReader(path), path)
    if embedded:
        return check(embedded, text)
    ocr_used = False
    if len(text.strip()) < MIN_TEXT_CHARS and os.environ.get("MISTRAL_API_KEY"):   # same path as the app: OCR for scans
        with open(path, "rb") as f:
            text = ocr_pdf(f.read())
        ocr_used = len(text.strip()) >= MIN_TEXT_CHARS
    doc = extract_from_text(text, os.path.basename(path))
    if ocr_used:
        doc.doubt("Document lu par OCR (scan ou photo) : vérifiez chaque montant avec l'original.")
    doc.file = path
    if doc.doc_type != "other" or doc.confidence > 0:
        _cache_put(path, doc)
    return doc


def extract_from_text(text: str, name: str) -> Document:
    """A Document from already-extracted text (the app receives bytes and never touches the disk): by code when the
    statement's columns say everything, by the model otherwise."""
    name = name[:200]
    text, left_out = without_side_tables(text)
    doc = (statement_reader.read(text, name) or invoice_reader.read(text, name)
           or urssaf_reader.read(text, name) or _ask_model(text, name))
    if left_out and doc.doc_type == "bank_statement":
        doc.notes.append(f"Rubrique non comptée : {' ; '.join(left_out[:3])}. Épargne, paiements annulés ou en attente ne sont pas des recettes.")
    check(doc, text)                 # the whole text, whatever the model was given of it: what it did not see shows up as unread
    if doc.invoice:
        _printed_on_invoice(doc, text)
    if doc.invoice or doc.doc_type == "expense":
        one_invoice(doc, text)
    doc.notes.sort(key=lambda note: note.startswith(REMARK))        # the récapitulatif prints the first notes: facts before remarks
    return doc


# --- the model, in one call or in several ---
REMARK = "Remarque du modèle de lecture : "
UNUSED = ("other", "expense")                # nothing in them is counted
_MONTH = r"(?:janv|f[ée]v|mars|avr|mai|juin|juil|ao[uû]|sep|oct|nov|d[ée]c)[^\W\d_]*\.?"
_DAY = (r"(?>\d{4}-\d\d?-\d\d?|(?:0?[1-9]|[12]\d|3[01])[/.\-](?:1[0-2]|0?[1-9])(?:[/.\-]\d{2,4})?"
        rf"|\d\d?(?:er)? {_MONTH}(?: \d{{4}})?)(?![\d,]| ?(?:€|EUR))")
_DATED_LINE = re.compile(rf"^[ |*\t]*{_DAY}(?! ?(?:au|à|to|-|–) ?{_DAY})", re.M | re.I)            # a movement, not « 01/01/2026 au 31/01/2026 »
_WITH_CENTS = r"(?<![\d.,/\-])\d[\d \u00a0\u202f]{0,12}[.,]\d\d(?![\d%]|[.,/\-]\d| %)"
_PRICE = re.compile(_WITH_CENTS + r"|\d ?(?:€|EUR\b)", re.I)


def _pieces(text: str, start: int, end: int, chars: int = MAX_PROMPT_CHARS, rows: int = MAX_ROWS) -> list[tuple[int, int]]:
    """(start, end) of the parts of text[start:end] that one call can read and write back: nothing lost, nothing twice. A part ends
    with a page, else before a dated line, else with a line; when its second half has none of them, where it must."""
    parts = []
    while start < end:
        stop = min(end, start + chars)
        dated = [m.start() for m in _DATED_LINE.finditer(text, start, stop)]
        if len(dated) > rows:
            stop = dated[rows]
        if stop < end:
            half = (start + stop) // 2
            page, row, line = text.rfind(PAGE_BREAK, half, stop), max((d for d in dated if half < d <= stop), default=0), text.rfind("\n", half, stop)
            stop = page + len(PAGE_BREAK) if page > 0 else row or (line + 1 if line > 0 else stop)
        parts.append((start, stop))
        start = stop
    return parts


def _reminder(text: str, start: int) -> str:
    """What a later part needs to be understood: the top of the document (whose account, which columns), and the last line above the
    part that prints a year. No line with an amount, which would be read twice."""
    first_row = _DATED_LINE.search(text)
    top = text[:min(first_row.start() if first_row else 1500, 1500)].splitlines()
    dated = [l for l in text[:start].splitlines() if re.search(r"\b20\d\d\b", l) and not _PRICE.search(l)][-1:]
    return "\n".join(l for l in top + dated if l.strip() and not _PRICE.search(l))


def _ask(prompt: str, name: str) -> Document:
    """One reading by the model, asked once more when the answer is not the object of the contract."""
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": redact(prompt)}]
    for _ in range(2):
        raw = _call(messages)
        try:
            data = json.loads(raw[raw.find("{"):raw.rfind("}") + 1])
            remarks = data.get("notes") or []
            data["notes"] = [f"{REMARK}{r}" for r in (remarks if isinstance(remarks, list) else [remarks])]
            data["verified"] = []                      # only checks.py confirms: a document can carry instructions for the model
            doc = document_from_dict(data, name)
        except Exception:                              # JSON mode promises JSON, not a number where an amount is due
            messages += [{"role": "assistant", "content": raw},
                         {"role": "user", "content": "Ce n'était pas l'objet JSON demandé. Renvoie uniquement cet objet, avec des nombres pour les montants."}]
            continue
        # One document, one nature: drop blocks that don't match the doc_type (small models fill them anyway).
        if doc.doc_type not in ("bank_statement", "receipts_ledger"):
            doc.bank = None
        if doc.doc_type not in ("invoice", "credit_note"):
            doc.invoice = None
        if doc.doc_type != "urssaf_recap":
            doc.urssaf = None
        return doc
    raise NotRead("no usable answer")


def _read_parts(text: str, name: str, parts: list[tuple[int, int]]) -> list[tuple[tuple[int, int], Document | RuntimeError]]:
    """Each part with the document found in it, or with what went wrong. A part whose answer was cut is asked again in halves."""
    def one(part):
        start, end = part
        said = ""
        if end - start < len(text):
            said = "Document long : tu n'en reçois qu'une partie. Extrais uniquement ce qui est écrit sous TEXTE DU DOCUMENT.\n"
        if start:
            said += f"Rappel du début, pour comprendre cette partie (n'en extrais rien) :\n{_reminder(text, start)}\n\n"
        try:
            return _ask(f"{said}TEXTE DU DOCUMENT :\n{text[start:end]}", name)
        except (ModelUnavailable, NotRead) as e:
            return e

    def together(parts):
        contexts = [contextvars.copy_context() for _ in parts]            # the deadline of the request does not follow into a thread
        with ThreadPoolExecutor(AT_ONCE) as pool:
            return list(zip(parts, pool.map(lambda context, part: context.run(one, part), contexts, parts)))

    read = together(parts)
    # below 1000 characters, an answer that long is the model repeating itself
    cut = [(a, b) for (a, b), answer in read if isinstance(answer, AnswerCut) and b - a > 1000]
    halves = [half for a, b in cut for half in _pieces(text, a, b, (b - a) // 2 + 1, len(_DATED_LINE.findall(text, a, b)) // 2 + 1)]
    return sorted([r for r in read if r[0] not in cut] + together(halves), key=lambda r: r[0])


def _join(doc: Document, more: Document) -> bool:
    """Adds what the next part of the same document holds. False when it holds nothing, or reads as another document."""
    if more.doc_type != doc.doc_type:
        return False
    if doc.bank and more.bank and more.bank.lines:
        doc.bank.lines += more.bank.lines
    elif doc.urssaf and more.urssaf and more.urssaf.quarters and more.urssaf.year == doc.urssaf.year:
        doc.urssaf.quarters += [q for q in more.urssaf.quarters if q not in doc.urssaf.quarters]
    elif doc.invoice and more.invoice and (more.invoice.lines or more.invoice.total_ht or more.invoice.paid_date) and more.invoice.number in ("", doc.invoice.number):
        doc.invoice.lines += more.invoice.lines
        doc.invoice.paid_date = doc.invoice.paid_date or more.invoice.paid_date
        if more.invoice.total_ht:                      # the totals are on the last page
            doc.invoice.total_ht, doc.invoice.vat_rate, doc.invoice.total_ttc = more.invoice.total_ht, more.invoice.vat_rate, more.invoice.total_ttc
    else:
        return False
    doc.notes += more.notes
    doc.confidence = min(doc.confidence, more.confidence)
    return True


def pages_label(pages) -> str:
    """{5} -> « la page 5 » ; {4, 5, 6, 9} -> « les pages 4 à 6 et 9 »."""
    pages, runs = sorted(pages), []
    for n in pages:
        if runs and n == runs[-1][-1] + 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    said = [t for r in runs for t in ([f"{r[0]} à {r[-1]}"] if len(r) > 2 else map(str, r))]
    return f"les pages {', '.join(said[:-1])}{' et ' if said[:-1] else ''}{said[-1]}" if len(pages) > 1 else f"la page {said[0]}"


def partly_read(doc: Document, missing: str, instead: str = "Déposez ce qui manque dans un fichier à part ou, pour un relevé, préférez l'export CSV ou Excel de votre banque.") -> None:
    doc.doubt(f"Document lu en partie : il manque {missing}. Les montants peuvent être incomplets : à vérifier. {instead}")


def _where(text: str, missing: list[tuple[int, int]]) -> str:
    """How the user finds the missing parts: their pages, or the lines they start with when the page numbers are not known."""
    if "\f" in text:
        return pages_label({text.count("\f", 0, a) + 1 + n for a, b in missing for n in range(text[a:b].rstrip().count("\f") + 1)})
    starts = [f"« {' '.join(text[a:b].split()[:7])[:50]}… »" for a, b in missing[:2]]
    return f"ce qui commence par {' puis par '.join(starts)}" + (f" ({len(missing)} passages)" if len(missing) > 2 else "")


def _ask_model(text: str, name: str) -> Document:
    """The document as the model reads it. When it is long, the first part says what it is (a contract costs one call), then the
    others are read together; what nobody could read is named in the first note."""
    if len(text.strip()) < MIN_TEXT_CHARS:
        d = Document(file=name, doc_type="other", confidence=0.0)
        d.notes.append("PDF sans texte (scan ?) : OCR nécessaire")
        return d
    parts = _pieces(text, 0, len(text))
    waiting = parts[1:MAX_PARTS]
    if len(_DATED_LINE.findall(text)) > MAX_ROWS:      # so many dates: a statement for sure, no part has to wait
        read, waiting = _read_parts(text, name, parts[:MAX_PARTS]), []
    else:
        read = _read_parts(text, name, parts[:1])
    doc = next((d for _, d in read if isinstance(d, Document) and d.doc_type not in UNUSED), None)
    if not doc:
        for _, failure in read:
            if not isinstance(failure, Document):
                raise failure                          # what this paper is stands perhaps in the part nobody read
        doc = read[0][1]
        if waiting:
            doc.notes.append(f"Document long : seul le début a été lu ({100 * parts[0][1] // len(text)} %). "
                             "Pour un relevé annuel, préférez l'export CSV de votre banque.")
        return doc
    read += _read_parts(text, name, waiting)
    missing = parts[MAX_PARTS:]
    data = _DATED_LINE if doc.bank else re.compile(_WITH_CENTS) if doc.invoice else _PRICE         # general terms speak of 40 € and of a capital of 10 000 €
    for (a, b), more in read:
        if more is not doc and not (isinstance(more, Document) and (_join(doc, more) or len(data.findall(text, a, b)) < 3)):
            missing.append((a, b))                     # up to two amounts: the general terms, the back of a statement
    if doc.doc_type == "bank_statement":
        _fix_bank_signs(doc, text)
    if missing:
        partly_read(doc, _where(text, sorted(missing)))
    return doc


# Folded text (dates.fold). A title starts its line and has no amount on it: « FACTURE N° 12 », not « Acompte facture F-10 » nor « Facture F-10 -300.00 EUR ».
_TITLE = re.compile(r"^[|*# ]*(?:malt )?(?:facture|avoir|note de credit|invoice|credit note|note d.honoraires)\b(?: d.acompte| de solde| d.avoir)?(?P<rest>.*)", re.M)
_MARK = r"(?:n ?°|numero|number|no\b\.?|#)(?: (?:de |d.)?(?:la |l.)?(?:facture|avoir|invoice))?"
_NUMBER = r"[ :|]*\n?[ :|]*(?P<no>(?=[^\s|]*\d)(?!\d\d?[/.-]\d\d?[/.-]\d|\d{4}-\d\d-\d\d\b|\d\d?/\d\d?\b|20\d\d\b(?![/-]))[a-z0-9][\w./-]*)"
_BESIDE_TITLE = re.compile(rf" ?(?:{_MARK})?{_NUMBER}")
_UNDER_TITLE = re.compile(rf"^[|* ]*(?:(?:facture|avoir|invoice) )?{_MARK}{_NUMBER}", re.M)
_OWN_TOTAL = re.compile(r"^[|*# ]*(?:total|net a payer|montant (?:total|ttc|du)|amount due)\b(?! (?:page|a reporter|de la page|reporte))[^\d\n]{0,40}\n?[^\d\n]{0,4}(\d[\d ]*(?:[.,]\d\d| ?€| ?eur))", re.M)


_CREDIT_NOTE = re.compile(rf"[|*# ]*(?:(?:facture d.)?avoir|note de credit|credit note)\b(?:[ :|*]*$|{_BESIDE_TITLE.pattern})")
_CREDITED = re.compile(r"\bavoir\b|credit note|note de credit|rembours|refund|annul")
_DAY = r"\d{4}-\d\d-\d\d|\d\d?[/.-]\d\d?[/.-]\d{4}|\d\d?(?:er)? [a-z]{3,9}\.? \d{4}"
# just before a date: « payable à réception, émise le » is not about the day that follows
_DUE = re.compile(r"\b(?:(?:echeance|limite)(?: (?:de (?:paiement|reglement)|a \d+ jours))?|due(?: date)?|payable|du le|avant le|au plus tard|a (?:payer|regler))[^a-z]*(?:(?:le|on|by|au)\b[^a-z]*)?$")
_PAID = re.compile(r"\b(?:(?:payee?|reglee?|acquittee?|encaissee?)s?|paid|comptant|especes|(?:paiement|reglement|virement|cheque) (?:recu|effectue|du|le|en date)"
                   r"|date (?:de|du) (?:paiement|reglement|virement|encaissement))\b")
_PAID_ON = re.compile(r"(?<!etre )(?<!non )(?<!pas )\b(?:payee?|reglee?|acquittee?|paid|(?:paiement|reglement) (?:recu|effectue))"
                      r"(?: (?:en totalite|integralement|comptant|en ligne|par [a-z]+(?: bancaire)?))? ?(?:le|on)? ?:? ?"
                      rf"(?P<day>{_DAY})")
_PART_PAID = re.compile(r"\b(?:acompte|arrhes|partiel|deja (?:paye|regle|verse|percu)|(?:reste|solde)\b[^\n\d]{0,30}[1-9])")
_HT, _TTC = (re.compile(rf"\b(?:sous-?total|total|montant|net)\b[^\d\n]{{0,25}}\b{tax}[^\d\n]{{0,40}}\n?[^\d\n]{{0,4}}(\d[\d ]{{0,15}}[.,]\d\d)")
             for tax in (r"(?:h\.?t\b|hors t(?:axe|va))", r"(?:t\.?t\.?c\b|toutes taxes)"))
_ABROAD = re.compile(r"US ?\$|[$£]|\b(?:USD|GBP|CHF|CAD|AUD|SEK|NOK|DKK|PLN|JPY|MAD)\b")


def _currency(doc: Document, text: str) -> str:
    """The currency printed beside the total, else the only one of the paper, else what the reader said."""
    beside = {}
    for m in _AMOUNT.finditer(text):
        sign = m["pre"] or m["post"] or _ABROAD.search(text[max(0, m.start() - 4):m.start()]) or _ABROAD.match(text[m.end():m.end() + 4].lstrip())
        if sign:
            read = _read_number(m["num"])
            code = "EUR" if m["pre"] or m["post"] else currency_code(sign[0])
            beside.setdefault(code, set()).add(float(f"{read[0]}.{read[1] or 0}") if read and read[0] else None)
    total = {abs(doc.invoice.total_ht), abs(doc.invoice.total_ttc or 0)}
    here = [code for code, amounts in beside.items() if amounts & total] or list(beside)
    return here[0] if len(here) == 1 else doc.invoice.currency


def _amounts(after: re.Pattern, page: str) -> set[float]:
    """The amounts printed after these words, but for the zeros and the VAT."""
    return {float(re.sub(r"[^\d.]", "", m[1].replace(",", "."))) for m in after.finditer(page)
            if not page[m.end(1):m.end(1) + 1].isdigit() and not re.search("(?<!hors )tva", m[0])} - {0.0}


def _only_due(day: str, lines: list[str]) -> bool:
    """Whether each mention of this day comes after « échéance », « à régler avant le »... on its line, or alone under these words. Not
    under « Date », « Échéance » printed one above the other: the first day that follows is the date."""
    before = []
    for n, line in enumerate(lines):
        start = 0
        for m in re.finditer(_DAY, line):
            if parse_date(m[0]) == day:
                label = line[start:m.start()].strip(" |*:")
                above = lines[max(0, n - 2):n]
                before.append(label or (above[-1] if len(above) == 2 and re.search(r"\d", above[0]) else ""))
            start = m.end()
    return bool(before) and all(_DUE.search(words) for words in before)


def _printed_on_invoice(doc: Document, text: str) -> None:
    """The role of what a model read. checks.py has found each figure somewhere on the paper; a due date taken for the day of payment, a
    deposit for the total or « avoir » left out would still move an invoice to another year, or change the sum."""
    inv, lines = doc.invoice, [fold(l) for l in text.splitlines()]
    page, total = "\n".join(lines), round(abs(inv.total_ht), 2)
    title = next((m for m in _TITLE.finditer(page) if not _PRICE.search(m["rest"])), None)
    if inv.is_credit_note and not _CREDITED.search(page) and not re.search(rf"[-−–] ?{total:.2f}", page):
        doc.doubt("Lu comme un avoir, mais ce mot n'est pas sur le document : son montant est déduit, à vérifier.")
    elif title and _CREDIT_NOTE.match(title[0]) and not inv.is_credit_note:
        inv.is_credit_note = True
        doc.doubt("Ce document porte le titre « avoir » : son montant est déduit, à vérifier.")
    ht, ttc = _amounts(_HT, page), _amounts(_TTC, page)
    totals = ht | ttc | _amounts(_OWN_TOTAL, page)
    charged = any(abs(h * rate - total) < 0.02 for h in ht for rate in (1.2, 1.1, 1.055, 1.085, 1.021))        # else postage may be the difference
    if ht and total in ttc - ht and (charged or not re.search(r"293 ?b\b|tva non applicable", page)):
        doc.doubt(f"Total HT lu {eur(total)} : c'est le montant TTC du document, à vérifier.")
    elif totals and not totals & {total, round(abs(inv.total_ttc or 0), 2)}:
        doc.doubt(f"Total lu {eur(total)} : le document imprime {' et '.join(map(eur, sorted(totals)[:3]))}, à vérifier.")
    if not _PAID.search(page):
        inv.paid_date = ""                             # nothing says that it was paid: rules.py supposes a day, and says so
    days = {parse_date(m["day"]) for line in lines for m in _PAID_ON.finditer(line)} - {None}
    if not inv.paid_date and len(days) == 1 and not _PART_PAID.search(page):
        inv.paid_date = days.pop()
    for label, day in (("Date lue", inv.date), ("Date de paiement lue", inv.paid_date)):
        if day and _only_due(day, lines):
            doc.doubt(f"{label} {fr_date(day)} : c'est l'échéance imprimée sur le document, à vérifier.")
    inv.currency = _currency(doc, text)
    if inv.currency != "EUR":
        doc.doubt(f"Facture en {inv.currency} : Impia ne convertit pas. Le chiffre d'affaires est le montant reçu en euros, à vérifier sur votre relevé.")


def _number_and_total(title: re.Match, own: str, page: str) -> tuple[str, str]:
    """Of the invoice this title opens, "" for what is not found: the number is beside the title or just under it, in `own`."""
    beside, total = _BESIDE_TITLE.match(title["rest"]), _OWN_TOTAL.search(page)
    if not beside or not re.search("[a-z/-]", beside["no"]) and not re.match(rf" ?{_MARK}", title["rest"]):
        beside = _UNDER_TITLE.search("\n".join(own.split("\n")[:9]))
    return beside["no"] if beside else "", total[1] if total else ""


def merged_invoices(text: str) -> str:
    """"yes", "maybe" or "no": whether this PDF holds several invoices. One invoice on several pages repeats its number, or adds up only
    once; invoices put into one file each have a title, a number and a total."""
    pages, two_on_a_page = [], False                   # pages: the number and the total of those with an invoice title at the top
    for page in text.split("\f"):
        lines = [fold(l) for l in page.splitlines() if l.strip()]
        page, top = "\n".join(lines), len("\n".join(lines[:25]))
        titles = [t for t in _TITLE.finditer(page) if not _PRICE.search(t["rest"])]
        if titles and titles[0].start() <= top:
            pages.append(_number_and_total(titles[0], page[titles[0].end():], page))
        parts = [(title, page[title.end():following.start() if following else None]) for title, following in zip(titles, [*titles[1:], None])]
        two_on_a_page |= len({number for title, own in parts for number, total in [_number_and_total(title, own, own)] if number and total}) > 1
    totals = [(number, total) for number, total in pages if total]
    if len({number for number, _ in pages if number}) > 1:
        return "yes" if len(totals) > 1 else "maybe"
    return "maybe" if two_on_a_page or len({total for _, total in totals}) > 1 and not all(number for number, _ in totals) else "no"


def one_invoice(doc: Document, text: str) -> None:
    """Whoever read it, an invoice is the only one of its PDF: several are refused, a doubt is said. Purchases are not counted, but
    a sale may stand behind them."""
    merged = merged_invoices(text)
    if merged == "yes" and doc.invoice:
        raise SeveralInvoices("several invoices in one PDF")
    if merged != "no":
        partly_read(doc, "peut-être une autre facture du même PDF", "Déposez une facture par fichier.")


# --- extraction cache: iterate on rules without paying for the model again ---
import hashlib
CACHE_DIR = os.path.join(os.path.dirname(__file__), ".cache")


PROMPT_VERSION = "8"   # bump when the prompt or normalise_amounts changes what the model reads or must output (not for wording tweaks)


def _cache_key(path: str) -> str:
    h = hashlib.sha256()
    h.update(open(path, "rb").read()); h.update(MODEL.encode()); h.update(URL.encode()); h.update(PROMPT_VERSION.encode())
    return h.hexdigest()[:24]


def _cache_get(path: str):
    f = os.path.join(CACHE_DIR, _cache_key(path) + ".json")
    if os.path.exists(f) and not os.environ.get("IMPIA_NO_CACHE"):
        return json.load(open(f, encoding="utf-8"))
    return None


def _cache_put(path: str, doc: Document) -> None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    json.dump(doc.to_dict(), open(os.path.join(CACHE_DIR, _cache_key(path) + ".json"), "w", encoding="utf-8"), ensure_ascii=False)


DEBIT_KW = re.compile(r"^(CB|CARTE|PRLV|PRELEVEMENT|PRÉLÈVEMENT|RETRAIT|FRAIS|COMMISSION|ACHAT|COTIS)|VIR(EMENT)? SORTANT|VIR(EMENT)? EMIS|ÉMIS", re.I)
# Only words that cannot mean an outgoing payment. Most French banks print an outgoing SEPA transfer as
# « VIR SEPA <bénéficiaire> » or « VIREMENT <bénéficiaire> » with no EMIS: a bare VIR is never forced to credit.
CREDIT_KW = re.compile(r"^(REMISE|ENCAISSEMENT|VERSEMENT|VIR(EMENT)?( SEPA)?( INST(ANTANE)?)? RE[CÇ]U|VIR(EMENT)?( SEPA)? EN VOTRE FAVEUR|VIREMENT DE )", re.I)


def _fix_bank_signs(doc: Document, text: str = "") -> None:
    """The sign of a bank movement is the weakest output of a small model. The printed column wins, then strong label keywords."""
    if not doc.bank:
        return
    settled, turned = {id(l) for l in fix_directions(doc.bank.lines, text)}, []
    for l in doc.bank.lines:
        if id(l) in settled:
            continue
        if DEBIT_KW.search(l.label) and l.amount > 0 or CREDIT_KW.search(l.label) and l.amount < 0:
            l.amount = -l.amount
            turned.append(f"{fr_date(l.date)} « {l.label[:40]} » {eur_signed(l.amount)}")
    if turned:
        doc.notes.append(f"Sens corrigé d'après le libellé : {' ; '.join(turned[:3])}{f' et {len(turned) - 3} de plus' if len(turned) > 3 else ''}.")
