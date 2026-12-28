"""Bank CSV exports -> schema.Document with a BankStatement. No LLM: columns are recognised by name.

Real users rarely have a yearly PDF statement; they have the export of their bank's web app, or the livre des
recettes they keep themselves. The layouts seen on public help pages and in open-source importers (2026-12-09,
2026-12-23) all fit one of these shapes, and the reader handles each of them:

- one amount column (Qonto, Revolut, N26, Boursorama, Société Générale…) or separate débit / crédit columns
  (Crédit Agricole, Caisse d'Épargne, Crédit Mutuel…), or a positive amount plus a column whose words say the
  direction (débit, D, sortie… / crédit, C, entrée…; an unknown word leaves the sign alone and is a doubt);
- French numbers ("1 234,56 €"), English ones ("1,234.56") and Swiss ones ("1'234.56"), unicode minus, parentheses, trailing minus;
- dates as JJ/MM/AAAA, AAAA-MM-JJ with or without time, "12 janv. 2026"; month-first files are detected per
  column (a second number above 12 somewhere);
- Windows-1252 files (most French banks), Mac Roman, UTF-8 with or without BOM, UTF-16 with or without BOM; ";", "," or tab;
- preamble lines before the header (account number, period, balance), a repeated header, total and "Solde" lines, and in the books
  people keep the sums that do not say their name (« Janvier », « S/T »), found because they add up;
- several accounts in one file (Crédit Agricole, the pockets of Revolut): savings are left out, a second current account is a doubt;
- a label that goes on below the movement, on lines without date (Société Générale pro: « DE: … », « MOTIF: … »);
- files without any header line (LCL): columns are inferred from the values, the first and last lines are balances;
- a status column (Qonto, Revolut, invoicing tools): what was not received (pending, rejeté, impayé…) is dropped. So is an invoice
  whose column « Payé » says no; one that is paid in part (« Montant payé », « Reste à payer ») is a doubt;
- a reference or detail column (Qonto "Référence", N26 "Payment Reference", Revolut "Reference", Société
  Générale "Détail de l'écriture") is appended to the label: that is where clients write the invoice number.
Several columns can look like the amount; the fee, balance, VAT, foreign-currency and original-amount columns
are never chosen. The operation / settlement / booking date wins over the value date and over the start date.

A wrong column is a wrong tax box, so nothing is guessed: a file whose columns are not certain leaves `bank` empty
(None) and its first note says what to export instead (unknown titles, accounting journal, sales of a payment
platform, unsigned card payments…). A row left out is counted in the notes; when it may be money received the
confidence falls below schema.DOUBTFUL and the sentence comes first, which the récapitulatif prints in amber.

A livre des recettes, or the list an invoicing tool exports, tells the same money as the bank statement: its
doc_type is "receipts_ledger", which the rules compare with the receipts and never add.
Excel workbooks (extract_xlsx) enter through `reading`, one table per sheet, with the same header search and column roles.
"""
from __future__ import annotations
import csv, io, re, unicodedata
from collections import defaultdict, namedtuple
from dataclasses import dataclass, field
from itertools import islice
from .checks import LOW_CONFIDENCE
from .fr import eur, plural
from .schema import Document, BankStatement, BankLine, MAX_BANK_LINES, MAX_EUROS, MAX_TEXT

Spec = namedtuple("Spec", "exact contains exclude")       # exact folded names first, then substrings, never a name matching exclude
Columns = namedtuple("Columns", "date label amount cents debit credit sign status currency extras")

DELIMITERS = (";", ",", "\t")
MAX_COLUMNS = 64                                           # real exports have under 45; the search of the columns is O(columns x rows)
MAX_ROWS = 5 * MAX_BANK_LINES                              # Société Générale pro writes up to four lines below a movement
CURRENCY = re.compile(r"(?i)(?<![a-z])(eur|euros?)\b|€")
# Thousands in groups of three under one mark, then the cents under another. « 1?640,00 » is the narrow space of a Java export, which
# Windows-1252 cannot write.
NUMBER = re.compile(r"([1-9]\d{0,2}([ .,'’?])\d{3}(?:\2\d{3})*|\d+)?(?:(?!\2)([.,])(\d*))?")
DATE_SHAPE = re.compile(r'[\s"]*(?:\d{1,4}([/.-])\d{1,2}\1\d{1,4}(?![\d/.-])|\d{1,2}(?:er)?\s+[^\W\d_]{3,9}\.?\s+\d{4}(?!\d))')
from .dates import parse_date, NUMERIC_DATE   # the date parser is shared with the schema boundary

# a header line names a date and an amount, in two different cells, and holds no date value
DATE_WORDS = ("date", "settled", "settlement", "booking", "completed", "reglement", "operation")
AMOUNT_WORDS = ("montant", "amount", "debit", "credit", "somme", "recette", "depense", "entree", "sortie", "encaisse", "decaisse")
AMOUNT_TITLES = ("total", "total ttc", "total ht", "ttc", "ht", "ca", "ca ht", "chiffre d'affaires", "prix total")          # an amount only as the whole title

CASH_DATE = re.compile(r"(?!.*(?:echeance|prevu|limite)).*(?:date.*(?:encaisse|paiement|paye|regle|recu|percu|verse)|(?:encaisse|paye|regle|recu|percu|verse)e?s? le\b)")
PAID_DATE = re.compile(r"encaisse|paiement|paye|regle|recu|percu|verse")          # empty: not paid yet
# Next to the amount, what was received of it (« 400,00 », « oui », « non ») and what was not, which is never the amount.
_PAID = r"(?:encaisse|percu|recu|regle|paye|verse)e?s?|paid|received"
PAID_TITLE = re.compile(rf"(?!.*\bnon (?:{_PAID}))(?=.*(?:\b(?:{_PAID})\b|(?:paie|regle|verse|encaisse)ments?$))"
                        rf"(?:[^a-z°]|(?<![a-z])(?:{_PAID}|(?:paie|regle|verse|encaisse)ments?|factures?|clients?|montants?|sommes?|total|amount|deja|bien|d[eu]s?|la|oui|non|yes|no|[on]|ttc|ht|eur|euros?)(?![a-z]))+")
OWED_TITLE = re.compile(r"reste\b|a (?:recevoir|percevoir|encaisser|payer|regler)\b|.*\brestant|.*impaye|.*\bdue?$|.*(?:unpaid|outstanding)|acompte|avoirs?$|rembours")
DATE = Spec(("date d'operation", "date operation", "date de l'operation", "dateop", "date comptable", "date de transaction",
             "booking date", "settlement date (utc)", "settlement date", "date de reglement (utc)", "date de reglement",
             "date completed (utc)", "date completed", "completed date", "date de fin (utc)", "date de fin", "settled_at", "date"),
            ("dateop", "date d'op", "date op", "date de l'op", "date compta", "booking", "settlement", "date de reglement",
             "completed", "date de fin", "settled", "date de transaction", "date"),
            re.compile(r"valeur|value|emission|emitted|started|debut|echeance|export|telechargement|naissance|factur|invoice"))
DATE_LAST_RESORT = re.compile(r"export|telechargement|naissance|echeance")
INVOICE_DATE = re.compile(r"factur|invoice|emission|emitted")
LABEL = Spec(("libelle operation", "libelle de l'operation", "libelle", "label", "description", "nom de la contrepartie",
              "counterparty name", "counterparty_name", "partner name", "nom du partenaire", "payee", "nature de l'operation",
              "libelle court", "nom"),
             ("libelle operation", "libelle", "label", "description", "contrepartie", "counterparty", "partner name",
              "nom du partenaire", "payee", "nature", "beneficiaire", "tiers", "name", "nom", "designation", "prestation", "objet",
              "client", "commentaire", "intitule", "detail"),
             re.compile(r"account name|nom du compte|card|carte|categor|status|statut|nombre|numero|montant|prix"))
EXTRA = Spec((), ("payment reference", "reference", "detail", "communication", "motif", "memo", "complement", "note", "facture", "client"),
             re.compile(r"date|\bid\b|num(?!.*facture)|card|carte|categor|montant"))
AMOUNT = Spec(("montant", "amount", "montant total (ttc)", "total amount (incl. vat)", "amount (eur)", "montant (eur)", "montant(euros)",
               "montant (euros)", "montant de l'operation", "montant operation en euro", "montant en euros", "somme"),
              ("montant total", "total amount", "amount (eur)", "montant", "amount", "somme"),
              re.compile(r"tva|vat|local|orig|foreign|etranger|fee|frais|balance|solde|cents|francs|\bht\b|hors.?taxe|devise|"
                         r"currency|exchange|taux|\brate\b|\bfx\b|unit"))
WITHOUT_VAT = re.compile(r"^(?!.*unit).*(?:\bht\b|hors.?taxe)")
CENTS = Spec((), ("amount_cents", "montant_cents", "cents"), None)
NOT_MONEY = r"card|carte|date|cents|num|n°|mode|moyen|type|nature|categor|solde|compte|client|"
DEBIT = Spec((), ("debit", "depense", "sortie", "decaisse"), re.compile(NOT_MONEY + "credit"))
CREDIT = Spec((), ("credit", "recette", "entree", "encaisse"), re.compile(NOT_MONEY + "debit"))
FOREIGN_TITLE = re.compile(r"\b(usd|gbp|chf|cad|aud|jpy|cny|sek|nok|dkk|pln|mad|tnd|dzd|xof|xaf|xpf)\b|[$£¥]")
PRODUCT_NAMES, SAVED = ("product", "produit"), ("savings", "epargne", "pocket")          # Revolut: the pockets are in the export of the account,
OWN_CARD = re.compile(r"(?:top-?up by|recharge par) \*\d{4}")                            # and so is what the person's own card puts there
SIGN_NAMES = ("sens", "side", "debit/credit", "d/c", "dc", "sens de l'operation")
SIGN_TITLE = re.compile(r"sens|direction|debit.*credit|credit.*debit")
DEBIT_WORDS = {"d", "dr", "db", "debit", "debits", "debiteur", "sortie", "sorties", "depense", "depenses", "decaissement", "decaissements", "achat", "achats", "emis",
               "virement emis", "paiement emis", "out", "outgoing", "sent", "-"}
CREDIT_WORDS = {"c", "cr", "credit", "credits", "crediteur", "entree", "entrees", "recette", "recettes", "encaissement", "encaissements", "vente", "ventes", "recu",
                "virement recu", "paiement recu", "in", "incoming", "received", "depot", "+"}
STATUS = Spec(("status", "statut", "state", "etat"), ("status", "statut"), re.compile(r"rapproch|reconcil|justif|piece|address|adresse|client|compte|declar|urssaf|cotis|\btva\b|taxe|impot|charge|frais|recu\b"))
CURRENCY_NAMES = ("devise", "monnaie", "currency", "payment currency", "devise du paiement")
NOT_RECEIVED = re.compile(r"pending|process(?!ed)|progress|en cours|traitement|attente|refus|reject|rejet|annul|cancel|fail|echou|echec|declin|"
                          r"expir|revers(?:ed|al)|revert|refunded|rembours|void|denied|held|block|bloqu|disput|litige|chargeback|incompl|"
                          r"uncaptured|requires|impay|unpaid|\bnon\b|^a |retard|overdue|brouillon|draft|programm|suspen|envoye|\bsent\b")
NOT_PAID = re.compile(r"^(?:n|no|false|faux)$|" + NOT_RECEIVED.pattern)             # the answer under « Payé »
RECEIVED = re.compile(r"^(?:complet|succe|settled|booked|processed|paid|paye|regle|execut|termin|valid|confirm|comptabilis|effectu|traite|"
                      r"reussi|reverse|encaisse|active|acquitt|solde|recu|credite|enregistr|ok$|oui$)")
PARTLY = re.compile(r"partiel|partial|acompte|\d ?%")
PAID_WORD = re.compile(r"(?:facture )?(?:im|non[ -])?(?:(?:paye|regle|encaisse|acquitte)e?s?|soldees?)")          # makes a status of the column it is in, whatever the title

# What the titles, the sheet or the file name say about the table. A register taken for an account counts the same money twice without
# a word, the opposite is compared and said: so its words win over « débit », « crédit » and « solde », which people also write in their own book.
OWN_TITLE = re.compile(r"recette|encaisse|entree")
BANK_TITLE = re.compile(r"iban|\bbic\b|contrepartie|counterparty|partner|partenaire|payee|valeur|interbancaire|comptab")
SOLD = re.compile(r"(?:^|\| |nom du )clients?\b|recette|encaisse|vente")
SPENT = re.compile(r"fournisseur|depense|achat|decaisse")
SPENT_SHEET = re.compile(r"\bfrais\b|\bcharges?\b|cotisation|urssaf|\bimpot|kilometr|deplacement|investissement|immobilis")     # a sheet or a file; as a title, a column next to the receipts
OWN_BOOK = re.compile(r"factur|invoice|\bht\b|hors.?taxe|\blivre\b|registre|\bdevis\b|previ|budget")
ACCOUNT_TITLE = re.compile(r"solde|balance|debit|credit|\bsens\b")
NOT_A_STATEMENT = (
    (re.compile(r"compte general|general account|code journal|journal ?code|ecriture ?num|compte ?num\b"),
     "journal comptable : chaque opération y figure deux fois. Exportez plutôt le relevé des opérations du compte."),
    (re.compile(r"avant commission|\bgross\b|amount refunded|pourboire|\btip amount\b|^(?=.*\bnet\b(?! a payer))(?=.*\b(?:commission|fees?|frais)\b)"),
     "export d'une plateforme de paiement : ses ventes s'ajouteraient à ses virements sur votre compte. Gardez le relevé de votre banque et ajoutez vos factures."),
)
TOO_LONG = "plus de 10 000 mouvements : exportez une période plus courte, un trimestre par fichier."
PURCHASES = "liste d'achats ou de dépenses : ces montants ne sont pas des encaissements, laissez ce fichier de côté."

# A balance or a total written as a row: the word, then nothing but statement words, dates and figures. « Solde site vitrine » and « TOTAL
# ENERGIES » are payments, and so is « Solde mars »: a month alone goes with a total, not with a balance.
MONTH = r"(?:janv?(?:ier)?|fevr?(?:ier)?|mars|avr(?:il)?|mai|juin|juil(?:let)?|aout|sept?(?:embre)?|oct(?:obre)?|nov(?:embre)?|dec(?:embre)?)"
FIGURE = re.compile(rf"\d{{1,2}}(?:er)?[ ./-]+(?:\d{{1,2}}|{MONTH})\b(?:[ ./-]+\d{{2,4}})?|\d[\d .]*[.,]\d\d(?!\d)")
_BALANCE = (r"au|du|des?|d|les?|la|l|a|en|et|en cours|fin|debut|depart|cloture|ouverture|periode|exercice|mois|annee|page|(?:compte|operation|mouvement)s?|courantes?|euros?|eur|"
            r"votre|notre|faveur|crediteur|debiteur|initial|final|precedent|anterieur|disponible|comptable|bancaire|theorique|reel|actuel|intermediaire|report[ea]?r?|nouveau|solde")
_TOTAL = (rf"{MONTH}|t[1-4]|er|e|eme|nd|trimestre|semestre|general|mensuel|annuel|trimestriel|net|brut|ht|ttc|tva|ca|chiffre|affaires|recettes?|depenses?|"
          r"encaiss[a-z]*|credits?|debits?|ecritures?|colonnes?|brought|carried|forward")
BALANCE_ROW = re.compile(rf"(?:(?:ancien|nouveau) )?solde(?:[^a-z0-9%]|(?<![a-z])(?:{_BALANCE}|(?:fin|debut) {MONTH})(?![a-z]))*"
                         rf"|(?:(?:sous[- ]?)?tota(?:l|ux)|(?:montant|somme|ca|chiffre d'affaires) totale?|somme|cumuls?|(?:a )?report(?:er)?|(?:(?:opening|closing) )?balance)(?:[^a-z]|(?<![a-z])(?:{_BALANCE}|{_TOTAL})(?![a-z]))*")
# The same without the word: « CA mars », « T1 2026 », « Montant du mois ». A sum only when it is the sum of the rows above.
SUM_ROW = re.compile(rf"20\d\d|(?=.*[a-z])(?:[^a-z]|(?<![a-z])(?:{_BALANCE}|{_TOTAL}|s/t|montant|somme|ensemble|bilan|recap[a-z]*|declar[a-z]*|urssaf)(?![a-z]))*")
SUM_NAME = re.compile(rf"{MONTH}(?![a-z])|\d+|\s")            # what changes from one sum to the next
SPENDING = re.compile(r"(?!.*(?:rejet|annul|rembours|retour|impaye))(?:cb|carte (?:x?\d|numero)|(?:paiement|achat)(?: par)? (?:cb|carte)|prlv|prelevement|retrait)\b")

LCL_ACCOUNT = re.compile(r"\d{4,5} ?\d{5,7}[A-Z]?")       # « 01234 012345A », the fourth and last cell of a balance line
ACCOUNT_LINE = re.compile(r"n ?°|\biban\b|\d{8,}")
SAVINGS = re.compile(r"\b(?:livret(?! (?:des? )?recettes?)|ldds?|lep|pel|cel|plan (?:d.)?epargne|compte (?:(?:d.)?epargne|a terme))\b")


@dataclass
class Reading:
    """What one table gave: its movements, and the rows that are not movements with their reason. When the columns are not
    certain `refusal` says why and what to export instead, and nothing of the table counts."""
    kind: str | None = None                     # 'bank', 'receipts' (livre des recettes), 'expenses', 'savings', None when nothing says
    lines: list[BankLine] = field(default_factory=list)
    who: list[str] = field(default_factory=list)                          # for each movement, the client the table names, or ""
    left: dict = field(default_factory=lambda: defaultdict(list))         # reason -> [(words of the row, amount or 0)]
    doubts: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)
    verified: list[str] = field(default_factory=list)
    columns: str = ""
    above: int = 0                              # rows before the titles
    unsigned: bool = False                      # nothing in the table says in or out
    refusal: str = ""


# ---------- small parsers ----------
def _fold(s: str) -> str:
    s = (s or "").strip().strip('"')[:MAX_TEXT].lower().replace("payée", "payé")          # a cell can hold megabytes; « payee » is another word, in English
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s)


def _words(name: str) -> str:
    """A sheet or a file name: « C:/Compta/Livret_A-2026.csv » -> « livret a 2026 csv »."""
    return re.sub(r"[\W_]+", " ", _fold(re.split(r"[\\/]", name)[-1])).strip()


def _num(s: str, marks: str = "") -> float | None:
    """`marks`: what separates the cents in the rest of the column. « 1.200 » is one thousand two hundred, unless a dot marks the
    cents just above: then nobody can tell, and it is not read. Nor are « 1.640.00 », « 12€50 » and the « 1640,- » of Swiss prices."""
    s = " ".join(CURRENCY.sub(" ", s or "").replace("−", "-").replace("–", "-").split())
    neg = s.startswith("(") and s.endswith(")")
    s = s[1:-1].strip() if neg else s.lstrip("+ ")
    if s.endswith("-") and not re.search(r"[.,] ?-$", s):
        neg, s = True, s[:-1].rstrip()
    if s.startswith("-"):
        neg, s = True, s[1:].lstrip()
    m = NUMBER.fullmatch(s)
    if not m or not (m[1] or m[4]) or m[2] and not m[3] and m[2] in marks:
        return None
    v = float(re.sub(r"\D", "", m[1] or "0") + "." + (m[4] or "0"))
    return None if v > MAX_EUROS else -v if neg else v                # above that the schema refuses the whole dossier


def _cents_marks(values: list[str]) -> str:
    return "".join({m.group(1) for m in (re.search(r"([.,])\d{1,2}\D*$", v) for v in values) if m})


def _date(s: str, month_first: bool = False) -> str | None:
    """The shared parser tries ten formats on whatever is not a date, thirty times the cost of a date: most cells do not look like one."""
    return parse_date(s, month_first) if DATE_SHAPE.match(s or "") else None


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


def _rows(lines: list[str], delim: str) -> list[list[str]]:
    """The filled rows. A quote that is never closed swallows the movements below it into one cell: the lines are then cut without quotes."""
    swallowed = re.compile(r'\n"?\d{1,4}[/.-]\d{1,2}[/.-]\d{2,4}"?' + re.escape(delim))
    try:
        rows = [r for r in csv.reader(io.StringIO("\n".join(lines)), delimiter=delim) if any(c.strip() for c in r)]
        if not any(swallowed.search(c) for r in rows for c in r):
            return rows
    except csv.Error:                                       # a cell of more than 128 KB: the same quote, in a long file
        pass
    return [[c.strip().strip('"') for c in l.split(delim)] for l in lines if l.strip(delim + " ")]


# ---------- header and columns ----------
def _is_header(cells: list[str]) -> bool:
    folded = [_fold(c) for c in cells if c]
    if len(folded) > MAX_COLUMNS:
        return False
    date_cells = {i for i, c in enumerate(folded) if any(w in c for w in DATE_WORDS) or CASH_DATE.match(c)}
    amount_cells = {i for i, c in enumerate(folded) if c in AMOUNT_TITLES or any(w in c for w in AMOUNT_WORDS)}
    return any(i != j for i in date_cells for j in amount_cells) and not any(DATE_SHAPE.match(c) for c in folded)


def _header_at(rows) -> int | None:
    """The first row that names every column needed; failing that the first that looks like a header, so that it can be quoted."""
    looks = [i for i, r in rows if _is_header(r)]
    return next((i for i, r in rows if i in looks and _columns([c.strip() for c in r])), looks[0] if looks else None)


def _find_header(lines: list[str]) -> tuple[int, str] | None:
    rows = [(i, _cells(line, _delimiter(line))) for i, line in enumerate(lines[:60]) if line.strip()]
    at = _header_at(rows)
    return None if at is None else (at, _delimiter(lines[at]))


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


def _one(cols: list[str]) -> str | None:
    """The only title that fits, or the only one without VAT: that is what is declared. Several that nothing separates give None."""
    net = [c for c in cols if WITHOUT_VAT.search(_fold(c))]
    return cols[0] if len(cols) == 1 else net[0] if len(net) == 1 else None


def _named(cols: list[str], names) -> str | None:
    return next((c for c in cols if _fold(c) in names), None)


def _kind(titles: list[str], names: list[str] = ()) -> str | None:
    """The titles speak first, then the names (the sheet, the file)."""
    row = " | ".join(_fold(c) for c in titles)
    if OWN_TITLE.search(row):
        return "receipts"
    if BANK_TITLE.search(row):
        return "bank"
    for said in (row, *map(_words, names)):
        if SOLD.search(said):
            return "receipts"
        if SPENT.search(said) or said is not row and SPENT_SHEET.search(said):
            return "expenses"
        if OWN_BOOK.search(said):
            return "receipts"
        if ACCOUNT_TITLE.search(said):
            return "bank"
    return None


def _is_balance(text: str) -> bool:
    return bool(BALANCE_ROW.fullmatch(FIGURE.sub("#", _fold(text))))


def _columns(header: list[str]) -> Columns | None:
    date = (next((c for c in header if CASH_DATE.match(_fold(c))), None) or _pick(header, DATE)
            or next((c for c in header if "date" in _fold(c) and not DATE_LAST_RESORT.search(_fold(c))), None))
    label = _pick(header, LABEL, taken=(date,))
    free = [c for c in header if c and c not in (date, label) and not OWED_TITLE.match(_fold(c))]
    own = _kind(header) == "receipts"
    debit, credit = _pick(free, DEBIT), _one([c for c in free if _matches(c, CREDIT)])
    amount = cents = None
    if not (debit and credit):
        fits = [c for c in free if _matches(c, AMOUNT) or _fold(c) in AMOUNT_TITLES or own and WITHOUT_VAT.search(_fold(c))]
        if not (own and credit) or any(WITHOUT_VAT.search(_fold(c)) for c in fits):     # own books: « Montant encaissé » before « Montant facturé »
            paid = [c for c in fits if PAID_TITLE.fullmatch(_fold(c))]
            amount = (_one(paid) if not any(WITHOUT_VAT.search(_fold(c)) for c in fits) else None) or _one(fits) or _pick([c for c in fits if _fold(c) in AMOUNT.exact or any(w in _fold(c) for w in AMOUNT.contains[:3])], AMOUNT)
        cents = None if amount or credit else _pick(free, CENTS)
        debit, credit = None, None if amount or cents else credit
    money = [c for c in (amount, cents, credit) if c]
    if not date or not label or not money or header.count(money[0]) > 1:
        return None
    sign, status, currency = _named(header, SIGN_NAMES), _pick(header, STATUS, taken=(date, label, *money)), _named(header, CURRENCY_NAMES)
    taken = {date, label, amount, cents, debit, credit, sign, status, currency}
    extras = [c for c in header if c not in taken and _matches(c, EXTRA)]
    return Columns(date, label, amount, cents, debit, credit, sign, status, currency, extras)


# ---------- rows ----------
def _amount(cell, row, cols: Columns, marks: str) -> float | None:
    if cols.amount or cols.cents:
        amt = _num(cell(row, cols.amount or cols.cents), marks)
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
    deb, cred = _num(cell(row, cols.debit), marks), _num(cell(row, cols.credit), marks)
    if deb is None and cred is None:
        return None
    return (cred or 0) - abs(deb or 0)


def _direction(rows: list[list[str]], header: list[str], cols: Columns, cell) -> str | None:
    """The column whose words all say in or out. « - » proves nothing, and « débit » alone may be a type of card: the title has to say it."""
    for c in header:
        words = {_fold(cell(r, c)) for r in rows} - {""} if c and c not in (cols.date, cols.amount) else set()
        if words and words <= (DEBIT_WORDS | CREDIT_WORDS) - {"-", "+"} and (words & CREDIT_WORDS or SIGN_TITLE.search(_fold(c))):
            return c
    return None


def _status(rows: list[list[str]], header: list[str], cols: Columns, cell) -> str | None:
    """The column where a cell says « payée » or « impayée » and nothing else: « Situation », « Suivi »…"""
    others = [c for c in header if c and c not in (cols.date, cols.label, cols.amount, cols.credit) and not STATUS.exclude.search(_fold(c))]
    return next((c for c in others if any(PAID_WORD.fullmatch(_fold(cell(r, c))) for r in rows)), None)


def _read_rows(rows: list[list[str]], header: list[str], cols: Columns, month_first: bool) -> Reading:
    """The movements of one table. A row that is not a movement, or cannot be read, goes to `left` with its reason."""
    idx = {c: header.index(c) for c in header}

    def cell(row, col):
        i = idx.get(col)
        return row[i].strip() if col is not None and i is not None and i < len(row) else ""

    def answers(said) -> bool:
        """« 400,00 », « x », « non », « 12/02/2026 »: how much of the amount was paid, or whether it was."""
        return (len(said) == 1 or _num(said, marks) is not None or _date(said) is not None
                or any(words.search(_fold(said)) for words in (RECEIVED, NOT_PAID, PARTLY)))

    money = [c for c in (cols.amount, cols.cents, cols.debit, cols.credit) if c]
    marks = _cents_marks([cell(r, c) for r in rows for c in money])
    amounts = cols.amount or cols.cents
    unsigned = bool(amounts) and not any((_num(cell(r, amounts), marks) or 0) < 0 for r in rows)
    if unsigned and not cols.sign:
        cols = cols._replace(sign=_direction([r for r in rows[:200] if _num(cell(r, amounts), marks) is not None], header, cols, cell))
    if not cols.status:
        cols = cols._replace(status=_status(rows[:200], header, cols, cell))
    beside = [] if PAID_TITLE.fullmatch(_fold(money[0])) else [c for c in header if c and c not in (*money, cols.date, cols.label, cols.status)]
    paid = [c for c in beside if PAID_TITLE.fullmatch(_fold(c)) and any(answers(cell(r, c)) for r in rows)]          # not « Règlement : virement »
    owed = [c for c in beside if OWED_TITLE.match(_fold(c)) or _fold(c) == "solde" and len(rows) > 1
            and all((_num(cell(r, c), marks) or 0) <= 1.2 * (_num(cell(r, money[0]), marks) or 0) for r in rows)]         # with VAT; not the balance after each row
    product = _named(header, PRODUCT_NAMES)
    payers = [c for c in cols.extras if re.search("client|factur", _fold(c))]
    client = next((c for c in (cols.label, *cols.extras) if "client" in _fold(c)), None)
    longer = [any(c.strip() for c in r[len(header):]) for r in rows]
    cut = 2 * sum(longer) < len(rows)                       # a few rows longer than the titles: a separator inside a label moved their cells
    out = Reading(unsigned=unsigned and not cols.sign)
    lines, left, odd, sums, named = out.lines, out.left, [], [], []         # named: the movements kept whose label reads like a sum
    total, starts = 0.0, {0.0: 0}                           # the sum at the top and at each total -> the number of movements above it
    unlabelled, spent, deposit = 0, False, False
    last, says_sum, goes_on = None, False, False            # about the last movement kept: its label, whether it reads like a sum, whether it can go on below

    def summed(amount) -> int:
        """How many of the last movements have this sum: all of them, or those that follow one of the totals. 0: it is no sum."""
        return len(lines) - starts.get(round(total - amount, 2), len(lines))

    def not_all_paid(row, amount) -> tuple[str, str] | None:
        """« unpaid » or « partly », with the title of the column next to the amount that says so."""
        for c in paid if amount > 0 else ():
            said, got = _fold(cell(row, c)).strip("-/ "), _num(cell(row, c), marks)
            if got == 0 or NOT_PAID.search(said):
                return "partly" if _fold(c) == "recu" else "unpaid", c          # « Reçu : non »: the money, or the paper given for it?
            if not said or PARTLY.search(said) or got is not None and got < amount:
                return "partly", c
        return next((("partly", c) for c in owed if amount > 0 and _num(cell(row, c), marks)), None)

    for row, too_long in zip(rows, longer):
        day, label = cell(row, cols.date), cell(row, cols.label)
        d, amt, state = _date(day, month_first), _amount(cell, row, cols, marks), _fold(cell(row, cols.status))
        unreadable = any(cell(row, c) for c in money)
        if not (d or amt is not None or label or too_long or unreadable):
            continue                                        # blank line, page number, name of the account
        name = label or max((c.strip() for c in row if re.search(r"[^\W\d_]{2}", CURRENCY.sub("", c))), key=len, default="")
        said = _fold(name)
        words = bool(SUM_ROW.fullmatch(said))
        paid_by_somebody = d and any(cell(row, c) not in ("", name) for c in payers)         # « ACME ; Solde ; 2 100 »: the end of a job
        follows, goes_on = goes_on, False
        if not paid_by_somebody and any(_is_balance(c) for c in ([name] if d else row)) or not d and amt is not None and summed(amt) >= (1 if words or not name else 2):
            left["total"].append((name, amt or 0))          # "Solde au 30/11", "Total", with or without a date; "À déclarer", the sum of the rows above
            if d and (amt or 0) > 0 and said == "solde" and deposit:
                left["odd"].append((name, amt))             # « Acompte » then « Solde »: the end of a job
            elif d and (amt or 0) > 0 and re.match(r"total\b|solde$", said) and not summed(amt):
                odd.append((name, amt))                     # a client called Total?
            starts[round(total, 2)] = len(lines)
        elif too_long and cut:
            left["unread"].append((name, 0))
        elif not d and amt is None:
            if unreadable:
                left["unread"].append((name, 0))
            elif follows and not day:
                goes_on = True
                if len(lines[-1].label) < MAX_TEXT:
                    lines[-1] = BankLine(lines[-1].date, f"{lines[-1].label} {label}", lines[-1].amount)
        elif NOT_RECEIVED.search(state) and not PARTLY.search(state):      # before the date: what is pending may have none yet
            left["status"].append((cell(row, cols.status), amt or 0))
        elif _fold(cell(row, product)) in SAVED or OWN_CARD.match(said):
            left["own"].append((name if OWN_CARD.match(said) else cell(row, product), amt or 0))
        elif not d:
            unpaid = PAID_DATE.search(_fold(cols.date)) and (not day or NOT_RECEIVED.search(_fold(day)))
            left["unpaid" if unpaid else "unread"].append((cols.date if unpaid else name, amt))
            starts[round(total, 2)] = len(lines)            # a sum that does not add up, for want of a row that was read? The next one can
        else:
            code = _fold(cell(row, cols.currency))
            like_a_sum = words if label else 2 * unlabelled <= len(lines)       # or no label where the others have one
            least = 1 if like_a_sum and not says_sum else 2 if said.startswith("total") else 3      # « Février » is not the sum of « Janvier »
            if re.search(r"[a-z$£]", code) and not CURRENCY.search(code):
                left["currency"].append((code.upper(), amt or 0))
            elif amt is None:
                if unreadable or label:                     # of two columns, both can be empty: another kind of expense
                    left["unread" if unreadable or len(money) == 1 else "empty"].append((name, 0))
            elif (like_a_sum or not spent) and not paid_by_somebody and said != last and summed(amt) >= least:
                sums.append((name, amt, least == 1, words + (summed(amt) > 1)))         # an account often emptied (spent) has the next receipt as its sum
                starts[round(total, 2)] = len(lines)
            elif (short := not_all_paid(row, amt)) and short[0] == "unpaid":
                left["unpaid"].append((short[1], amt))
            else:
                if short:
                    left["partly"].append((short[1], amt))
                if state and (PARTLY.search(state) or not RECEIVED.search(state)):
                    left["state"].append((cell(row, cols.status), amt))
                if unsigned and cols.sign and _fold(cell(row, cols.sign)) not in DEBIT_WORDS | CREDIT_WORDS:
                    left["sign"].append((cell(row, cols.sign) or "vide", amt))
                lines.append(BankLine(d, " ".join(p for p in [name] + [cell(row, e) for e in cols.extras if cell(row, e) != name] if p), amt))
                out.who.append(cell(row, client))
                total, spent, deposit, unlabelled = total + amt, spent or amt < 0, deposit or "acompte" in said, unlabelled + (not label)
                last, says_sum, goes_on = said, like_a_sum, True
                if like_a_sum:
                    starts[round(total, 2)] = len(lines)
                    named.append((len(lines) - 1, name))
    _settle_sums(out, sums, named, odd)
    return out


def _settle_sums(out: Reading, sums: list[tuple], named: list[tuple], odd: list[tuple]) -> None:
    """What only the whole table tells: whether the rows equal to a sum are sums (`sums`: words, amount, alike in form, proofs), what
    their neighbours are then, and whether the rows called « Total » (`odd`) that add up to nothing are the total of it all."""
    left = out.left
    proved = sum(proof for _, _, alike, proof in sums if alike) > 1         # its name, or several movements added up: one of each, or twice
    for name, amount, alike, _ in sums:
        left["total" if alike and proved else "sum"].append((name, amount))
    names = {SUM_NAME.sub("", _fold(name)) for name, _, alike, _ in sums if alike and proved and name}
    for i, name in reversed(named):
        if name and SUM_NAME.sub("", _fold(name)) in names:                 # « CA mai » counts no more than « CA avril », even when it is wrong
            left["odd"].append((name, out.lines.pop(i).amount))
            out.who.pop(i)
    total = sum(l.amount for l in out.lines)
    if not (left["status"] or left["unpaid"] or left["currency"]):         # those rows may be in the total of the file
        left["odd"] += [(name, amount) for name, amount in odd if round(amount - total, 2)]          # the total of the year can come first


def _said(left: dict) -> tuple[list[str], list[str]]:
    """(doubts, information) on the rows left out: one sentence per reason, with their number and their total."""
    def s(k):
        return "s" if len(left[k]) > 1 else ""

    def total(k):
        return eur(sum(abs(a) for _, a in left[k]))

    def words(k):
        return ", ".join(list(dict.fromkeys(f"« {w[:40]} »" for w, _ in left[k] if w))[:3])

    n = {k: len(v) for k, v in left.items() if v}
    doubts, info = [], []
    if "unread" in n:
        read = sum(abs(a) for _, a in left["unread"])
        doubts.append(f"{n['unread']} ligne{s('unread')} sans date ou sans montant lisible, non comptée{s('unread')}"
                      + (f" ({eur(read)} lus)" if read else "") + (f" : {words('unread')}" if words("unread") else "") + ". À vérifier sur l'original.")
    if "currency" in n:
        doubts.append(f"{n['currency']} ligne{s('currency')} en {', '.join(sorted({w for w, _ in left['currency']}))}, non comptée{s('currency')} "
                      f"({total('currency')[:-2]}) : à convertir en euros, à vérifier.")
    if "state" in n:
        doubts.append(f"{n['state']} ligne{s('state')} au statut {words('state')}, comptée{s('state')} ({total('state')}) : à vérifier.")
    if "partly" in n:
        doubts.append(f"{n['partly']} ligne{s('partly')} peut-être pas payée{s('partly')} en entier (colonne {words('partly')}), comptée{s('partly')} pour {total('partly')} : "
                      "seul l'argent reçu se déclare, à vérifier.")
    if "sign" in n:
        doubts.append(f"{n['sign']} ligne{s('sign')} au sens inconnu ({words('sign')}), comptée{s('sign')} comme encaissement{s('sign')} ({total('sign')}) : à vérifier.")
    if "sum" in n:
        doubts.append(f"{n['sum']} montant{s('sum')} égal au total des lignes précédentes, non compté{s('sum')} ({total('sum')}) : total ou encaissement, à vérifier."
                      if n["sum"] == 1 else f"{n['sum']} montants égaux au total des lignes précédentes, non comptés ({total('sum')}) : totaux ou encaissements, à vérifier.")
    if "odd" in n:
        doubts.append(f"{words('odd')} ({total('odd')}) : non compté, mais ce n'est pas la somme des lignes au-dessus. Total ou encaissement, à vérifier.")
    if "status" in n:
        info.append(f"{_plural(n['status'], 'ligne', 'ignorée')} (statut {words('status')}, {total('status')}).")
    if "own" in n:
        info.append(f"{n['own']} ligne{s('own')} hors chiffre d'affaires ({words('own')}), non comptée{s('own')} ({total('own')}).")
    if "unpaid" in n:
        info.append(f"{n['unpaid']} ligne{s('unpaid')} sans {words('unpaid')}, non comptée{s('unpaid')} ({total('unpaid')}).")
    if "total" in n:
        info.append(f"{n['total']} ligne{s('total')} de solde ou de total, non comptée{s('total')}{' : ' + words('total') if words('total') else ''}.")
    if "empty" in n:
        info.append(f"{n['empty']} ligne{s('empty')} sans montant dans les colonnes lues, non comptée{s('empty')} : {words('empty')}.")
    return doubts, info


def _plural(n: int, word: str, adj: str) -> str:
    return f"{n} {word}{'s' if n > 1 else ''} {adj}{'s' if n > 1 else ''}"


def _finish(doc: Document, readings: list[Reading], doubts: list[str] = (), info: list[str] = ()) -> Document:
    """One file, one or several tables (the sheets of a workbook). The doubts come first: the récapitulatif shows the first notes."""
    if readings[0].refusal:
        doc.notes.append(readings[0].refusal)
        return doc
    lines = [l for r in readings for l in r.lines]
    if len(lines) > MAX_BANK_LINES:                         # the server refuses the whole dossier above that
        doc.notes.append(TOO_LONG)
        return doc
    left = defaultdict(list)
    for r in readings:
        for why, rows in r.left.items():
            left[why] += rows
    rows_doubts, rows_info = _said(left)
    doubts = [*doubts, *rows_doubts, *(d for r in readings for d in r.doubts)]
    columns, above = {r.columns for r in readings}, sum(r.above for r in readings)
    info = [plural(len(lines), "ligne") + (f", {columns.pop()}" if len(columns) == 1 else "."), *info]
    if above:
        info.append(_plural(above, "ligne", "ignorée") + " avant l'en-tête (en-tête du fichier).")
    years: dict[str, int] = {}
    for l in lines:
        years[l.date[:4]] = years.get(l.date[:4], 0) + 1
    doc.bank = BankStatement(int(max(years, key=years.get)) if years else 0, lines)
    doc.doc_type = "receipts_ledger" if any(r.kind == "receipts" for r in readings) else "bank_statement"
    doc.notes.extend(dict.fromkeys([*doubts, *info, *rows_info, *(i for r in readings for i in r.info)]))     # twelve sheets say the same thing once
    doc.verified.extend(v for r in readings for v in r.verified)
    if doubts:
        doc.confidence = LOW_CONFIDENCE
    return doc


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
        mac = data.count(b"\x8e") > data.count(b"\xe9")         # « é » as Excel for Mac writes it; that byte is a « Ž » in Windows-1252
        doc = extract_from_text(data.decode("mac_roman" if mac else "cp1252", errors="replace"), name)
        doc.notes.append(f"Fichier encodé {'Mac Roman (« CSV Macintosh »)' if mac else 'Windows-1252 (export de banque française)'}, lu tel quel.")
        return doc


def extract_from_text(raw: str, name: str) -> Document:
    doc = Document(file=name, doc_type="bank_statement")
    if not raw.strip():
        doc.notes.append("CSV vide")
        return doc
    lines = raw.splitlines()
    found = _find_header(lines)
    if found is None:
        return _finish(doc, [_without_header(lines, [name])])
    at, delim = found
    header = [c.strip() for c in _cells(lines[at], delim)]
    return _finish(doc, [_with_header(header, _rows(lines[at + 1:], delim), [_cells(l, delim) for l in lines[:at] if l.strip()], [name])])


def extract_from_rows(rows: list[list[str]], name: str, source: str = "CSV") -> Document:
    """One table whose cells are already split; `source` names the format in the notes."""
    doc = Document(file=name, doc_type="bank_statement")
    table = reading(rows, [name])
    if table is None:
        doc.notes.append(f"{source} vide")
        return doc
    return _finish(doc, [table])


def reading(rows: list[list[str]], names: list[str]) -> Reading | None:
    """One sheet of a workbook (extract_xlsx), every value a string; None when it is empty. Same header search, column roles
    and headerless fallback as the text path. `names`: the sheet, then the file."""
    rows = [[c or "" for c in r] for r in rows]
    filled = [(i, r) for i, r in enumerate(rows) if any(c.strip() for c in r)]
    if not filled:
        return None
    at = _header_at(filled[:60])
    if at is None:
        return _without_header_rows([r for _, r in filled if sum(1 for c in r if c.strip()) >= 2], names)
    return _with_header([c.strip() for c in rows[at]], rows[at + 1:], [r for i, r in filled if i < at], names)


def _unknown(titles: list[str]) -> str:
    shown = ", ".join(f"« {c.strip()[:24]} »" for c in titles if c.strip())
    shown = shown if len(shown) < 160 else shown[:shown.rfind(", ", 0, 160)] + "…"
    return f"colonnes non reconnues : {shown}. Il faut une date, un libellé et un montant, ou débit et crédit : renommez ces titres, ou exportez le relevé des opérations."


def _tables(header: list[str], rows: list[list[str]], above: list[list[str]]):
    """The titles come back on every page, or for the next account. Yields (line that names the account or "", titles, rows)."""
    def account(loose):
        said = (" ".join(c.strip() for c in r if c.strip()) for r in reversed(loose))
        return next((t for t in said if ACCOUNT_LINE.search(_fold(t))), "")

    name, body, loose = account(above), [], []
    for row in rows:
        if _is_header(row) and _columns([c.strip() for c in row]):
            yield name, header, body
            name, header, body, loose = account(loose), [c.strip() for c in row], [], []
            continue
        body.append(row)
        if sum(1 for c in row if c.strip()) > 2:            # a movement: what names the next account comes after the last one
            loose.clear()
        else:
            loose.append(row)
    yield name, header, body


def _with_header(header: list[str], rows: list[list[str]], above: list[list[str]], names: list[str]) -> Reading:
    out = Reading(_kind(header, names), above=len(above))
    said = " | ".join(_fold(c) for c in header)
    out.refusal = TOO_LONG if len(rows) > MAX_ROWS else next((why for words, why in NOT_A_STATEMENT if words.search(said)), "")
    if out.refusal:
        return out
    again = next((i for i, c in enumerate(header) if c and c in header[:i]), 0)
    if again and _columns(header[:again]) and _columns(header[again:]):        # receipts and expenses side by side, each with its titles
        sides = [(s, [" ".join(r[s]) for r in above[-1:]]) for s in (slice(0, again), slice(again, None))]
        sides = [(s, title) for s, title in sides if _kind(header[s], title) != "expenses"]
        if len(sides) != 1:
            out.refusal = "deux tableaux côte à côte dans la même feuille : gardez seulement celui des recettes."
            return out
        s, title = sides[0]
        return _with_header(header[s], [r[s] for r in rows], [r[s] for r in above], title + names)
    cols = _columns(header)
    if cols is None:
        out.refusal = PURCHASES if out.kind == "expenses" else _unknown(header)
        return out
    amount = cols.amount or cols.cents or cols.credit
    if FOREIGN_TITLE.search(_fold(amount)):
        out.refusal = f"montants dans une autre monnaie (« {amount} ») : la déclaration est en euros. Exportez le compte en euros, ou ajoutez vos factures."
        return out
    out.columns = f"colonnes {cols.date} / {cols.label} / {f'{cols.debit} + {cols.credit}' if cols.debit else amount}"
    if INVOICE_DATE.search(_fold(cols.date)):
        out.doubts.append(f"Seule date du fichier : « {cols.date} ». C'est la date d'encaissement qui compte, à vérifier.")
    month_first = _month_first([r[header.index(cols.date)] for r in rows if header.index(cols.date) < len(r)])
    savings, accounts = next((n for n in names if SAVINGS.search(_words(n))), ""), 0
    for account, titles, body in _tables(header, rows, above):
        if account:
            savings = re.split(r"n ?°|\d{4}", account)[0].strip() if SAVINGS.search(_fold(account)) else ""
        part = _read_rows(body, titles, _columns(titles), month_first)
        if savings:
            out.kind = "savings"
            out.info.append(f"« {savings[:40]} » : compte d'épargne, {_plural(len(part.lines), 'mouvement', 'non compté')}, hors du chiffre d'affaires.")
            continue
        accounts += bool(account or not accounts) and any(l.amount > 0 for l in part.lines)
        out.unsigned |= part.unsigned
        out.lines += part.lines
        out.who += part.who
        for why, some in part.left.items():
            out.left[why] += some
    if accounts > 1:
        out.doubts.append(f"{accounts} comptes dans ce fichier, additionnés : les virements entre vos comptes ne sont pas du chiffre d'affaires, à vérifier.")
    return _checked(out, amount, own=bool(OWN_TITLE.search(said)))


def _checked(out: Reading, amount: str, own: bool = False) -> Reading:
    """What only the movements tell, and the last refusals."""
    spending = [l for l in out.lines if SPENDING.match(_fold(l.label))]
    if out.kind in ("receipts", None) and not own and any(l.amount < 0 for l in spending):
        out.kind = "bank"                                   # a register holds no card payment: an account whose export names the client
    if not out.lines:
        out.refusal = (out.info[0] if out.info else
                       f"aucun montant en euros ({', '.join(sorted({w for w, _ in out.left['currency']}))}) : exportez le compte en euros, ou ajoutez vos factures." if out.left["currency"] else
                       "aucun encaissement : toutes les lignes sont en attente, refusées ou impayées." if out.left["status"] or out.left["unpaid"] else
                       f"aucun montant lisible dans « {amount} ». Si la colonne contient des formules, ouvrez le fichier dans votre tableur et enregistrez-le de nouveau."
                       if out.left["unread"] and not any(a for _, a in out.left["unread"]) else
                       "aucune ligne datée reconnue : format de date non pris en charge")
    elif any(l.amount < 0 for l in out.lines):
        out.kind = None if out.kind == "expenses" else out.kind
    elif out.kind == "expenses":
        out.refusal = PURCHASES
    elif out.unsigned and spending and out.kind != "receipts":
        out.refusal = ("montants sans signe : les paiements par carte et les prélèvements seraient comptés comme des encaissements. "
                       "Exportez le relevé avec une colonne débit et une colonne crédit, ou avec des montants signés.")
    return out


def _without_header(lines: list[str], names: list[str]) -> Reading:
    data = [l for l in lines if l.strip()]
    delim = _delimiter(data[0])
    return _without_header_rows([r for r in _rows(data, delim) if len(r) >= 2], names)


def _without_header_rows(rows: list[list[str]], names: list[str]) -> Reading:
    """No header line: the column that parses as a date is the date, the longest text column the label, and the numeric
    column the amount. Two exclusive numeric columns are débit then crédit when the card payments are in the first one."""
    out = Reading(_kind([], names))
    if not rows:
        out.refusal = "colonnes non reconnues : aucune ligne à deux colonnes ou plus"
        return out
    width = max(len(r) for r in rows)
    if width > MAX_COLUMNS or len(rows) > MAX_ROWS:
        out.refusal = TOO_LONG if len(rows) > MAX_ROWS else f"colonnes non reconnues : fichier de {width} colonnes"
        return out
    first = next((i for i, r in enumerate(rows[:60]) if any(_date(c) for c in r)), None)
    titles = next((r for r in rows[:60 if first is None else first] if sum(1 for c in r if c.strip() and _num(c) is None) >= 3), None)
    if titles:                                           # titles, in words this reader does not know: no amount column is guessed
        out.refusal = _unknown(titles)
        return out
    rows = rows[first or 0:]
    is_balance = lambda r: len(r) > 3 and bool(LCL_ACCOUNT.fullmatch(r[3].strip())) and sum(1 for c in r if c.strip()) == 3
    balances, rows = [r for r in rows if is_balance(r)], [r for r in rows if not is_balance(r)]
    sample = rows[:200]                                  # column roles are decided on a sample, not on the whole file

    def values(i, source=rows):
        return [r[i] for r in source if i < len(r) and r[i].strip()]

    def mostly(parse, i):                                # four values out of five, and no need to read on after one too many
        vals = values(i, sample)
        return bool(vals) and len(list(islice((v for v in vals if parse(v) is None), len(vals) // 5 + 1))) <= len(vals) // 5

    dates = [i for i in range(width) if mostly(_date, i)]
    nums = [i for i in range(width) if i not in dates and mostly(_num, i)]
    texts = [i for i in range(width) if i not in dates and i not in nums]
    if not dates or not nums or not texts:
        out.refusal = "colonnes non reconnues : fichier sans en-tête et sans colonne date / montant / libellé identifiable"
        return out
    i_date, i_label = dates[0], max(texts, key=lambda i: sum(map(len, set(values(i)))))       # « Virement », « Virement » says less than the names
    money = [i for i in nums if any(re.search(r"^\s*-|[.,]\d", v) for v in values(i, sample))] or nums      # LCL: « 9 » is a category
    pair = len(money) == 2 and not any(all(i < len(r) and r[i].strip() for i in money) for r in rows)
    if pair:
        paid = [any(i < len(r) and r[i].strip() and any(SPENDING.match(_fold(c)) for c in r) for r in rows) for i in money]
        pair = paid == [True, False]
    if len(money) > 1 and not pair:
        out.refusal = f"colonnes non reconnues : fichier sans ligne de titres, plusieurs colonnes de montants possibles ({', '.join(str(i + 1) for i in money)}). Exportez-le avec ses titres."
        return out
    header = [f"colonne {i + 1}" for i in range(width)]
    amount, debit, credit = (None, header[money[0]], header[money[1]]) if pair else (header[money[0]], None, None)
    cols = Columns(header[i_date], header[i_label], amount, None, debit, credit, None, None, None, [])
    part = _read_rows(rows, header, cols, _month_first(values(i_date)))
    out.lines, out.who, out.left, out.unsigned = part.lines, part.who, part.left, part.unsigned
    where = f"débit {money[0] + 1} / crédit {money[1] + 1}" if pair else f"montant {money[0] + 1}"
    out.columns = f"fichier sans en-tête : colonnes déduites des valeurs (date {i_date + 1}, {where}, libellé {i_label + 1})."
    if out.unsigned and out.kind != "receipts" and len(balances) < 2:
        out.doubts.append("Fichier sans titres ni signe moins : tous les montants sont comptés comme des encaissements, à vérifier.")
    if len(balances) == 2:
        start, end = (_num(r[1]) or 0 for r in sorted(balances, key=lambda r: _date(r[0]) or ""))
        gap = round(end - start - sum(l.amount for l in out.lines), 2)
        if gap:
            out.doubts.append(f"Le solde ne se recalcule pas : {eur(start)} au départ, {eur(end)} à l'arrivée, écart de {eur(gap)} avec les mouvements lus. À vérifier sur l'original.")
        else:
            out.verified.append(f"Solde recalculé : {eur(start)} au départ, {eur(end)} à l'arrivée, comme sur le relevé.")
    return _checked(out, header[money[0]])
