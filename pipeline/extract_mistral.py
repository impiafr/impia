"""Production extractor: one Mistral call per document, JSON output matching schema.Document.

Needs MISTRAL_API_KEY in the environment. Text is pulled from the PDF with pypdf; a PDF without a text layer
(scan, photo) is flagged by the CLI and OCR'd by the app through ocr_pdf() (Mistral OCR, cloud only).
Cost control: mistral-small by default, temperature 0, one retry on invalid JSON.
Time budget: the app calls set_deadline() per request so retries never outlive the hosting limit.
"""
from __future__ import annotations
import contextvars, io, json, os, re, time, urllib.error, urllib.request
from pypdf import PdfReader
from .schema import Document, document_from_dict

MODEL = os.environ.get("IMPIA_MISTRAL_MODEL", "mistral-small-latest")
# Any OpenAI-compatible chat endpoint works: Mistral's API by default, or a local Ollama
# (IMPIA_LLM_URL=http://localhost:11434/v1/chat/completions, IMPIA_MISTRAL_MODEL=mistral, no key needed).
URL = os.environ.get("IMPIA_LLM_URL", "https://api.mistral.ai/v1/chat/completions")
MIN_TEXT_CHARS = 40   # below this, a PDF has no usable text layer (scan, photo)


class ModelUnavailable(RuntimeError):
    """The model endpoint could not be used (no key, HTTP failure, time budget exhausted): not the document's fault."""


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
             "total_ht": number, "vat_rate": number, "total_ttc": number|null, "is_credit_note": bool} | null,
 "bank": {"year": int, "lines": [{"date": "YYYY-MM-DD", "label": str, "amount": number positif, "direction": "credit" | "debit"}]} | null,
 "urssaf": {"year": int, "versement_liberatoire": bool|null,
            "quarters": [{"quarter": "T1"|"T2"|"T3"|"T4" (ou "M1".."M12" si l'historique est mensuel), "category": "BIC_VENTES"|"BIC_SERVICES"|"BNC", "amount": number}]} | null,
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
- Facture à plusieurs lignes : amount_ht d'une ligne = son total (quantité × prix unitaire), pas le prix unitaire ; total_ht = le "Sous-total HT" ou "Net à payer" hors TVA du document.
- Récapitulatif URSSAF : "Prestations de services BNC" ou toute mention BNC -> category "BNC" ; "Ventes de marchandises" -> "BIC_VENTES" ; "Prestations de services (BIC)" -> "BIC_SERVICES". Un historique mensuel donne une ligne par mois ("M1".."M12").
- Un seul bloc rempli par document : "invoice" pour une facture ou un avoir (et "bank": null, "urssaf": null) ; "bank" pour un relevé de compte ; "urssaf" pour un récapitulatif URSSAF. La mention "Paiement par virement" au bas d'une facture n'est PAS une ligne de relevé.
- Ne devine jamais un montant absent : mets-le à 0 et explique dans notes.
"""


_AMOUNT = re.compile(r"(-?)(\d{1,3}(?:[   ]\d{3})*|\d+),(\d{2})\s*€")


def normalise_amounts(text: str) -> str:
    """'2 250,00 €' -> '2250.00 EUR'. Small models misread French thousands separators; make it unambiguous."""
    return _AMOUNT.sub(lambda m: f"{m.group(1)}{m.group(2).replace(' ', '').replace(chr(0x202f), '').replace(chr(0xa0), '')}.{m.group(3)} EUR", text)


OCR_URL = os.environ.get("IMPIA_OCR_URL", "https://api.mistral.ai/v1/ocr")
OCR_MODEL = os.environ.get("IMPIA_OCR_MODEL", "mistral-ocr-latest")
MAX_OCR_PAGES = 20            # OCR is billed per page: never send more than this, whatever the file claims
MAX_OUTPUT_TOKENS = 4000
MAX_PROMPT_CHARS = 12000     # document text sent to the model; the app warns the user when a document is longer      # a 50-line statement needs far less; bounds the output bill and the parse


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
    """Text layer of a PDF, amounts normalised. Accepts a path or a binary stream (the app passes bytes)."""
    return normalise_amounts("\n".join((p.extract_text() or "") for p in PdfReader(path_or_stream).pages))


def _call(messages: list[dict]) -> str:
    key = os.environ.get("MISTRAL_API_KEY", "")
    local = "localhost" in URL or "127.0.0.1" in URL
    if not key and not local:
        raise ModelUnavailable("MISTRAL_API_KEY manquante (ou IMPIA_LLM_URL vers un Ollama local)")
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
    """The model call on already-extracted text (the app receives bytes and never touches the disk)."""
    name = name[:200]
    if len(text.strip()) < MIN_TEXT_CHARS:
        d = Document(file=name, doc_type="other", confidence=0.0)
        d.notes.append("PDF sans texte (scan ?) : OCR nécessaire")
        return d
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"Nom du fichier : {name}\n\nTEXTE DU DOCUMENT :\n{text[:MAX_PROMPT_CHARS]}"}]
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
    _fix_bank_signs(doc)
    return doc


# --- extraction cache: iterate on rules without paying for the model again ---
import hashlib
CACHE_DIR = os.path.join(os.path.dirname(__file__), ".cache")


PROMPT_VERSION = "3"   # bump when the prompt changes what the model must output (not for wording tweaks)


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


def _fix_bank_signs(doc: Document) -> None:
    """The sign of a bank movement is the weakest output of a small model. Strong label keywords win."""
    if not doc.bank:
        return
    for l in doc.bank.lines:
        if DEBIT_KW.search(l.label) and l.amount > 0:
            l.amount = -l.amount
            doc.notes.append(f"{l.date} « {l.label} » : forcé en débit (mot-clé)")
        elif CREDIT_KW.search(l.label) and l.amount < 0:
            l.amount = -l.amount
            doc.notes.append(f"{l.date} « {l.label} » : forcé en crédit (mot-clé)")
