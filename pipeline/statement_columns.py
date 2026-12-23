"""Bank statement PDFs whose amounts carry no sign: the column (Débit or Crédit) is the only thing that says which
way the money went, and plain text extraction loses it. « VIR SEPA PAUL EXEMPLE 350,00 » reads the same whether
the user was paid or paid their rent.

On a page with a Débit / Crédit table header, StatementReader rewrites each movement on one line for the model:

    2026-01-05 | 2026-01-05 | VIR SEPA PAUL EXEMPLE LOYER BUREAU | 350.00 EUR [débit]

- the side comes from the position of the amount under the header; an amount that cannot be placed stays untagged;
- « 05.01 » gets its year from the period printed above the table (« du 12.12.2025 au 12.01.2026 »), so a statement
  that straddles New Year puts each receipt in the right year;
- label lines printed under a movement (often the invoice number) join its label.

Any other page comes back exactly as pypdf's plain mode gives it. When every movement of a statement was rewritten,
statement_reader.py needs no model; otherwise sides() reads the tags back after the model call.
No model, no network. Tests: pipeline/test_statement_columns.py.
"""
from __future__ import annotations
import re
from datetime import date, timedelta
from .dates import fold, is_iso_day, parse_date

DEBIT, CREDIT, BALANCE = "débit", "crédit", "solde"
_SIDES = ((DEBIT, r"debits?|argent sortant|sortant|sorties?|retraits?|depenses?|money out|paid out|withdrawals?"),
          (CREDIT, r"credits?|argent entrant|entrant|entrees?|versements?|depots?|encaissements?|money in|paid in|deposits?"),
          (BALANCE, r"soldes?|solde progressif|balance"))
_HEADS = [(side, re.compile(rf"(?:{words})(?: ?\(?(?:en )?(?:€|¤|eur|euros?)\)?)?")) for side, words in _SIDES]
_MAY_HAVE_COLUMNS = [re.compile(rf"\b(?:{words})\b") for side, words in _SIDES[:2]]
_CELL = re.compile(r"\S+(?: \S+)*")                                         # layout mode: two spaces or more separate cells
_AMOUNT = re.compile(r"([-−+] ?)?(\d{1,3}(?:[ .\u00a0\u202f]\d{3})+|\d+),(\d{2})(?: ?(?:€|EUR))?")
_DAY = re.compile(r"(\d{1,2})[./-](\d{1,2})(?:[./-](\d{4}|\d{2}))?|\d{1,2}(?:er)? [^\W\d_]{3,9}\.? \d{4}")
_DATE = r"(\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})|\d{1,2}(?:er)? [a-z]+\.? \d{4})(?!\d)"
_PERIOD = re.compile(r"(?<![\d./-])" + _DATE + r" (?:au|a|to|-) " + _DATE)
# « SOLDE PRECEDENT AU 12/12/25 », « Date d'arrêté : 12 Janvier 2026 », « Relevé édité le 12 janvier 2026 », « RELEVE N° 12 AU 04/01/2026 »
_DATED_BALANCE = re.compile(r"\bsolde\b[a-z ]*\b(?:au|du) " + _DATE)
_CLOSED_ON = re.compile(r"(?:\barrete[a-z ']*(?: :)?|\brelev[a-z0-9 °]*\b(?:edite le|au|le|du)) " + _DATE)
_NOT_A_MOVEMENT = re.compile(r"(?:ancien |nouveau |sous-)?(?:solde|total|totaux|report)\b")
SLACK, YEAR = timedelta(days=10), timedelta(days=355)                       # value dates drift; a statement covers a year at most
_TAGGED = re.compile(r"^(?:(\d{4}-\d{2}-\d{2}) \| )?.*?(\d+\.\d{2}) EUR \[(débit|crédit)\]$", re.M)


def _cells(line: str) -> list[tuple[int, int, str]]:
    cells = [(m.start(), m.end(), m.group()) for m in _CELL.finditer(line)]
    glued = _DAY.match(cells[0][2]) if cells else None                       # « 13/12 VIR SEPA X »: the date and the label in one cell
    if glued and cells[0][2][glued.end():glued.end() + 1] == " " and not _AMOUNT.match(cells[0][2]):
        a, b, t = cells[0]
        cells[:1] = [(a, a + glued.end(), glued.group()), (a + glued.end() + 1, b, t[glued.end() + 1:])]
    return cells


def _header(cells) -> list[tuple[int, int, str]] | None:
    """[(start, end, side)] left to right when the line is a table header: one Débit, one Crédit, maybe a running Solde."""
    found = [(a, b, side) for a, b, t in cells for side, word in _HEADS if word.fullmatch(fold(t))]
    return found if sorted(f[2] for f in found) in ([CREDIT, DEBIT], [CREDIT, DEBIT, BALANCE]) else None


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

    def page_text(self, page) -> str:
        text = page.extract_text() or ""
        folded = fold(text)
        if not all(words.search(folded) for words in _MAY_HAVE_COLUMNS):
            self._read_period(folded)
            return text
        try:
            return self.rewrite(page.extract_text(extraction_mode="layout") or "") or text
        except Exception:            # layout mode is stricter about fonts and coordinates: the plain text is still worth reading
            return text

    def rewrite(self, layout: str) -> str | None:
        """Layout-mode text -> the page with its movements rewritten; None when there is no Débit / Crédit table."""
        lines = [(raw, _cells(raw)) for raw in layout.splitlines()]
        heads = [i for i, (_, c) in enumerate(lines) if _header(c)]
        # never from a label (« LOYER DU … AU … »): above the table, then the balance lines
        above = lines[:heads[0]] if heads else lines
        self._read_period(fold(" ".join(raw for raw, _ in above)), [fold(raw) for raw, _ in lines])
        if not heads:
            return None
        out = [" ".join(raw.split()) for raw, _ in above if raw.strip()]
        for at, end in zip(heads, heads[1:] + [len(lines)]):
            out.append(" ".join(lines[at][0].split()))
            self._table(_header(lines[at][1]), [c for _, c in lines[at + 1:end]], out)
        return "\n".join(out)

    def _table(self, header, body, out) -> None:
        """Appends the lines printed under one header, movements rewritten."""
        body = [self._without_marks(cells) for cells in body]
        body = [(c, self._amounts(c)) for c in body]
        columns = _columns([c[i][:2] for c, idx in body for i in idx], header)
        current = None                                                     # [cells of the open movement, label start, amount]
        for cells, idx in body:
            if not cells:
                current = self._close(current, out)
                continue
            label_at = next((i for i, c in enumerate(cells) if not _DAY.fullmatch(c[2])), None)
            dated = label_at != 0
            if label_at is not None and _NOT_A_MOVEMENT.match(fold(cells[label_at][2])):
                current = self._close(current, out)
                out.append(" | ".join(self._clean(c[2]) if i in idx else c[2] for i, c in enumerate(cells)))
                continue
            placed = [(i, side) for i in idx for a, b, side in columns if _overlap(cells[i], (a, b))]
            balance = {i for i, side in placed if side == BALANCE}          # a running balance is not a movement
            placed = [p for p in placed if p[1] != BALANCE]
            tagged = placed[0] if len(placed) == 1 and self._clean(cells[placed[0][0]][2], placed[0][1]) else None
            amount = f"{self._clean(cells[tagged[0]][2], tagged[1])} [{tagged[1]}]" if tagged else None
            rest = [c for i, c in enumerate(cells) if i not in balance and not (tagged and i == tagged[0])]
            if (not dated and current and (tagged or not idx) and not (amount and current[2])
                    and len(rest) == 1 and rest[0][0] >= current[1] and rest[0][0] < header[0][0]):
                current[0].append(rest[0][2])                               # second line of the same label
                current[2] = current[2] or amount
                continue
            current = self._close(current, out)
            split = len(rest) if label_at is None else label_at                 # a line of dates alone has no label
            days = [self._day(c[2]) for c in rest[:split]]
            texts = [c[2] for c in rest[split:] if not _DAY.fullmatch(c[2])]    # a value date printed after the label says nothing more
            if dated and texts:
                current = [[" | ".join(days + texts)], cells[label_at][0], amount]
            else:
                out.append(" | ".join(days + texts + ([amount] if amount else [])))
        self._close(current, out)

    @staticmethod
    def _close(current, out) -> None:
        if current:
            out.append(" ".join(current[0]) + (f" | {current[2]}" if current[2] else ""))

    @staticmethod
    def _without_marks(cells):
        """Drops what some banks print after the amount: a tick box, a star or a dot (one character), a value date."""
        end = len(cells)
        while end > 1 and (_DAY.fullmatch(cells[end - 1][2]) or (len(cells[end - 1][2]) == 1 and not cells[end - 1][2].isdigit())):
            end -= 1
        return cells[:end] if end > 1 and _AMOUNT.fullmatch(cells[end - 1][2]) else cells

    @staticmethod
    def _amounts(cells) -> list[int]:
        """Indexes of the amounts that end the line. An amount preceded by a lone 1-3 digit cell may have lost its thousands: skipped."""
        idx = []
        for i in range(len(cells) - 1, -1, -1):
            if not _AMOUNT.fullmatch(cells[i][2]):
                break
            idx.append(i)
        if idx and idx[-1] > 0 and re.fullmatch(r"\d{1,3}", cells[idx[-1] - 1][2]):
            return []
        return idx

    @staticmethod
    def _clean(text: str, side: str = "") -> str:
        """'1 640,00' -> '1640.00 EUR'. A negative amount in the Crédit column is a reversal, not a receipt: '' (left to the model)."""
        m = _AMOUNT.fullmatch(text)
        minus = bool(m.group(1)) and m.group(1)[0] in "-−"
        if side == CREDIT and minus:
            return ""
        return f"{'-' if minus and not side else ''}{re.sub(r'[^0-9]', '', m.group(2))}.{m.group(3)} EUR"

    def _read_period(self, folded: str, lines: list[str] = ()) -> None:
        """First and last day of the statement: « du … au … » when printed, else the dated balances and the closing date."""
        for m in _PERIOD.finditer(folded):
            start, end = (_full_date(g) for g in m.groups())
            if start and end and timedelta(0) <= end - start <= timedelta(days=366):
                self.period = (start, end)
                return
        if all(self.period):
            return
        balances = [d for l in lines for m in _DATED_BALANCE.finditer(l) if (d := _full_date(m.group(1)))]
        closed = [d for m in _CLOSED_ON.finditer(folded) if (d := _full_date(m.group(1)))]
        start, end = self.period
        if len(set(balances)) > 1:
            start, end = min(balances), max(balances)
        elif balances and closed and max(closed) - balances[0] > SLACK:
            start, end = balances[0], end or max(closed)
        elif balances and start is None:                                    # one dated balance: opening if a movement follows it
            at = next(i for i, l in enumerate(lines) if _DATED_BALANCE.search(l))
            follows = any(_DAY.match(l) for l in lines[at + 1:])
            start, end = (balances[0], end) if follows else (start, balances[0])
        elif closed and end is None:
            end = max(closed)
        self.period = (start, end)

    def _day(self, text: str) -> str:
        return with_year(text, self.period)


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
    first, last = start or end - YEAR, end or start + YEAR
    found = [date.fromisoformat(iso) for year in range(first.year - 1, last.year + 2) if (iso := parse_date(f"{d}/{m}/{year}"))]
    for slack in (timedelta(0), SLACK):
        fits = [x for x in found if first - slack <= x <= last + slack]
        if len(fits) == 1:
            return fits[0].isoformat()
    return text


def period_of(text: str) -> tuple[date | None, date | None]:
    """The period a whole statement covers, for the rows printed without their year."""
    reader, lines = StatementReader(), [fold(l) for l in text.splitlines()]
    first_row = next((i for i, l in enumerate(lines) if _DAY.match(l)), len(lines))
    reader._read_period(" ".join(lines[:first_row]), lines)
    return reader.period


def _full_date(folded: str) -> date | None:
    """A date with its year, as printed ('12/12/25', '12.12.2025', '12 janvier 2026')."""
    parts = re.split(r"[./-]", folded)
    iso = parse_date("/".join(parts[:2] + [parts[2] if len(parts[2]) == 4 else "20" + parts[2]]) if len(parts) == 3 else folded)
    return date.fromisoformat(iso) if iso else None


# Tables that are not the account: savings printed on the same statement, payments sent back or still pending
_SIDE_TABLE = re.compile(r"(?:compte (?:sur )?|votre |vos )?(?:livrets?\b|ldds?\b|lep\b|pel\b|cel\b|epargne\b|a terme\b|titres\b|pea\b)"
                         r"|(?:transactions?|operations?|paiements?|virements?)? ?(?:annule|renvoye|rejete|refuse|en attente|a venir|reverted|pending)e?s?\b")
_TABLE_START = re.compile(r"date\b.*\b(?:libelle|description|operations?|details?|nature|montant|debit|sortant)|(?:ancien |solde )(?:solde|precedent|initial|anterieur|au |crediteur|debiteur)")
_ACCOUNT = re.compile(r"(?:votre )?compte (?:courant|cheques?|de depot|professionnel|principal|bancaire)|(?:transactions|operations) du compte")
_CLOSED = re.compile(r"(?:nouveau solde|solde (?:final|de cloture|de fin|en euros))")


def without_side_tables(text: str) -> tuple[str, list[str]]:
    """The statement without its savings accounts and its cancelled or pending payments, and the titles left out.
    A title counts only when a table header or an opening balance follows within three lines: « LIVRET A » inside a
    label changes nothing."""
    lines = text.splitlines()
    kept, left_out, skipping = [], [], False
    for i, raw in enumerate(lines):
        line = fold(raw.strip(" |*"))
        if skipping:
            if _ACCOUNT.match(line):
                skipping = False
            else:
                skipping = not _CLOSED.match(line)
                continue
        below = [fold(l) for l in lines[i + 1:] if l.strip()][:3]
        if _SIDE_TABLE.match(line) and not re.search(r"\d[.,]\d{2}\b", line) and any(_TABLE_START.match(l) for l in below):
            skipping = True
            left_out.append(" ".join(raw.split())[:80])
            continue
        kept.append(raw)
    return ("\n".join(kept), left_out) if left_out else (text, [])


def sides(text: str) -> list[tuple[str, float, str]]:
    """[(ISO date or '', amount, 'débit' | 'crédit')] for every tagged movement of a rewritten statement."""
    return [(m.group(1) or "", float(m.group(2)), m.group(3)) for m in _TAGGED.finditer(text)]


def fix_directions(lines, text: str) -> list:
    """Give each bank line read by the model the sign of its column, matched on date and amount (amount alone when the
    date is not found). Two movements that contradict each other settle nothing. Returns the lines the columns settled."""
    known, settled = sides(text), []
    if not known:
        return settled
    for l in lines:
        same = [k for k in known if abs(k[1] - abs(l.amount)) < 0.005]
        if is_iso_day(l.date):
            same = [k for k in same if k[0] == l.date] or same
        found = {k[2] for k in same}
        if len(found) == 1:
            l.amount = abs(l.amount) if found == {CREDIT} else -abs(l.amount)
            settled.append(l)
    return settled
