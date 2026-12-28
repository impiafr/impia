"""Bank exports and registers saved as Excel workbooks (.xlsx) -> the same reader as CSV.

Qonto, Revolut Business and most traditional banks offer « Excel » next to CSV, and the free templates of a livre des
recettes are workbooks: one sheet per month, receipts and expenses apart, a recap. The workbook is opened read-only with
openpyxl, every cell becomes the string the CSV reader expects (dates as AAAA-MM-JJ, numbers with a dot), and
pipeline.extract_csv reads each visible sheet as one table.

One sheet read alone is a total too low, and one sheet too many a total too high. So every sheet that holds movements is
added, except those that say something else (recap, quotes, budget, expenses, savings), those that repeat other sheets
(« Année 2026 » after the twelve months, the sheet of one client after the register) and the register kept next to the account it describes. The notes name the sheets
that count; a choice that changes the total and that nothing proves is a doubt (see extract_csv).

The file is untrusted, so: it must be a zip whose declared uncompressed size stays under MAX_UNZIPPED (an .xlsx
is XML and compresses 10 to 100 times; a 4 MB file that announces gigabytes is a bomb, not a statement) and whose parts are
not made of one giant row or a million styles; defusedxml is installed so openpyxl parses with entity expansion disabled; at most MAX_SHEETS sheets are looked
at and MAX_SCANNED rows walked in the workbook, of which MAX_ROWS filled rows are kept per sheet. Formulas are read
through their cached values (data_only): a workbook saved by a tool that never computed them has empty cells there, and
the reader then refuses the file like any export without readable amounts.
"""
from __future__ import annotations
import io, re, zipfile
from collections import Counter, namedtuple
from datetime import date, datetime, time
from .fr import eur
from .schema import MAX_TEXT, BankLine, Document
from . import extract_csv
from .extract_csv import MONTH, Reading, _fold, _words

MAX_UNZIPPED = 20 * 1024 * 1024      # declared size of the XML inside the zip; real exports are a few MB at most
MAX_PIECE = 2 * 1024 * 1024
MAX_SHEETS = 40
MAX_SCANNED = 200_000                # rows written in the whole workbook, empty ones included
MAX_ROWS = 20_000                    # filled rows kept per sheet (a year of a busy account is a few thousand)
UNREADABLE = "fichier Excel illisible"

Repeat = namedtuple("Repeat", "title holders lines whole")          # a sheet, the longer ones that hold the same lines, these lines, whether it has no other

# Titles of sheets that are not money received: totals of the others, amounts hoped for, lists, models.
NOT_RECEIPTS = re.compile(r"recap|synthese|resume|\bbilan\b(?! de)|tableau de bord|\btota(?:l|ux)\b|\bstat(?:s|istiques?)?\b|^graph(?:ique)?s?\b|\bdevis\b|budget|\bprevi|objectif|"
                          r"^modele|exemple|relance|impaye|echeanc|a encaisser|factures? (?:emise|client)|^clients?$")
INVOICES, CASHED = re.compile(r"\bfactur"), re.compile(r"recette|encaisse|\blivre\b|paiement|reglement")
# One word at a time, each read in one way (?>): a title is hostile text, and « trim 1 trim 1… » could be cut in a million ways.
PERIOD = re.compile(rf"(?:(?>{MONTH}(?:\d\d(?:\d\d)?)?|(?:[1-4](?:er|e|eme)? ?)?trim(?:estre)?(?: ?[1-4]\b)?|[ts][1-4]|annee|exercice|\d\d(?:\d\d)?)(?: |$))+")


def _text(v) -> str:
    """One cell -> the string the CSV reader parses. Dates keep only the day; numbers use a dot and no grouping."""
    if v is None or isinstance(v, time):
        return ""
    if isinstance(v, bool):
        return "oui" if v else "non"                     # a box ticked under « Payé »
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        return repr(round(v, 2))                         # a sum leaves 0.30000000000000004 in the file
    return str(v)[:MAX_TEXT]                             # thousands of cells can point to one giant text


def _declared_size(data: bytes) -> int | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if any(i.compress_size > i.file_size + 4096 for i in z.infolist()):      # deflate never grows a part: the size is a lie
                return None
            return sum(i.file_size for i in z.infolist())
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError):
        return None


def _dense(data: bytes) -> bool:
    """openpyxl keeps a whole row, every style and every shared string as objects, a hundred times their XML. Cut at the rows and at
    the strings, a real workbook has no piece of MAX_PIECE: a row holds 16 384 cells at most."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for i in z.infolist():
            with z.open(i) as f:
                part = f.read(i.file_size + 1)
            if part[:4].lstrip(b"\xef\xbb\xbf\xff\xfe\x00 \t\r\n")[:1] in (b"<", b"") and max(map(len, re.split(rb"<(?:\w+:)?(?:row|si)\b", part))) > MAX_PIECE:
                return True
    return False


def _hidden_rows(ws) -> set[int]:
    """Numbers of the rows hidden by hand or by a filter: the file holds them, the user does not see them."""
    with ws._get_source() as f:
        tags = [piece.partition(b">")[0] for piece in re.split(rb"<(?:\w+:)?row\s", f.read(MAX_UNZIPPED))[1:]]
    return {int(n) for tag in tags if b'hidden="1"' in tag or b'hidden="true"' in tag for n in re.findall(rb'\br="(\d+)"', tag)}


def _sheet_rows(ws, limit: int) -> tuple[list[list[str]], int, bool, int]:
    """(filled rows, rows walked, whether the sheet ends there, movements hidden among visible ones of the same year). Some
    programs announce a smaller sheet than the one they write, and LibreOffice often writes the row 1 048 576: openpyxl gives
    the same empty tuple for all the rows in between."""
    ws.reset_dimensions()
    rows, walked, whole, last = [], 0, True, None
    hidden, years = _hidden_rows(ws), {True: [], False: []}
    for n, row in enumerate(ws.iter_rows(max_row=1_048_576, max_col=extract_csv.MAX_COLUMNS, values_only=True), 1):
        if row is last:
            continue
        if walked >= limit or len(rows) >= MAX_ROWS:
            whole = False
            break
        walked, last = walked + 1, row
        cells = [_text(c) for c in row]
        if any(c.strip() for c in cells):
            rows.append(cells)
            if hidden:
                years[n in hidden].append(next(filter(None, map(extract_csv._date, cells)), "")[:4])
    width = max((i + 1 for r in rows for i, c in enumerate(r) if c), default=0)
    return [r[:width] for r in rows], walked, whole, sum(bool(y) and y in years[False] for y in years[True])


def _shown(titles) -> str:
    titles = [f"« {t[:30]} »" for t in titles]
    return ", ".join(titles[:6]) + (f" et {len(titles) - 6} autres" if len(titles) > 6 else "")


def _holds_amounts(rows: list[list[str]]) -> bool:
    """A day and a number on the same row, other than a balance: movements, whatever the titles say."""
    for r in rows[:50]:
        days = [bool(extract_csv._date(c)) for c in r]
        if any(days) and any(not day and extract_csv._num(c) is not None for day, c in zip(days, r)) and not any(map(extract_csv._is_balance, r)):
            return True
    return False


def _held(keys: list[tuple], lines: list[BankLine], seen: Counter) -> list[BankLine]:
    """The lines whose key is in `seen`, each as many times as it is there."""
    left, held = Counter(keys) & seen, []
    for key, line in zip(keys, lines):
        if left[key]:
            left[key] -= 1
            held.append(line)
    return held


def _repeats(some: list[Repeat], how: str, end: str) -> list[str]:
    """One sentence for all these sheets; `end` says what became of their lines, and of which total."""
    lines = [l for r in some for l in r.lines]
    s = "s" if len(lines) > 1 else ""
    end = end.format(eur(sum(l.amount for l in lines if l.amount > 0)))
    return [f"{len(lines)} ligne{s} de {_shown(r.title for r in some)} {how} {_shown(sorted({h for r in some for h in r.holders}))}, comptée{s} {end}"] if lines else []


def _once(sheets: list[tuple[str, Reading]]) -> tuple[list[tuple[str, Reading]], list[str], list[str]]:
    """(sheets that count, doubts, information). A sheet that lists again what a longer one lists is counted once: the months after
    the year, whatever the words, or a sheet whose days, amounts and clients are all in another. Elsewhere the same day, price
    and words may be two receipts, the lessons of two pupils: both count, and it is said."""
    calendar = {t for t, _ in sheets if PERIOD.fullmatch(_words(t))}
    months = {t for t in calendar if re.search(rf"\b{MONTH}", _words(t))}
    seen, owner, copies, twins = Counter(), {}, [], []                 # seen: the lines of the longer sheets; owner: the first that holds each
    for title, table in sorted(sheets, key=lambda s: -len(s[1].lines)):
        lines = table.lines
        days = [(l.date, l.amount) for l in lines]
        clients = [(*day, "", _fold(who or title)) for day, who in zip(days, table.who)]        # the sheet of one client bears its name
        words = [(*day, _fold(l.label)) for day, l in zip(days, lines)]
        by_day, by_client, by_words = (_held(keys, lines, seen) for keys in (days, clients, words))
        holders = {owner[k] for k in days if k in owner}
        same = by_day if title in calendar and holders <= calendar else max(by_client, by_words, key=len)
        repeat = Repeat(title, holders, same or by_day, len(same or by_day) == len(lines))
        if same and (title in calendar or len(by_client) == len(lines)):
            copies.append(repeat)
            gone = {id(l) for l in same}
            table.lines = [l for l in lines if id(l) not in gone]
        elif (same or repeat.whole) and any(l.amount > 0 for l in repeat.lines):
            twins.append(repeat)
        every = Counter(days + clients + words)
        seen |= every
        for k in every:
            owner.setdefault(k, title)
    whole, holders = {r.title for r in copies if r.whole}, {h for r in copies for h in r.holders}

    def sure(r: Repeat) -> bool:
        """The months are the year when each of them is; the sheet of a client is a copy when chance no longer explains it."""
        if r.title not in calendar:
            return len(r.lines) > 2
        return r.whole and (months if r.title in months else calendar - months - holders) <= whole

    doubts = (_repeats([r for r in copies if not sure(r)], "déjà dans", "une seule fois ({}) : à vérifier.")
              + _repeats(twins, "au même jour et au même montant que dans", "dans les deux ({}) : si c'est une copie, retirez-la. À vérifier."))
    return [s for s in sheets if s[1].lines], doubts, _repeats([r for r in copies if sure(r)], "déjà dans", "une seule fois.")


def _chosen(sheets: list[tuple[str, list[list[str]], Reading]]) -> tuple[list[Reading], list[str], list[str], list[str]]:
    """(tables that count, their titles, doubts, information)."""
    readable = [(title, table) for title, _, table in sheets if not table.refusal]
    if not readable:
        return [max(sheets, key=lambda s: len(s[1]))[2]], [], [], []
    cashed = any(CASHED.search(_words(t)) for t, _ in readable)
    count = ([(t, table) for t, table in readable if not NOT_RECEIPTS.search(_words(t)) and not (cashed and INVOICES.search(_words(t)))]
             or [max(readable, key=lambda s: len(s[1].lines))])
    doubts = [f"« {t} » non lue, {table.refusal}" for t, rows, table in sheets
              if table.refusal and table.kind not in ("expenses", "savings") and not NOT_RECEIPTS.search(_words(t)) and _holds_amounts(rows)]
    books = [t for t, table in count if table.kind == "receipts"]
    if books and any(table.kind == "bank" for _, table in count):
        count = [(t, table) for t, table in count if table.kind != "receipts"]
        doubts.append(f"{_shown(books)} : registre non ajouté au compte du même classeur. S'il contient des espèces ou un autre compte, ces montants manquent, à vérifier.")
    count, twice, info = _once(count)
    titles = [t for t, _ in count]
    if len(count) > 1 and any(table.kind != "receipts" and not PERIOD.fullmatch(_words(t)) for t, table in count):
        doubts.append(f"Feuilles additionnées : {_shown(titles)}. Un virement d'un de vos comptes à l'autre n'est pas du chiffre d'affaires, à vérifier.")
    if len(sheets) > 1:
        rest = [t for t, _, _ in sheets if t not in titles]
        info.insert(0, (f"{len(titles)} feuilles additionnées ({_shown(titles)})" if len(titles) > 1 else f"Classeur de {len(sheets)} feuilles : {_shown(titles)} lue")
                    + (f" ; non comptées : {_shown(rest)}." if rest else "."))
    return [table for _, table in count], titles, twice + doubts, info


def extract(path: str) -> Document:
    with open(path, "rb") as f:
        return extract_from_bytes(f.read(), path)


def extract_from_bytes(data: bytes, name: str) -> Document:
    doc = Document(file=name, doc_type="bank_statement")
    size = _declared_size(data)
    if size is None:
        doc.notes.append(f"{UNREADABLE} (fichier corrompu, ancien format .xls ou protégé par mot de passe)")
        return doc
    if size > MAX_UNZIPPED:
        doc.notes.append(f"{UNREADABLE} (contenu décompressé de {size // (1024 * 1024)} Mo)")
        return doc
    try:
        if _dense(data):
            raise ValueError("a part too dense to be a table")
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:                                     # openpyxl raises a dozen different types on a bad file
        doc.notes.append(f"{UNREADABLE} (fichier corrompu ou protégé par mot de passe)")
        return doc
    visible = [ws for ws in wb.worksheets if ws.sheet_state == "visible"]
    hidden = [ws.title for ws in wb.worksheets if ws.sheet_state != "visible"]
    read, cut, masked, budget = [], [], {}, MAX_SCANNED
    try:
        for ws in visible[:MAX_SHEETS]:
            rows, walked, whole, masked[ws.title] = _sheet_rows(ws, budget)
            read.append((ws.title, rows))
            cut += [] if whole else [ws.title]
            budget -= walked
    except Exception:
        doc.notes.append(f"{UNREADABLE} (feuille illisible)")
        return doc
    finally:
        wb.close()
    sheets = [(title, rows, table) for title, rows in read if (table := extract_csv.reading(rows, [title, name]))]
    if not sheets:
        doc.notes.append("Fichier Excel vide")
        return doc
    tables, titles, doubts, info = _chosen(sheets)
    doubts += [f"{n} ligne{'s' if n > 1 else ''} masquée{'s' if n > 1 else ''} dans « {t} », comptée{'s' if n > 1 else ''} aussi : à vérifier." for t, n in masked.items() if n and t in titles]
    if len(visible) > MAX_SHEETS:
        doubts.insert(0, f"{len(visible) - MAX_SHEETS} feuilles non lues, au-delà de {MAX_SHEETS} : enregistrez-les dans un autre classeur.")
    if cut:
        doubts.insert(0, f"{_shown(cut)} : trop de lignes, la lecture s'est arrêtée avant la fin. Exportez une période plus courte.")
    if hidden:
        info.append(f"Non lu, car masqué : {_shown(hidden)}.")
    return extract_csv._finish(doc, tables, doubts, info)
