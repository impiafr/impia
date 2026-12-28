"""Bank statement PDFs whose amounts carry no sign: the column (Débit or Crédit) is the only thing that says which
way the money went, and plain text extraction loses it. « VIR SEPA PAUL EXEMPLE 350,00 » reads the same whether
the user was paid or paid their rent.

On a page with a Débit / Crédit table header, StatementReader rewrites each movement on one line for the model:

    2026-01-05 | 2026-01-05 | VIR SEPA PAUL EXEMPLE LOYER BUREAU | 350.00 EUR [débit]

- the side comes from the position of the amount under the header; an amount that cannot be placed stays untagged;
- « 05.01 » gets its year from the period printed above the table (« du 12.12.2025 au 12.01.2026 »), so a statement
  that straddles New Year puts each receipt in the right year;
- label lines printed under a movement (often the invoice number) join its label;
- a page that does not repeat the header goes on with the same columns, when all of them are there; another table
  (« Vos paiements par carte ») has no side.

Any other page comes back as pypdf's plain mode gives it, with « | » between a label that ends with a number and its
amount when the page shows a gap there. A page read by OCR goes the same way through markdown_text().

When every movement of a statement was rewritten, statement_reader.py needs no model; otherwise sides() reads the tags
back after the model call.
No model, no network. Tests: pipeline/test_statement_columns.py.
"""
from __future__ import annotations
import re
from collections import Counter
from datetime import date, timedelta
from itertools import groupby
from .checks import NOT_A_ROW, Balance, balance_lines, printed_amounts, printed_rows
from .dates import fold, is_iso_day, parse_date

DEBIT, CREDIT, BALANCE = "débit", "crédit", "solde"
_SIDES = ((DEBIT, r"debits?|argent sortant|sortant|sorties?|retraits?|depenses?|outgoing|money out|paid out|withdrawals?"),
          (CREDIT, r"credits?|argent entrant|entrant|entrees?|versements?|depots?|encaissements?|recettes?|incoming|money in|paid in|deposits?"),
          (BALANCE, r"soldes?|solde progressif|balance"))
_HEADS = [(side, re.compile(rf"(?:{words})(?: ?\(?(?:en )?(?:€|¤|eur|euros?)\)?)?")) for side, words in _SIDES]
SIDE_WORDS = [re.compile(rf"\b(?:{words})\b") for side, words in _SIDES[:2]]
_THIN_SPACE = re.compile("[\u2000-\u200a\u205f]")                             # inside an amount, in some fonts: read as another separator, « 1 234,56 » would lose its thousands
_CELL = re.compile(r"\S+(?: \S+)*")                                         # layout mode: two spaces or more separate cells
_AMOUNT = re.compile(r"([-−+] ?)?(\d{1,3}(?:[ .\u00a0\u202f]\d{3})+|\d+),(\d{2})(?: ?(?:€|EUR))?")
_DECIMALS = re.compile(r"\d[.,]\d{2}(?!\d)")
_AFTER_THOUSANDS = re.compile(r"\d{3}(?:[ .\u00a0\u202f]\d{3}){0,3}[.,]\d{2}(?!\d)")
_FIGURE = re.compile(r"\d[.,/-]\d")
_GLUED = re.compile(r"[^\s|] \d{1,3}(?:[ .\u00a0\u202f]\d{3}){1,4}[.,]\d{2}(?!\d)|\w[-−+]\d{1,3} \d{3}[.,]\d{2}(?!\d)")         # the thousands of an amount, or the last number of the label before it
_DOTTED = re.compile(r"((?:[-−+] ?)?(?:\d{1,3}(?:[ ,'’]\d{3})+|\d+))\.(\d{2}(?: ?(?:€|EUR))?)")       # « 1 234.56 », « 1,234.56 »
_DAY = re.compile(r"(?!(?:3[2-9]|[4-9]\d)\.)(\d{1,2})(?:[/-]|\.(?=(?:0?[1-9]|1[0-2])(?!\d)))(\d{1,2})(?:[./-](\d{4}|\d{2}))?|\d{1,2}(?:er)? [^\W\d_]{3,9}\.? \d{4}")
_DATE_TITLE = re.compile(r"dates?(?: (?:de |d.)?(?:l.)?(?:valeur|ope\w*\.?|compta\w*\.?))?")           # the first column of any table
_DATE = r"(\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})|\d{1,2}(?:er)? [a-z]+\.? \d{4})(?!\d)"
_PERIOD = re.compile(r"(?<![\d./-])" + _DATE + r" (?:au|a|to|-) " + _DATE)
# « SOLDE PRECEDENT AU 12/12/25 », « Date d'arrêté : 12 Janvier 2026 », « Relevé édité le 12 janvier 2026 », « RELEVE N° 12 AU 04/01/2026 »
_DATED_BALANCE = re.compile(r"\bsolde\b[a-z ]{0,40}\b(?:au|du)(?: ?:)? " + _DATE)
_CLOSED_ON = re.compile(r"(?:\barrete[a-z ']{0,40}(?: :)?|\brelev[a-z0-9 °]{0,40}\b(?:edite le|au|le|du)) " + _DATE)
_MONTH_OF = re.compile(r"\b(?:releve|mois|periode)\b[a-z °:,-]{0,40}\b(janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre) (\d{4})\b")
_OF_SOMETHING_ELSE = re.compile(r"\b(?:frais|tarif|garantie|assurance|cotisation|commission|interet|agios|taux|plafond)")          # « Récapitulatif annuel de vos frais du 01/01/2025 au 31/12/2025 »
SLACK, NEAR = timedelta(days=10), timedelta(days=3)                         # value dates drift; an opening balance is dated the day before
MONTH, YEAR, QUARTER = timedelta(days=31), timedelta(days=355), timedelta(days=120)                    # after its opening a statement covers a year at most; before its closing, less: the next one in the PDF is a month later
_TAGGED = re.compile(r"^(?:(\d{4}-\d{2}-\d{2}) \| )?(?:.*[^\d\n])?(\d{1,12}\.\d{2}) EUR \[(débit|crédit)\]$", re.M)


def _cells(line: str) -> list[tuple[int, int, str]]:
    cells = [(m.start(), m.end(), m.group()) for m in _CELL.finditer(line)]
    glued = _DAY.match(cells[0][2]) if cells else None                       # « 13/12 VIR SEPA X », « 13/12VIR SEPA X »: the date and the label in one cell
    if glued and re.match(r" |[^\W\d_]", cells[0][2][glued.end():]) and not _AMOUNT.match(cells[0][2]):
        a, b, t = cells[0]                                                  # the date may have pushed the label: its other lines can start further left
        cells[:1] = [(a, a + glued.end(), glued.group()), (a + glued.end() // 2, b, t[glued.end():].lstrip())]
    return cells


def _whole(cells):
    """« 1 | 640,00 » in one cell again: some fonts draw the space of the thousands as wide as the one between two columns. Read alone,
    640,00 is even confirmed by the balances, which lose their thousands with it. It may also be a number printed before the amount."""
    out = []
    for a, b, t in reversed(cells):
        if out and re.fullmatch(r"[-−+]? ?\d{1,3}", t) and _AFTER_THOUSANDS.match(out[-1][2]):
            out[-1] = (a, out[-1][1], f"{t} {out[-1][2]}")
        else:
            out.append((a, b, t))
    return out[::-1]


def _header(cells) -> list[tuple[int, int, str]] | None:
    """[(start, end, side)] left to right when the line is a table header: one Débit, one Crédit, maybe a running Solde."""
    found = [(a, b, side) for a, b, t in cells for side, word in _HEADS if word.fullmatch(fold(t))]
    return found if sorted(f[2] for f in found) in ([CREDIT, DEBIT], [CREDIT, DEBIT, BALANCE]) else None


def _label_at(cells) -> int | None:
    """The first cell that is not a date."""
    return next((i for i, c in enumerate(cells) if not _DAY.fullmatch(c[2])), None)


def _is_total(cells) -> bool:
    """A balance, a total or the foot of the page: printed like a movement, never one."""
    at = _label_at(cells)
    return at is not None and bool(NOT_A_ROW.match(fold(cells[at][2])))


def _overlap(a, b) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _columns(spans, header):
    """The horizontal extent of each side: amounts that overlap each other form one column. As many columns as
    headers are matched left to right, whatever the alignment; otherwise only an amount printed right under a
    header word is placed. [] when the two readings contradict each other."""
    groups: list[list[int]] = []
    for a, b in sorted(spans):
        if groups and a < groups[-1][1]:
            groups[-1][1] = max(groups[-1][1], b)
        else:
            groups.append([a, b])
    under = [(g[0], g[1], [h[2] for h in header if _overlap(g, h)]) for g in groups]
    if len(groups) == len(header):
        if any(s and s != [h[2]] for (_, _, s), h in zip(under, header)):
            return []
        return [(g[0], g[1], h[2]) for g, h in zip(groups, header)]
    return [(a, b, s[0]) for a, b, s in under if len(s) == 1]


class StatementReader:
    """One per PDF, pages in order: the period printed on one page still holds on the next."""

    def __init__(self):
        self.period: tuple[date | None, date | None] = (None, None)         # first day, last day, as far as they are printed
        self.other: tuple[date | None, date | None] = (None, None)          # another one that may be the right one: a day they date differently stays as printed
        self.closed: date | None = None                                     # the closing date they rest on: another one is another statement
        self.order: list[str] = []                                          # the columns of the last table, left to right: its next page may not repeat the header
        self.unsigned_debits = False                                        # « 71,76 » was seen under Débit: there, « -71,76 » may be money given back

    def page_text(self, page) -> str:
        text = _THIN_SPACE.sub("\u00a0", page.extract_text() or "")
        folded, rewritten = [fold(l.strip()) for l in text.splitlines()], None
        first = next((i for i, l in enumerate(folded) if _DAY.match(l)), len(folded))
        if self.order or all(any(map(words.search, folded)) for words in SIDE_WORDS):
            try:
                rewritten = self.rewrite(page.extract_text(extraction_mode="layout") or "")
            except Exception:        # layout mode is stricter about fonts and coordinates: the plain text is still worth reading
                pass
        else:
            self._read_period(folded[:first], folded)
        return rewritten or self._apart(text, first, page)

    def markdown_text(self, page: str) -> str:
        """The same for a scanned page: the OCR gives its table as Markdown (« | 13.12 | VIR A | | 836,50 | »), laid out here in columns.
        As it is when a row has not as many cells as the others: nothing says which one it lost."""
        laid = []
        for is_table, lines in groupby(page.splitlines(), lambda line: line.lstrip().startswith("|")):
            if not is_table:
                laid += lines
                continue
            rows = [[" ".join(re.sub(r"<br ?/?>|\*\*", " ", c).split()) for c in line.strip()[1:].removesuffix("|").split("|")] for line in lines]
            if len({len(r) for r in rows}) > 1:
                return page
            rows = [r for r in rows if not all(re.fullmatch(r":?-+:?", c) for c in r)]
            widths = [max(map(len, column)) + 3 for column in zip(*rows)]
            laid += ["".join(c.ljust(w) for c, w in zip(r, widths)) for r in rows]
        return self.rewrite("\n".join(laid)) or page

    @staticmethod
    def _apart(text: str, first: int, page) -> str:
        """« FACTURE 12 350,00 » -> « FACTURE 12 | 350,00 » from the `first` line that starts with a date, when the layout shows a gap there."""
        lines = text.splitlines()
        if not any(map(_GLUED.search, lines[first:])):
            return text
        try:
            cells = [_cells(re.sub("[\u00a0\u202f]", " ", raw)) for raw in (page.extract_text(extraction_mode="layout") or "").splitlines()]
        except Exception:                                                   # as in page_text()
            return text
        apart = {" ".join(t for *_, t in line): " | ".join(t for *_, t in line) for line in cells if _whole(line) == line}
        return "\n".join(apart.get(" ".join(l.split()), l) if i >= first and _GLUED.search(l) else l for i, l in enumerate(lines))

    def rewrite(self, layout: str) -> str | None:
        """Layout-mode text -> the page with its movements rewritten; None when there is no Débit / Crédit table. Without its header,
        the table goes on from the last page when it has as many columns of amounts."""
        lines = [(raw, _cells(raw)) for raw in re.sub("[\u00a0\u202f]", " ", _THIN_SPACE.sub(" ", layout)).splitlines()]
        if _dots_for_commas([cells for _, cells in lines]) is None:
            return None
        heads = {i: header for i, (_, c) in enumerate(lines) if (header := _header(c))}
        dated = [i for i, (_, c) in enumerate(lines) if c and _DAY.fullmatch(c[0][2])]
        rows = {*dated, *(i for i, (_, c) in enumerate(lines) if self._amounts(c))}
        titles = {i for i, (_, c) in enumerate(lines) if any(_DATE_TITLE.fullmatch(fold(t)) for *_, t in c)}
        start = min(heads) if heads else min(rows, default=len(lines))
        # never from a label (« LOYER DU … AU … »): above the table, then the balance lines
        self._read_period([fold(raw) for raw, _ in lines[:start]], [fold(raw) for raw, _ in lines])
        if heads:
            self.order = [side for *_, side in heads[max(heads)]]
        elif not self.order or not dated or min(titles, default=start) < start:
            return None
        # the holder's address is often printed beside the bank's: two spaces keep them apart
        out = [" ".join(raw.split()) if _FIGURE.search(raw) else "  ".join(c[2] for c in cells) for raw, cells in lines[:start] if cells]
        cuts, seen = [], False
        for i in range(start, len(lines)):                                  # after some rows, another « Date » title is another table (« Vos paiements par carte »): its amounts have no side
            seen = i in rows or seen and i not in heads
            if i in heads or seen and i in titles:
                cuts.append(i)
        cuts.append(len(lines))
        if not heads:
            self._table([(-1, -1, side) for side in self.order], [c for _, c in lines[start:cuts[0]]], out)
        for at, end in zip(cuts, cuts[1:]):
            out.append(" ".join(lines[at][0].split()))
            self._table(heads.get(at, []), [c for _, c in lines[at + 1:end]], out)
        text = "\n".join(out)
        return text if heads or _TAGGED.search(text) else None

    def _table(self, header, body, out) -> None:
        """Appends the lines printed under one header, movements rewritten."""
        body = [self._without_marks(cells) for cells in body]
        whole = [_whole(c) for c in body]
        body = [(w, self._amounts(c, whole != body) if w == c else []) for c, w in zip(body, whole)]
        columns = _columns([c[i][:2] for c, idx in body for i in idx], header)
        labels_end = header[0][0] if header and header[0][0] >= 0 else min((a for a, *_ in columns), default=0)
        body = [(c, idx, [(i, side) for i in idx for a, b, side in columns if _overlap(c[i], (a, b))]) for c, idx in body]
        self.unsigned_debits |= any(side == DEBIT and c[i][2][0] not in "-−" for c, _, placed in body if not _is_total(c) for i, side in placed)
        current = None                                                     # [label lines, where they start, amount: None as long as none was seen, cells that look like one]
        for cells, idx, placed in body:
            if not cells:
                current = self._close(current, out)
                continue
            label_at = _label_at(cells)
            if _is_total(cells):
                current = self._close(current, out)
                side = placed[0][1] if len(idx) == len(placed) == 1 and "tota" not in fold(cells[label_at][2]) else None
                out.append(" | ".join(self._signed(c[2], side) if i in idx else c[2] for i, c in enumerate(cells)))
                continue
            if current and current[1] <= cells[0][0] <= current[1] + 8:     # a date where the label is: « 31/12/2024 FACTURE F-12 » is its next line
                label_at = 0
            dated = label_at != 0
            balance = {i for i, side in placed if side == BALANCE}          # a running balance is not a movement
            placed = [p for p in placed if p[1] != BALANCE]
            amount = self._movement(cells[placed[0][0]][2], placed[0][1]) if len(placed) == 1 else None
            rest = [c for i, c in enumerate(cells) if i not in balance and not (amount and i == placed[0][0])]
            if (not dated and current and (amount or balance.issuperset(idx)) and not (amount and current[2] is not None)
                    and rest and rest[0][0] >= current[1] and rest[-1][0] < labels_end):
                current[0] += [c[2] for i, c in enumerate(rest) if not (i and _DAY.fullmatch(c[2]))]        # second line of the same label
                current[2] = amount or current[2]
                continue
            current = self._close(current, out)
            split = len(rest) if label_at is None else label_at                 # a line of dates alone has no label
            days = [self._day(c[2]) for c in rest[:split]]
            texts = [c[2] for c in rest[split:] if not _DAY.fullmatch(c[2])]    # a value date printed after the label says nothing more
            if texts and (dated or amount):                                 # no date: a second movement under the same one
                cut = next((i for i, t in enumerate(texts) if i and _DECIMALS.search(t)), len(texts))
                current = [[" | ".join(days + texts[:cut])], cells[label_at][0], amount or ("" if texts[cut:] else None), texts[cut:]]
            else:
                out.append(" | ".join(days + texts + ([amount] if amount else [])))
        self._close(current, out)

    @staticmethod
    def _close(current, out) -> None:
        if current:
            out.append(" | ".join([" ".join(current[0]), *current[3], *([current[2]] if current[2] else [])]))

    @staticmethod
    def _without_marks(cells):
        """Drops what some banks print after the amount: a tick box, a star or a dot (one character), a value date. A minus is no mark."""
        end = len(cells)
        while end > 1 and (_DAY.fullmatch(cells[end - 1][2]) or re.fullmatch(r"[^\d\-−]", cells[end - 1][2])):
            end -= 1
        return cells[:end] if end > 1 and _AMOUNT.fullmatch(cells[end - 1][2]) else cells

    @staticmethod
    def _amounts(cells, wide=False) -> list[int]:
        """Indexes of the amounts that end the line. After a lone 1-3 digit cell an amount may have lost its thousands, after a lone
        minus its sign: skipped. `wide`: the page draws the space of the thousands wide, a label may end with them too."""
        idx = []
        for i in range(len(cells) - 1, -1, -1):
            if not _AMOUNT.fullmatch(cells[i][2]):
                break
            idx.append(i)
        if idx and idx[-1] > 0 and re.search(r"(?:^| )\d{1,3}$|^[-−]$" if wide else r"^(?:\d{1,3}|[-−])$", cells[idx[-1] - 1][2]):
            return []
        return idx

    @staticmethod
    def _clean(text: str) -> str:
        """'- 1 640,00' -> '-1640.00 EUR'."""
        m = _AMOUNT.fullmatch(text)
        return f"{'-' if text[0] in '-−' else ''}{re.sub(r'[^0-9]', '', m.group(2))}.{m.group(3)} EUR"

    def _movement(self, text: str, side: str) -> str | None:
        """'1 640,00' -> '1640.00 EUR [débit]'. A negative amount in the Crédit column is a reversal, not a receipt, and so is the
        only one with a sign in the Débit column: None (left as printed)."""
        amount = self._clean(text)
        if amount[0] == "-" and (side == CREDIT or self.unsigned_debits):
            return None
        return f"{amount.lstrip('-')} [{side}]"

    @staticmethod
    def _signed(text: str, side: str | None) -> str:
        """A balance with the sign of its column: under Débit the account is overdrawn, and nothing else may say so."""
        amount = StatementReader._clean(text)
        return amount if side is None or amount[0] == "-" else ("-" if side == DEBIT else "+") + amount

    def _read_period(self, head: list[str], lines: list[str] = ()) -> None:
        """First and last day of the statement: « du … au … » when it is printed above the movements (`head`), else the dated balances
        of the page (`lines`) and the closing date. The shortest period wins and it must hold every dated balance. A longer one on
        another page is a yearly summary or another statement: nothing tells which, both stay possible."""
        balances = [d for l in lines for m in _DATED_BALANCE.finditer(l) if (d := _full_date(m.group(1)))]
        above = " ".join(l for l in head if not _OF_SOMETHING_ELSE.search(l))
        closed = max([d for m in _CLOSED_ON.finditer(above) if (d := _full_date(m.group(1)))] or
                     [_full_date(f"28 {month} {year}") + NEAR for month, year in _MONTH_OF.findall(above)], default=None)

        def holds(period) -> bool:
            start, end = period
            return all((not start or start - NEAR <= d) and (not end or d <= end + NEAR) for d in balances)
        printed = [p for m in _PERIOD.finditer(above) if all(p := tuple(map(_full_date, m.groups())))
                   and timedelta(0) <= p[1] - p[0] <= timedelta(days=366) and holds(p)]
        if not holds(self.period):
            self.period = (None, None)                                      # the next statement of the same PDF
        if not holds(self.other):
            self.other = (None, None)
        length = self.period[1] - self.period[0] if all(self.period) else None
        if printed:
            shortest = min(printed, key=lambda p: p[1] - p[0])
            if length is not None and shortest[1] - shortest[0] > max(length, MONTH):
                self.other = shortest
            else:
                self.period, self.other, self.closed = shortest, (None, None), None
            return
        if closed and length is not None and length > QUARTER and not self.period[0] <= closed <= self.period[1] + SLACK:
            self.period, self.other, self.closed = (None, closed), self.period, closed
            return
        if closed and self.closed not in (None, closed):
            self.period = self.other = (None, None)
        self.closed = closed or self.closed
        if all(self.period):
            return
        start, end = self.period
        if len(set(balances)) > 1:
            start, end = min(balances), max(balances)
        elif balances and closed and closed - balances[0] > SLACK:
            start, end = balances[0], end or closed
        elif balances and start is None:                                    # one dated balance: opening if a movement follows it
            at = next(i for i, l in enumerate(lines) if _DATED_BALANCE.search(l))
            follows = any(_DAY.match(l) for l in lines[at + 1:])
            start, end = (balances[0], end) if follows else (start, balances[0])
        elif closed and end is None:
            end = closed
        self.period = (start, end)

    def _day(self, text: str) -> str:
        days = {day for period in (self.period, self.other) if is_iso_day(day := with_year(text, period))}
        return days.pop() if len(days) == 1 else text


def with_year(text: str, period) -> str:
    """'05.01' -> '2026-01-05' when exactly one year fits the period (10 days of slack for value dates); else as printed."""
    printed = _DAY.fullmatch(text)
    d, m, y = printed.groups() if printed else (None, None, None)
    if not d:                                                               # « 5 janv. 2026 », « 2026-01-05 »
        return parse_date(text) or text
    if y:
        return parse_date(f"{d}/{m}/{y if len(y) == 4 else '20' + y}") or text
    start, end = period
    if not start and not end:
        return text
    first, last = start or end - QUARTER, end or start + YEAR
    found = [date.fromisoformat(iso) for year in range(first.year - 1, last.year + 2) if (iso := parse_date(f"{d}/{m}/{year}"))]
    for slack in (timedelta(0), SLACK):
        fits = [x for x in found if first - slack <= x <= last + slack]
        if len(fits) == 1:
            return fits[0].isoformat()
    return text


def days_of(text: str, rows) -> tuple[list[str], tuple[date | None, date | None]]:
    """(the day of each row in ISO, as printed when its year is not certain; the period of the last page). Read page after page, as
    StatementReader does: a PDF may hold several statements."""
    reader, days, start = StatementReader(), [], 0
    for page in text.split("\f"):
        lines = [fold(l) for l in (page + "\f").splitlines()]
        after = start + len(lines)
        first = rows[len(days)].at if len(days) < len(rows) else after
        reader._read_period(lines[:first - start], lines)
        while len(days) < len(rows) and rows[len(days)].at < after:
            days.append(reader._day(rows[len(days)].day))
        start = after
    return days, reader.period


def _dots_for_commas(lines) -> bool | None:
    """Rewrites « 1 234.56 » and « 1,234.56 » as « 1 234,56 » when that is how the page prints its amounts. None when its
    dates are written « 12.10 » too: an amount and a value date would look the same."""
    dotted = [(cells, i) for cells in lines for i, c in enumerate(cells) if i and _DOTTED.fullmatch(c[2])]
    if all(_DAY.fullmatch(cells[i][2]) for cells, i in dotted) or any(_AMOUNT.fullmatch(c[2]) for cells in lines for c in cells):
        return False
    if any(re.fullmatch(r"\d{1,2}\.\d{1,2}", cells[0][2]) for cells in lines if cells):
        return None
    for cells, i in dotted:
        a, b, text = cells[i]
        cells[i] = (a, b, re.sub("[,'’]", " ", _DOTTED.fullmatch(text).group(1)) + "," + _DOTTED.fullmatch(text).group(2))
    return True


def _full_date(folded: str) -> date | None:
    """A date with its year, as printed ('12/12/25', '12.12.2025', '12 janvier 2026')."""
    parts = re.split(r"[./-]", folded)
    iso = parse_date("/".join(parts[:2] + [parts[2] if len(parts[2]) == 4 else "20" + parts[2]]) if len(parts) == 3 else folded)
    return date.fromisoformat(iso) if iso else None


# Tables that are not the account: savings printed on the same statement, payments sent back or still pending
_SIDE_TABLE = re.compile(r"(?:compte (?:sur )?|votre |vos |plan (?:d.)?)?(?:livrets?\b|ldds?\b|lep\b|pel\b|cel\b|epargne\b|a terme\b|titres\b|pea\b)"
                         r"|(?:transactions?|operations?|paiements?|virements?)? ?(?:annule|renvoye|rejete|refuse|en attente|a venir|reverted|pending)e?s?\b")
_TABLE_START = re.compile(r"date\b.*\b(?:libelle|description|operations?|details?|nature|montant|debit|sortant)|(?:ancien |solde )(?:solde|precedent|initial|anterieur|au |crediteur|debiteur)")
_ROW = re.compile(r"\d{4}-\d{2}-\d{2} \||" + _DAY.pattern)                    # rewritten by _table(), or as printed
_ACCOUNT = re.compile(r"(?:votre )?compte (?:courant|cheques?|de depot|pro\b|professionnel|principal|bancaire)|(?:transactions|operations) du compte")


def without_side_tables(text: str) -> tuple[str, list[str]]:
    """The statement without its savings accounts and its cancelled or pending payments, and the titles left out.
    A title counts only when a table header or an opening balance follows within three lines: « LIVRET A » inside a
    label changes nothing."""
    lines = text.splitlines()
    folded = [fold(l.strip(" |*")) for l in lines]
    titles = {i: " ".join(lines[i].split())[:80] for i, line in enumerate(folded)
              if _SIDE_TABLE.match(line) and not re.search(r"\d[.,]\d{2}\b", line) and _starts_a_table(folded[i + 1:i + 12])}
    if not titles:
        return text, []
    balances, kept, end = {b.at: b for b in balance_lines(text)}, [], 0
    for i, line in enumerate(lines):
        if i in titles:
            end = _end_of_table(i, folded, titles, balances)
        elif i >= end:
            kept.append(line)
    return "\n".join(kept), list(dict.fromkeys(titles.values()))


def _starts_a_table(folded: list[str]) -> bool:
    below = [l for l in folded if l][:3]                                    # plain mode prints each cell of the header on its line
    return any(_TABLE_START.match(l) for l in [*below, " ".join(below)])


def _end_of_table(title: int, folded: list[str], titles, balances: dict[int, Balance]) -> int:
    """The line after a side table: after its last balance, or where another account starts. That one may have a title
    nobody knows (« COMPTE N° 2 »): two balances in a row that differ, or a day before the last one, show it as well."""
    before, row, newest_first = None, title, False
    for at in range(title + 1, len(folded)):
        if at in titles or _ACCOUNT.match(folded[at]):
            return at
        b = balances.get(at)
        if b is None or b.kind == "carried":
            row = at if b is None and _ROW.match(folded[at]) else row
        elif before is None and row == title:
            before, newest_first = b, b.kind == "closing"
        elif b.kind == ("opening" if newest_first else "closing"):
            return at + 1
        elif b.kind == "opening" or before and (b.day and before.day and (b.day > before.day if newest_first else b.day < before.day)
                                                or row < before.at and b.cents != before.cents):
            return max(row, before.at if before else 0) + 1
        else:
            before = b
    return len(folded)


def sides(text: str) -> list[tuple[str, float, str]]:
    """[(ISO date or '', amount, 'débit' | 'crédit')] for every tagged movement of a rewritten statement."""
    return [(m.group(1) or "", float(m.group(2)), m.group(3)) for m in _TAGGED.finditer(text)]


def fix_directions(lines, text: str) -> list:
    """Give each bank line read by the model the sign the statement prints for it: its column or, when there is none, the mark of its
    amount. Matched on date and amount; on the amount alone when nothing else has it. Two movements that contradict each other settle
    nothing. Returns the lines settled."""
    known, settled = [(day, round(100 * amount), side == CREDIT) for day, amount, side in sides(text)], []
    if not known:                                                           # among columns, a minus may be money given back
        rows = printed_rows(text)
        known = [(day, cents, sign > 0) for row, day in zip(rows, days_of(text, rows)[0]) for cents, sign in row.amounts if sign]
    if not known:
        return settled
    printed, read = printed_amounts(text), Counter(round(100 * abs(l.amount)) for l in lines)
    for l in lines:
        cents = round(100 * abs(l.amount))
        found = {credit for day, c, credit in known if c == cents and day and day == l.date}
        if not found and printed[cents] == read[cents] == 1:
            found = {credit for _, c, credit in known if c == cents}
        if len(found) == 1:
            l.amount = abs(l.amount) if found == {True} else -abs(l.amount)
            settled.append(l)
    return settled
