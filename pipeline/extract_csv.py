"""Bank CSV exports -> schema.Document with a BankStatement. No LLM: columns are recognised by name.

Real users rarely have a yearly PDF statement; they have the export of their bank's web app. The layouts seen
on public help pages and in open-source importers (2026-12-09) all fit one of these shapes, and the reader
handles each of them:

- one amount column (Qonto, Revolut, N26, Boursorama, Société Générale…) or separate débit / crédit columns
  (Crédit Agricole, Caisse d'Épargne, Crédit Mutuel…), or a positive amount plus a "Sens" / "side" column;
- French numbers ("1 234,56 €") and English ones ("1,234.56"), unicode minus, parentheses, trailing minus;
- Windows-1252 files (most French banks) and UTF-8 with or without BOM; ";", "," or tab separators;
- preamble lines before the header (account number, period, balance) and a repeated header or total line;
- files without any header line (LCL style): columns are inferred from the values;
- a status column (Qonto, Revolut): pending / declined / reverted rows are dropped;
- a reference or detail column (Qonto "Référence", N26 "Payment Reference", Revolut "Reference", Société
  Générale "Détail de l'écriture") is appended to the label: that is where clients write the invoice number.
Several columns can look like the amount; the fee, balance, VAT, foreign-currency and original-amount columns
are never chosen.
"""
from __future__ import annotations
import csv, io, re, unicodedata
from datetime import datetime
from .schema import Document, BankStatement, BankLine

DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%y",
                "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M")
DELIMITERS = (";", ",", "\t")
CURRENCY = re.compile(r"(?i)\b(eur|euros?)\b|€")
SPACES = (" ", " ", " ", " ")

# header words: a header line names a date and an amount; folded = lowercase, no accents
DATE_WORDS = ("date", "settled", "settlement", "booking", "completed", "reglement", "operation")
AMOUNT_WORDS = ("montant", "amount", "debit", "credit", "somme")

# column choice: exact folded names first, then substrings, never a name matching the exclusion
DATE_EXACT = ("date d'operation", "date operation", "dateop", "date de l'operation", "booking date", "settlement date (utc)",
              "settlement date", "date de reglement (utc)", "date de reglement", "date completed (utc)", "date completed",
              "completed date", "settled_at", "date")
DATE_CONTAINS = ("dateop", "settle", "reglement", "booking", "completed", "operation", "date")
DATE_EXCLUDE = re.compile(r"valeur|value|emission|emitted|started|debut|\bfin\b|echeance|export|telechargement")
LABEL_EXACT = ("libelle operation", "libelle de l'operation", "libelle", "label", "description", "nom de la contrepartie",
               "counterparty name", "counterparty_name", "partner name", "payee", "nature de l'operation", "libelle court")
LABEL_CONTAINS = ("libelle operation", "libelle", "label", "description", "contrepartie", "counterparty", "partner name",
                  "payee", "nature", "beneficiaire", "tiers", "name")
LABEL_EXCLUDE = re.compile(r"account name|nom du compte|card|carte|categor|status|statut")
EXTRA_CONTAINS = ("payment reference", "reference", "detail", "communication", "motif", "memo", "complement", "note")
EXTRA_EXCLUDE = re.compile(r"date|\bid\b|num|card|carte|categor")
AMOUNT_EXACT = ("montant", "amount", "montant total (ttc)", "total amount (incl. vat)", "amount (eur)", "montant (eur)",
                "montant(euros)", "montant (euros)", "montant de l'operation", "montant operation en euro", "montant en euros",
                "somme")
AMOUNT_CONTAINS = ("montant total", "total amount", "amount (eur)", "montant", "amount", "somme")
AMOUNT_EXCLUDE = re.compile(r"tva|vat|local|orig|foreign|etranger|fee|frais|balance|solde|cents|francs|\bht\b|hors.?taxe|devise|"
                            r"currency|exchange|taux|\brate\b|\bfx\b")
DEBIT_CONTAINS, CREDIT_CONTAINS = ("debit",), ("credit",)
DC_EXCLUDE = re.compile(r"card|carte|date|cents")
SIGN_NAMES = ("sens", "side", "debit/credit", "d/c", "dc", "type de mouvement", "sens de l'operation")
STATUS_NAMES = ("status", "statut", "state", "etat")
BAD_STATUS = {"pending", "declined", "reverted", "reversed", "rejected", "canceled", "cancelled", "failed", "refused",
              "expired", "en attente", "refuse", "rejete", "annule", "annulee", "echoue", "en cours", "a venir", "programme"}


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").strip().strip('"'))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", s)


def _num(s: str) -> float | None:
    s = (s or "").strip()
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    s = CURRENCY.sub("", s).replace("−", "-").replace("–", "-")
    for sp in SPACES:
        s = s.replace(sp, "")
    if s.endswith("-"):
        neg, s = True, s[:-1]
    s = s.lstrip("+")
    if s.startswith("-"):
        neg, s = True, s[1:]
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):           # 1.234,56
            s = s.replace(".", "").replace(",", ".")
        else:                                       # 1,234.56
            s = s.replace(",", "")
    elif s.count(",") > 1:                          # 1,234,567
        s = s.replace(",", "")
    elif s.count(".") > 1:                          # 1.234.567
        s = s.replace(".", "")
    else:
        s = s.replace(",", ".")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def _date(s: str) -> str | None:
    s = (s or "").strip().strip('"')
    if "T" in s and len(s) > 19:
        s = s[:19]
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _delimiter(line: str) -> str:
    counts = {d: line.count(d) for d in DELIMITERS}
    return max(DELIMITERS, key=lambda d: counts[d])


def _cells(line: str, delim: str) -> list[str]:
    try:
        return next(csv.reader([line], delimiter=delim))
    except (csv.Error, StopIteration):
        return line.split(delim)


def _is_header(cells: list[str]) -> bool:
    folded = [_fold(c) for c in cells]
    return len(cells) >= 2 and any(w in c for c in folded for w in DATE_WORDS) and any(w in c for c in folded for w in AMOUNT_WORDS)


def _pick(cols: list[str], exact, contains, exclude: re.Pattern | None = None, taken=()) -> str | None:
    folded = [(c, _fold(c)) for c in cols if c not in taken]
    for e in exact:
        for c, fc in folded:
            if fc == e:
                return c
    for sub in contains:
        for c, fc in folded:
            if sub in fc and not (exclude and exclude.search(fc)):
                return c
    return None


def _named(cols: list[str], names) -> str | None:
    for c in cols:
        if _fold(c) in names:
            return c
    return None


def extract(path: str) -> Document:
    with open(path, "rb") as f:
        return extract_from_bytes(f.read(), path)


def extract_from_bytes(data: bytes, name: str) -> Document:
    """The app and the CLI both start here: encoding is decided from the bytes, not guessed from the name."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):                 # "Unicode text" exports from Excel
        return extract_from_text(data.decode("utf-16", errors="replace"), name)
    try:
        return extract_from_text(data.decode("utf-8-sig"), name)
    except UnicodeDecodeError:
        doc = extract_from_text(data.decode("cp1252", errors="replace"), name)
        doc.notes.append("Fichier encodé Windows-1252 (export de banque française), lu tel quel.")
        return doc


def extract_from_text(raw: str, name: str) -> Document:
    doc = Document(file=name, doc_type="bank_statement")
    lines = [l for l in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    if not raw.strip():
        doc.notes.append("CSV vide")
        return doc
    header_at, delim = None, None
    for i, line in enumerate(lines[:60]):
        if not line.strip():
            continue
        d = _delimiter(line)
        if _is_header(_cells(line, d)):
            header_at, delim = i, d
            break
    if header_at is None:
        return _without_header(doc, lines)
    skipped = sum(1 for l in lines[:header_at] if l.strip())
    header = [c.strip() for c in _cells(lines[header_at], delim)]
    rows = list(csv.reader(io.StringIO("\n".join(lines[header_at + 1:])), delimiter=delim))

    c_date = _pick(header, DATE_EXACT, DATE_CONTAINS, DATE_EXCLUDE)
    c_label = _pick(header, LABEL_EXACT, LABEL_CONTAINS, LABEL_EXCLUDE, taken=(c_date,))
    c_amt = _pick(header, AMOUNT_EXACT, AMOUNT_CONTAINS, AMOUNT_EXCLUDE, taken=(c_date, c_label))
    c_cents = None if c_amt else _pick(header, (), ("amount_cents", "montant_cents", "cents"), None, taken=(c_date, c_label))
    c_deb = _pick(header, (), DEBIT_CONTAINS, DC_EXCLUDE, taken=(c_date, c_label, c_amt))
    c_cred = _pick(header, (), CREDIT_CONTAINS, DC_EXCLUDE, taken=(c_date, c_label, c_amt))
    if not c_date or not c_label or not (c_amt or c_cents or (c_deb and c_cred)):
        doc.notes.append(f"colonnes non reconnues : {header}")
        return doc
    c_sign, c_status = _named(header, SIGN_NAMES), _named(header, STATUS_NAMES)
    taken = {c_date, c_label, c_amt, c_cents, c_deb, c_cred, c_sign, c_status}
    extras = [c for c in header if c not in taken and any(k in _fold(c) for k in EXTRA_CONTAINS) and not EXTRA_EXCLUDE.search(_fold(c))]
    idx = {c: header.index(c) for c in header}

    def cell(row, col):
        i = idx.get(col)
        return row[i].strip() if col is not None and i is not None and i < len(row) else ""

    out, years, dropped = [], {}, 0
    for row in rows:
        if len(row) < 2:
            continue
        d = _date(cell(row, c_date))
        if not d:
            continue                                        # repeated header, total line, blank line
        if c_status and _fold(cell(row, c_status)) in BAD_STATUS:
            dropped += 1
            continue
        if c_amt or c_cents:
            amt = _num(cell(row, c_amt or c_cents))
            if amt is None:
                continue
            if c_cents:
                amt /= 100
            sign = _fold(cell(row, c_sign)) if c_sign else ""
            if sign:
                amt = -abs(amt) if sign.startswith("d") else abs(amt)
        else:
            deb, cred = _num(cell(row, c_deb)), _num(cell(row, c_cred))
            if deb is None and cred is None:
                continue
            amt = (cred or 0) - abs(deb or 0)
        label = " ".join(p for p in [cell(row, c_label)] + [cell(row, e) for e in extras] if p)
        out.append(BankLine(d, label, amt))
        years[d[:4]] = years.get(d[:4], 0) + 1
    year = int(max(years, key=years.get)) if years else 0
    doc.bank = BankStatement(year, out)
    amount_desc = c_amt or c_cents or f"{c_deb} + {c_cred}"
    doc.notes.append(f"{len(out)} lignes, colonnes {c_date} / {c_label} / {amount_desc}")
    if skipped:
        doc.notes.append(f"{skipped} ligne{'s' if skipped > 1 else ''} avant l'en-tête ignorée{'s' if skipped > 1 else ''} (en-tête du fichier).")
    if dropped:
        doc.notes.append(f"{dropped} ligne{'s' if dropped > 1 else ''} ignorée{'s' if dropped > 1 else ''} (statut : opération non exécutée).")
    return doc


def _without_header(doc: Document, lines: list[str]) -> Document:
    """No header line: the column that parses as a date is the date, the first numeric one the amount,
    the longest text one the label (LCL exports look like this)."""
    data = [l for l in lines if l.strip()]
    delim = _delimiter(data[0])
    rows = [r for r in csv.reader(io.StringIO("\n".join(data)), delimiter=delim) if len(r) >= 2]
    if not rows:
        doc.notes.append("CSV vide")
        return doc
    width = max(len(r) for r in rows)

    def ratio(pred, i):
        vals = [r[i] for r in rows if i < len(r) and r[i].strip()]
        return (sum(1 for v in vals if pred(v)) / len(vals)) if vals else 0.0

    dates = [i for i in range(width) if ratio(lambda v: _date(v) is not None, i) >= 0.8]
    nums = [i for i in range(width) if i not in dates and ratio(lambda v: _num(v) is not None, i) >= 0.8]
    texts = [i for i in range(width) if i not in dates and i not in nums]
    if not dates or not nums or not texts:
        doc.notes.append("colonnes non reconnues : fichier sans en-tête et sans colonne date / montant / libellé identifiable")
        return doc
    i_date, i_amt = dates[0], nums[0]
    i_label = max(texts, key=lambda i: sum(len(r[i]) for r in rows if i < len(r)))
    out, years = [], {}
    for r in rows:
        d = _date(r[i_date]) if i_date < len(r) else None
        amt = _num(r[i_amt]) if i_amt < len(r) else None
        if not d or amt is None:
            continue
        out.append(BankLine(d, r[i_label].strip() if i_label < len(r) else "", amt))
        years[d[:4]] = years.get(d[:4], 0) + 1
    doc.bank = BankStatement(int(max(years, key=years.get)) if years else 0, out)
    doc.notes.append(f"{len(out)} lignes, fichier sans en-tête : colonnes déduites des valeurs (date {i_date + 1}, montant {i_amt + 1}, libellé {i_label + 1}).")
    return doc
