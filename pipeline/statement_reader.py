"""Bank statements read by code alone, when the document itself proves the reading. No model, no network.

What settles the direction of each movement, in order:
- its column: every movement was printed under Débit or Crédit (statement_columns.py wrote the side next to it);
- its own mark: « -12,00 », « 12,00 CR »;
- the balances: opening + movements = closing decides the few that carry nothing;
- a running balance: each printed balance is the previous one plus or minus the movement, from the first row to the last.
When balances are printed they must agree in every case: between two of them when the PDF holds several months, several
accounts or a balance carried from page to page, else from the first to the last. One row in doubt and read() returns
None: the statement goes to the model, and checks.py says what could not be confirmed.
Tests: pipeline/test_statement_reader.py, and pipeline/test_bank_layouts.py for the way banks lay out their pages.
"""
from __future__ import annotations
import re
from collections import Counter
from dataclasses import replace
from datetime import date
from itertools import product
from .checks import Balance, Row, balance_lines, balance_runs, first_and_last, no_movement, printed_rows
from .dates import fold, is_iso_day
from .schema import BankLine, BankStatement, Document, Issuer
from .statement_columns import SLACK, days_of

MAX_UNMARKED = 10             # movements whose side the balances alone may settle: 1024 combinations, one must fit
_CONFIRMED = "ligne par ligne, sens confirmé par les soldes"
_STATEMENT = re.compile(r"\b(?:releves?|extrait de compte|solde|iban|debit|statement)\b")
_HOLDER = re.compile(r"titulaires?(?: du compte)? ?:", re.I)
_CIVILITY = re.compile(r"(?:m|mr|mme|mlle|monsieur|madame)\.? ", re.I)
_NAME = re.compile(r"[^\d|:]{4,80}")
_STAFF = re.compile(r"conseill|interlocut|gestionnaire|direct|contact|charge")
_NOT_A_NAME = re.compile(r"\b(?:comptes?|releves?|extrait|virements?|banque|credit|caisse|agence|livret|carte|epargne|page|operations?)\b")
_BESIDE_A_NAME = frozenset("m mr mme mlle monsieur madame ou et ei eirl".split())


def _by_mark(rows: list[Row], changes: list[int]) -> tuple[list[int], str] | None:
    """Signed cents when each row prints one amount. `changes` = closing - opening, one value for each sign the balances
    may have; [] when they are not printed."""
    if any(len(r.amounts) != 1 or r.glued and not changes for r in rows):
        return None
    moves, how = [r.amounts[0][0] * r.amounts[0][1] for r in rows], "directement dans ses colonnes Débit et Crédit"
    if not all(r.in_column for r in rows):
        how = _CONFIRMED if changes else "ligne par ligne avec le signe imprimé"
    bare = [i for i, m in enumerate(moves) if not m]
    if not bare:                                                    # tags and signs mixed: the one without its tag may be a reversal, only the balances tell
        columns = {r.in_column for r in rows}
        settled = sum(moves) == changes[0] if changes else columns == {True} or columns == {False} and min(moves) < 0 < max(moves)
        return (moves, how) if settled else None
    for i in bare:                                                  # « 937,50 » and « -71,76 »: only the debits carry a sign
        moves[i] = rows[i].amounts[0][0]
    if [sum(moves)] == changes and (len(bare) == 1 or any(m < 0 for m in moves)):
        return moves, how
    if len(bare) > MAX_UNMARKED:
        return None
    marked = sum(m for i, m in enumerate(moves) if i not in bare)
    fits = {signed for signs in product((1, -1), repeat=len(bare))
            if marked + sum(signed := tuple(s * moves[i] for s, i in zip(signs, bare))) in changes}
    if len(fits) != 1:
        return None
    for i, m in zip(bare, fits.pop()):
        moves[i] = m
    return moves, how


def _by_running_balance(rows: list[Row], opening: int | None) -> tuple[list[int], str] | None:
    """Signed cents when « balance = previous balance ± movement » holds on every row, in the order of their days."""
    if len(rows) < 2 or any(len(r.amounts) != 2 for r in rows):
        return None
    steps = [1] * (rows[0].day <= rows[-1].day) + [-1] * (rows[-1].day <= rows[0].day)
    for at, step in product((0,) if opening is None else (0, 1), steps):         # the balance printed before its movement: too easy to believe without the opening one
        before, out = opening, []
        for r in rows[::step]:
            (cents, sign), (balance, minus) = r.amounts[at], r.amounts[1 - at]
            balance = -balance if minus < 0 else balance
            if before is None:                                      # nothing printed before the first row: its own sign decides
                move = cents * sign or None
            else:
                move = balance - before if abs(balance - before) == cents and (balance - before) * sign >= 0 else None
            if move is None:
                break
            out.append(move)
            before = balance
        if len(out) == len(rows):
            return out[::step], "ligne par ligne avec son solde progressif"
    return None


def _changes(first: Balance | None, last: Balance | None) -> list[int]:
    """Closing - opening, one value for each sign the two balances may have; [] when one of them is not printed."""
    if not first or not last:
        return []
    signs = [(1,) if b.signed else (1, -1) for b in (first, last)]
    return list(dict.fromkeys(z * last.cents - a * first.cents for a, z in product(*signs)))


def _settle(rows: list[Row], first: Balance | None = None, last: Balance | None = None) -> tuple[list[int], str] | None:
    """(signed cents of the rows between two balances, how); without balances, when each row says enough by itself."""
    changes = _changes(first, last)
    found = _by_mark(rows, changes) or _by_running_balance(rows, first.cents if first else None)
    return found if found and (not changes or sum(found[0]) in changes) else None


def _prove(rows: list[Row], balances: list[Balance], unplaced: list[str]) -> tuple[list[int], str, bool] | None:
    """(signed cents in the order of the rows, how, whether the opening or the closing balance is missing). Where balances
    are printed they agree. Rows that they do not all cover say enough by themselves, in one account, with nothing left in
    `unplaced`."""
    runs, ends = balance_runs(rows, balances), first_and_last(balances, rows)
    if runs and all(first and last for first, last, _ in runs):
        settled = [_settle(between, first, last) for first, last, between in runs]
        if all(settled):
            hows = {how for _, how in settled}
            cut = runs[0][0].kind in ("carried", "closing") or runs[-1][1].kind in ("carried", "opening")
            return [cents for moves, _ in settled for cents in moves], hows.pop() if len(hows) == 1 else _CONFIRMED, cut
    elif runs and not ends and not unplaced and all(a[1] and b[0] and a[1].cents == b[0].cents for a, b in zip(runs, runs[1:])):
        found = _settle(rows)
        move = dict(zip(map(id, rows), found[0])) if found else {}
        if found and all(sum(move[id(r)] for r in between) in _changes(first, last) for first, last, between in runs if first and last):
            return *found, bool(balances)
    found = _settle(rows, *ends) if ends else None
    return (*found, False) if found else None


def _holder(head: str, labels: list[str]) -> str:
    """The account holder's name as printed above the movements: after « Titulaire », else alone in its place when a transfer repeats it
    whole (« VIR DE CAMILLE EXEMPLE »), else after « MME » unless it is somebody who works for the bank. "" when two names are possible."""
    cells = [c.strip() for c in re.split(r"\n| {2,}| [|·] | - ", head) if c.strip()]
    words = [re.findall(r"[^\W\d_]+", fold(l)) for l in labels if fold(l).startswith("vir")]
    repeated = {frozenset(w[i:i + n]) for w in words for n in range(2, 6) for i in range(len(w) - n + 1)}
    found: list[dict] = [{}, {}, {}]                                # from the surest to the least sure: {words of the name: the name}
    for before, cell in zip(["", *cells], cells):
        title = _HOLDER.search(cell)
        name = cell[title.end():].strip() if title else cell
        person = frozenset(re.findall(r"[^\W\d_]+", fold(name))) - _BESIDE_A_NAME
        if not _NAME.fullmatch(name) or len(person) < 2 or _NOT_A_NAME.search(fold(name)):
            continue
        if title or before.endswith(":") and _HOLDER.search(before):
            found[0][person] = name
        elif person in repeated:
            found[1][person] = name
        elif _CIVILITY.match(name) and not _STAFF.search(fold(f"{before} {cell}")):
            found[2][person] = name
    names = next(filter(None, found), {})
    return next(iter(names.values())) if len(names) == 1 else ""


def read(text: str, name: str) -> Document | None:
    """The statement, or None as soon as something is not certain."""
    if not _STATEMENT.search(fold(text)):
        return None
    unplaced: list[str] = []
    rows, balances = printed_rows(text, unplaced), balance_lines(text, unplaced)
    days, period = days_of(text, rows)
    if not rows and not unplaced and any(period) and no_movement(text):
        return Document(file=name, doc_type="bank_statement", bank=BankStatement((period[1] or period[0]).year, []), verified=["Relevé lu directement, sans IA."])
    if not rows or not all(r.label and not r.doubtful for r in rows) or not all(is_iso_day(d) for d in days):
        return None
    rows = [replace(r, day=d) for r, d in zip(rows, days)]
    dated = [date.fromisoformat(b.day) for b in balances if b.day]
    if len(set(dated)) > 1 and not all(min(dated) - SLACK <= date.fromisoformat(d) <= max(dated) + SLACK for d in days):
        return None                                                 # a year that the dates of the balances contradict
    if any(sign < 0 for r in rows if not r.in_column for _, sign in r.amounts):
        balances = [replace(b, signed=True) for b in balances]      # minus signs are printed here: a balance without one is positive
    found = _prove(rows, balances, unplaced)
    if not found:
        return None
    moves, how, cut = found
    return Document(file=name, doc_type="bank_statement", confidence=1.0,
                    issuer=Issuer(name=_holder("\n".join(text.splitlines()[:rows[0].at]), [r.label for r in rows])),
                    bank=BankStatement(int(Counter(d[:4] for d in days).most_common(1)[0][0]),
                                       [BankLine(day, r.label[:300], cents / 100) for day, r, cents in zip(days, rows, moves)]),
                    notes=["Solde de départ ou d'arrivée introuvable sur ce relevé : vérifiez qu'il ne manque pas une page."] if cut else [],
                    verified=[f"Relevé lu {how}, sans IA."])
