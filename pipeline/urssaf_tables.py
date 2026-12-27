"""The tables of an URSSAF document: a header made of known column titles, then one row of amounts per category or per period.

An amount is accepted when its table proves it: every cell of the row is there, in whole euros; the contributions printed next to it
are a plausible share of it, so one column cannot be taken for the other; no category and no period comes twice; a printed total is
the sum. What the page says around its tables is not judged here: `gaps` hands these parts to urssaf_reader.py, which must know every
word of them. Tests: pipeline/test_urssaf_reader.py.
"""
from __future__ import annotations
import re
from calendar import monthrange
from collections import namedtuple
from .dates import FR_MONTHS

MOST = 400_000_00              # cents: twice the highest ceiling of the regime. Above, a footnote mark or another number is glued to the amount

# --- a page as a list of amounts, periods and words ---
MONTH = r"(?:janv(?:ier)?|fevr?(?:ier)?|mars|avr(?:il)?|mai|juin|juil(?:let)?|aout|sept(?:embre)?|oct(?:obre)?|nov(?:embre)?|dec(?:embre)?)\b\.?"
PERIOD = (rf"(?:(?:{MONTH} |t ?[1-4][ /-]{{1,3}}|[1-4] ?(?:er|e|eme|nd|ieme)? ?trimestre (?:de l'annee )?|trimestre [1-4][ /-]{{1,3}})20\d\d(?!\d)"
          r"|du \d\d/\d\d/20\d\d au \d\d/\d\d/20\d\d(?!\d))")
DATE = rf"(?:\d{{1,2}}[/.-]\d{{1,2}}[/.-](?:20)?\d\d(?!\d)|\d{{1,2}}(?:er)? {MONTH}(?: 20\d\d)?)"
EUROS = r" ?(?:€|euros?\b|eur\b)"
AMOUNT = rf"(?:(?:0|[1-9]\d{{0,11}})(?:\.\d\d)?|[1-9]\d{{0,2}}(?: \d{{3}}){{1,3}}){EUROS}"      # « 12 400.00 EUR »: a cell that holds 12, then 400
_TOKEN = re.compile(rf"(?P<money>{AMOUNT})|(?P<period>{PERIOD})|(?P<date>{DATE})|(?P<rate>\(\d{{1,2}}(?:[.,]\d{{1,3}})? ?%\))"
                    r"|(?P<skip>:(?!\S)|[-:=]{2,}(?!\S))|(?P<dash>[-–—−•·](?!\S))|(?P<word>\S+)")
Token = namedtuple("Token", "kind text start")                 # dash: an empty cell, or a bullet; skip, left out: a colon, or the rule drawn under a header
_SPANS = [(m, m, f"M{m}") for m in range(1, 13)] + [(m, m + 2, f"T{m // 3 + 1}") for m in (1, 4, 7, 10)]


def cents(printed: str) -> int:
    return int(re.sub(r"\D", "", printed)) * (1 if "." in printed else 100)


def period(printed: str) -> tuple[int, str]:
    """« mars 2026 » -> (2026, "M3"); « 3eme trimestre 2026 », « t3 2026 », « du 01/07/2026 au 30/09/2026 » -> (2026, "T3").
    (2026, "?") when the two dates are not a whole month or quarter."""
    named, year = printed[:-4], int(printed[-4:])
    if named.startswith("du "):
        return year, next((p for a, b, p in _SPANS if printed == f"du 01/{a:02}/{year} au {monthrange(year, b)[1]}/{b:02}/{year}"), "?")
    quarter = re.search(r"[1-4]", named)
    return year, f"T{quarter.group()}" if quarter else f"M{next(n for prefix, n in FR_MONTHS if named.startswith(prefix))}"


# --- headers ---
_TURNOVER = r"(?:chiffres? d'affaires|ca|recettes)"
_COLUMNS = {
    "label": (r"periodes?(?: (?:concernee|declaree)s?(?! le\b))?|nature(?: (?:du chiffre d'affaires|des recettes|(?:de l'|d')activite))?|regime fiscal|activites?"
              r"|(?:type|categorie)(?: (?:d'activite|de recettes|fiscale))?|origine de la declaration"),
    "turnover": rf"(?:montants? |total )?(?:(?:du|des|de|votre) ){{0,2}}{_TURNOVER}(?: (?:ou|et) (?:(?:de|des) )?{_TURNOVER})?(?: declaree?s?)?(?: \((?:en )?(?:€|euros?)\))?(?! des )",
    "option": r"(?:montants? )?(?:du |dont )?versement liberatoire(?: de l'(?:impot(?: sur le revenu)?|ir))?",
    "due": (r"(?:montants? |total )?(?:des )?(?:cotisations|contributions)(?: sociales)?(?: et (?:cotisations|contributions)(?: sociales)?)?(?: (?:payees|dues|a payer))?"
            r"|cfp|taxes? (?:cci|cma)(?: ?/ ?(?:cci|cma))?|montant (?:du paiement|paye|regle|a payer|du)|(?:reste|total) a payer"),
    "day": r"date (?:du|de) (?:paiement|declaration)|enregistree? le|declaree? le|exigible (?:au|le)",
    "text": r"modes?(?: de paiement)?|justificatifs?|statut|etat",
}
_COLUMN = re.compile("(?:" + "|".join(f"(?P<{kind}>{titles})" for kind, titles in _COLUMNS.items()) + r")(?: ?\(\d\))?(?: |$)")
_HEAD = re.compile(rf"(?<!\S)(?:{_COLUMNS['label']})(?!\S)")
ANNOUNCED = r"recapitulatif des chiffres d'affaires declares 20\d\d|montants de chiffre d'affaires ou de recettes declares au titre de l'annee 20\d\d"
Table = namedtuple("Table", "title columns days start end")    # columns: the ones that hold amounts, left to right; days: how many hold a date; end: where its rows begin
_SUMMARY = "origine"                                           # « Origine de la déclaration »: one row that repeats the total of the declaration


def tables(flat: str) -> list[Table]:
    """Every table with a column of turnover or of contributions. Without any, the sentence that announces a list of turnover."""
    found, at = [], 0
    while head := _HEAD.search(flat, at):
        at, kinds = head.start(), []
        while (column := _COLUMN.match(flat, at)) and (column.lastgroup != "label" or set(kinds) <= {"label"}):
            kinds.append(column.lastgroup)
            at = column.end()
        at = max(at, head.end())
        if {"turnover", "due"} & set(kinds):
            found.append(Table(flat[head.start():at].strip(), [k for k in kinds if k in ("turnover", "option", "due")], kinds.count("day"), head.start(), at))
    if not any("turnover" in t.columns for t in found) and (m := re.search(ANNOUNCED, flat)):
        found.append(Table("", ["turnover"], 0, m.end(), m.end()))
    return found


# --- rows ---
_LABEL_START = re.compile(r"(?:(?:montant )?(?:du |des )?(?:chiffres? d affaires|recettes|ca) (?:des? |d )?)?"
                          r"(?:achats?|activites?|autres|bic|bnc|locations?|prestations?|professions?|services?|(?:re)?ventes?)\b")
_SALES = {"vente", "ventes", "revente", "reventes", "logement", "hebergement"}  # lodging is taxed with the sales: « prestations d'hébergement » stays in doubt
_LET = {"location", "locations", "meuble", "meubles", "meublee", "meublees"}
_LIBERAL, _WORK, _CRAFT = {"bnc", "liberale", "liberales"}, {"prestation", "prestations", "service", "services"}, {"artisanale", "artisanales"}
_TRADE = {"bic", "commerciale", "commerciales"} | _CRAFT
_LABEL_WORDS = _SALES | _LET | _LIBERAL | _WORK | _TRADE | set("""a achat activite activites affaires assimilees assimiles au aux autres ca chiffre chiffres cipav
    classe classee classees classes consommer d de denrees des et emporter fourniture fournitures l la le les marchandises montant objets ou
    place professions recettes reglementees relevant sur tourisme""".split())
_TOTAL = re.compile(r"(?:montants? )?tota(?:l|ux)(?: (?:du |des )?(?:chiffres? d affaires|recettes|ca))?(?: (?:general|annuel|declare))?(?: (?:(?:de l )?annee )?20\d\d)?")
_NOT_DECLARED = r"(?:revenus )?\b(?:a|non|pas|pas encore) declare(?:r|e?s?)"
_ROW_SAYS = re.compile(rf"(?<!\S)(?:{_NOT_DECLARED}|(?:declaree?|enregistree|payee?|reglee?)(?: le {DATE})?|(?:voir|telecharger)(?: (?:mon|le) (?:detail|justificatif))?"
                       r"|justificatif|telepaiement)\.?(?: |$)")


def _tokens(flat: str) -> list[Token] | None:
    """None when an amount is written in a way not read here (« 1.250 € »)."""
    found = [Token(m.lastgroup, m.group(), m.start()) for m in _TOKEN.finditer(flat) if m.lastgroup != "skip"]
    return found if len(re.findall(rf"\d{EUROS}", flat)) == sum(t.kind == "money" for t in found) else None


def _category(label: str) -> str | None:
    """"TOTAL", or the one category a row label names. None when the words are no label (« Prestations de services » alone says
    nothing), "" when they are one in doubt: two categories, an unknown word, or a sign such as « ? »."""
    words = re.findall(r"[a-z0-9]+", re.sub(r"\(\d\)", " ", label))
    line, said, clean = " ".join(words), set(words), not re.search(r"[^\w '(),./:-]", label)
    if _TOTAL.fullmatch(line):
        return "TOTAL" if clean else ""
    kinds = [kind for kind, named in (
        ("BIC_VENTES", said & _SALES), ("BNC", said & _LIBERAL or line in ("autres prestations de services", "autres prestations de service")),
        ("BIC_SERVICES", said & _TRADE and said & (_WORK | _LIBERAL) or said & _SALES and said & (_WORK | _CRAFT)),
        ("NO_BOX", said & _LET)) if named]                                      # rules.py has no box for a furnished let
    if not kinds or not _LABEL_START.match(line):
        return None
    return kinds[0] if len(kinds) == 1 and said <= _LABEL_WORDS and clean else ""


def _row(tokens: list[Token], i: int, table: Table) -> tuple[str, list[int | None], int]:
    """(label, amounts, index of what follows) from `i`: words, then one cell per column, None where the page prints « - ».
    A day is read where a column is made for it, a rate under a contribution: anywhere else they say something about the amount."""
    words, cells, days = [], [], table.days
    while i < len(tokens):
        kind, printed, _ = tokens[i]
        missing = len(cells) < len(table.columns)
        if kind == "money" and missing:
            cells.append(cents(printed))
        elif kind == "dash" and missing and (cells or i + 1 == len(tokens) or tokens[i + 1].kind != "word"):
            cells.append(None)
        elif kind == "word" and not cells:
            words.append(printed)
        elif kind == "date" and days:
            days -= 1
        elif not (kind == "dash" and missing or kind == "rate" and len(cells) > 1):
            break
        i += 1
    return " ".join(words), cells, i


def _said_of_a_row(flat: str, tokens: list[Token]) -> tuple[str, list[Token]]:
    """What a row is known to say after its amounts (« Déclarée le 2 avril 2026 », « Télécharger mon justificatif »), and what is left."""
    said, i = "", 0
    while i < len(tokens) and ((m := _ROW_SAYS.match(flat, tokens[i].start)) or tokens[i].kind == "dash"):
        said, end, i = f"{said} {m.group() if m else ''}", m.end() if m else 0, i + 1
        while i < len(tokens) and tokens[i].start < end:
            i += 1
    return said, tokens[i:]


def _by_category(tokens: list[Token], table: Table) -> tuple[list, list[Token]] | None:
    """([(category or "TOTAL", amounts)], what follows the last row); None when a label is in doubt or has no amount after it."""
    rows, i = [], 0
    while i < len(tokens):
        label, cells, after = _row(tokens, i, table)
        category = _category(label)
        if category is None and (label or not cells):
            break
        if not category or len(cells) < len(table.columns):                     # no label at all: one cell too many in the row above
            return None
        rows.append((category, cells))
        i = after
    return rows, tokens[i:]


def _by_period(flat: str, tokens: list[Token], table: Table, first: str = "turnover") -> tuple[list, list, list[Token]] | None:
    """([(period, category, amounts)], periods not declared yet, what follows the last row); None when a row is in doubt."""
    starts, rows, waiting, rest = [i for i, t in enumerate(tokens) if t.kind == "period"], [], [], []
    for a, b in zip(starts, starts[1:] + [len(tokens)]):
        label, cells, after = _row(tokens[a + 1:b], 0, table)
        said, rest = _said_of_a_row(flat, tokens[a + 1 + after:b])
        said, label = f"{label} {said}", _ROW_SAYS.sub("", label).strip()
        category = _category(label) if label else "UNKNOWN"
        whole = len(cells) == len(table.columns)
        not_yet = re.search(_NOT_DECLARED, said) or whole and cells[table.columns.index(first)] is None
        if rest and b < len(tokens) or category in (None, "", "TOTAL") or (any(cells) if not_yet else not whole):
            return None
        (waiting if not_yet else rows).append((period(tokens[a].text), category, cells))
    return rows, [when for when, _, _ in waiting], rest


# --- the figures of a page ---
Figures = namedtuple("Figures", "declared waiting summed cut option gaps")


def figures(flat: str, found: list[Table]) -> Figures | None:
    """What the tables with turnover say; None as soon as a cell, a label or a sum is in doubt.
    declared: {(year, "M3" or "T3"): {category: cents}}, the key is None when the rows are categories: the page names the period.
    summed: a printed total confirms them. cut: the attestation fiscale has four rows, even at zero (since the one for 2023), and one is missing.
    option: cents in the versement libératoire column, None without one. gaps: [(from, to)] left to read."""
    main, summary = [t for t in found if not t.title.startswith(_SUMMARY)], [t for t in found if t.title.startswith(_SUMMARY)]
    if len({t.title for t in main}) != 1 or len(summary) > 1 or any(t.columns.count("turnover") != 1 for t in found):
        return None
    table, at = main[0], main[0].columns.index("turnover")
    flat = flat[:table.end] + flat[table.end:].replace(table.title, " " * len(table.title))      # printed again at the top of the next page
    if (tokens := _tokens(flat)) is None:
        return None
    begin, rest, rows, waiting = table.start, [t for t in tokens if t.start >= table.end], [], []
    if next((t.kind for t in rest if t.kind in ("money", "period")), "") == "period":
        if not table.title:                                                     # after a sentence, who declares may come before the rows
            rest = rest[next(i for i, t in enumerate(rest) if t.kind == "period"):]
            begin = rest[0].start
        by_period = _by_period(flat, rest, table)
        if not by_period or table.title and (rest[0].kind != "period" or "periode" not in table.title):          # an unknown column title before the first row
            return None
        rows, waiting, rest = by_period
    if not (by_category := _by_category(rest, table)):                          # under periods: their total, or nothing
        return None
    labelled, rest = by_category
    totals = [cells for category, cells in labelled if category == "TOTAL"]
    if len(totals) < len(labelled):
        if rows or len(main) > 1:
            return None
        rows = [(None, category, cells) for category, cells in labelled if category != "TOTAL"]
    if not rows or not all(_plausible(cells, at, table.title) for cells in totals + [cells for *_, cells in rows]):
        return None
    declared, sums = {}, {cells[at] for cells in totals}
    for when, category, cells in rows:
        if category in declared.setdefault(when, {}) or category == "NO_BOX" and cells[at]:
            return None
        if category != "NO_BOX":
            declared[when][category] = cells[at] or 0
    if None not in declared:                                                    # the periods of a history follow each other: else this text does not follow the page
        order, every = [int(when[1:]) for _, when in declared if when != "?"], [*declared, *waiting]
        if ({when[0] for _, when in every} not in ({"M"}, {"T"}) or len({year for year, _ in every}) > 1 or set(declared) & set(waiting)
                or order not in (sorted(order), sorted(order, reverse=True)) or len({c == "UNKNOWN" for amounts in declared.values() for c in amounts}) > 1):
            return None
    gaps, after = [(0, begin)], rest[0].start if rest else len(flat)
    for t in summary:
        label, cells, i = _row(below := [x for x in tokens if x.start >= t.end], 0, t)
        if len(cells) < len(t.columns) or label not in ("site internet", "application mobile") or not t.end < begin:
            return None
        sums.add(cells[t.columns.index("turnover")])
        left = _said_of_a_row(flat, below[i:])[1]
        gaps = [(0, t.start), (left[0].start, begin)]
    if sums - {sum(cells[at] or 0 for *_, cells in rows)} or sum(sum(amounts.values()) for amounts in declared.values()) > MOST:
        return None
    cut, paid = table.title.startswith("regime fiscal") and len(rows) < 4, None
    if "option" in table.columns:
        column = table.columns.index("option")
        paid = sum(cells[column] or 0 for *_, cells in rows) or sum(cells[column] or 0 for cells in totals)
    return Figures(declared, waiting, bool(sums), cut, paid, gaps + [(after, len(flat))])


def _plausible(cells: list[int | None], at: int, title: str) -> bool:
    """Turnover is declared in whole euros, and contributions go from 2 % of it (overseas) to 29 % (BNC, tax included), 2 € of rounding aside."""
    turnover, highest = cells[at] or 0, max((c or 0 for i, c in enumerate(cells) if i != at), default=0)
    return not (turnover % 100 or highest > turnover / 2 + 200 or "cotisations" in title and highest < turnover / 50 - 200)


def only_contributions(flat: str, found: list[Table]) -> bool:
    """A history of contributions: every amount of the page is in a row of a table without any turnover."""
    if len({t.title for t in found}) != 1 or "periode" not in found[0].title:
        return False
    before, rows_of = _tokens(flat[:found[0].start]), flat[found[0].end:].replace(found[0].title, " ")
    rest = _tokens(rows_of)
    if before is None or not rest or rest[0].kind != "period":
        return False
    rows = _by_period(rows_of, rest, found[0], found[0].columns[0])
    return bool(rows and rows[0]) and not any(t.kind == "money" for t in before + rows[2])
