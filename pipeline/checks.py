"""Checks on what the reader returned, against the text it was given. No model here.

A language model can misread a digit, invent a total or skip a line, and the answer looks the same either way.
Three things can be verified without trusting it:
- every amount, date and invoice number it returns is printed in the document;
- an invoice adds up: lines = total HT, total HT + TVA = total TTC;
- a statement is complete and adds up: each dated row is in the answer, opening balance + movements = closing balance.
Without balances, what nothing on the statement confirms is said too: the year, the side, an amount nobody took.

What does not hold becomes a sentence in Document.notes and lowers the confidence; what holds is said in
Document.verified. Nothing is corrected here: the user is told which figure to compare with the original.
Matching is generous on purpose (a number counts under each of its plausible readings), so that a warning
means « this figure is not in your document » and not « this figure is written in an unusual way ».
"""
from __future__ import annotations
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from .dates import FR_MONTHS, fold, is_iso_day, parse_date
from .fr import eur, fr_date, plural
from .schema import Document

LOW_CONFIDENCE = 0.5          # below schema.DOUBTFUL: the récapitulatif asks the user to look at the original
CENT = 0.011
MAX_LISTED = 3                # movements named in one sentence; the rest is counted

_NUM = re.compile(r"\d+(?:[.,'’]\d+)*")
_SPACES = " \u00a0\u202f"


def _readings(token: str) -> set[int]:
    """Every plausible value of a printed number, in cents: '1.250' may be 1250.00 or 1.25; '12.01.2026' is no amount."""
    if len(token) > 24:                               # no amount is that long, and int() refuses thousands of digits
        return set()
    parts = re.split(r"[.,'’]", token)
    if len(parts) == 1:
        return {int(token) * 100} if len(token) <= 12 else set()
    whole, last = "".join(parts[:-1]), parts[-1]
    thousands = all(len(p) == 3 for p in parts[1:]) and 1 <= len(parts[0]) <= 3
    decimals = len(last) <= 2 and (len(parts) == 2 or (all(len(p) == 3 for p in parts[1:-1]) and len(parts[0]) <= 3))
    out = set()
    if thousands:
        out.add(int(whole + last) * 100)
    if decimals:
        out.add(int(whole) * 100 + int(last.ljust(2, "0")))
    if len(parts) == 2 and len(last) == 3:            # 1.250: three decimals are rare but printed (unit prices)
        out.add(round(float(f"{whole}.{last}") * 100))
    return out


def printed_amounts(text: str) -> Counter:
    """{cents: times printed} for every number of the text. '1 250,00' counts as 1 250,00 and as 250,00 (the 1 may be a quantity)."""
    out: Counter = Counter()
    tokens = [(m.start(), m.end(), m.group()) for m in _NUM.finditer(text)]
    for i, (_, end, token) in enumerate(tokens):
        out.update(_readings(token))
        joined = token
        for a, b, nxt in tokens[i + 1:i + 4]:         # thousands separated by one space
            if a != end + 1 or text[end] not in _SPACES or not joined.isdigit() or not re.match(r"\d{3}(?!\d)", nxt):
                break
            joined, end = joined + nxt, b
            out.update(_readings(joined))
    return out


_MONTHS_EN = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_FULL = re.compile(r"(?<!\d)(\d{1,2}) ?[/.\-] ?(\d{1,2}) ?[/.\-] ?(\d{4}|\d{2})(?!\d)")
_WORDS = re.compile(r"(?<!\d)(\d{1,2})(?:er|st|nd|rd|th)? ([a-z]{3,9})\.?,? (\d{4})")
_WORDS_EN = re.compile(r"\b([a-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})")
_DAY_MONTH = re.compile(r"(?<![\d/.,\-])(\d{1,2})[/.\-](\d{1,2})(?![\d/\-]|[.,]\d)")
_DAY_WORD = re.compile(r"(?<!\d)(\d{1,2})(?:er)? (janvier|janv|jan|fevrier|fevr|fev|mars|avril|avr|mai|juin|juillet|juil|aout|septembre|sept|sep|"
                       r"octobre|oct|novembre|nov|decembre|dec)\b\.?(?! ?\d{4})")


def _month(word: str) -> int | None:
    return next((n for p, n in FR_MONTHS if word.startswith(p)), None) or _MONTHS_EN.get(word[:3])


def printed_dates(text: str) -> tuple[set[str], set[tuple[int, int]]]:
    """(full dates in ISO, (month, day) pairs printed without a year), day first and month first when both are possible."""
    folded = fold(text)
    full, short = set(), set()

    def add(y: int, m: int | None, d: int) -> None:
        iso = parse_date(f"{y + 2000 if y < 100 else y}-{m}-{d}") if m else None
        if iso:
            full.add(iso)
    for y, m, d in _ISO.findall(folded):
        add(int(y), int(m), int(d))
    for a, b, y in _FULL.findall(folded):
        add(int(y), int(b), int(a))
        add(int(y), int(a), int(b))
    for d, word, y in _WORDS.findall(folded):
        add(int(y), _month(word), int(d))
    for word, d, y in _WORDS_EN.findall(folded):
        add(int(y), _month(word), int(d))
    for a, b in _DAY_MONTH.findall(folded):
        short.update({(int(b), int(a)), (int(a), int(b))})
    for d, word in _DAY_WORD.findall(folded):
        short.add((_month(word), int(d)))
    return full, short


def _date_is_printed(iso: str, dates) -> bool:
    full, short = dates
    return iso in full or (int(iso[5:7]), int(iso[8:10])) in short


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(s))


def _cents(x: float) -> int:
    return round(abs(x) * 100)


# --- one checker per kind of document: each returns (what does not hold, what holds) ---

def _check_invoice(doc: Document, text: str, printed: Counter, dates) -> tuple[list[str], list[str]]:
    inv, bad = doc.invoice, []
    ht, ttc = abs(inv.total_ht), None if inv.total_ttc is None else abs(inv.total_ttc)
    lines = abs(sum(l.amount_ht for l in inv.lines))
    ttc_printed = ttc is not None and _cents(ttc) in printed
    # a total HT the document does not print is still sound when it follows from printed figures
    derived = ((ttc_printed and abs(ttc / (1 + inv.vat_rate / 100) - ht) < 0.02 + CENT)
               or (inv.lines and abs(lines - ht) < CENT and all(_cents(l.amount_ht) in printed for l in inv.lines)))
    if not ht:
        bad.append("Aucun montant lu sur cette facture : à vérifier sur l'original.")
    elif _cents(ht) not in printed and not derived:
        bad.append(f"Total HT lu {eur(ht)}, introuvable dans le document : à vérifier sur l'original.")
    if ttc and not ttc_printed and abs(ht * (1 + inv.vat_rate / 100) - ttc) >= 0.10:
        bad.append(f"Total TTC lu {eur(ttc)}, introuvable dans le document : à vérifier sur l'original.")
    elif ttc and ht and abs(ht * (1 + inv.vat_rate / 100) - ttc) >= 0.10:
        bad.append(f"{eur(ht)} HT et {eur(ttc)} TTC ne correspondent pas à une TVA de {inv.vat_rate:g} %".replace(".", ",") + " : à vérifier.")
    if inv.lines and ht and abs(lines - ht) >= max(0.05, 0.01 * len(inv.lines)):
        bad.append(f"Lignes lues : {eur(lines)} ; total HT : {eur(ht)}. À vérifier sur l'original.")
    number = _squash(inv.number)
    if not number:
        bad.append("Numéro de facture non lu : le rapprochement avec vos relevés se fait sur le montant et le client.")
    elif number not in _squash(text):
        bad.append(f"Numéro lu « {inv.number} », introuvable dans le document : à vérifier.")
    for label, day in (("Date lue", inv.date), ("Date de paiement lue", inv.paid_date)):
        if is_iso_day(day) and not _date_is_printed(day, dates):
            bad.append(f"{label} {fr_date(day)}, introuvable dans le document : à vérifier.")
    return bad, [] if bad else ["Montants, numéro et date retrouvés dans le document."]


# « 05.01 » is a day; « 71.76 » and « 12.10 EUR » are amounts, « 12 MOIS » is the second line of a label
_ROW_DATE = re.compile(r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/\-]\d{1,2}(?:[/\-](?:\d{4}|\d{2}))?|(?:0?[1-9]|[12]\d|3[01])\.(?:0?[1-9]|1[0-2])(?:\.(?:\d{4}|\d{2}))?"
                       r"|\d{1,2}(?:er)? (?i:jan|f[eé]v|feb|mar|a[vp]r|ma[iy]|jui|ju[nl]|ao[uû]|aug|sep|oct|nov|d[eé]c)[^\W\d_]{0,7}\.?(?: \d{4})?)(?![\d,]| ?(?:€|EUR\b))")
_UNKNOWN = r"[^\t\n\r -~\u00a0\u202f]"                                         # between two digits, it may separate the thousands: such an amount is not read
# not a rate, not an amount in another currency
_MONEY = re.compile(rf"(?<![\d.,/\-])(?<!\d{_UNKNOWN})" r"((?:(?<!\w)|(?=.\d+[.,]))[-−+] ?)?((?:(?!0)\d{1,3}(?:[ \u00a0\u202f.,'’]\d{3}){1,4}|\d{1,12})[.,]\d{2})"
                    r"(?![\d/]|[.,]\d| ?(?:%|[$£]|(?:USD|GBP|CHF)\b))(?: ?(€|EUR\b))?(?: \[(débit|crédit)\]| ?(CR|DB|DT)\b| ?([-−+CD])(?=\s*$))?")
_HYPHEN = re.compile(r"\w[-−+][1-9]\d{0,2} $")                                    # « F-1 639,69 »: the invoice F-1, or minus 1 639,69 next to a long label
_LOST = re.compile(rf"\d{_UNKNOWN}" r"\d{3}[.,]\d{2}(?!\d)")                     # what _MONEY leaves of it
# « TOTAL DES OPERATIONS » but not a card payment at « TOTAL ACCESS », « Page 2/3 » but not a client called « PAGE BLANCHE »
NOT_A_ROW = re.compile(r"[\s|]*+(?:(?:(?:ancien|nouveau|votre|cumul|montant|somme|sous|s|a)[ /-]){0,3}"
                       r"(?:solde|balance|totaux|total(?! (?:energies?|access|station|direct))|cumul|report(?:er|e)?)\b|page ?\d|.*\bcapital (?:de|variable)\b)")
_PERIOD_LINE = re.compile(_ROW_DATE.pattern + r"(?: \[[^\]\n]{1,20}\])? ?(?:au|jusqu'au|jusqu’au|à|to|-|–|→) ?" + _ROW_DATE.pattern)      # « 1 décembre 2025 [GMT+01:00] - 31 décembre 2025 »
_VALUE_DATE = re.compile(r"(?:date de )?valeur\b", re.I)
_DAY_LIKE = re.compile(r"(?:0[1-9]|[12]\d|3[01])\.(?:0[1-9]|1[0-2])")          # « 11.01 » next to an amount is a value date
_UNPADDED = re.compile(r"[1-9]\d?/[1-9]\d?")                                 # a day printed without zeros
_PAGE = re.compile(r"[1-9]/[1-9]\d?")                                         # « 2/3 » alone on its line, where days are written « 02/03 »
_MAX_TRAILING, _MAX_ON_PAGE = 3, 8                                          # label lines printed under the amount: when the top of the next page is not recognised, and when it is


def _value(m: re.Match) -> tuple[int, int]:
    """(cents, sign) of a printed amount. sign: -1, +1, 0 = none printed."""
    mark = m.group(4) or m.group(5) or m.group(6) or (m.group(1) or "").strip()
    return int(re.sub(r"\D", "", m.group(2))), -1 if mark in ("débit", "DB", "DT", "D", "-", "−") else 1 if mark else 0


# « Ancien solde », « Solde initial », « SOLDE CREDITEUR AU 12.12.2025 », « Solde au : 01/01/2026 », « Nouveau solde », « SOLDE EN EUROS », « A REPORTER »
_SOLDE = r"solde (?:(?:crediteur|debiteur) )?"
_OPENING = re.compile(rf"(?:ancien solde|{_SOLDE}(?:initial|precedent|anterieur|d.ouverture|de depart|(?:en |au |de )?debut)|opening balance)\b")
_CLOSING = re.compile(rf"(?:nouveau solde|{_SOLDE}(?:final|de cloture|(?:de |en )?fin|en euros?)|closing balance)\b")
_CARRIED = re.compile(r"(?:a )?report(?:er|e)?\b")
_DATED = re.compile(r"\bsolde (?:(?:crediteur|debiteur|precedent|anterieur|initial|final|comptable|intermediaire) )?(?:au|en date du|du)(?: ?:)? (\d{1,2}[/.\-]\d{1,2}[/.\-](?:\d{4}|\d{2})|\d{1,2}(?:er)? [a-z]+\.? \d{4})")
_BALANCE_WORD = re.compile(r"\b(?:(?:ancien|nouveau|a|opening|closing) )?(?:solde|report(?:er|e)?|balance)\b")


@dataclass
class Balance:
    """A balance as the statement prints it."""
    at: int                                                         # the line of its amount
    cents: int                                                      # negative when overdrawn
    signed: bool                                                    # « créditeur », « débiteur », « - »: nothing else can be meant
    kind: str                                                       # "opening", "closing", "carried" from one page to the next, "" when only a date tells
    day: str                                                        # ISO, "" when none is printed with it


def _balance_on(rest: str, below: str, label: str) -> tuple[int, int] | None:
    """(cents, sign) of the one amount printed after a balance label, or alone on the next line. Two amounts: not decidable, None."""
    found = [m for m in [_MONEY.fullmatch(below.strip().upper())] if m] if below else list(_MONEY.finditer(rest.upper()))
    if len(found) != 1:
        return None
    cents, sign = _value(found[0])
    return cents, -1 if "debiteur" in label else 1 if "crediteur" in label and not sign else sign


def balance_lines(text: str, unread: list[str] | None = None) -> list[Balance]:
    """Every balance whose amount can be read, in the order of the document; a line may hold two. `unread` receives the
    lines where an amount is printed but not certain."""
    lines, found = text.splitlines(), []
    for i, line in enumerate(lines):
        if not re.search("(?i)solde|report|balance", line) or "[" in line:                           # « VIR SOLDE DU 12/01/2026 | 500.00 EUR [crédit] » is a movement
            continue
        line = fold(line)
        starts = [m.start() for m in _BALANCE_WORD.finditer(line)]
        for start, end in zip(starts, starts[1:] + [len(line)]):
            label = line[start:end]
            kind = next((k for k, pattern in (("opening", _OPENING), ("closing", _CLOSING), ("carried", _CARRIED)) if pattern.match(label)), "")
            dated = _DATED.search(label)
            if not kind and not dated:
                continue
            after = dated.end() if dated else _BALANCE_WORD.match(label).end()
            below = lines[i + 1] if end == len(line) and i + 1 < len(lines) and not re.search(r"\d", label[after:]) else ""
            amount = _balance_on(label[after:], below, label)
            if amount is None and unread is not None and re.search(r"\d[.,]\d{2}(?!\d)", label[after:]):
                unread.append(line)
            if amount:
                day = dated and parse_date(re.sub(r"[.\-]", "/", dated.group(1)) if " " not in dated.group(1) else dated.group(1))
                found.append(Balance(i + bool(below), amount[0] * (amount[1] or 1), bool(amount[1]), kind, day or ""))
    return found


def first_and_last(balances: list[Balance], rows: Sequence[Row] = ()) -> tuple[Balance, Balance] | None:
    """The opening and the closing balance when each can be told without doubt: one account, its dates in order, no
    balance printed between two rows, none that says something else."""
    balances = [b for b in balances if not rows or not rows[0].at < b.at < rows[-1].at]
    dated = list({(b.day, b.cents): b for b in balances if b.day}.values())        # above the table, then in it: the same one twice
    days = [b.day for b in dated]
    if len(set(days)) == len(days) > 1 and days in (sorted(days), sorted(days, reverse=True)):
        ends = min(dated, key=lambda b: b.day), max(dated, key=lambda b: b.day)
        if {b.cents for b in balances} == {b.cents for b in ends}:
            return ends
    opening, closing = ({b.cents: b for b in balances if b.kind == kind} for kind in ("opening", "closing"))
    return (*opening.values(), *closing.values()) if len(opening) == len(closing) == 1 else None


def printed_balances(text: str) -> tuple[float, float] | None:
    """(opening, closing) balance of a statement when each can be read without doubt, else None."""
    ends = first_and_last(balance_lines(text))
    return (ends[0].cents / 100, ends[1].cents / 100) if ends else None


def balance_runs(rows: list[Row], balances: list[Balance]) -> list[tuple[Balance | None, Balance | None, list[Row]]]:
    """[(balance before, balance after, the rows between the two)], None where no balance is printed on that side. One run
    on a plain statement, more when the PDF holds several months or accounts, or a balance on each page or each day.
    [] when two balances of one account follow each other and differ: something between them was not read. Another account
    starts on an opening balance or goes back in time; before the first row, balances of one day are a list of accounts."""
    runs, before, between = [], None, []
    for item in sorted([*rows, *balances], key=lambda x: x.at):
        if isinstance(item, Row):
            between.append(item)
            continue
        if between:
            newest_first = before and (item.day < before.day if item.day and before.day else (before.kind, item.kind) == ("closing", "opening"))
            runs.append((item, before, between) if newest_first else (before, item, between))
        elif before and item.cents != before.cents and not (
                item.kind == "opening" and before.kind in ("closing", "") or "" < item.day < before.day or not runs and "" < item.day == before.day):
            return []
        before, between = item, []
    return runs + ([(before, None, between)] if between else [])


@dataclass
class Row:
    """A movement as the statement prints it."""
    day: str                                                        # as printed: « 05.01 », « 2026-01-05 »
    amounts: list[tuple[int, int]] = field(default_factory=list)    # (cents, sign): the movement, maybe a running balance
    label: str = ""
    in_column: bool = False                                         # the amount carries its [débit] / [crédit] tag: the line is complete
    glued: bool = False                                             # « FACTURE 12 350,00 »: the thousands may be the end of the label
    at: int = 0                                                     # its line in the text
    shape: str = ""                                                 # what comes before the amount: « DDw » = two dates alone on their lines, then words; « dw » = one line; « dw+ » = the amount is on the next one, after other words
    above: str = ""                                                 # the line just above the date
    under: list[str] = field(default_factory=list)                  # the lines under the amount
    closed: bool = False                                            # a balance or a total comes next
    doubtful: bool = False                                          # above it, a date and words without amount: this date may be the next line of that label


def printed_rows(text: str, unplaced: list[str] | None = None) -> list[Row]:
    """A row starts at a line that begins with a date and runs to the next one: plain extraction may put the label and
    the amounts on their own lines. Balance and total lines are left out. [] when a row cannot be told from its neighbour:
    the date printed after its movement (Wise), the value date printed last, a date of issue above a movement.
    `unplaced` receives what only the balances can clear: an amount outside the rows, a dated line without its amount, a
    second movement under one date (or a subtotal under a name nobody knows)."""
    rows: list[Row] = []
    head: list[str] = []                                            # what is printed above the first row
    unplaced = [] if unplaced is None else unplaced
    under: list[str] = []                                           # text under the amounts of the open row
    total_above, above = False, ""                                  # « Solde final » alone on its line: its amounts are below
    lines = [re.sub(r"[ \t]+", " ", raw).strip(" |*") for raw in text.splitlines()]
    lines = ["" if _PERIOD_LINE.match(line) else line for line in lines]
    padded = any(m and not _UNPADDED.fullmatch(m.group()) for m in map(_ROW_DATE.match, lines))
    for at, line in enumerate(lines):
        if not line or padded and _PAGE.fullmatch(line):
            continue
        start = _ROW_DATE.match(line)
        rest = line[start.end():].lstrip(" |") if start else line
        value_date = _ROW_DATE.match(rest) if start else None
        rest = rest[value_date.end():].lstrip(" |") if value_date else rest
        money = list(_MONEY.finditer(rest))
        if NOT_A_ROW.match(fold(rest)):                             # « 01/01/2026 Solde initial », not « VIR SOLDE F-12 »
            if start and money:
                unplaced.append(line)
            if rows:
                rows[-1].closed = True
            total_above, under = not money, []
            continue
        if _LOST.search(_MONEY.sub("", rest)):
            unplaced.append(line)
        tagged = [m for m in money if m.group(4)]
        money = tagged[-1:] or money                                # on a tagged line, any other amount is part of the label
        words = " ".join((rest[:money[0].start()] if money else rest).replace("|", " ").split())
        if total_above and money and not start and not words:
            continue
        total_above = False
        before = rest[:money[0].start()] if words and money and not money[0].group(1) else "| "
        glued = not before.endswith("| ") and (_value(money[0])[0] >= 100_000 or not _value(money[0])[1] and bool(_HYPHEN.search(before)))
        if start:
            if rest or not rows or rows[-1].amounts or rows[-1].closed:      # else a second date alone on its line, before the amount
                rows.append(Row(start.group(), at=at, above=above, under=(under := [])))
            rows[-1].shape += ("d" if rest else "D") * (2 if value_date else 1)
        above = words or above
        if not rows:
            if tagged and words:
                unplaced.append(line)
                return []
            head.append(line)
            continue
        if not start and (tagged or rows[-1].in_column):
            if money:
                unplaced.append(line)
            if not tagged:                                          # its label was completed when the columns were read
                continue
            rows.append(Row(rows[-1].day, at=at, under=(under := [])))       # a second movement under the same date
        row = rows[-1]
        if words and row.amounts and not start:
            under.append(words)
        elif words:
            row.label, row.shape = f"{row.label} {words}".strip(), row.shape.rstrip("w") + ("w+" if money and not start and row.shape[:1] == "d" else "w")
        row.glued = row.glued or glued and not row.amounts
        for m in money:
            if _DAY_LIKE.fullmatch(m.group(2)) and not (m.group(1) or m.group(3)) and (len(money) > 1 or row.amounts):
                continue
            row.amounts.append(_value(m))
        row.in_column = row.in_column or bool(tagged)
    for r, after in zip(rows, rows[1:]):
        after.doubtful = bool(r.label) and not (r.amounts or r.closed or after.in_column)
    unplaced += [f"{r.day} {r.label}" for r in rows if not r.amounts and (r.label or r.closed)]
    rows = [r for r in rows if r.amounts]
    shapes, plain = [r.shape for r in rows], {r.shape[:1] + r.shape[-1:] for r in rows if not r.in_column}
    if (len(plain) > 1 or len({s for s in shapes if s[:1] == "D"}) > 1 or {"d", "DD"} <= {s.split("w")[0] for s in shapes}
            or any(re.search("wD+w|DDD", s) for s in shapes) or shapes == ["DwD"]):
        unplaced.append(rows[0].day)
        return []
    _complete_labels(rows, head, text)
    return rows


def _letters(line: str) -> str:
    return re.sub(r"[\d\W_]+", "", fold(line))


def _unnumbered(line: str) -> str:
    """A line without its page number, « 2/3 »: the foot of every page, while « FACTURE F-12 » and « FACTURE F-13 » differ."""
    return re.sub(r"\d+ ?(?:/|sur) ?\d+", "", fold(line))


def _complete_labels(rows: list[Row], head: list[str], text: str) -> None:
    """Adds to each label the lines printed under its amount, where the invoice number often is, without the foot of the
    page or the top of the next one: the lines above the first row, printed again."""
    name_first = not any(r.label for r in rows)                     # N26: the name is printed above the date, the details under the amount
    known = {_letters(l) for l in (head[:-1] if name_first else head)} - {""}
    header = "" if name_first or not head else _letters(head[-1])   # printed again inside a page: enough by itself
    pages, inside = [], set()                                       # lines under the last row of each page, under the others
    for r in rows:
        at_top = [i for i, l in enumerate(r.under) if _letters(l) in known]
        if len(at_top) > 1 or at_top and _letters(r.under[at_top[0]]) == header:
            r.under = r.under[:at_top[0]]
        if len(at_top) > 1:
            pages.append(r.under)
        elif r is not rows[-1]:
            inside.update(map(_unnumbered, r.under))
    foot: set[str] = set()
    for one, other in zip(pages, [*pages[1:], [l for l in text.splitlines()[-40:] if l.strip()]]):
        for a, b in zip(map(_unnumbered, reversed(one)), map(_unnumbered, reversed(other))):
            if a != b or a in inside:
                break
            foot.add(a)
    starts = {l.split()[0] for r in rows[:-1] for l in r.under}
    for r, following in zip(rows, [*rows[1:], None]):
        under = r.under[:-1] if name_first and following and r.under[-1:] == [following.above] else r.under
        while under and _unnumbered(under[-1]) in foot:
            under = under[:-1]
        if name_first:
            under = [t for t in under if not _VALUE_DATE.match(t)][:_MAX_TRAILING - 1]
        elif len(under) > (_MAX_ON_PAGE if pages else _MAX_TRAILING) or not (
                pages or following or r.closed and all(t.split()[0] in starts or r.label + t == (r.label + t).upper() for t in under)):
            under = []                                              # small print: nothing tells where the label ends
        r.label = " ".join([r.above if name_first else r.label, *under]).strip()


_PAIRS = {("opening", "closing"), ("opening", ""), ("", "closing"), ("opening", "carried"), ("carried", "closing")}


def printed_spans(rows: list[Row], balances: list[Balance]) -> list[tuple[float, float]]:
    """[(opening, closing)]: one per account, or per series of months whose balances follow each other."""
    runs, spans = balance_runs(rows, balances), []
    if not runs or not all(first and last for first, last, _ in runs):
        ends, pairs = first_and_last(balances, rows), list(zip(balances[::2], balances[1::2]))
        runs = [(*ends, rows)] if ends else []
        if not ends and not rows and len(balances) % 2 == 0 and all((a.kind, b.kind) in _PAIRS for a, b in pairs):       # one pair per account or per page
            runs = [(*pair, []) for pair in pairs]
    for first, last, _ in runs:
        opening, closing = spans[-1] if spans else (None, None)
        if first.cents == closing:
            spans[-1] = (opening, last.cents)
        elif last.cents == opening:                                 # newest first
            spans[-1] = (first.cents, closing)
        else:
            spans.append((first.cents, last.cents))
    return [(a / 100, b / 100) for a, b in spans]


def no_movement(text: str) -> bool:
    """For a text without any row: the same balance at both ends, and no other amount than zero anywhere."""
    ends = printed_balances(text)
    return bool(ends) and ends[0] == ends[1] and {_value(m)[0] for m in _MONEY.finditer(text)} <= {0, _cents(ends[0])}


def _on_row(line, row) -> bool:
    """Same amount and same day as a printed row. A row printed without its year is compared on day and month."""
    if _cents(line.amount) not in {c for c, _ in row.amounts}:
        return False
    if not is_iso_day(line.date):
        return True
    full, short = printed_dates(row.day)
    return line.date in full if full else (int(line.date[5:7]), int(line.date[8:10])) in short


def _what_stays(rows, taken, days, text: str) -> tuple[list[str], list[str]]:
    """The amounts that no line of the answer took, between two rows of a page: movements nobody read, or a running balance
    when it follows the movements somewhere, and then the days where it does not. `taken`: [(line, its row, printed sign)]."""
    page = [n for n, one in enumerate(text.split("\f")) for _ in (one + "\f").splitlines()]
    moved, unsigned = Counter(), not any(sign for *_, sign in taken)
    for line, row, _ in taken:
        moved[id(row)] += round(line.amount * 100)
    stays = [{cents * (sign or 1) for cents, sign in r.amounts if id(r) in moved and (sign or unsigned)} for r in rows]
    pairs = [(a, x, b, y, max(two)) for a, x, b, y, *two in zip(rows, stays, rows[1:], stays[1:], days, days[1:])
             if not a.closed and page[a.at] == page[b.at]]
    follows = [not x.isdisjoint(v - moved[id(b)] for v in y) or not y.isdisjoint(u - moved[id(a)] for u in x) for a, x, b, y, _ in pairs]      # oldest first, newest first
    if any(follows):
        return [], [fr_date(day) for (_, x, _, y, day), ok in zip(pairs, follows) if x and y and not ok]
    return [f"{fr_date(a.day)} {eur(cents / 100)}" for a, x, *_ in pairs for cents in x], []


def _list(items: list[str]) -> str:
    more = len(items) - MAX_LISTED
    return " ; ".join(items[:MAX_LISTED]) + (f" et {more} de plus" if more > 0 else "")


_CURRENCY = re.compile(r"\b(?:releve (?:de compte )?en|devise(?: du compte)? ?:?|currency ?:?) ?(usd|gbp|chf|cad|aud|sek|nok|dkk|pln|jpy|mad)\b")


def _check_bank(doc: Document, text: str, printed: Counter, dates) -> tuple[list[str], list[str]]:
    from .statement_columns import SIDE_WORDS, days_of, with_year     # not above: that module finds the rows with this one
    lines = [l for l in doc.bank.lines if not NOT_A_ROW.match(fold(l.label))]      # a balance the reader kept: the rules drop it too
    unplaced: list[str] = []
    rows, bad = printed_rows(text, unplaced), []
    if not lines and not rows and not unplaced and no_movement(text):
        return [], ["Aucun mouvement sur ce relevé : le solde n'a pas changé."]
    if not lines:
        return ["Aucun mouvement lu sur ce relevé : à vérifier sur l'original."], []
    foreign = _CURRENCY.search(fold(text))
    if foreign:
        bad.append(f"Relevé en {foreign.group(1).upper()} : montants à convertir en euros avant de déclarer.")
    say = lambda l: f"{fr_date(l.date)} {eur(l.amount)}"
    days, period = days_of(text, rows)
    for row, day in zip(rows, days):
        if is_iso_day(day) and not printed_dates(row.day)[0]:              # « 13.12 »: the year comes from the period of the statement
            row.day = day
    left, open_rows, taken = list(lines), [], []

    def take(line, row):                                               # what stays in the row is a running balance, or a second movement of that day
        used = min((a for a in row.amounts if a[0] == _cents(line.amount)), key=lambda a: a[1] * line.amount < 0)
        left.remove(line)
        row.amounts.remove(used)
        taken.append((line, row, used[1]))

    for row in rows:                                                   # each printed row takes one line of the answer
        hit = next((l for l in left if _on_row(l, row)), None)
        if hit is None:
            open_rows.append(row)
        else:
            take(hit, row)
    for l in list(left):                                               # several movements under one printed date
        row = next((r for r in rows if _on_row(l, r)), None)
        if row:
            take(l, row)
    unread = []
    for row in open_rows:                                              # right amount, wrong day: the year of a receipt hangs on it
        moved = next((l for l in left if _cents(l.amount) in {c for c, _ in row.amounts}), None)
        if moved:
            left.remove(moved)
            bad.append(f"Mouvement de {eur(moved.amount)} lu au {fr_date(moved.date)}, imprimé au {fr_date(row.day)} : date à vérifier.")
        else:
            unread.append(f"{fr_date(row.day)} {eur(row.amounts[0][0] / 100)}")
    spans, signs, rest = printed_spans(rows, balance_lines(text)), {sign for *_, sign in taken}, []
    other = 0
    if not spans:
        more, breaks = _what_stays(rows, taken, days, text)
        unread += more
        if breaks:
            bad.append(f"Le solde imprimé après chaque mouvement ne suit pas les mouvements lus ({_list(breaks)}) : ligne oubliée ou sens inversé, à vérifier sur l'original.")
        if 0 in signs and not any(r.in_column for r in rows):          # « 350,00 » and « -20,00 »: only one side carries its sign
            other = -sum(signs)
    against = [say(l) for l, _, sign in taken if (sign or other) * l.amount < 0]
    no_side = [l for l, _, sign in taken if not (sign or other)]
    no_year = [l for l, row, _ in taken if is_iso_day(l.date) and not printed_dates(row.day)[0]]
    glued = [say(l) for l, row, _ in taken if row.glued]
    if not rows:                                                       # no dated row recognised: amounts and dates one by one
        stock = Counter(printed)
        for l in lines:
            stock[_cents(l.amount)] -= 1
        left = [l for l in lines if stock[_cents(l.amount)] < 0 or (is_iso_day(l.date) and not _date_is_printed(l.date, dates))]
        no_year = [l for l in lines if l not in left and is_iso_day(l.date) and l.date not in dates[0] and with_year(f"{l.date[8:]}/{l.date[5:7]}", period) != l.date]
        found = [list(_MONEY.finditer(line)) for line in text.splitlines() if not NOT_A_ROW.match(fold(line))]
        amounts = [m for line in found for m in [m for m in line if m.group(4)] or line if m.group(1) or m.group(3) or not _DAY_LIKE.fullmatch(m.group(2))]
        no_side = [] if any(_value(m)[1] for m in amounts) else lines
        rest = [eur(cents / 100) for cents in (Counter(_value(m)[0] for m in amounts) - Counter(_cents(l.amount) for l in lines)).elements()]
    if against:
        bad.append(f"Sens contraire au signe imprimé ({_list(against)}) : à vérifier sur l'original.")
    if no_year:
        years, many = " et ".join(sorted({l.date[:4] for l in no_year})), "s" if len(no_year) > 1 else ""
        bad.append(f"Année non imprimée sur ce relevé pour {plural(len(no_year), 'mouvement')}, lu{many} en {years} : à vérifier, elle décide de la déclaration.")
    if left:
        bad.append(f"{plural(len(left), 'mouvement')} introuvable{'s' if len(left) > 1 else ''} dans le relevé ({_list([say(l) for l in left])}) : à vérifier sur l'original.")
    if unread:
        bad.append(f"{plural(len(unread), 'ligne')} du relevé non lue{'s' if len(unread) > 1 else ''} ({_list(unread)}) : à vérifier sur l'original.")
    if rest and not spans:
        bad.append(f"Montants de ce relevé absents des mouvements lus ({_list(rest)}) : soldes ou lignes oubliées, à vérifier sur l'original.")
    if glued and not spans:
        bad.append(f"Montant incertain pour {plural(len(glued), 'mouvement')} ({_list(glued)}) : il touche le dernier nombre de son libellé. À vérifier sur l'original.")
    if no_side and not spans and any(words.search(fold(text)) for words in SIDE_WORDS):         # two columns that nobody could place: the reader took the side from the label
        bad.append(f"Sens non confirmé pour {plural(len(no_side), 'mouvement')}, dont {eur(sum(l.amount for l in no_side if l.amount > 0))} d'encaissements : ni signe, "
                   "ni colonne Débit ou Crédit reconnue, ni solde sur ce relevé. À vérifier sur l'original.")
    good = [] if bad or not rows else [f"{plural(len(lines), 'mouvement')} retrouvé{'s' if len(lines) > 1 else ''} sur le relevé, aucune ligne oubliée."]
    if spans:
        gap = round(sum(b - a for a, b in spans) - sum(l.amount for l in lines), 2)
        said = _list([f"{_signed(a)} au départ, {_signed(b)} à l'arrivée" for a, b in spans])
        if abs(gap) < CENT:
            good.append(f"Solde recalculé : {said}, comme sur le relevé.")
        else:
            bad.append(f"Le solde ne se recalcule pas : {said}, écart de {eur(gap)} "
                       "avec les mouvements lus. Une ligne manque ou a été mal lue : à vérifier sur l'original.")
    return bad, good


def _signed(x: float) -> str:
    return ("-" if x < 0 else "") + eur(x)


def _check_urssaf(doc: Document, text: str, printed: Counter, dates) -> tuple[list[str], list[str]]:
    qs = doc.urssaf.quarters
    if not qs:
        return ["Aucune période lue sur ce document URSSAF : à vérifier sur l'original."], []
    unknown = [q for q in qs if q.amount and _cents(q.amount) not in printed]
    if not unknown:
        return [], ["Montants retrouvés dans le document."]
    listed = " ; ".join(f"{q.quarter} {eur(q.amount)}" for q in unknown[:MAX_LISTED])
    return [f"{plural(len(unknown), 'montant')} URSSAF introuvable{'s' if len(unknown) > 1 else ''} dans le document ({listed}) : à vérifier sur l'original."], []


def check(doc: Document, text: str) -> Document:
    """Compare `doc` with the text it was read from. Adds to doc.notes and doc.verified; returns the same document."""
    if not text.strip():
        return doc
    checker = (_check_invoice if doc.invoice and doc.doc_type in ("invoice", "credit_note") else
               _check_bank if doc.bank and doc.doc_type == "bank_statement" else
               _check_urssaf if doc.urssaf and doc.doc_type == "urssaf_recap" else None)
    if checker is None:
        return doc
    bad, good = checker(doc, text, printed_amounts(text), printed_dates(text))
    doc.notes.extend(bad)
    doc.verified.extend(good)
    if bad:
        doc.confidence = min(doc.confidence, LOW_CONFIDENCE)
    return doc
