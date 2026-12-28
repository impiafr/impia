"""Bank statements the way French banks lay them out: one fictitious PDF per layout, and the movements it really holds.

pipeline/test_bank_layouts.py reads each of them with statement_reader.py: same days, amounts, signs and labels, or no
answer at all. A layout is described, never copied: no bank's name, logo or wording. Pages are drawn in memory, nothing
is committed. To look at them: python testset/bank_layouts.py <folder>
"""
from __future__ import annotations
import re, sys
from dataclasses import dataclass, replace
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from typing import Callable
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).parent))
from generate_v3 import stamp  # noqa: E402

MONTHS = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
SHORT = "janv. févr. mars avr. mai juin juil. août sept. oct. nov. déc.".split()
CLIENTS = ("ATELIER FICTIF", "LIBRAIRIE EXEMPLE", "MAIRIE DE TESTVILLE", "STUDIO IMAGINAIRE", "GARAGE INVENTE", "ECOLE MODELE", "HOTEL FACTICE")
PAYEES = ("SCI DES TESTS", "PAPETERIE FICTIVE", "LEA EXEMPLE", "TELECOM FACTICE", "BUREAU PARTAGE TEST", "ASSURANCE MODELE", "CAFE INVENTE")


class Day(date):
    """A date that writes its month in French (%B, %b) and its day without a zero (%e)."""
    def __format__(self, spec: str) -> str:
        return self.strftime(spec.replace("%B", MONTHS[self.month - 1]).replace("%b", SHORT[self.month - 1]).replace("%e", str(self.day)))


def movements(start: Day, n: int, a_day: int = 1, scale: float = 1) -> list[tuple[Day, list[str], float]]:
    """[(day, printed label lines, signed amount)]. « VIR SEPA <name> » is paid as often as received: only the page says which."""
    out = []
    for i in range(n):
        day, size, client, payee = start + timedelta(days=i // a_day), (i * 37 + 11) % 97, CLIENTS[i % len(CLIENTS)], PAYEES[i % len(PAYEES)]
        label, amount = (([f"VIR SEPA {client}", f"FACTURE F-2025-{40 + i:03d}"], 400 + size * 21.5 + (12000 if i % 4 == 0 else 0)),
                         ([f"CB {payee} {day:%d/%m}"], -6 - size * 1.37),
                         ([f"VIR SEPA {payee}", "PART LOYER ATELIER"], -300 - size * 13.25),
                         ([f"VIR SEPA {client}", f"FACTURE F-2025-{40 + i:03d}"], 400 + size * 21.5),
                         ([f"PRLV SEPA {payee}", "MANDAT FR00ZZZ EXEMPLE"], -12 - size * .83),
                         ([f"VIREMENT {client}", f"F-2025-{40 + i:03d}", "MERCI ET BONNE ANNEE"], 150 + size * 11.1))[i % 6]
        out.append((day, label, round(amount * scale, 2)))
    return out


def fees(start: Day, n: int):
    """What a bank charges or pays by itself: rates, bases and foreign amounts are printed inside the labels."""
    lines = (("FRAIS DE TENUE DE COMPTE", "", -12.0), ("ARRETE DE COMPTE AU 31/12/2025", "INTERETS DEBITEURS TAUX 16,50 %", -3.42),
             ("COMMISSION D'INTERVENTION", "3 OPERATIONS A 8,00 EUR", -24.0), ("INTERETS CREDITEURS", "BASE 1 250,00 TAUX 2,00 %", 2.05),
             ("CB HEBERGEUR FICTIF 14/12", "23,99 USD COURS 1,0801", -22.21), ("COTISATION CARTE PRO 1 AN", "", -135.0),
             ("REMBOURSEMENT DE FRAIS", "GESTE COMMERCIAL 50,00 %", 6.0), ("VIR SEPA ATELIER FICTIF", "ACOMPTE 30,00 % F-2025-052", 360.0))
    return [(start + timedelta(days=i), [t for t in (a, b) if t], amount) for i, (a, b, amount) in enumerate(lines[:n])]


def money(amount: float, like: str) -> str:
    """`amount` written like the sample: « 1 234,56 », « - 1.234,56 € », « 1,234.56 »."""
    thousands, mark = re.search(r"1(\D?)234(\D)56", like).groups()
    whole, cents = f"{abs(amount):,.2f}".split(".")
    return like.replace(f"1{thousands}234{mark}56", whole.replace(",", thousands) + mark + cents)


@dataclass(frozen=True)
class Section:
    """One account, or one month: its own movements between its own balances."""
    title: str = ""                                          # left|middle|right, printed once above its table
    start: Day = Day(2025, 12, 13)
    n: int = 18
    balance: float | None = 3412.80                          # before the first movement; None = no balance is printed
    moves: Callable = movements
    counted: bool = True                                     # False: savings, cancelled payments. Printed, left out on purpose
    new_page: bool = True


@dataclass(frozen=True)
class Layout:
    tests: str                                               # what makes it hard to read
    columns: tuple                                           # (content, header, x); x < 0 = right edge of the text
    head: tuple = ("RELEVE DE COMPTE|du {a:%d/%m/%Y} au {b:%d/%m/%Y}|P. {page}",)          # top of each page: left|middle|right
    day: str = "%d/%m/%Y"
    value: str = ""                                          # the value date, when it is not written like the day
    plus: str = "1 234,56"                                   # how 1234.56 received is written
    minus: str = "1 234,56"                                  # how 1234.56 paid is written
    opening: str = "SOLDE CREDITEUR AU {a:%d/%m/%Y}"
    closing: str = "SOLDE CREDITEUR AU {b:%d/%m/%Y}"
    total: str = ""
    foot: str = ""
    more: str | None = "{}"                                  # the next label lines; None = the whole label on one line
    under: str = ""                                          # printed under each movement, not part of its label
    mark: Callable = lambda i, amount: ""                    # what is ticked, starred or dotted next to an amount
    repeat: bool = True                                      # the table header on every page, or on the first one only
    every: int = 0                                           # the table header again after so many movements, inside the page
    day_once: bool = False                                   # several movements under one printed date
    each_day: str = ""                                       # a balance after the last movement of each day
    carry: tuple = ()                                        # the balance at the bottom of a page and at the top of the next
    newest_first: bool = False
    rows: int = 12                                           # movements per page
    sections: tuple = (Section(),)


class _Pages:
    """A4 pages written from the top down."""

    def __init__(self, target, layout: Layout):
        self.canvas, self.layout, self.number, self.y = canvas.Canvas(target, pagesize=A4), layout, 0, 0

    def write(self, x: float, text: str, size: float = 8) -> None:
        self.canvas.setFont("Helvetica", size)
        (self.canvas.drawString if x > 0 else self.canvas.drawRightString)(abs(x), self.y, text)

    def line(self, text: str, facts: dict) -> None:
        for x, part in zip((40, 300, -550), text.split("|")):
            self.write(x, part.format(page=self.number, **facts))
        self.down(1.3)

    def down(self, lines: float = 1) -> None:
        self.y -= 11 * lines

    def finish(self) -> None:
        self.y = 30
        self.write(40, self.layout.foot)

    def start(self, facts: dict) -> None:
        if self.number:
            self.finish()
            self.canvas.showPage()
        stamp(self.canvas)
        self.number, self.y = self.number + 1, 800
        for text in self.layout.head:
            self.line(text, facts)

    def table(self) -> None:
        self.down()
        top, more_rows = self.y, max(h.count("\n") for _, h, _ in self.layout.columns)
        for _, header, x in self.layout.columns:
            for k, text in enumerate(header.split("\n")):
                self.y = top - k * 13.2 / max(more_rows, 1)
                self.write(x, text)
        self.y = top - (13.2 if more_rows else 0)
        self.down(1.6)


def draw(name: str, folder=None):
    """(the PDF in memory, or its path in `folder`; [(ISO day, whole label, signed amount)] as a right reading finds them)."""
    layout, truth = LAYOUTS[name], []
    target = Path(folder) / f"{name}.pdf" if folder else BytesIO()
    pages = _Pages(str(target) if folder else target, layout)
    for section in layout.sections:
        found = _section(pages, layout, section)
        truth += found if section.counted else []
    pages.finish()
    pages.canvas.save()
    return target, truth


def _section(pages: _Pages, layout: Layout, section: Section) -> list[tuple[str, str, float]]:
    at = {content: x for content, _, x in layout.columns}
    rows, after = [], section.balance or 0
    for day, label, amount in section.moves(section.start, section.n):
        after += amount
        rows.append((day, label, amount, after))
    own_column = at.get("balance") or at.get("amount")
    overdrawn = layout.minus if layout.minus != layout.plus else "-" + layout.plus

    def written_balance(amount: float) -> str:                # alone in its column, or in a sentence, an overdrawn balance has a sign
        return money(amount, overdrawn if amount < 0 and (own_column or not layout.opening) else layout.plus)

    facts = {"a": section.start - timedelta(days=1), "b": (rows[-1][0] if rows else section.start) + timedelta(days=1),
             "before": written_balance(section.balance or 0), "after": written_balance(after)}

    def balance(text: str, amount: float, **more) -> None:
        if text and section.balance is not None:
            pages.write(at["label"], text.format(**facts, **more))
            pages.write(own_column or at["debit" if amount < 0 else "credit"], written_balance(amount))
            pages.down(1.4)

    if section.new_page:
        pages.start(facts)
    else:
        pages.down(3)
    if section.title:
        pages.line(section.title, facts)
    pages.table()
    balance(layout.opening, section.balance or 0)
    truth, shown = [], None
    for i, (day, label, amount, after_it) in enumerate(reversed(rows) if layout.newest_first else rows):
        if i and i % layout.rows == 0:
            carried = after_it - amount
            balance(layout.carry[0] if layout.carry else "", carried)
            pages.start(facts)
            if layout.repeat:
                pages.table()
            balance(layout.carry[1] if layout.carry else "", carried)
        elif layout.every and i and i % layout.every == 0:
            pages.table()
        lines = [label[0], *(layout.more.format(t) for t in label[1:])] if layout.more else [" ".join(label)]
        written = money(amount, layout.minus if amount < 0 else layout.plus)
        cells = {"label": lines[0], "ref": str(4100000 + i * 137), "mark": layout.mark(i, amount), "amount": written, "debit" if amount < 0 else "credit": written,
                 "balance": written_balance(after_it) if section.balance is not None else ""}
        if not (layout.day_once and shown == day):
            cells.update(day=f"{day:{layout.day}}", value=f"{day:{layout.value or layout.day}}")
        for content, _, x in layout.columns:
            pages.write(x, cells.get(content, ""))
        pages.down()
        for text in lines[1:] + ([layout.under.format(day=day, i=i)] if layout.under else []):
            pages.write(at["label"], text, 7)
            pages.down()
        shown = day
        truth.append((day.isoformat(), " ".join([lines[0], *([cells["ref"]] if "ref" in at else []), *lines[1:]]), amount))
        if layout.each_day and (i + 1 == len(rows) or rows[i + 1][0] != day):
            balance(layout.each_day, after_it, day=day)
    pages.down()
    if layout.total:
        pages.write(at["label"], layout.total)
        for content, sign in (("debit", -1), ("credit", 1)):
            pages.write(at[content], money(sum(r[2] for r in rows if r[2] * sign > 0), layout.plus))
        pages.down()
    balance(layout.closing, after)
    return truth


def _months(balance: float) -> tuple[Section, ...]:
    """A year in one PDF: each month opens with the balance the previous one closed on."""
    out = []
    for month in range(1, 13):
        out.append(Section(start=Day(2026, month, 3), n=6, balance=round(balance, 2)))
        balance += sum(a for *_, a in movements(Day(2026, month, 3), 6))
    return tuple(out)


SIDES = (("debit", "Débit", -470), ("credit", "Crédit", -550))
PLAIN = (("day", "Date", 40), ("label", "Libellé", 110), *SIDES)
TWO_DATES = (("day", "Date", 40), ("value", "Valeur", 95), ("label", "Nature de l'opération", 150))
_A = Layout("value date printed after the label, dates without a year, period in words, capital of the bank in the footer",
            (("day", "Date", 42), ("label", "Nature des opérations", 85), ("value", "Valeur", 365), *SIDES), ("RELEVE DE COMPTE CHEQUES||P. {page}", "du {a:%d %B %Y} au {b:%d %B %Y}"),
            day="%d.%m", opening="SOLDE CREDITEUR AU {a:%d.%m.%Y}", closing="SOLDE CREDITEUR AU {b:%d.%m.%Y}", total="TOTAL DES OPERATIONS",
            foot="BANQUE A SA au capital de 1 000 000 000 euros - 1 rue Fictive 75000 Paris - RCS 000 000 000")
_B = Layout("a star after some of the amounts, dot for the thousands, an amount in the footer", (*TWO_DATES, ("debit", "Débit", -478), ("mark", "", 482), ("credit", "Crédit", -550)),
            plus="1.234,56", minus="1.234,56", mark=lambda i, amount: "*" if amount < 0 and i % 5 in (1, 2) else "", opening="SOLDE PRÉCÉDENT AU {a:%d/%m/%Y}",
            closing="NOUVEAU SOLDE AU {b:%d/%m/%Y}", total="TOTAUX DES MOUVEMENTS", foot="BANQUE B S.A. au capital de 2 000 000 000,50 Eur - 000 000 000 RCS Paris")
_C = Layout("a tick box after each amount, header on two rows, closing date instead of a period, opening balance above the table",
            (("day", "Date\nopé.", 40), ("value", "Date\nvaleur", 75), ("label", "\nLibellé des opérations", 115), ("debit", "\nDébit", -470), ("credit", "\nCrédit", -545), ("mark", "\nþ", 552)),
            ("BANQUE C|RELEVE DE COMPTES EN EUROS N° 001", "|Date d'arrêté : {b:%d %B %Y}|Page {page} / 2"), day="%d.%m", mark=lambda i, amount: "¨", opening="",
            closing="Nouveau solde créditeur au {b:%d.%m.%Y}", total="Total des opérations", foot="BANQUE C, société coopérative à capital variable - RCS 000 000 000",
            sections=(Section("Ancien solde créditeur au {a:%d.%m.%Y}||{before}"),))
_D = Layout("a dot in the credit column of each debit, headers far from their amounts, undated balances",
            (("day", "DATE", 42), ("label", "", 75), ("", "LIBELLE", 197), ("value", "VALEUR", 365), ("", "DEBIT", 433), ("debit", "", -480), ("", "CREDIT", 504), ("credit", "", -558), ("mark", "", 557)),
            ("RELEVE DE COMPTE|du {a:%d.%m.%Y} au {b:%d.%m.%Y} - N° 7|Page {page} / 2",), day="%d.%m", value="%d.%m.%y", more="LIBELLE:{}",
            mark=lambda i, amount: "." if amount < 0 else "", opening="ANCIEN SOLDE", closing="SOLDE EN EUROS", total="TOTAUX", foot="BANQUE D-SA au capital de 3 000 000 000 euros")
_E = Layout("a savings account under the current account, on the same page", (("day", "Date", 40), ("label", "Détail des opérations", 70), *SIDES),
            ("BANQUE E||Page {page}", "RELEVE DE VOS COMPTES - le {b:%d %B %Y}"), day="%d/%m", more="-Réf. {}", opening="SOLDE PRECEDENT AU {a:%d/%m/%y}",
            closing="NOUVEAU SOLDE CREDITEUR AU {b:%d/%m/%y}",
            sections=(Section("COMPTE DE DEPOT N° 00000000000"), Section("LIVRET A N° 00000000001", n=5, balance=2000.0, counted=False, new_page=False)))
_F = Layout("header on three rows, a reference and two dates after the label",
            (("day", "DATE\n\nCOMPTA", 40), ("label", "\nLIBELLE/REFERENCE", 90), ("ref", "", 275), ("day", "DATE\n\nOPERATION", 330), ("value", "DATE\n\nVALEUR", 380), ("debit", "DEBIT\n\nEUROS", -480), ("credit", "CREDIT\n\nEUROS", -550)),
            ("BANQUE F|RELEVE N° 12 AU {b:%d/%m/%Y}",), day="%d/%m", opening="SOLDE CREDITEUR AU {a:%d/%m/%Y}*", closing="SOLDE CREDITEUR AU {b:%d/%m/%Y}*", total="TOTAL DES MOUVEMENTS")
_J = Layout("a currency sign inside the headers, date of issue instead of a period", (("day", "Date", 40), ("label", "Opérations", 90), ("debit", "Débit (¤)", -480), ("credit", "Crédit (¤)", -550)),
            ("BANQUE J|Relevé de vos comptes - n° 1", "|Relevé édité le {b:%d %B %Y}|Page {page}/2"), day="%d/%m", opening="Ancien solde au {a:%d/%m/%Y}", closing="Nouveau solde au {b:%d/%m/%Y}",
            total="Total des opérations", sections=(Section("Vos opérations Compte Courant n° 00 000 00"),))
_M = Layout("one signed column, the name printed above the date, the value date under it", (("label", "Description", 40), ("day", "Date de réservation", 330), ("amount", "Montant", -550)),
            ("Relevé de compte Nr. 12/2025|{a:%d.%m.%Y} jusqu'au {b:%d.%m.%Y}",), day="%d.%m.%Y", plus="+1.234,56€", minus="-1.234,56€", under="Date de valeur {day:%d.%m.%Y}",
            opening="", closing="", foot="CAMILLE EXEMPLE   Émis le 02.01.2026   IBAN: FR00 0000 0000 0000 0000 0000 000")
_Q = Layout("one column, CR or DB after each amount", (*TWO_DATES, ("amount", "Montant EUR", -540)), plus="1 234,56 CR", minus="1 234,56 DB", opening="", closing="")
_R = Layout("a running balance after each movement", (("day", "Date", 40), ("value", "Valeur", 80), ("label", "Libellé", 120), ("debit", "Débit", -420), ("credit", "Crédit", -485), ("balance", "Solde", -555)),
            day="%d/%m", opening="", closing="")

LAYOUTS = {
    "value_date_after_label": _A,
    "header_on_page_1": replace(_A, tests="the same, table header on page 1 only, one movement left for page 2", repeat=False, sections=(Section(n=13),)),
    "star_after_amount": _B,
    "two_date_columns": replace(_B, tests="the same without the stars", mark=lambda i, amount: ""),
    "tick_box": _C,
    "tick_box_without_header": replace(_C, tests="the same, nothing above the tick boxes", columns=(*_C.columns[:-1], ("mark", "", 552))),
    "header_on_two_rows": replace(_C, tests="the same without tick boxes", columns=_C.columns[:-1]),
    "dot_in_credit_column": _D,
    "headers_far_from_amounts": replace(_D, tests="the same without the dots", mark=lambda i, amount: ""),
    "savings_account": _E,
    "date_glued_to_label": replace(_E, tests="the same, no space between the date and the label", columns=(("day", "Date", 40), ("label", "Détail des opérations", 61), *SIDES)),
    "header_on_three_rows": _F,
    "one_signed_column": replace(_F, tests="one column, « - 12,00 € » paid and « 12,00 € » received", columns=(*_F.columns[:-2], ("amount", "\nMONTANT", -550)), plus="1 234,56 €", minus="- 1 234,56 €", total=""),
    "value_date_last": Layout("the value date after the amounts", (("day", "Date", 40), ("label", "Référence", 85), ("debit", "Débit", -420), ("credit", "Crédit", -490), ("value", "Valeur", 515)),
        ("BANQUE H|Relevé de compte du {a:%d.%m.%Y} au {b:%d.%m.%Y}",), day="%d.%m", value="%d.%m.%y", plus="1.234,56", minus="1.234,56", opening="Solde précédent", closing="Nouveau solde", total="Total des mouvements"),
    "savings_account_full_dates": Layout("the unit inside the headers, no period, a savings account with the same balance dates",
        (("day", "Date", 40), ("value", "Date valeur", 95), ("label", "Opération", 155), ("debit", "Débit EUROS", -470), ("credit", "Crédit EUROS", -550)), ("BANQUE I|RELEVE ET INFORMATIONS BANCAIRES", "|{b:%d %B %Y}|Page {page} / 2"),
        plus="1.234,56", minus="1.234,56", sections=(Section("COMPTE PRO N° 00000000000"), Section("LIVRET D'EPARGNE N° 00000000001", n=4, balance=5000.0, counted=False, new_page=False))),
    "currency_in_header": _J,
    "euro_in_header": replace(_J, tests="the same with the euro sign", columns=(*_J.columns[:2], ("debit", "Débit (€)", -480), ("credit", "Crédit (€)", -550))),
    "balance_with_colon": Layout("« SOLDE AU : 30/11/2025 » and « Nouveau solde en EUR : »", (("day", "Date opération", 40), ("label", "Libellé", 105), ("value", "Valeur", 375), ("debit", "Débit", -490), ("credit", "Crédit", -555)),
        ("BANQUE K|Extrait de votre compte en EUR", "|du {a:%d/%m/%Y} au {b:%d/%m/%Y}|{page}/2", "MOUVEMENTS EN EUR"), plus="1.234,56", minus="1.234,56", opening="SOLDE AU : {a:%d/%m/%Y}", closing="Nouveau solde en EUR :"),
    "cancelled_payments": Layout("dates in words, amounts aligned on the left, running balance, then a table of payments sent back",
        (("day", "Date", 40), ("label", "Description", 110), ("debit", "Argent sortant", 345), ("credit", "Argent entrant", 425), ("balance", "Solde", 510)), ("Relevé en EUR|Généré le 2 janv. 2026",),
        day="%e %b %Y", plus="1 234,56 €", minus="1 234,56 €", more="Référence : {}", opening="", closing="",
        sections=(Section("Transactions du compte du {a:%e %B %Y} au {b:%e %B %Y}"), Section("Paiements renvoyés du {a:%e %B %Y} au {b:%e %B %Y}", n=1, balance=None, counted=False, new_page=False))),
    "name_above_date": _M,
    "date_under_movement": Layout("newest first, the date on the line under its movement: a row cannot be told from its neighbour", (("label", "Description", 40), ("credit", "Entrant", -380), ("debit", "Sortant", -460), ("balance", "Montant", -550)),
        ("Relevé EUR", "{a:%e %B %Y} [GMT+01:00] - {b:%e %B %Y} [GMT+01:00]"), plus="1.234,56", minus="-1.234,56", more=None, under="{day:%e %B %Y}  Transaction : TRANSFER-{i}", opening="", closing="", repeat=False, newest_first=True),
    "one_line_per_movement": Layout("the whole label on one line", PLAIN, ("Relevé de compte|Période du {a:%d/%m/%Y} au {b:%d/%m/%Y}",), more=None, opening="Solde au {a:%d/%m/%Y}", closing="Solde au {b:%d/%m/%Y}"),
    "signs_inside_columns": Layout("« - 12,00 EUR » under Débit, « + 12,00 EUR » under Crédit, no closing balance", (("day", "Date de valeur", 40), ("label", "Transactions", 120), *SIDES), ("Relevé de compte|Du {a:%d/%m/%Y} au {b:%d/%m/%Y}",),
        day="%d/%m", plus="+ 1 234,56 EUR", minus="- 1 234,56 EUR", opening="Solde au {a:%d/%m/%Y}", closing=""),
    "cr_db_after_amount": _Q,
    "sign_after_amount": replace(_Q, tests="one column, plus or minus after each amount", plus="1 234,56 +", minus="1 234,56 -"),
    "running_balance": _R,
    "running_balance_header_on_page_1": replace(_R, tests="the same, table header on the first page only", repeat=False),
    # --- what else a freelancer's statement can hold ---
    "new_year_without_a_year": Layout("December and January rows without a year: the closing date is the only one printed", PLAIN, ("RELEVE DE COMPTE N° 1||P. {page}", "Arrêté au {b:%e %B %Y}"),
        day="%d/%m", opening="ANCIEN SOLDE", closing="NOUVEAU SOLDE", sections=(Section(start=Day(2025, 12, 20)),)),
    "two_accounts": replace(_J, tests="two current accounts in one PDF, the same dates, each with its own balances",
        sections=(Section("COMPTE COURANT PRO N° 00000000001"), Section("COMPTE COURANT N° 00000000002", start=Day(2025, 12, 14), n=8, balance=150.25))),
    "one_date_for_several": Layout("several movements under one printed date, with their second label lines", PLAIN, day_once=True, sections=(Section(moves=lambda start, n: movements(start, n, 3)),)),
    "one_credit_on_page_2": replace(_D, tests="a page whose only movement is a credit, far from its header", sections=(Section(n=13),)),
    "dot_decimals": Layout("« 1 234.56 »: a dot before the cents", PLAIN, plus="1 234.56", minus="1 234.56"),
    "english_amounts": Layout("« 1,234.56 » and dates with dots", PLAIN, day="%d.%m.%Y", plus="1,234.56", minus="1,234.56"),
    "trailing_minus": Layout("one column, « 12,00- » paid and « 12,00 » received", (*TWO_DATES, ("amount", "Montant", -540)), minus="1 234,56-"),
    "overdrawn": Layout("overdrawn from the first day to the last, « SOLDE DEBITEUR »", PLAIN, opening="SOLDE DEBITEUR AU {a:%d/%m/%Y}", closing="SOLDE DEBITEUR AU {b:%d/%m/%Y}",
        sections=(Section(balance=-2480.15, moves=lambda start, n: movements(start, n, scale=.05)),)),
    "overdrawn_by_column": Layout("overdrawn, said only by the column of the balance", PLAIN, opening="ANCIEN SOLDE", closing="NOUVEAU SOLDE",
        sections=(Section(balance=-2480.15, moves=lambda start, n: movements(start, n, scale=.05)),)),
    "twelve_months": Layout("a year of monthly statements in one PDF, dates without a year, undated balances", PLAIN, day="%d/%m", opening="Ancien solde", closing="Nouveau solde", sections=_months(3412.80)),
    "no_movement": Layout("a month without any movement", PLAIN, ("RELEVE DE COMPTE|du {a:%d/%m/%Y} au {b:%d/%m/%Y}|P. {page}", "Aucune opération sur la période"), sections=(Section(n=0),)),
    "fees_and_interest": Layout("fees and interest: rates, bases and foreign amounts inside the labels", PLAIN, sections=(Section(n=8, moves=fees),)),
    "four_hundred_movements": replace(_R, tests="400 movements on 14 pages", rows=30, sections=(Section(start=Day(2026, 1, 2), n=400, moves=lambda start, n: movements(start, n, 2)),)),
    "carried_forward": Layout("the balance carried from page to page", PLAIN, day="%d/%m", carry=("A REPORTER", "REPORT"), rows=7),
    "balance_each_day": Layout("a balance after each day", PLAIN, day="%d/%m", each_day="SOLDE AU {day:%d/%m/%Y}", closing="", sections=(Section(moves=lambda start, n: movements(start, n, 2)),)),
    "balances_above_table": Layout("both balances in a box above the table, none inside", PLAIN, ("RELEVE DE COMPTE||P. {page}", "Solde au {a:%d/%m/%Y} : {before}|Solde au {b:%d/%m/%Y} : {after}"), day="%d/%m", opening="", closing=""),
    "label_line_with_a_date": Layout("the second line of each label starts with a date", PLAIN, more="31/12/2024 {}"),
    "header_inside_page": Layout("the table header printed again in the middle of the page", PLAIN, every=5),
    "newest_first": Layout("newest first, a typographic minus, a running balance", (("day", "Date", 40), ("label", "Libellé", 110), ("amount", "Montant", -470), ("balance", "Solde", -550)),
        plus="+1 234,56 €", minus="−1 234,56 €", opening="", closing="", newest_first=True),
    "credit_first": Layout("the credit column before the debit column, headers « Recettes » and « Dépenses »", (*PLAIN[:2], ("credit", "Recettes", -470), ("debit", "Dépenses", -550)), day="%d-%m-%Y"),
}


if __name__ == "__main__":
    for layout in LAYOUTS:
        print(draw(layout, sys.argv[1])[0], "-", LAYOUTS[layout].tests)
