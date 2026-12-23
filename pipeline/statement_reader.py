"""Bank statements read by code alone, when the document itself proves the reading. No model, no network.

What settles the direction of each movement, in order:
- its column: every movement was printed under Débit or Crédit (statement_columns.py wrote the side next to it);
- its own mark: « -12,00 », « 12,00 CR »;
- the balances: opening + movements = closing decides the few that carry nothing;
- a running balance: each printed balance is the previous one plus or minus the movement, from the first row to the last.
When the opening and closing balances are printed they must agree in every case. One row in doubt and read() returns
None: the statement goes to the model, and checks.py says what could not be confirmed. Tests: pipeline/test_statement_reader.py.
"""
from __future__ import annotations
import re
from collections import Counter
from itertools import product
from .checks import Row, printed_balances, printed_rows
from .dates import fold, is_iso_day
from .schema import BankLine, BankStatement, Document, Issuer
from .statement_columns import period_of, with_year

MAX_UNMARKED = 10             # movements whose side the balances alone may settle: 1024 combinations, one must fit
_STATEMENT = re.compile(r"\b(?:releves?|extrait de compte|solde|iban|debit|statement)\b")
_HOLDER = re.compile(r"^(?:.*\btitulaire(?: du compte)? ?: ?|(?=(?:M|MR|MME|MLLE|MONSIEUR|MADAME)\.? ))([^|·:\d]{4,80}?)(?: [·|].*)?$", re.M | re.I)


def _by_mark(rows: list[Row], change: int | None) -> tuple[list[int], str] | None:
    """Signed cents when each row prints one amount. `change` = closing - opening, None when the balances are not printed."""
    if any(len(r.amounts) != 1 for r in rows):
        return None
    moves, how = [r.amounts[0][0] * r.amounts[0][1] for r in rows], "directement dans ses colonnes Débit et Crédit"
    if not all(r.in_column for r in rows):
        how = "ligne par ligne, sens confirmé par les soldes" if change is not None else "ligne par ligne avec le signe imprimé"
    bare = [i for i, m in enumerate(moves) if not m]
    if not bare:
        settled = change in (None, sum(moves))
        return (moves, how) if settled and (change is not None or all(r.in_column for r in rows) or min(moves) < 0 < max(moves)) else None
    if change is None:
        return None
    for i in bare:                                                  # « 937,50 » and « -71,76 »: only the debits carry a sign
        moves[i] = rows[i].amounts[0][0]
    if sum(moves) == change and (len(bare) == 1 or any(m < 0 for m in moves)):
        return moves, how
    if len(bare) > MAX_UNMARKED:
        return None
    rest = change - sum(m for i, m in enumerate(moves) if i not in bare)
    fits = {signs for signs in product((1, -1), repeat=len(bare)) if sum(s * moves[i] for s, i in zip(signs, bare)) == rest}
    if len({tuple(s * moves[i] for s, i in zip(signs, bare)) for signs in fits}) != 1:
        return None
    for s, i in zip(fits.pop(), bare):
        moves[i] *= s
    return moves, how


def _by_running_balance(rows: list[Row], opening: int | None) -> tuple[list[int], str] | None:
    """Signed cents when « balance = previous balance ± movement » holds on every row, oldest or newest first."""
    if len(rows) < 2 or any(len(r.amounts) != 2 for r in rows):
        return None
    for at, step in product((0, 1), (1, -1)):                       # the movement printed before or after the balance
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


def read(text: str, name: str) -> Document | None:
    """The statement, or None as soon as something is not certain."""
    unplaced: list[str] = []
    rows = printed_rows(text, unplaced)
    if not rows or not all(r.label for r in rows) or not _STATEMENT.search(fold(text)):
        return None
    period = period_of(text)
    days = [with_year(r.day, period) for r in rows]
    if not all(is_iso_day(d) for d in days):
        return None
    balances = printed_balances(text)
    change = round((balances[1] - balances[0]) * 100) if balances else None
    found = _by_mark(rows, change) or _by_running_balance(rows, round(balances[0] * 100) if balances else None)
    if not found or change not in (None, sum(found[0])):
        return None
    if change is None and unplaced:                                 # an amount outside the rows, and no balance to say it does not matter
        return None
    lines = [BankLine(day, r.label[:300], cents / 100) for day, r, cents in zip(days, rows, found[0])]
    holder = _HOLDER.search(text[:text.index(rows[0].day)])
    return Document(file=name, doc_type="bank_statement", confidence=1.0,
                    issuer=Issuer(name=holder.group(1).strip() if holder else ""),
                    bank=BankStatement(int(Counter(d[:4] for d in days).most_common(1)[0][0]), lines),
                    verified=[f"Relevé lu {found[1]}, sans IA."])
