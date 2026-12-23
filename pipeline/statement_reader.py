"""Bank statements read by code alone, when the document itself proves the reading. No model, no network.

Two proofs are accepted:
- columns: every movement was printed under Débit or Crédit (statement_columns.py wrote the side next to it);
- running balance: each printed balance is the previous one plus or minus the movement, from the first row to the last.
When the opening and closing balances are printed they must agree as well. One row in doubt and read() returns None: the
statement goes to the model, and checks.py says what could not be confirmed. Tests: pipeline/test_statement_reader.py.
"""
from __future__ import annotations
import re
from collections import Counter
from .checks import Row, printed_balances, printed_rows
from .dates import parse_date
from .schema import BankLine, BankStatement, Document, Issuer

_HOLDER = re.compile(r"^(?:.*\btitulaire(?: du compte)? ?: ?|(?=(?:M|MR|MME|MLLE|MONSIEUR|MADAME)\.? ))([^|·:\d]{4,80}?)(?: [·|].*)?$", re.M | re.I)


def _by_columns(rows: list[Row], text: str) -> list[int] | None:
    """Signed cents of each row when all of them carry a [débit] / [crédit] tag."""
    if text.count(" EUR [") != len(rows) or any(len(r.amounts) != 1 or not r.amounts[0][1] for r in rows):
        return None
    return [cents * sign for r in rows for cents, sign in r.amounts]


def _by_running_balance(rows: list[Row], opening: int | None) -> list[int] | None:
    """Signed cents of each row when « balance = previous balance ± movement » holds on every row, oldest or newest first."""
    if len(rows) < 2 or any(len(r.amounts) != 2 for r in rows):
        return None
    for at in (0, 1):                                               # the movement is printed before or after the balance
        for step in (1, -1):
            ordered, out = rows[::step], []
            before = opening
            for r in ordered:
                (cents, sign), (balance, minus) = r.amounts[at], r.amounts[1 - at]
                balance = -balance if minus < 0 else balance
                if before is None:                                  # nothing printed before the first row: its own sign decides
                    move = cents * sign if sign else None
                else:
                    move = balance - before
                    move = move if abs(move) == cents and (not sign or move * sign >= 0) else None
                if move is None:
                    break
                out.append(move)
                before = balance
            if len(out) == len(rows):
                return out[::step]
    return None


def read(text: str, name: str) -> Document | None:
    """The statement, or None as soon as something is not certain."""
    rows = printed_rows(text)
    days = [parse_date(r.day) for r in rows]
    if not rows or not all(days) or not all(r.label for r in rows):
        return None
    balances = printed_balances(text)
    moves, how = _by_columns(rows, text), "directement dans ses colonnes Débit et Crédit"
    if moves is None:
        moves, how = _by_running_balance(rows, round(balances[0] * 100) if balances else None), "ligne par ligne avec son solde progressif"
    if moves is None or (balances and round((balances[1] - balances[0]) * 100) != sum(moves)):
        return None
    lines = [BankLine(day, r.label[:300], cents / 100) for day, r, cents in zip(days, rows, moves)]
    holder = _HOLDER.search(text[:text.index(rows[0].day)])
    return Document(file=name, doc_type="bank_statement", confidence=1.0,
                    issuer=Issuer(name=holder.group(1).strip() if holder else ""),
                    bank=BankStatement(int(Counter(d[:4] for d in days).most_common(1)[0][0]), lines),
                    verified=[f"Relevé lu {how}, sans IA."])
