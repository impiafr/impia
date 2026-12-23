"""Production extractor: at most one Mistral call per document, JSON output matching schema.Document.

Two kinds of PDF need no model and are read by code alone: a Factur-X invoice (facturx.py) and a statement whose columns
or running balance prove every movement (statement_reader.py). For the others, text is pulled from the PDF with
pypdf and sent to the model, which needs MISTRAL_API_KEY in the environment; a PDF without a text layer (scan, photo)
goes through ocr_pdf() first (Mistral OCR, cloud only). Whatever the reader, checks.py compares the answer with the text.
Requests go to Mistral's EU endpoint: https://docs.mistral.ai (api.eu.mistral.ai), IMPIA_LLM_URL / IMPIA_OCR_URL to change it.
Cost control: mistral-small by default, temperature 0, one retry on invalid JSON.
Time budget: the app calls set_deadline() per request so retries never outlive the hosting limit.
"""
from __future__ import annotations
import contextvars, io, json, os, re, time, urllib.error, urllib.request
from pypdf import PdfReader
from . import facturx, statement_reader
from .checks import check
from .redact import redact
from .schema import Document, document_from_dict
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
 "doc_type": "invoice" | "credit_note" | "bank_statement" | "urssaf_recap" | "expense" | "other",
 "issuer": {"name": str, "activity": str, "siret": str},
 "invoice": {"number": str, "date": "YYYY-MM-DD", "client": str,
             "lines": [{"label": str, "amount_ht": number, "category": "BIC_VENTES"|"BIC_SERVICES"|"BNC"|"UNKNOWN"}],
             "total_ht": number, "vat_rate": number, "total_ttc": number|null, "is_credit_note": bool, "paid_date": "YYYY-MM-DD"|null} | null,
 "bank": {"year": int, "lines": [{"date": "YYYY-MM-DD", "label": str, "amount": number positif, "direction": "credit" | "debit"}]} | null,
 "urssaf": {"year": int, "versement_liberatoire": bool|null,
            "quarters": [{"quarter": "T1"|"T2"|"T3"|"T4" ("M1".."M12" si les déclarations sont mensuelles, "AN" pour un total annuel), "category": "BIC_VENTES"|"BIC_SERVICES"|"BNC", "amount": number}]} | null,
 "confidence": number entre 0 et 1,
 "notes": [str]
}
Règles :
- Montants en euros, nombres (pas de texte). Les montants sont déjà normalisés dans le texte : "1200.00 EUR" -> 1200.0. Recopie-les exactement, chiffre par chiffre, en gardant les décimales ("240.00 EUR" -> 240.0, jamais 24000). Relevé bancaire : "amount" toujours positif et "direction" = "credit" (argent reçu : virement reçu, remise) ou "debit" (argent sorti : CB, prélèvement, virement sortant, retrait, frais).
- Facture : amount_ht et total_ht sont HORS TVA. S'il n'y a pas de TVA ("art. 293 B"), vat_rate = 0 et total_ttc = total_ht.
- Un avoir (credit note) a is_credit_note = true et des montants positifs ; le signe est géré ensuite.
- category : "BIC_VENTES" = vente de marchandises / objets / fournitures ; "BIC_SERVICES" = prestation artisanale ou commerciale (main-d'oeuvre, entretien, formation, coaching, développement web...) ; "BNC" = activité libérale (conseil, graphisme, traduction, photographie, rédaction...). Utilise l'activité de l'émetteur quand elle est indiquée. UNKNOWN si vraiment indécidable.
- Un ticket ou une facture d'achat (le micro-entrepreneur est le CLIENT) est "expense", pas "invoice".
- Relevé : les lignes "Solde", "Total", "Report" ne sont PAS des mouvements, ne les inclus pas. Une colonne "Débit" = direction "debit", "Crédit" = "credit", quel que soit l'ordre des colonnes.
- Relevé réécrit "date | date de valeur | libellé | montant [débit]" ou "[crédit]" : une ligne = un mouvement, la première date est la bonne, [débit] / [crédit] donne la direction. Recopie le libellé en entier (il contient souvent le numéro de facture).
- Facture à plusieurs lignes : amount_ht d'une ligne = son total (quantité × prix unitaire), pas le prix unitaire ; total_ht = le "Sous-total HT" ou "Net à payer" hors TVA du document.
- Récapitulatif URSSAF : "Prestations de services BNC" ou toute mention BNC -> category "BNC" ; "Ventes de marchandises" -> "BIC_VENTES" ; "Prestations de services (BIC)" -> "BIC_SERVICES". Un historique mensuel donne une ligne par mois ("M1".."M12"). Une attestation fiscale donne une ligne "AN" par catégorie. Ne prends que le chiffre d'affaires ou les recettes déclarés, jamais les cotisations payées.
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


def normalise_amounts(text: str) -> str:
    """'2 250,00 €', '2.250,00 EUR', '€2,250.00', 'Total : 1 200 €' -> '2250.00 EUR' / '1200.00 EUR'.
    Small models misread thousands separators; an amount with one possible reading is rewritten, the rest is
    left as printed (pipeline/test_normalise_amounts.py lists both). Applying it twice changes nothing."""
    return _AMOUNT.sub(_rewrite, text)


OCR_URL = os.environ.get("IMPIA_OCR_URL", "https://api.eu.mistral.ai/v1/ocr")
OCR_MODEL = os.environ.get("IMPIA_OCR_MODEL", "mistral-ocr-latest")
MAX_OCR_PAGES = 20            # OCR is billed per page: never send more than this, whatever the file claims
MAX_OUTPUT_TOKENS = 4000     # a 50-line statement needs far less; bounds the output bill and the parse
MAX_PROMPT_CHARS = 12000     # document text sent to the model; a longer document gets a note that says how much was read


def ocr_pdf(data: bytes, n_pages: int | None = None) -> str:
    """Text of a scanned PDF through Mistral OCR (cloud only; needs MISTRAL_API_KEY). Returns "" when unavailable.
    Only the first MAX_OCR_PAGES pages are requested (the `pages` field), so a 45,000-page file cannot run up the bill.
    Not exercised by the test suite against the real endpoint: the app tests mock this function."""
    import base64
    key = os.environ.get("MISTRAL_API_KEY")
    if not key:
        return ""
    if n_pages is None:
        try:
            n_pages = len(PdfReader(io.BytesIO(data)).pages)
        except Exception:
            n_pages = MAX_OCR_PAGES
    body = json.dumps({"model": OCR_MODEL, "pages": list(range(max(1, min(n_pages, MAX_OCR_PAGES)))),
                       "document": {"type": "document_url",
                                    "document_url": "data:application/pdf;base64," + base64.b64encode(data).decode()}}).encode()
    req = urllib.request.Request(OCR_URL, data=body, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    timeout = _remaining(120)
    if timeout < 1:
        raise ModelUnavailable("time budget exhausted before OCR")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            pages = json.load(r).get("pages", [])
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as e:
        raise ModelUnavailable(f"OCR endpoint failed: {type(e).__name__}") from None
    return normalise_amounts("\n".join(p.get("markdown", "") for p in pages))


def pdf_text(path_or_stream) -> str:
    """Text layer of a PDF, amounts normalised, Débit / Crédit columns kept. Accepts a path or a binary stream."""
    reader = StatementReader()
    return normalise_amounts("\n".join(reader.page_text(p) for p in PdfReader(path_or_stream).pages))


def _call(messages: list[dict]) -> str:
    key = os.environ.get("MISTRAL_API_KEY", "")
    local = "localhost" in URL or "127.0.0.1" in URL
    if not key and not local:
        raise ModelNotConfigured("MISTRAL_API_KEY manquante (ou IMPIA_LLM_URL vers un Ollama local)")
    body = json.dumps({"model": MODEL, "temperature": 0, "max_tokens": MAX_OUTPUT_TOKENS, "response_format": {"type": "json_object"},
                       "messages": messages}).encode()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    last = None
    for attempt in range(4):                      # transient 5xx / timeouts: retry with backoff, inside the time budget
        timeout = _remaining(300 if local else 60)
        if timeout < 1:
            break
        try:
            req = urllib.request.Request(URL, data=body, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)["choices"][0]["message"]["content"]
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
            code = getattr(e, "code", None)
            if code is not None and 400 <= code < 500 and code != 429:
                break                              # our fault (bad key, bad request): retrying would not help
            time.sleep(min(2 * (attempt + 1), _remaining(10)))
    detail = f"{type(last).__name__} {getattr(last, 'code', '')}".strip() if last else "time budget exhausted"
    raise ModelUnavailable(f"LLM endpoint failed: {detail}")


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
        doc.notes.append("Document lu par OCR (scan ou photo) : vérifiez chaque montant avec l'original.")
    doc.file = path
    if doc.doc_type != "other" or doc.confidence > 0:
        _cache_put(path, doc)
    return doc


def extract_from_text(text: str, name: str) -> Document:
    """A Document from already-extracted text (the app receives bytes and never touches the disk): by code when the
    statement's columns say everything, by the model otherwise."""
    name = name[:200]
    text, left_out = without_side_tables(text)
    doc = statement_reader.read(text, name) or _ask_model(text, name)
    if left_out and doc.doc_type == "bank_statement":
        doc.notes.append(f"Rubrique non comptée : {' ; '.join(left_out[:3])}. Épargne, paiements annulés ou en attente ne sont pas des recettes.")
    return check(doc, text)          # the whole text, not only the part the model was given: what was cut off shows up as unread


def _ask_model(text: str, name: str) -> Document:
    if len(text.strip()) < MIN_TEXT_CHARS:
        d = Document(file=name, doc_type="other", confidence=0.0)
        d.notes.append("PDF sans texte (scan ?) : OCR nécessaire")
        return d
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": redact(f"Nom du fichier : {name}\n\nTEXTE DU DOCUMENT :\n{text[:MAX_PROMPT_CHARS]}")}]
    raw = _call(messages)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        messages.append({"role": "assistant", "content": raw})
        messages.append({"role": "user", "content": "Ce n'était pas du JSON valide. Renvoie uniquement l'objet JSON."})
        data = json.loads(_call(messages))
    doc = document_from_dict(data, name)
    # One document, one nature: drop blocks that don't match the doc_type (small models fill them anyway).
    if doc.doc_type != "bank_statement":
        doc.bank = None
    if doc.doc_type not in ("invoice", "credit_note"):
        doc.invoice = None
    if doc.doc_type != "urssaf_recap":
        doc.urssaf = None
    _fix_bank_signs(doc, text)
    if len(text) > MAX_PROMPT_CHARS:
        doc.notes.append(f"Document long : seul le début a été lu ({100 * MAX_PROMPT_CHARS // len(text)} %). "
                         "Pour un relevé annuel, préférez l'export CSV de votre banque.")
    return doc


# --- extraction cache: iterate on rules without paying for the model again ---
import hashlib
CACHE_DIR = os.path.join(os.path.dirname(__file__), ".cache")


PROMPT_VERSION = "6"   # bump when the prompt or normalise_amounts changes what the model reads or must output (not for wording tweaks)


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
    settled = {id(l) for l in fix_directions(doc.bank.lines, text)}
    for l in doc.bank.lines:
        if id(l) in settled:
            continue
        if DEBIT_KW.search(l.label) and l.amount > 0:
            l.amount = -l.amount
            doc.notes.append(f"{l.date} « {l.label} » : forcé en débit (mot-clé)")
        elif CREDIT_KW.search(l.label) and l.amount < 0:
            l.amount = -l.amount
            doc.notes.append(f"{l.date} « {l.label} » : forcé en crédit (mot-clé)")
