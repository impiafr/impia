"""Whole years of invented micro-entrepreneurs, whose right answer is known before any rule runs.

A year is written movement by movement: each one says what it brings to the boxes, and the year lists what a point to check has to name
because the papers cannot settle it. pipeline/rules.py then sees the papers only, and problems() says where the two disagree:
a wrong box, a doubt nobody is told about, a question an ordinary year should not raise, or an answer that moves when the papers say
the same thing in another order. Every name is invented, and a seed always gives the same year. pipeline/test_rules_years.py runs a few.

Many more, by hand: python testset/years.py 50              50 years of each trade
                    python testset/years.py 50 designer     one trade
                    python testset/years.py designer-17     one year: its papers, the right answer and what the engine says
"""
from __future__ import annotations
import random, sys, time
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import rules  # noqa: E402
from pipeline.schema import BankLine, BankStatement, Document, Invoice, InvoiceLine, Issuer, UrssafQuarter, UrssafRecap  # noqa: E402

YEAR = 2026
# The second row holds the words that set private money aside, or name a platform, a till, a body: here they are clients like any other.
COMPANIES = ("Agence Lumen", "Studio Pavot", "PME Atlas", "Startup Kiwi", "Menuiserie Alder", "Fleurs et Papier",
             "Atelier du Livret", "Cabinet Gestion Salaires", "Hotel des Voyageurs", "Interne Media SAS", "Epargne Solidaire Conseil")
PEOPLE = ("Mme Ines Aubin", "M. Paul Garnier", "Mme Nadia Morvan", "M. Yann Besset", "Mme Alice Carlin", "M. Luc Noblet")
MONTHS = "JANVIER FEVRIER MARS AVRIL MAI JUIN JUILLET AOUT SEPTEMBRE OCTOBRE NOVEMBRE DECEMBRE".split()
# How four banks word a transfer, received then sent.
RECEIVED = ("VIR SEPA RECU /DE {who} /MOTIF {why}", "VIREMENT EN VOTRE FAVEUR {who} {why}", "VIREMENT DE {who} {why}", "VIR {who} {why}")
SENT = ("VIR SEPA EMIS /MOTIF {why} /BEN {who}", "VIREMENT EMIS WEB {who} {why}", "VIREMENT POUR {who} {why}", "VIR VERS {who} {why}")
ALWAYS_SAID = ("Aucun document URSSAF",)


@dataclass
class Move:
    day: date
    label: str
    amount: float
    income: dict = field(default_factory=dict)      # {category: turnover of the year, VAT excluded}; empty for what is private or spent
    account: int = 0


class Year:
    """One person, one trade, one seed. The trade writes the work, household() the rest of what an account holds."""

    def __init__(self, trade: str, seed: int):
        self.name, self.random = f"{trade}-{seed}", random.Random(f"{trade}-{seed}")
        self.me, self.activity, self.answer = "Clara Exemplaire", "", None       # `answer`: what the user says on the page, when no paper gives the trade
        self.invoices: list[Document] = []
        self.moves: list[Move] = []
        self.asks: list[str] = []                   # each of them has to be in a point to check, and every point to check has to hold one
        self.vat, self.bank, self.number = 0.0, self.random.randrange(len(RECEIVED)), self.random.choice(("F-{y}-{n:03d}", "{y}-{n:03d}", "FA{y}{n:04d}"))
        TRADES[trade](self)
        self.household()

    # What the papers hold
    def day(self, first: int = 1, last: int = 10) -> date:
        return date(YEAR, self.random.randint(first, last), self.random.randint(1, 28))

    def bill(self, day: date, client: str, *lines: tuple[str, float, str], note_on: str = "") -> Invoice:
        """An invoice, or the credit note on invoice `note_on`."""
        ht, n = round(sum(amount for _, amount, _ in lines), 2), len(self.invoices) + 1
        paper = Invoice(f"AV-{day.year}-{n:03d}" if note_on else self.number.format(y=day.year, n=n), day.isoformat(), client, [InvoiceLine(*line) for line in lines],
                        ht, self.vat, round(ht * (1 + self.vat / 100), 2), bool(note_on))
        self.invoices.append(Document(f"{paper.number}.pdf", "credit_note" if note_on else "invoice", Issuer(self.me, self.activity), invoice=paper))
        return paper

    def move(self, day: date, label: str, amount: float, income: dict | None = None, account: int = 0) -> str:
        self.moves.append(Move(day, " ".join(label.split()), round(amount, 2), income or {}, account))
        return self.moves[-1].label

    def receive(self, day: date, who: str, why: str, amount: float, income: dict | None = None, account: int = 0) -> str:
        return self.move(day, RECEIVED[self.bank].format(who=printed(who), why=printed(why)), amount, income, account)

    def send(self, day: date, who: str, why: str, amount: float, income: dict | None = None) -> str:
        return self.move(day, SENT[self.bank].format(who=printed(who), why=printed(why)), -amount, income)

    def pay(self, paper: Invoice, why: str | None = None, after: int = 20, share: float = 1.0) -> str:
        """The client pays this invoice, or a share of it."""
        return self.receive(date.fromisoformat(paper.date) + timedelta(after), paper.client, paper.number if why is None else why, paper.total_ttc * share, brings(paper, share))

    def household(self) -> None:
        """What an ordinary account holds next to the work. None of it is turnover, and none of it is worth a question."""
        r = self.random
        for m in range(1, 13):
            self.send(date(YEAR, m, 3), "SCI des Tilleuls", f"Loyer {MONTHS[m - 1]}", 620.0)
            self.move(date(YEAR, m, 10), "PRLV SEPA ENERGIE FICTIVE", -r.randint(3000, 9000) / 100)
            self.move(date(YEAR, m, r.randint(11, 27)), f"CB SUPERMARCHE {r.randint(1, 28):02d}/{m:02d}", -r.randint(1000, 12000) / 100)
            self.move(date(YEAR, m, 28), "FRAIS TENUE DE COMPTE", -3.5)
        self.move(date(YEAR, 5, 4), "PRLV SEPA URSSAF ILE DE FRANCE", -412.0)
        self.move(date(YEAR, 6, 9), "REMBOURSEMENT CB LIBRAIRIE", 23.9)
        self.move(date(YEAR, 7, 6), "VIR VERS LIVRET A", -300.0)
        self.move(date(YEAR, 9, 7), "VIR DEPUIS LIVRET A", 250.0)

    # The same papers, as they are given to the engine
    def statements(self, monthly: bool = False, tag: str = "") -> list[Document]:
        files = defaultdict(list)
        for m in sorted(self.moves, key=lambda m: m.day):
            files[f"releve-{m.account}{f'-{m.day.month:02d}' if monthly else ''}{tag}.pdf"].append(BankLine(m.day.isoformat(), m.label, m.amount))
        return [Document(name, "bank_statement", Issuer(self.me), bank=BankStatement(YEAR, lines)) for name, lines in files.items()]

    def papers(self) -> list[Document]:
        return self.invoices + self.statements()

    def declared(self, less: float = 0.0) -> Document:
        """The four declarations of the year, exact to the euro, or `less` euros short in the largest one."""
        amounts = defaultdict(float)
        for m in self.moves:
            for category, amount in m.income.items():
                amounts[f"T{(m.day.month + 2) // 3}", category] += amount
        largest = max(amounts, key=amounts.get)
        amounts[largest] -= less
        categories = sorted({c for _, c in amounts})
        return Document("urssaf.pdf", "urssaf_recap", Issuer(self.me), urssaf=UrssafRecap(YEAR, False, [
            UrssafQuarter(f"T{q}", c, float(round(amounts.get((f"T{q}", c), 0.0)))) for q in range(1, 5) for c in categories]))

    def boxes(self) -> dict:
        """The right answer."""
        total = defaultdict(float)
        for m in self.moves:
            for category, amount in m.income.items():
                total[rules.BOXES[category][0]] += amount
        return {box: round(amount, 2) for box, amount in sorted(total.items()) if round(amount, 2)}


def printed(text: str) -> str:
    """As a bank prints a name: capitals, no accent, no dot."""
    return rules._fold(text).upper().replace(".", "")


def brings(paper: Invoice, share: float = 1.0) -> dict:
    """The turnover of a paid invoice, by category."""
    income = defaultdict(float)
    for line in paper.lines:
        income[line.category] += line.amount_ht * share
    return dict(income)


# What happens to an invoice. Each function says itself what has to be asked.
def paid(y: Year, paper: Invoice) -> None:
    y.pay(paper, y.random.choice((None, f"FACTURE {paper.number}", "")), after=y.random.randint(3, 40))


def paid_in_two(y: Year, paper: Invoice) -> None:
    y.pay(paper, f"ACOMPTE {paper.number}", after=2, share=0.4)
    y.pay(paper, f"SOLDE {paper.number}", after=35, share=0.6)


def paid_short(y: Year, paper: Invoice) -> None:
    """4 % less than the invoice, straight from the client: no platform kept it, so the box holds what came."""
    y.pay(paper, share=0.96)
    y.asks.append(paper.number)


def paid_through_stripe(y: Year, paper: Invoice) -> None:
    """The box holds what the client paid, not what is left of it."""
    y.receive(date.fromisoformat(paper.date) + timedelta(4), "Stripe Payments Europe", paper.number, paper.total_ttc * 0.985 - 0.25, brings(paper))


def paid_and_partly_returned(y: Year, paper: Invoice) -> None:
    """The label proves the refund: the box goes down, and it is said."""
    y.pay(paper)
    y.asks.append(y.send(date.fromisoformat(paper.date) + timedelta(45), paper.client, f"REMBOURSEMENT {paper.number}", paper.total_ttc / 4, brings(paper, -0.25)))


def paid_then_money_sent(y: Year, paper: Invoice) -> None:
    """Nothing proves what was sent to the client: the box stays, and it is asked."""
    y.pay(paper)
    y.asks.append(y.send(date.fromisoformat(paper.date) + timedelta(45), paper.client, y.random.choice(("TROP PERCU", "")), paper.total_ttc / 5))


def paid_twice(y: Year, paper: Invoice) -> None:
    """The second payment is sent back: the box holds one, and the invoice is named."""
    y.pay(paper)
    again = date.fromisoformat(paper.date) + timedelta(24)
    y.receive(again, paper.client, paper.number, paper.total_ttc)
    y.send(again + timedelta(9), paper.client, f"REMBOURSEMENT DOUBLE PAIEMENT {paper.number}", paper.total_ttc)
    y.asks.append(paper.number)


def corrected(y: Year, paper: Invoice) -> None:
    """A credit note, and the money goes back with its number: the papers say it all, nothing is asked."""
    y.pay(paper)
    line = paper.lines[0]
    note = y.bill(date.fromisoformat(paper.date) + timedelta(30), paper.client, (f"Avoir sur la facture {paper.number}", -line.amount_ht / 2, line.category), note_on=paper.number)
    y.send(date.fromisoformat(note.date) + timedelta(6), paper.client, note.number, -note.total_ttc, brings(note))


def deducted_from_the_next(y: Year, paper: Invoice) -> None:
    """A credit note on goods, taken off the payment of some labour: the box of the goods goes down, and it is said."""
    y.pay(paper, after=3)
    goods = paper.lines[0].amount_ht / 4
    note = y.bill(date.fromisoformat(paper.date) + timedelta(10), paper.client, (f"Avoir sur la facture {paper.number}", -goods, "BIC_VENTES"), note_on=paper.number)
    labour = y.bill(date.fromisoformat(paper.date) + timedelta(12), paper.client, ("Pose", 2 * goods + 600.0, "BIC_SERVICES"))
    y.receive(date.fromisoformat(labour.date) + timedelta(9), paper.client, labour.number, labour.total_ttc + note.total_ttc, {**brings(labour), **brings(note)})
    y.asks.append(note.number)


def taken_back_by_stripe(y: Year, paper: Invoice) -> None:
    """A debit of the platform proves no refund to a customer: the box stays, and it is asked."""
    paid_through_stripe(y, paper)
    y.asks.append(y.move(date.fromisoformat(paper.date) + timedelta(20), f"PRLV STRIPE REFUND {paper.number}", -paper.total_ttc / 2))


def never_paid(y: Year, paper: Invoice) -> None:
    y.asks.append(paper.number)


ACCIDENTS = (paid_in_two, paid_short, paid_through_stripe, paid_and_partly_returned, paid_then_money_sent, paid_twice, corrected, never_paid)


def work(y: Year, clients, line, n: int, accidents=ACCIDENTS) -> None:
    """`n` invoices, most of them simply paid, and one accident out of three. No client has two accidents: each sentence then has one cause."""
    clients = y.random.sample(clients, min(n, len(clients)))
    for i in range(n):
        happens = y.random.choice(accidents) if i < len(clients) and y.random.random() < 0.35 else paid
        happens(y, y.bill(y.day(), clients[i % len(clients)], *line()))


# The trades
def designer(y: Year) -> None:
    y.activity, y.vat = "Graphiste indépendante (BNC)", y.random.choice((0.0, 20.0))
    work(y, COMPANIES, lambda: [(y.random.choice(("Logo", "Brochure", "Affiche")), float(y.random.randrange(200, 3000, 10)), "BNC")], y.random.randint(6, 12))
    old = y.bill(date(YEAR - 1, 12, y.random.randint(5, 20)), "Galerie Olivade", ("Catalogue", 840.0, "BNC"))
    y.receive(date(YEAR, 1, 19), old.client, old.number, old.total_ttc, brings(old))                                     # counts the year it is paid
    y.bill(date(YEAR, 12, 18), "Galerie Olivade", ("Catalogue", 910.0, "BNC"))                                           # and this one next year: nothing to ask
    town = y.bill(y.day(), "Mairie de Valbrune", ("Bulletin municipal", 1455.0, "BNC"))
    y.receive(date.fromisoformat(town.date) + timedelta(30), "Tresor public Valbrune", f"MANDAT 1034 {town.number}", town.total_ttc, brings(town))
    if y.random.random() < 0.5:
        day, amount = y.day(), float(y.random.randrange(150, 900, 10))
        y.asks.append(y.receive(day, "Theatre du Lavoir", "PRESTATION", amount, {"BNC": round(amount / (1 + y.vat / 100), 2)}))
    else:
        paid_short(y, y.bill(y.day(), "Brasserie du Malt", ("Carte des boissons", 1000.0, "BNC")))


def craftsman(y: Year) -> None:
    """Goods in one box, labour in the other, on the same invoice."""
    y.activity, y.vat = "Artisan plombier : fourniture et pose", y.random.choice((0.0, 10.0))
    goods, labour = (lambda: ("Fourniture", float(y.random.randrange(300, 3000, 10)), "BIC_VENTES")), (lambda: ("Pose", float(y.random.randrange(150, 1500, 10)), "BIC_SERVICES"))
    work(y, PEOPLE + COMPANIES, lambda: y.random.choice((lambda: [goods(), labour()], lambda: [goods(), labour()], lambda: [goods()], lambda: [labour()]))(), y.random.randint(7, 12))
    deducted_from_the_next(y, y.bill(y.day(), "Librairie Olivade", goods()))


def shop(y: Year) -> None:
    y.activity = "Vente de bijoux en ligne (BIC ventes)"
    work(y, PEOPLE, lambda: [("Bijou", y.random.choice((18.0, 24.9, 45.0, 75.0)), "BIC_VENTES")], y.random.randint(12, 24), (paid_through_stripe, paid_through_stripe, taken_back_by_stripe))


def tutor(y: Year) -> None:
    """Private clients, the same ones each month."""
    y.activity = "Cours particuliers de maths (BNC)"
    for family in y.random.sample(PEOPLE, 3):
        for m in (1, 2, 3, 4, 5, 6, 9, 10, 11):
            y.pay(y.bill(date(YEAR, m, y.random.randint(20, 28)), family, ("Cours de maths", 35.0 * y.random.randint(2, 7), "BNC")), y.random.choice((None, "COURS DE MATHS")), after=y.random.randint(1, 6))


def hairdresser(y: Year) -> None:
    """No invoice: the terminal, the cheques and the cash are the only papers."""
    y.answer = "Prestations de services (BIC)"
    y.asks.append("Pas de factures")
    terminal = y.random.choice(("REMISE CB {d} TPE 4587123", "CREDIT CARTE BANCAIRE {d} REMISE 3424995", "REMISE CARTES BANCAIRES {d}", "CREDIT CB COMMERCE {d}"))
    for m in range(1, 13):
        for d in (7, 14, 21, 27):
            amount = float(y.random.randint(80, 620))
            y.move(date(YEAR, m, d), terminal.format(d=f"{d:02d}{m:02d}26"), amount, {"BIC_SERVICES": amount})
        y.move(date(YEAR, m, 22), y.random.choice(("REMISE CHEQUES BORDEREAU 004512", "VERSEMENT ESPECES AGENCE")), 95.0 + m, {"BIC_SERVICES": 95.0 + m})


def driver(y: Year) -> None:
    """Payouts without a document: they count as received, and the commission is asked."""
    y.answer = "Prestations de services (BIC)"
    y.asks += ["Pas de factures", "avant commission"]
    for week in range(2, 50):
        amount = y.random.randint(20000, 70000) / 100
        y.receive(date(YEAR, 1, 5) + timedelta(7 * week), y.random.choice(("Uber Payments BV", "Bolt Operations OU")), f"PAYOUT {1000 + week}", amount, {"BIC_SERVICES": amount})


def employee(y: Year) -> None:
    """A salary and a housing allowance next to the work: private money, set aside without a question."""
    designer(y)
    pay = y.random.choice(("SALAIRE {month}", "PAIE {month} 2026", "VIREMENT SALAIRE {m:02d} 2026"))
    for m in range(1, 13):
        y.receive(date(YEAR, m, 27), "Transports Modeles SARL", pay.format(month=MONTHS[m - 1], m=m), 1430.0 + y.random.randint(-30, 30))
        y.move(date(YEAR, m, 5), "VIR CAF DU RHONE APL", 212.0)


def two_accounts(y: Year) -> None:
    """The work on one account, the household on the other, the person's own money between them, and a client who pays both on the same day."""
    designer(y)
    for m in range(1, 13):
        amount, day = y.random.choice((800.0, 1000.0, 1200.0)), y.random.randint(2, 25)
        y.send(date(YEAR, m, day), y.me, "COMPTE PERSO", amount)
        y.receive(date(YEAR, m, day + 1), y.me, "COMPTE PERSO", amount, account=1)
        y.move(date(YEAR, m, 28), "CB BOULANGERIE", -4.2, account=1)
    day, amount = y.day(), 480.0
    for account in (0, 1):
        y.asks.append(y.receive(day, "Theatre du Lavoir", "PRESTATION ATELIER", amount, {"BNC": round(amount / (1 + y.vat / 100), 2)}, account))


TRADES = {f.__name__: f for f in (designer, craftsman, shop, tutor, hairdresser, driver, employee, two_accounts)}


# The judge
def engine(y: Year, papers: list[Document]) -> tuple[dict, list[str], rules.Result]:
    """What the rules answer: the boxes, the points to check without the ones said to everybody, and the whole result."""
    res = rules.compute(papers, YEAR, activity=y.answer, vl=False)
    return {b: round(v, 2) for b, v in sorted(res.boxes.items()) if round(v, 2)}, [f for f in res.flags if not f.startswith(ALWAYS_SAID)], res


def differ(a: dict, b: dict) -> bool:
    return any(abs(a.get(box, 0.0) - b.get(box, 0.0)) >= 1 for box in {*a, *b})


def same_papers(y: Year):
    """(what is done to the papers, the papers): nothing here may move a box or add a question."""
    papers, moved = y.papers(), deepcopy(y)
    yield "files in the other order", papers[::-1]
    yield "a statement for each month", y.invoices + y.statements(monthly=True)
    yield "the statements given twice", papers + y.statements(tag="-copie")
    yield "the year and its months", papers + y.statements(monthly=True)
    if y.invoices:
        scan = deepcopy(y.random.choice(y.invoices))
        scan.file = "scan.pdf"
        yield "an invoice given twice", papers + [scan]
    for m in range(1, 13):
        moved.move(date(YEAR, m, 15), f"CB QUINCAILLERIE {m:02d}", -40.0 - m)
    yield "more spending", moved.papers()


def problems(y: Year, thorough: bool = True) -> list[str]:
    """What the engine gets wrong on this year, one sentence each. `thorough` also gives it the papers in other ways."""
    papers, right = y.papers(), y.boxes()
    boxes, asked, res = engine(y, papers)
    found = [f"boxes {boxes}, should be {right}"] if differ(boxes, right) else []
    found += [f"never asked: {word}" for word in y.asks if not any(word in f for f in asked)]
    found += [f"asked for nothing: {f}" for f in asked if not any(word in f for word in y.asks)]
    if abs(sum(r.amount_ht for r in res.receipts) - sum(boxes.values())) >= 0.02:
        found.append("the receipts shown do not add up to the boxes")
    told = "\n".join([p["text"] for r in res.receipts for p in r.proof] + [a["label"] for a in res.aside] + asked)
    found += [f"money received that the summary never mentions: {m.label}" for m in y.moves if m.amount > 0 and m.label not in told]
    if not thorough:
        return found
    for how, others in same_papers(y):
        other, more, _ = engine(y, others)
        if differ(other, boxes):
            found.append(f"{how}: boxes {other} instead of {boxes}")
        elif len(more) > len(asked):
            found.append(f"{how}: a new question, {[f for f in more if f not in asked]}")
    declared, more, _ = engine(y, papers + [y.declared()])
    if differ(declared, boxes) or any("écart" in f.lower() for f in more):
        found.append(f"declared to the euro: boxes {declared}, {[f for f in more if f not in asked]}")
    if not any("écart" in f.lower() for f in engine(y, papers + [y.declared(less=137.0)])[1]):
        found.append("137 € missing in a declaration, and nothing says so")
    return found


def show(y: Year) -> None:
    for d in y.invoices:
        i = d.invoice
        print(f"{i.number}  {i.date}  {i.client}: " + ", ".join(f"{line.label} {line.amount_ht:.2f} {line.category}" for line in i.lines) + f"  ({i.total_ttc:.2f} with VAT)")
    for m in sorted(y.moves, key=lambda m: m.day):
        print(f"account {m.account}  {m.day}  {m.amount:>10.2f}  {m.label}" + (f"  -> {m.income}" if m.income else ""))
    boxes, asked, _ = engine(y, y.papers())
    print(f"\nright answer {y.boxes()}, to ask {y.asks}\nengine       {boxes}", *asked, sep="\n  ")


def main(args: list[str]) -> int:
    first, trades = args[0] if args else "50", args[1:] or list(TRADES)
    trade, _, number = first.rpartition("-")
    if not number.isdigit() or not {trade or trades[0], *trades} <= {*TRADES}:
        print(__doc__, "Trades: " + ", ".join(TRADES), sep="\n")
        return 2
    if trade:
        show(y := Year(trade, int(number)))
        found = problems(y)
        print("", *(found or ["No problem."]), sep="\n")
        return bool(found)
    n, start, wrong = int(number), time.perf_counter(), 0
    for trade in trades:
        found = {y.name: p for y in (Year(trade, seed) for seed in range(n)) if (p := problems(y))}
        wrong += len(found)
        print(f"{trade:14}{n - len(found):5} right of {n}")
        for name, said in found.items():
            print(f"    {name}: {said[0][:230]}" + (f" (and {len(said) - 1} more)" if len(said) > 1 else ""))
    print(f"\n{n * len(trades)} years, {time.perf_counter() - start:.0f} s: " + (f"{wrong} with a problem. One in full: python testset/years.py <name>" if wrong else "all right."))
    return bool(wrong)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
