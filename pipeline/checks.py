"""Checks on what the reader returned, against the text it was given. No model here.

A language model can misread a digit, invent a total or skip a line, and the answer looks the same either way.
Three things can be verified without trusting it:
- every amount, date and invoice number it returns is printed in the document;
- an invoice adds up: lines = total HT, total HT + TVA = total TTC;
- a statement is complete and adds up: each dated row is in the answer, opening balance + movements = closing balance.

What does not hold becomes a sentence in Document.notes and lowers the confidence; what holds is said in
Document.verified. Nothing is corrected here: the user is told which figure to compare with the original.
Matching is generous on purpose (a number counts under each of its plausible readings), so that a warning
means « this figure is not in your document » and not « this figure is written in an unusual way ».
"""
from __future__ import annotations
import re
from collections import Counter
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


# « Ancien solde », « Solde initial », « Solde au 01/01/2026 », « SOLDE CREDITEUR AU 12.12.2025 », « Nouveau solde », « Solde final »
_OPENING = re.compile(r"\b(?:ancien solde|solde (?:initial|precedent|anterieur|reporte|d.ouverture|de depart|en debut|debut)|opening balance)")
_CLOSING = re.compile(r"\b(?:nouveau solde|solde (?:final|de cloture|de fin|en fin|fin)|closing balance)")
_DATED = re.compile(r"\bsolde (?:(crediteur|debiteur) )?(?:au|en date du|du) (\d{1,2}[/.\-]\d{1,2}[/.\-](?:\d{4}|\d{2})|\d{1,2}(?:er)? [a-z]+\.? \d{4})")
_BALANCE_AMOUNT = re.compile(r"([-−+] ?)?(\d{1,3}(?:[ \u00a0\u202f.]\d{3})+|\d+)[.,](\d{2})(?!\d)")


def _balance_on(rest: str, below: str, label: str) -> float | None:
    """The one amount printed after a balance label, or alone on the next line. Two amounts: not decidable, None."""
    found = list(_BALANCE_AMOUNT.finditer(rest))
    if not found and not re.search(r"\d", rest):
        found = list(_BALANCE_AMOUNT.finditer(below)) if _BALANCE_AMOUNT.fullmatch(re.sub(r" ?(?:€|eur)$", "", below.strip())) else []
    if len(found) != 1:
        return None
    m = found[0]
    value = int(re.sub(r"\D", "", m.group(2))) + int(m.group(3)) / 100
    return -value if "debiteur" in label or (m.group(1) or "+")[0] in "-−" else value


def printed_balances(text: str) -> tuple[float, float] | None:
    """(opening, closing) balance of a statement when each can be read without doubt, else None."""
    lines = [fold(l) for l in text.splitlines()]
    opening, closing, dated = [], [], {}
    for i, l in enumerate(lines):
        below = lines[i + 1] if i + 1 < len(lines) else ""
        m = _DATED.search(l)
        if m:
            day = parse_date(re.sub(r"[.\-]", "/", m.group(2)) if m.group(2)[0].isdigit() and " " not in m.group(2) else m.group(2))
            value = _balance_on(l[m.end():], below, l)
            if day and value is not None:
                dated.setdefault(day, set()).add(round(value, 2))
            continue
        for pattern, bucket in ((_OPENING, opening), (_CLOSING, closing)):
            m = pattern.search(l)
            if m:
                value = _balance_on(l[m.end():], below, l)
                if value is not None:
                    bucket.append(round(value, 2))
    if len(dated) >= 2 and all(len(v) == 1 for v in dated.values()):
        days = sorted(dated)
        return next(iter(dated[days[0]])), next(iter(dated[days[-1]]))
    if len(set(opening)) == 1 and len(set(closing)) == 1:
        return opening[0], closing[0]
    return None


_ROW_DATE = re.compile(r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.\-]\d{1,2}(?:[/.\-](?:\d{4}|\d{2}))?|\d{1,2}(?:er)? [^\W\d_]{3,9}\.?(?: \d{4})?)(?![\d,])")
_MONEY = re.compile(r"(?<![\d.,/\-])([-−+] ?)?((?:\d{1,3}(?:[ \u00a0\u202f.,'’]\d{3})+|\d+)[.,]\d{2})(?![\d/]|[.,]\d)"
                    r"(?: ?(€|EUR\b))?(?: \[(débit|crédit)\]| ?(CR|DB|DT)\b| ?([-−+])(?=\s*$))?")
# « TOTAL DES OPERATIONS » but not a card payment at « TOTAL ACCESS », « Page 2/3 » but not a client called « PAGE BLANCHE »
_NOT_A_ROW = re.compile(r"[\s|]*(?:(?:(?:ancien|nouveau) solde|solde|(?:sous-)?totaux|(?:sous-)?total(?! (?:energies?|access|station|direct))|report|balance)\b|page ?\d|.*\bcapital (?:de|variable)\b)")
_PERIOD_LINE = re.compile(_ROW_DATE.pattern + r" ?(?:au|jusqu'au|jusqu’au|à|to|-|–|→) ?" + _ROW_DATE.pattern)
_VALUE_DATE = re.compile(r"(?:date de )?valeur\b", re.I)
_DAY_LIKE = re.compile(r"(?:0[1-9]|[12]\d|3[01])\.(?:0[1-9]|1[0-2])")          # « 11.01 » next to an amount is a value date
_MAX_TRAILING = 3             # label lines printed under the amount; more than that is the foot of a page


@dataclass
class Row:
    """A movement as the statement prints it."""
    day: str                                                        # as printed: « 05.01 », « 2026-01-05 »
    amounts: list[tuple[int, int]] = field(default_factory=list)    # (cents, sign): the movement, maybe a running balance. sign: -1, +1, 0 = none printed
    label: str = ""
    in_column: bool = False                                         # the amount carries its [débit] / [crédit] tag: the line is complete


def printed_rows(text: str, unplaced: list[str] | None = None) -> list[Row]:
    """A row starts at a line that begins with a date and runs to the next one: plain extraction may put the label and
    the amounts on their own lines. Balance and total lines are left out. [] when the dates come after their movement
    (Wise), where a row cannot be told from its neighbour. `unplaced` receives the lines with an amount that belong to
    no row: the small print of a statement, or a movement nobody could date."""
    rows: list[Row] = []
    trailing: list[str] = []                                        # text under the amounts of the open row
    names: list[tuple[str, list[str]]] = []                         # [(line just above the date, text under the amounts)] per row
    total_above, above = False, ""                                  # « Solde final » alone on its line: its amounts are below
    for raw in text.splitlines():
        line = raw.strip(" |*\t")
        if not line:
            continue
        start = _ROW_DATE.match(line)
        rest = line[start.end():].lstrip(" |") if start else line
        value_date = _ROW_DATE.match(rest) if start else None
        rest = rest[value_date.end():].lstrip(" |") if value_date else rest
        if _PERIOD_LINE.match(line):
            continue
        if start:
            if not rest and rows and not rows[-1].amounts:
                continue                                            # a value date alone on its line
            names.append((above, trailing := []))
            rows.append(Row(start.group()))
        money = list(_MONEY.finditer(rest))
        if _NOT_A_ROW.match(fold(rest)):                            # « 01/01/2026 Solde initial », not « VIR SOLDE F-12 »
            total_above = not money
            continue
        words = " ".join((rest[:money[0].start()] if money else rest).replace("|", " ").split())
        if total_above and money and not start and not words:
            continue
        total_above = False
        above = words or above
        tagged = any(m.group(4) for m in money)
        if not rows:
            if tagged and words:
                return []
            continue
        if not start and rows[-1].in_column:
            if not tagged:                                          # its label was completed when the columns were read
                if money and unplaced is not None:
                    unplaced.append(line)
                continue
            names.append(("", trailing := []))
            rows.append(Row(rows[-1].day))                          # a second movement under the same date
        row = rows[-1]
        if row.amounts and not start:
            trailing.append(words)
        elif words:
            row.label = f"{row.label} {words}".strip()
        for m in money:
            if _DAY_LIKE.fullmatch(m.group(2)) and not (m.group(1) or m.group(3)) and (len(money) > 1 or row.amounts):
                continue
            mark = m.group(4) or m.group(5) or m.group(6) or (m.group(1) or "").strip()
            sign = -1 if mark in ("débit", "DB", "DT", "-", "−") else 1 if mark else 0
            row.amounts.append((int(re.sub(r"\D", "", m.group(2))), sign))
        row.in_column = row.in_column or tagged
    name_first = rows and not any(r.label for r in rows)            # N26: the name is printed above the date, the details under the amount
    for i, (row, (name, under)) in enumerate(zip(rows, names)):
        last = i == len(rows) - 1
        if name_first:
            under = [t for t in (under if last else under[:-1]) if not _VALUE_DATE.match(t)]
        if len(under) <= _MAX_TRAILING and not last or name_first:
            row.label = " ".join([name if name_first else row.label, *under[:_MAX_TRAILING - 1 if name_first else None]]).strip()
    return [r for r in rows if r.amounts]


def _on_row(line, row) -> bool:
    """Same amount and same day as a printed row. A row printed without its year is compared on day and month."""
    if _cents(line.amount) not in {c for c, _ in row.amounts}:
        return False
    if not is_iso_day(line.date):
        return True
    full, short = printed_dates(row.day)
    return line.date in full if full else (int(line.date[5:7]), int(line.date[8:10])) in short


def _list(items: list[str]) -> str:
    more = len(items) - MAX_LISTED
    return " ; ".join(items[:MAX_LISTED]) + (f" et {more} de plus" if more > 0 else "")


_CURRENCY = re.compile(r"\b(?:releve (?:de compte )?en|devise(?: du compte)? ?:?|currency ?:?) ?(usd|gbp|chf|cad|aud|sek|nok|dkk|pln|jpy|mad)\b")


def _check_bank(doc: Document, text: str, printed: Counter, dates) -> tuple[list[str], list[str]]:
    lines = [l for l in doc.bank.lines if not _NOT_A_ROW.match(fold(l.label))]      # a balance the reader kept: the rules drop it too
    if not lines:
        return ["Aucun mouvement lu sur ce relevé : à vérifier sur l'original."], []
    rows, bad = printed_rows(text), []
    foreign = _CURRENCY.search(fold(text))
    if foreign:
        bad.append(f"Relevé en {foreign.group(1).upper()} : montants à convertir en euros avant de déclarer.")
    say = lambda l: f"{fr_date(l.date)} {eur(l.amount)}"
    left, open_rows = list(lines), []
    for row in rows:                                                   # each printed row takes one line of the answer
        hit = next((l for l in left if _on_row(l, row)), None)
        if hit is None:
            open_rows.append(row)
            continue
        left.remove(hit)
        used = next(a for a in row.amounts if a[0] == _cents(hit.amount))
        row.amounts.remove(used)                                            # what stays is a running balance, or a second movement of that day
        if used[1] and (hit.amount > 0) != (used[1] > 0):
            bad.append(f"Sens contraire au signe imprimé ({say(hit)}) : à vérifier sur l'original.")
    for l in list(left):                                               # several movements under one printed date
        row = next((r for r in rows if _on_row(l, r)), None)
        if row:
            left.remove(l)
            row.amounts.remove(next(a for a in row.amounts if a[0] == _cents(l.amount)))
    unread = []
    for row in open_rows:                                              # right amount, wrong day: the year of a receipt hangs on it
        moved = next((l for l in left if _cents(l.amount) in {c for c, _ in row.amounts}), None)
        if moved:
            left.remove(moved)
            bad.append(f"Mouvement de {eur(moved.amount)} lu au {fr_date(moved.date)}, imprimé au {fr_date(row.day)} : date à vérifier.")
        else:
            unread.append(f"{fr_date(row.day)} {eur(row.amounts[0][0] / 100)}")
    if not rows:                                                       # no dated row recognised: amounts and dates one by one
        stock = Counter(printed)
        for l in lines:
            stock[_cents(l.amount)] -= 1
        left = [l for l in lines if stock[_cents(l.amount)] < 0 or (is_iso_day(l.date) and not _date_is_printed(l.date, dates))]
    if left:
        bad.append(f"{plural(len(left), 'mouvement')} introuvable{'s' if len(left) > 1 else ''} dans le relevé ({_list([say(l) for l in left])}) : à vérifier sur l'original.")
    if unread:
        bad.append(f"{plural(len(unread), 'ligne')} du relevé non lue{'s' if len(unread) > 1 else ''} ({_list(unread)}) : à vérifier sur l'original.")
    good = [] if bad or not rows else [f"{plural(len(lines), 'mouvement')} retrouvé{'s' if len(lines) > 1 else ''} sur le relevé, aucune ligne oubliée."]
    balances = printed_balances(text)
    if balances:
        opening, closing = balances
        gap = round(closing - opening - sum(l.amount for l in lines), 2)
        if abs(gap) < CENT:
            good.append(f"Solde recalculé : {_signed(opening)} au départ, {_signed(closing)} à l'arrivée, comme sur le relevé.")
        else:
            bad.append(f"Le solde ne se recalcule pas : {_signed(opening)} au départ, {_signed(closing)} à l'arrivée, écart de {eur(gap)} "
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
