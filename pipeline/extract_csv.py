"""Bank CSV exports -> schema.Document with a BankStatement. No LLM: columns are recognised by name.

Real users rarely have a yearly PDF statement; they have the export of their bank's web app. The layouts seen
on public help pages and in open-source importers (2026-12-09) all fit one of these shapes, and the reader
handles each of them:

- one amount column (Qonto, Revolut, N26, Boursorama, Société Générale…) or separate débit / crédit columns
  (Crédit Agricole, Caisse d'Épargne, Crédit Mutuel…), or a positive amount plus a "Sens" / "side" column
  whose words say the direction (débit, D, sortie… / crédit, C, entrée…; an unknown word leaves the sign alone);
- French numbers ("1 234,56 €") and English ones ("1,234.56"), unicode minus, parentheses, trailing minus;
- dates as JJ/MM/AAAA, AAAA-MM-JJ with or without time, "12 janv. 2026"; month-first files are detected per
  column (a second number above 12 somewhere);
- Windows-1252 files (most French banks), UTF-8 with or without BOM, UTF-16 with or without BOM; ";", "," or tab;
- preamble lines before the header (account number, period, balance), a repeated header, total and "Solde" lines;
- files without any header line (LCL style): columns are inferred from the values, a pair of exclusive
  positive numeric columns is read as débit then crédit;
- a status column (Qonto, Revolut): pending / declined / reverted / rejeté(e) rows are dropped;
- a reference or detail column (Qonto "Référence", N26 "Payment Reference", Revolut "Reference", Société
  Générale "Détail de l'écriture") is appended to the label: that is where clients write the invoice number.
Several columns can look like the amount; the fee, balance, VAT, foreign-currency and original-amount columns
are never chosen. The operation / settlement / booking date wins over the value date and over the start date.
A recognised header with no readable date leaves `bank` empty (None) so the app can refuse the file with a reason.
Excel workbooks (extract_xlsx) enter through extract_from_rows with the same header search and column roles.
"""
from __future__ import annotations
import csv, io, re, unicodedata
from collections import namedtuple
from datetime import datetime
from .schema import Document, BankStatement, BankLine
from .rules import NOT_A_MOVEMENT

Spec = namedtuple("Spec", "exact contains exclude")       # exact folded names first, then substrings, never a name matching exclude
Columns = namedtuple("Columns", "date label amount cents debit credit sign status extras")

DELIMITERS = (";", ",", "\t")
MAX_HEADERLESS_COLUMNS = 64
CURRENCY = re.compile(r"(?i)\b(eur|euros?)\b|€")
SPACES = (" ", " ", " ", " ")
TIME_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M")
ISO_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]|$)")
NUMERIC_DATE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")
TEXT_DATE = re.compile(r"^(\d{1,2})(?:er)?\s+([a-z]+)\.?\s+(\d{4})$")
FR_MONTHS = (("janv", 1), ("jan", 1), ("fev", 2), ("mars", 3), ("mar", 3), ("avr", 4), ("mai", 5), ("juin", 6), ("juil", 7),
             ("aou", 8), ("sep", 9), ("oct", 10), ("nov", 11), ("dec", 12))

# a header line names a date and an amount, in two different cells, and holds no date value
DATE_WORDS = ("date", "settled", "settlement", "booking", "completed", "reglement", "operation")
AMOUNT_WORDS = ("montant", "amount", "debit", "credit", "somme")

DATE = Spec(("date d'operation", "date operation", "date de l'operation", "dateop", "date comptable", "date de transaction",
             "booking date", "settlement date (utc)", "settlement date", "date de reglement (utc)", "date de reglement",
             "date completed (utc)", "date completed", "completed date", "date de fin (utc)", "date de fin", "settled_at", "date"),
            ("dateop", "date d'op", "date op", "date de l'op", "date compta", "booking", "settlement", "date de reglement",
             "completed", "date de fin", "settled", "date de transaction", "date"),
            re.compile(r"valeur|value|emission|emitted|started|debut|echeance|export|telechargement|naissance"))
DATE_LAST_RESORT = re.compile(r"export|telechargement|naissance|echeance")
LABEL = Spec(("libelle operation", "libelle de l'operation", "libelle", "label", "description", "nom de la contrepartie",
              "counterparty name", "counterparty_name", "partner name", "nom du partenaire", "payee", "nature de l'operation",
              "libelle court", "nom"),
             ("libelle operation", "libelle", "label", "description", "contrepartie", "counterparty", "partner name",
              "nom du partenaire", "payee", "nature", "beneficiaire", "tiers", "name", "nom"),
             re.compile(r"account name|nom du compte|card|carte|categor|status|statut|nombre|numero"))
EXTRA = Spec((), ("payment reference", "reference", "detail", "communication", "motif", "memo", "complement", "note"),
             re.compile(r"date|\bid\b|num|card|carte|categor"))
AMOUNT = Spec(("montant", "amount", "montant total (ttc)", "total amount (incl. vat)", "amount (eur)", "montant (eur)", "montant(euros)",
               "montant (euros)", "montant de l'operation", "montant operation en euro", "montant en euros", "somme"),
              ("montant total", "total amount", "amount (eur)", "montant", "amount", "somme"),
              re.compile(r"tva|vat|local|orig|foreign|etranger|fee|frais|balance|solde|cents|francs|\bht\b|hors.?taxe|devise|"
                         r"currency|exchange|taux|\brate\b|\bfx\b"))
CENTS = Spec((), ("amount_cents", "montant_cents", "cents"), None)
DEBIT_CREDIT_EXCLUDE = re.compile(r"card|carte|date|cents|num")
DEBIT = Spec((), ("debit",), DEBIT_CREDIT_EXCLUDE)
CREDIT = Spec((), ("credit",), DEBIT_CREDIT_EXCLUDE)
SIGN_NAMES = ("sens", "side", "debit/credit", "d/c", "dc", "sens de l'operation")
DEBIT_WORDS = {"d", "dr", "debit", "sortie", "sorties", "depense", "depenses", "out", "outgoing", "-"}
CREDIT_WORDS = {"c", "cr", "credit", "entree", "entrees", "recette", "recettes", "in", "incoming", "depot", "+"}
STATUS_NAMES = ("status", "statut", "state", "etat")
BAD_STATUS = {"pending", "declined", "reverted", "reversed", "rejected", "canceled", "cancelled", "failed", "refused", "expired",
              "en attente", "refuse", "refusee", "rejete", "rejetee", "annule", "annulee", "echoue", "echouee", "en echec",
              "decline", "declinee", "expire", "expiree", "en cours", "a venir", "programme", "programmee"}


# ---------- small parsers ----------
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
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")   # 1.234,56 / 1,234.56
    elif s.count(",") > 1:
        s = s.replace(",", "")                                                                             # 1,234,567
    elif s.count(".") > 1:
        s = s.replace(".", "")
    else:
        s = s.replace(",", ".")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def _date(s: str, month_first: bool = False) -> str | None:
    s = (s or "").strip().strip('"')
    if ISO_PREFIX.match(s):
        s = s[:10]
    m = NUMERIC_DATE.match(s)
    if m:
        a, b, y = (int(x) for x in m.groups())
        day, month = (b, a) if month_first else (a, b)
        try:
            return datetime(y, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return None
    m = TEXT_DATE.match(_fold(s))
    if m:
        day, word, y = int(m.group(1)), m.group(2), int(m.group(3))
        for prefix, month in FR_MONTHS:
            if word.startswith(prefix):
                try:
                    return datetime(y, month, day).strftime("%Y-%m-%d")
                except ValueError:
                    return None
        return None
    for f in TIME_FORMATS:
        try:
            return datetime.strptime(s[:19], f).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _month_first(values: list[str]) -> bool:
    """US files put the month first; a second number above 12 gives them away (a first one above 12 settles day-first)."""
    firsts, seconds = [], []
    for v in values:
        m = NUMERIC_DATE.match((v or "").strip().strip('"'))
        if m:
            firsts.append(int(m.group(1))); seconds.append(int(m.group(2)))
    return not any(a > 12 for a in firsts) and any(b > 12 for b in seconds)


def _delimiter(line: str) -> str:
    counts = {d: line.count(d) for d in DELIMITERS}
    return max(DELIMITERS, key=lambda d: counts[d])


def _cells(line: str, delim: str) -> list[str]:
    try:
        return next(csv.reader([line], delimiter=delim))
    except (csv.Error, StopIteration):
        return line.split(delim)


# ---------- header and columns ----------
def _is_header(cells: list[str]) -> bool:
    folded = [_fold(c) for c in cells]
    if sum(1 for c in folded if c) < 2 or any(_date(c) for c in folded if c):
        return False
    date_cells = {i for i, c in enumerate(folded) if any(w in c for w in DATE_WORDS)}
    amount_cells = {i for i, c in enumerate(folded) if any(w in c for w in AMOUNT_WORDS)}
    return any(i != j for i in date_cells for j in amount_cells)


def _find_header(lines: list[str]) -> tuple[int, str] | None:
    for i, line in enumerate(lines[:60]):
        if line.strip():
            delim = _delimiter(line)
            if _is_header(_cells(line, delim)):
                return i, delim
    return None


def _matches(col: str, spec: Spec) -> bool:
    fc = _fold(col)
    return fc in spec.exact or any(sub in fc and not (spec.exclude and spec.exclude.search(fc)) for sub in spec.contains)


def _pick(cols: list[str], spec: Spec, taken=()) -> str | None:
    folded = [(c, _fold(c)) for c in cols if c not in taken]
    for e in spec.exact:
        for c, fc in folded:
            if fc == e:
                return c
    for sub in spec.contains:
        for c, fc in folded:
            if sub in fc and not (spec.exclude and spec.exclude.search(fc)):
                return c
    return None


def _named(cols: list[str], names) -> str | None:
    return next((c for c in cols if _fold(c) in names), None)


def _columns(header: list[str]) -> Columns | None:
    date = _pick(header, DATE) or next((c for c in header if "date" in _fold(c) and not DATE_LAST_RESORT.search(_fold(c))), None)
    label = _pick(header, LABEL, taken=(date,))
    amount = _pick(header, AMOUNT, taken=(date, label))
    cents = None if amount else _pick(header, CENTS, taken=(date, label))
    debit = _pick(header, DEBIT, taken=(date, label, amount))
    credit = _pick(header, CREDIT, taken=(date, label, amount))
    if not date or not label or not (amount or cents or (debit and credit)):
        return None
    sign, status = _named(header, SIGN_NAMES), _named(header, STATUS_NAMES)
    taken = {date, label, amount, cents, debit, credit, sign, status}
    extras = [c for c in header if c not in taken and _matches(c, EXTRA)]
    return Columns(date, label, amount, cents, debit, credit, sign, status, extras)


# ---------- rows ----------
def _amount(cell, row, cols: Columns) -> float | None:
    if cols.amount or cols.cents:
        amt = _num(cell(row, cols.amount or cols.cents))
        if amt is None:
            return None
        if cols.cents:
            amt /= 100
        if cols.sign:
            word = _fold(cell(row, cols.sign))
            if word in DEBIT_WORDS:
                amt = -abs(amt)
            elif word in CREDIT_WORDS:
                amt = abs(amt)
        return amt
    deb, cred = _num(cell(row, cols.debit)), _num(cell(row, cols.credit))
    if deb is None and cred is None:
        return None
    return (cred or 0) - abs(deb or 0)


def _read_rows(rows: list[list[str]], header: list[str], cols: Columns) -> tuple[list[BankLine], int]:
    idx = {c: header.index(c) for c in header}

    def cell(row, col):
        i = idx.get(col)
        return row[i].strip() if col is not None and i is not None and i < len(row) else ""

    month_first = _month_first([cell(r, cols.date) for r in rows])
    out, dropped = [], 0
    for row in rows:
        if len(row) < 2:
            continue
        d = _date(cell(row, cols.date), month_first)
        if not d:
            continue                                        # repeated header, total line, blank line
        if cols.status and _fold(cell(row, cols.status)) in BAD_STATUS:
            dropped += 1
            continue
        label = " ".join(p for p in [cell(row, cols.label)] + [cell(row, e) for e in cols.extras] if p)
        if NOT_A_MOVEMENT.search(label):
            continue                                        # "Solde au 30/11", "Total" rows that carry a date
        amt = _amount(cell, row, cols)
        if amt is not None:
            out.append(BankLine(d, label, amt))
    return out, dropped


def _finish(doc: Document, lines: list[BankLine], notes: list[str]) -> Document:
    years: dict[str, int] = {}
    for l in lines:
        years[l.date[:4]] = years.get(l.date[:4], 0) + 1
    doc.bank = BankStatement(int(max(years, key=years.get)) if years else 0, lines)
    doc.notes.extend(notes)
    return doc


def _plural(n: int, word: str, adj: str) -> str:
    return f"{n} {word}{'s' if n > 1 else ''} {adj}{'s' if n > 1 else ''}"


# ---------- entry points ----------
def extract(path: str) -> Document:
    with open(path, "rb") as f:
        return extract_from_bytes(f.read(), path)


def extract_from_bytes(data: bytes, name: str) -> Document:
    """The app and the CLI both start here: encoding is decided from the bytes, not guessed from the name."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):                 # "Unicode text" exports from Excel
        return extract_from_text(data.decode("utf-16", errors="replace"), name)
    if b"\x00" in data[:400]:                                  # UTF-16 without BOM
        return extract_from_text(data.decode("utf-16-le" if data[1:2] == b"\x00" else "utf-16-be", errors="replace"), name)
    try:
        return extract_from_text(data.decode("utf-8-sig"), name)
    except UnicodeDecodeError:
        doc = extract_from_text(data.decode("cp1252", errors="replace"), name)
        doc.notes.append("Fichier encodé Windows-1252 (export de banque française), lu tel quel.")
        return doc


def extract_from_text(raw: str, name: str) -> Document:
    doc = Document(file=name, doc_type="bank_statement")
    if not raw.strip():
        doc.notes.append("CSV vide")
        return doc
    lines = raw.splitlines()
    found = _find_header(lines)
    if found is None:
        return _without_header(doc, lines)
    at, delim = found
    header = [c.strip() for c in _cells(lines[at], delim)]
    rows = list(csv.reader(io.StringIO("\n".join(lines[at + 1:])), delimiter=delim))
    return _with_header(doc, header, rows, skipped=sum(1 for l in lines[:at] if l.strip()))


def extract_from_rows(rows: list[list[str]], name: str, source: str = "CSV") -> Document:
    """Spreadsheet path (extract_xlsx): the cells are already split and every value is a string. Same header
    search, column roles and headerless fallback as the text path; `source` names the format in the notes."""
    doc = Document(file=name, doc_type="bank_statement")
    rows = [[c or "" for c in r] for r in rows]
    filled = [i for i, r in enumerate(rows) if any(c.strip() for c in r)]
    if not filled:
        doc.notes.append(f"{source} vide")
        return doc
    at = next((i for i in filled[:60] if _is_header(rows[i])), None)
    if at is None:
        return _without_header_rows(doc, [rows[i] for i in filled if sum(1 for c in rows[i] if c.strip()) >= 2])
    header = [c.strip() for c in rows[at]]
    return _with_header(doc, header, rows[at + 1:], skipped=sum(1 for i in filled if i < at))


def _with_header(doc: Document, header: list[str], rows: list[list[str]], skipped: int) -> Document:
    cols = _columns(header)
    if cols is None:
        doc.notes.append(f"colonnes non reconnues : {header}")
        return doc
    out, dropped = _read_rows(rows, header, cols)
    if not out:
        doc.notes.append("aucune ligne datée reconnue : format de date non pris en charge")
        return doc
    notes = [f"{len(out)} lignes, colonnes {cols.date} / {cols.label} / {cols.amount or cols.cents or f'{cols.debit} + {cols.credit}'}"]
    if skipped:
        notes.append(_plural(skipped, "ligne", "ignorée") + " avant l'en-tête (en-tête du fichier).")
    if dropped:
        notes.append(_plural(dropped, "ligne", "ignorée") + " (statut : opération non exécutée).")
    return _finish(doc, out, notes)


def _without_header(doc: Document, lines: list[str]) -> Document:
    data = [l for l in lines if l.strip()]
    delim = _delimiter(data[0])
    return _without_header_rows(doc, [r for r in csv.reader(io.StringIO("\n".join(data)), delimiter=delim) if len(r) >= 2])


def _without_header_rows(doc: Document, rows: list[list[str]]) -> Document:
    """No header line: the column that parses as a date is the date, the longest text column the label, and the
    numeric columns the amount: one column as is, or two exclusive positive columns as débit then crédit (LCL style)."""
    if not rows:
        doc.notes.append("colonnes non reconnues : aucune ligne à deux colonnes ou plus")
        return doc
    width = max(len(r) for r in rows)
    if width > MAX_HEADERLESS_COLUMNS:                   # real exports have under 30 columns; the column scan is O(columns × rows)
        doc.notes.append(f"colonnes non reconnues : fichier sans en-tête de {width} colonnes")
        return doc
    sample = rows[:200]                                  # column roles are decided on a sample, not on the whole file

    def values(i, source=rows):
        return [r[i] for r in source if i < len(r) and r[i].strip()]

    def ratio(pred, i):
        vals = values(i, sample)
        return (sum(1 for v in vals if pred(v)) / len(vals)) if vals else 0.0

    dates = [i for i in range(width) if ratio(lambda v: _date(v) is not None, i) >= 0.8]
    nums = [i for i in range(width) if i not in dates and ratio(lambda v: _num(v) is not None, i) >= 0.8]
    texts = [i for i in range(width) if i not in dates and i not in nums]
    if not dates or not nums or not texts:
        doc.notes.append("colonnes non reconnues : fichier sans en-tête et sans colonne date / montant / libellé identifiable")
        return doc
    i_date, i_label = dates[0], max(texts, key=lambda i: sum(len(r[i]) for r in rows if i < len(r)))
    pair = None
    if len(nums) >= 2:
        a, b = nums[0], nums[1]
        exclusive = all(not (a < len(r) and b < len(r) and r[a].strip() and r[b].strip()) for r in rows)
        positive = all((_num(v) or 0) >= 0 for i in (a, b) for v in values(i))
        if exclusive and positive:
            pair = (a, b)
    month_first = _month_first(values(i_date))
    out = []
    for r in rows:
        d = _date(r[i_date], month_first) if i_date < len(r) else None
        label = r[i_label].strip() if i_label < len(r) else ""
        if not d or NOT_A_MOVEMENT.search(label):
            continue
        if pair:
            deb = _num(r[pair[0]]) if pair[0] < len(r) else None
            cred = _num(r[pair[1]]) if pair[1] < len(r) else None
            if deb is None and cred is None:
                continue
            amt = (cred or 0) - abs(deb or 0)
        else:
            amt = _num(r[nums[0]]) if nums[0] < len(r) else None
            if amt is None:
                continue
        out.append(BankLine(d, label, amt))
    if not out:
        doc.notes.append("aucune ligne datée reconnue : format de date non pris en charge")
        return doc
    where = f"débit {pair[0] + 1} / crédit {pair[1] + 1}" if pair else f"montant {nums[0] + 1}"
    return _finish(doc, out, [f"{len(out)} lignes, fichier sans en-tête : colonnes déduites des valeurs (date {i_date + 1}, {where}, libellé {i_label + 1})."])
