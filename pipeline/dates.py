"""One date parser for every reader: bank exports, invoice text, the model's answers.

parse_date returns ISO 'YYYY-MM-DD' or None when the text is not a date. The rules only ever compare ISO
strings; whatever cannot be read stays raw and is reported as « date non reconnue » instead of becoming
« hors année » by accident.
"""
from __future__ import annotations
import re, unicodedata
from datetime import date, datetime

TIME_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M")
ISO_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]|$)")
ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LOOSE_ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")                 # 2026-3-5, as a small model sometimes writes it
NUMERIC_DATE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")
TEXT_DATE = re.compile(r"^(\d{1,2})(?:er)?\s+([a-z]+)\.?\s+(\d{4})$")
FR_MONTHS = (("janv", 1), ("jan", 1), ("fev", 2), ("mars", 3), ("mar", 3), ("avr", 4), ("mai", 5), ("juin", 6), ("juil", 7),
             ("aou", 8), ("sep", 9), ("oct", 10), ("nov", 11), ("dec", 12))


def fold(s: str) -> str:
    """lowercase, accents stripped, spaces squeezed."""
    s = unicodedata.normalize("NFKD", (s or "").strip().strip('"'))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", s)


def is_iso_day(s: str) -> bool:
    """'2026-02-28', a day of the calendar: '2026-02-31' has the shape of one and was counted."""
    try:
        return bool(ISO_DAY.match(s or "") and date.fromisoformat(s))
    except ValueError:
        return False


def parse_date(s: str, month_first: bool = False) -> str | None:
    """'15/03/2026', '15 mars 2026', '1er janv. 2026', '2026-03-15T10:00:00', '2026-3-5' -> '2026-03-15' ; else None."""
    s = (s or "").strip().strip('"')
    if ISO_PREFIX.match(s):
        s = s[:10]
    m = LOOSE_ISO.match(s)
    if m:
        y, month, day = (int(x) for x in m.groups())
        try:
            return datetime(y, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return None
    m = NUMERIC_DATE.match(s)
    if m:
        a, b, y = (int(x) for x in m.groups())
        day, month = (b, a) if month_first else (a, b)
        try:
            return datetime(y, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return None
    m = TEXT_DATE.match(fold(s))
    if m:
        day, word, y = int(m.group(1)), m.group(2), int(m.group(3))
        for prefix, month in FR_MONTHS:
            if word.startswith(prefix):
                try:
                    return datetime(y, month, day).strftime("%Y-%m-%d")
                except ValueError:
                    return None
        return None
    for f in TIME_FORMATS:
        try:
            return datetime.strptime(s[:19], f).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None
