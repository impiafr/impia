"""French wording shared by everything the user reads: amounts, dates, plurals."""
from __future__ import annotations
import re


def eur(x: float) -> str:
    """1234.5 -> « 1 234,50 € » (thousands and decimal marks as impots.gouv and the banks print them)."""
    return f"{abs(x):,.2f}".replace(",", " ").replace(".", ",") + " €"


def eur_signed(x: float) -> str:
    return ("+" if x >= 0 else "-") + eur(x)


def fr_date(s: str) -> str:
    """ISO 2026-08-30 -> 30/08/2026; anything else is shown as the document wrote it."""
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s or "")
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else (s or "date non lue")


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n > 1 else ''}"
