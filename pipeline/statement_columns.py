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
_CELL = re.compile(r"\S+(?: \S+)*")                                         # layout mode: two spaces or more separate cells
_HEAD = re.compile(r"(debit|credit|solde)s?(?: ?\(?(?:en )?(?:€|eur|euros?)\)?)?")
_AMOUNT = re.compile(r"([-−+] ?)?(\d{1,3}(?:[ .\u00a0\u202f]\d{3})+|\d+),(\d{2})(?: ?(?:€|EUR))?")
_DAY = re.compile(r"(\d{1,2})[./-](\d{1,2})(?:[./-](\d{4}|\d{2}))?")
_DATE = r"(\d{1,2}[./-]\d{1,2}[./-]\d{4}|\d{1,2}(?:er)? [a-z]+\.? \d{4})"
_PERIOD = re.compile(r"(?<![\d./-])" + _DATE + r" (?:au|a) " + _DATE)
_NOT_A_MOVEMENT = re.compile(r"(?:ancien |nouveau |sous-)?(?:solde|total|totaux|report)\b")
_TAGGED = re.compile(r"^(?:(\d{4}-\d{2}-\d{2}) \| )?.*?(\d+\.\d{2}) EUR \[(débit|crédit)\]$", re.M)


def _cells(line: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.group()) for m in _CELL.finditer(line)]


def _header(cells) -> list[tuple[int, int, str]] | None:
    """[(start, end, side)] left to right when the line is a table header: one Débit, one Crédit, maybe a running Solde."""
    names = {"debit": DEBIT, "credit": CREDIT, "solde": BALANCE}
    found = [(a, b, names[m.group(1)]) for a, b, t in cells if (m := _HEAD.fullmatch(fold(t)))]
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
        self.period: tuple[date, date] | None = None

    def page_text(self, page) -> str:
        text = page.extract_text() or ""
        folded = fold(text)
        if "debit" not in folded or "credit" not in folded:
            self._read_period(folded)
            return text
        try:
            return self.rewrite(page.extract_text(extraction_mode="layout") or "") or text
        except Exception:            # layout mode is stricter about fonts and coordinates: the plain text is still worth reading
            return text

    def rewrite(self, layout: str) -> str | None:
        """Layout-mode text -> the page with its movements rewritten; None when there is no Débit / Crédit table."""
        lines = [(raw, _cells(raw)) for raw in layout.splitlines()]
        at = next((i for i, (_, c) in enumerate(lines) if _header(c)), None)
        if at is None:
            self._read_period(fold(layout))
            return None
        self._read_period(fold(" ".join(raw for raw, _ in lines[:at])))     # never from a label (« LOYER DU … AU … »)
        header = _header(lines[at][1])
        body = [(c, self._amounts(c, header)) for _, c in lines[at + 1:]]
        columns = _columns([c[i][:2] for c, idx in body for i in idx], header)
        out = [" ".join(raw.split()) for raw, _ in lines[:at + 1] if raw.strip()]
        current = None                                                     # [cells of the open movement, label start, amount]
        for cells, idx in body:
            if not cells or _header(cells):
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
            texts = [c[2] for c in rest[split:]]
            if dated and texts:
                current = [[" | ".join(days + texts)], cells[label_at][0], amount]
            else:
                out.append(" | ".join(days + texts + ([amount] if amount else [])))
        self._close(current, out)
        return "\n".join(out)

    @staticmethod
    def _close(current, out) -> None:
        if current:
            out.append(" ".join(current[0]) + (f" | {current[2]}" if current[2] else ""))

    @staticmethod
    def _amounts(cells, header) -> list[int]:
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

    def _read_period(self, folded: str) -> None:
        for m in _PERIOD.finditer(folded):
            ends = [parse_date(re.sub(r"[.-]", "/", g) if g[-5] in "./-" else g) for g in m.groups()]
            if all(ends):
                start, end = (date.fromisoformat(e) for e in ends)
                if timedelta(0) <= end - start <= timedelta(days=366):
                    self.period = (start, end)
                    return

    def _day(self, text: str) -> str:
        """'05.01' -> '2026-01-05' when exactly one year of the period fits (10 days of slack for value dates)."""
        d, m, y = _DAY.fullmatch(text).groups()
        if y:
            return parse_date(f"{d}/{m}/{y if len(y) == 4 else '20' + y}") or text
        if not self.period:
            return text
        start, end = self.period
        found = [date.fromisoformat(iso) for year in {start.year, end.year} if (iso := parse_date(f"{d}/{m}/{year}"))]
        for slack in (timedelta(0), timedelta(days=10)):
            fits = [x for x in found if start - slack <= x <= end + slack]
            if len(fits) == 1:
                return fits[0].isoformat()
        return text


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
