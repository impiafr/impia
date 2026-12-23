"""What leaves the server is only what the reader model needs. Bank details, card numbers, social security numbers,
phone numbers and e-mail addresses say nothing about turnover: they are masked before the text goes out.

Client names, labels, amounts, dates and invoice numbers stay, they are what is being read. That is why a number is
masked only when it proves what it is (IBAN, RIB, card and social security keys) or is announced as such: an amount,
a SIRET or an invoice number must never be damaged.
"""
from __future__ import annotations
import re

SP = r"[ \u00a0\u202f]?"
_LENGTHS = {"AD": 24, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "EE": 20, "ES": 24, "FI": 18, "FR": 27, "GB": 22,
            "GR": 27, "HR": 21, "HU": 28, "IE": 22, "IS": 26, "IT": 27, "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MC": 27, "MT": 31, "NL": 18, "NO": 15,
            "PL": 28, "PT": 25, "RO": 24, "SE": 24, "SI": 19, "SK": 24, "SM": 27}
_IBAN = re.compile("|".join(rf"\b{cc}\d{{2}}(?:{SP}[A-Z0-9]){{{n - 4}}}(?![A-Z0-9])" for cc, n in _LENGTHS.items()))
_RIB = re.compile(rf"(?<![\w])\d{{5}}{SP}\d{{5}}{SP}[A-Z0-9]{{11}}{SP}\d{{2}}(?!\w)")
_CARD = re.compile(rf"(?<![\w,.-])[3-6]\d{{3}}(?:{SP}\d){{11,12}}(?![\w,])")
_NIR = re.compile(rf"(?<![\w,.])[12]{SP}\d{{2}}{SP}\d{{2}}{SP}\d[\dAB]{SP}\d{{3}}{SP}\d{{3}}{SP}\d{{2}}(?![\w,])")
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,4}")
# « 05 01 05 01 12 345,00 » is two dates and an amount, not a phone number: the last pair must not start an amount
_NOT_AN_AMOUNT = r"(?!\w|[.,]\d|[ \u00a0]?(?:\d{3}(?!\d)|€|EUR))"
_PHONE = re.compile(r"(?<![\w,./+-])(?:(?:\+|00)33[ .\u00a0-]?(?:\(0\) ?)?[1-9](?:[ .\u00a0-]?\d{2}){4}|0[1-9](?:([ .\u00a0-])\d{2})(?:\1\d{2}){3})" + _NOT_AN_AMOUNT)
_PHONE_NAMED = re.compile(r"(?i)\b(t[ée]l(?:[ée]phone)?|portable|mobile|fax)(\W{1,4})0[1-9]\d{8}(?!\d)")
_ANNOUNCED = re.compile(r"(?i)(?:iban|rib)\W{0,4}$")          # also glued to the word before, as PDF text often is


def redact(text: str) -> str:
    """The text with personal identifiers replaced by [IBAN], [carte], [n° de sécurité sociale], [e-mail], [téléphone]."""
    text = _IBAN.sub(lambda m: "[IBAN]" if _mod97(_digits(m[0][4:] + m[0][:4])) == 1 or _announced(m) else m[0], text)
    text = _RIB.sub(lambda m: "[IBAN]" if _rib_key(_plain(m[0])) or _announced(m) else m[0], text)
    text = _NIR.sub(lambda m: "[n° de sécurité sociale]" if _nir_key(_plain(m[0])) else m[0], text)
    text = _CARD.sub(lambda m: "[carte]" if _luhn(_plain(m[0])) else m[0], text)
    text = _EMAIL.sub("[e-mail]", text)
    text = _PHONE_NAMED.sub(r"\1\2[téléphone]", text)
    return _PHONE.sub("[téléphone]", text)


def _plain(s: str) -> str:
    return re.sub(r"[ \u00a0\u202f]", "", s)


def _announced(m: re.Match) -> bool:
    return bool(_ANNOUNCED.search(m.string[max(0, m.start() - 12):m.start()]))


def _digits(s: str) -> str:
    """Letters as the IBAN key reads them: A = 10 … Z = 35."""
    return "".join(str(int(c, 36)) for c in _plain(s))


def _mod97(digits: str) -> int:
    return int(digits) % 97


def _rib_key(rib: str) -> bool:
    """Key of a French account number: letters count as their column on a phone-like grid (A, J = 1; B, K, S = 2…)."""
    account = "".join(c if c.isdigit() else str((ord(c) - 65) % 9 + 1 if c < "S" else (ord(c) - 83) % 9 + 2) for c in rib[10:21])
    return (89 * int(rib[:5]) + 15 * int(rib[5:10]) + 3 * int(account) + int(rib[21:])) % 97 == 0


def _nir_key(nir: str) -> bool:
    body = nir[:13].replace("2A", "19", 1) if "2A" in nir[5:7] else nir[:13].replace("2B", "18", 1) if "2B" in nir[5:7] else nir[:13]
    return body.isdigit() and 97 - int(body) % 97 == int(nir[13:])


def _luhn(number: str) -> bool:
    odd = [int(c) for c in number[-1::-2]]
    even = [sum(divmod(2 * int(c), 10)) for c in number[-2::-2]]
    return (sum(odd) + sum(even)) % 10 == 0
