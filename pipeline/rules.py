"""Tax rules for the micro regime, applied to extracted documents. No LLM in here on purpose:
every euro in the output can be traced to a document, a date and a rule.

Rule set (see impia/research/2042-c-pro-rules.md):
- Declare the turnover CASHED between 1 Jan and 31 Dec of the year, excl. VAT, before abattement.
- Credit notes refunded in the year reduce turnover. Supplier purchases and personal transfers never count.
- Category decides the box: sales -> 5KO, services (BIC) -> 5KP, BNC -> 5HQ; with versement libératoire -> 5TA/5TB/5TE.
- Box 5HY is never used for micro-entrepreneur turnover.
- Cashed amounts are compared with the URSSAF recap (per quarter when payment dates are known).
- A payment platform (Stripe, PayPal, Malt…) pays out net of its commission; the commission is not deductible, so the
  invoiced amount is declared, not the payout (URSSAF, « Déterminer mon chiffre d'affaires », read 2026-12-21).
"""
from __future__ import annotations
import re
from collections import Counter, defaultdict
from .dates import is_iso_day
from dataclasses import dataclass, field
from .fr import eur as _eur, eur_signed as _eur_signed, fr_date as _fr_date, plural as _plural
from .schema import DOUBTFUL, Document, Invoice, BankLine, UrssafRecap, UrssafQuarter

BOXES = {"BIC_VENTES": ("5KO", "5TA"), "BIC_SERVICES": ("5KP", "5TB"), "BNC": ("5HQ", "5TE")}
TOL = 0.5  # euros
GROUP_QUARTER_GAPS_FROM = 3   # from this many quarter gaps (same category), one grouped flag instead of one per quarter
CAT_LABEL = {"BIC_VENTES": "ventes", "BIC_SERVICES": "prestations BIC", "BNC": "BNC"}   # what the user reads in flags

NOT_A_MOVEMENT = re.compile(r"^\s*(solde|total|sous-total|report|nouveau solde|ancien solde|balance)\b", re.I)

NOT_TURNOVER = re.compile(
    r"\b(maman|papa|cadeau|anniv|livret|epargne|épargne|depuis mon|vers mon|interne|rembours|amazon|"
    r"remboursement|pret|prêt|caf|pole emploi|pôle emploi|salaire|loyer re[cç]u|"
    r"urssaf|dgfip|impots?|impôts?|tresor public|trésor public|finances publiques|cpam|ameli)\b", re.I)

# Payment platforms and marketplaces whose payouts arrive net of their commission (matched on the folded label).
PLATFORM = re.compile(r"\b(stripe|paypal|sumup|malt|izettle|zettle|mollie|gocardless|payplug|stancer|shopify|etsy|"
                      r"fiverr|upwork|uber|deliveroo|comeup)\b")
PLATFORM_FEE_MAX = 0.15       # a payout up to 15 % (+1 €) under the invoice is a commission; further below, a partial payment

# An all-digit invoice number of up to 5 digits (« 12 », « 2026 ») is also a day, a street number or a year: in a bank
# label it only counts after an invoice word, or bare when the movement is exactly the invoice amount.
WEAK_NUMBER_DIGITS = 5
INVOICE_WORD = r"(?<![a-z0-9])(?:facture|fact|fac|fa|f|invoice|inv|reference|ref|numero|num|no|n)\s*[.:#°º-]*\s*(?:n\s*[°º]\s*)?0*"


def _platform(label: str) -> str:
    """'VIR STRIPE PAYOUT' -> 'Stripe'; '' when the label names no known platform."""
    m = PLATFORM.search(_fold(label))
    return m.group(1).capitalize() if m else ""


def _is_commission(invoiced: float, cashed: float) -> bool:
    return 0 < invoiced - cashed <= PLATFORM_FEE_MAX * invoiced + 1


@dataclass
class Receipt:
    date: str
    amount_ht: float
    category: str
    source: str              # e.g. "facture K-3 · virement 30/08/2026"
    inferred_date: bool = False


@dataclass
class Result:
    year: int
    versement_liberatoire: bool
    boxes: dict = field(default_factory=dict)          # {"5HQ": 7500.0}
    receipts: list = field(default_factory=list)       # Receipt objects (the audit trail)
    excluded: list = field(default_factory=list)       # strings
    flags: list = field(default_factory=list)          # what to check before declaring: anything that may change a box or an amount
    info: list = field(default_factory=list)           # what was done and changes nothing for the user; when in doubt, use flags
    activity: str = ""                                 # the activity the boxes follow, as text
    activity_source: str = ""                          # "user" (answered on the page), "documents" (read there), "unknown"
    documents: list = field(default_factory=list)      # one dict per document given: what it was read as, whether it counted

    def to_dict(self):
        return {"year": self.year, "versement_liberatoire": self.versement_liberatoire,
                "boxes": {k: round(v, 2) for k, v in self.boxes.items()},
                "receipts": [r.__dict__ for r in self.receipts], "excluded": self.excluded, "flags": self.flags, "info": self.info,
                "activity": self.activity, "activity_source": self.activity_source, "documents": self.documents}


MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")


def quarter(date: str) -> str | None:
    """'2026-08-30' -> 'T3'; None when the month cannot be read (the caller then compares the year only)."""
    m = re.match(r"^\d{4}-(\d{1,2})", date or "")
    return "T" + str((int(m.group(1)) - 1) // 3 + 1) if m and 1 <= int(m.group(1)) <= 12 else None


def _expected_ttc(inv: Invoice) -> float:
    return abs(inv.total_ttc if inv.total_ttc is not None else inv.total_ht * (1 + inv.vat_rate / 100))


def _find_bank_lines(inv: Invoice, bank_lines: list[BankLine], taken=frozenset()) -> tuple[list[BankLine], str]:
    """All bank movements paying an invoice: by invoice number in the label (several lines = instalments),
    else one line by amount + client. Returns (lines, "number" | "amount" | ""). A line found by amount is
    never given to two invoices (`taken`): two 100 € invoices to the same client are not paid by one 100 €
    transfer. A line found by number may be shared (one transfer paying F-1 and F-2); compute() splits it."""
    num = inv.number.strip()
    expected = _expected_ttc(inv)
    sign = -1 if inv.is_credit_note else 1
    if num.isdigit() and len(num) <= WEAK_NUMBER_DIGITS:
        after_word = re.compile(INVOICE_WORD + num + r"(?![\w/-])(?![.,]\d)")
        bare = re.compile(r"(?<![\w/.,-])" + num + r"(?![\w/-])(?![.,]\d)")
        cands = [l for l in bank_lines if after_word.search(_fold(l.label))
                 or (bare.search(l.label) and abs(abs(l.amount) - expected) < TOL)]
    else:
        cands = [l for l in bank_lines if num and re.search(r"(?<![\w-])" + re.escape(num) + r"(?![\w-])", l.label)]
    cands = [l for l in cands if l.amount * sign > 0]
    if cands:
        return cands, "number"
    # fallback: same amount and a client word (4+ letters, accents ignored) in the label
    client_toks = [t for t in re.findall(r"\w+", _fold(inv.client)) if len(t) >= 4]
    cands = [l for l in bank_lines if id(l) not in taken and l.amount * sign > 0 and abs(abs(l.amount) - expected) < TOL
             and any(t in _fold(l.label) for t in client_toks)]
    return cands[:1], ("amount" if cands else "")


def _pair_platform_payouts(invoices: list[Invoice], bank_lines: list[BankLine], claims: dict) -> dict:
    """Payouts whose label names a platform but no invoice (« STRIPE PAYMENTS UK »): an invoice that nothing else pays
    is attached to a payout only when the pairing is unambiguous both ways — one payout fits the invoice (its amount
    less a plausible commission, not dated before it) and that payout fits no other unpaid invoice.
    Returns {id(invoice): bank line}."""
    unpaid = [i for i in invoices if not i.is_credit_note and not _find_bank_lines(i, bank_lines)[0]]
    payouts = [l for l in bank_lines if l.amount > 0 and id(l) not in claims and _platform(l.label)]
    fits = lambda i, l: _is_commission(_expected_ttc(i), l.amount) and not (is_iso_day(i.date) and l.date < i.date)
    by_inv = {id(i): [l for l in payouts if fits(i, l)] for i in unpaid}
    by_line = Counter(id(l) for ls in by_inv.values() for l in ls)
    return {k: ls[0] for k, ls in by_inv.items() if len(ls) == 1 and by_line[id(ls[0])] == 1}


def _share(pl: BankLine, inv: Invoice, claims: dict) -> BankLine:
    """One transfer whose label names several invoices pays each of them its own amount when the sum matches,
    its share otherwise. Never more in total than the transfer itself."""
    invs = claims.get(id(pl), [])
    if len(invs) <= 1:
        return pl
    exp = {id(i): _expected_ttc(i) for i in invs}
    total = sum(exp.values())
    if abs(total - abs(pl.amount)) < TOL:
        part = exp[id(inv)]
    else:
        part = abs(pl.amount) * exp[id(inv)] / total if total else abs(pl.amount) / len(invs)
    return BankLine(pl.date, pl.label, part if pl.amount >= 0 else -part)


def _merge_recaps(docs: list[Document], year: int, default_cat: str) -> tuple:
    """Every URSSAF document of the dossier, as one récapitulatif: four quarterly PDFs equal one annual one,
    an attestation next to the historique does not double anything. Returns (recap or None, flags)."""
    recaps = [d.urssaf for d in docs if d.urssaf]
    flags = []
    if not recaps:
        return None, flags
    if default_cat in BOXES:
        # same principle as for invoice lines: one activity, one category, whatever the recap's wording
        for r in recaps:
            for q in r.quarters:
                q.category = default_cat
    for r in recaps:
        if not r.year and r.quarters:
            r.year = year
            flags.append(f"Année d'un récapitulatif URSSAF non lue : supposée {year}. Vérifiez le document.")
    same = [r for r in recaps if r.year == year]
    if not same:
        return recaps[0], flags
    amounts: dict = {}
    for r in same:
        for q in r.quarters:
            key = (q.quarter, q.category)
            if key in amounts and abs(amounts[key] - q.amount) >= TOL:
                flags.append(f"URSSAF {_period_label(q.quarter)} ({CAT_LABEL.get(q.category, q.category)}) : deux montants différents dans vos documents, "
                             f"{_eur(amounts[key])} et {_eur(q.amount)} ; {_eur(amounts[key])} retenu, à vérifier.")
                continue
            amounts.setdefault(key, q.amount)
    amounts, more = _by_quarter(amounts)
    flags += more
    vls = [r.versement_liberatoire for r in same if r.versement_liberatoire is not None]
    vl = True if any(vls) else (False if vls else None)
    merged = UrssafRecap(year, vl, [UrssafQuarter(q, c, a) for (q, c), a in sorted(amounts.items())])
    return merged, flags


def _period_label(period: str) -> str:
    return "total annuel" if period == "AN" else MONTHS[int(period[1:]) - 1] if period[0] == "M" else period


def _by_quarter(amounts: dict) -> tuple[dict, list[str]]:
    """{(T1..T4, category): amount} from what was declared by quarter, by month or for the year. Months add up to
    their quarter; a quarter declared as such wins over its months. The yearly total of an attestation stays ("AN")
    when it is all there is, or when it contradicts the periods."""
    out: dict = {}
    months: dict = defaultdict(float)
    for (period, cat), amount in amounts.items():
        if period[0] == "M":
            months[(f"T{(int(period[1:]) - 1) // 3 + 1}", cat)] += amount
        elif period != "AN":
            out[(period, cat)] = amount
    for key, amount in months.items():
        out.setdefault(key, round(amount, 2))
    flags = []
    for (period, cat), yearly in amounts.items():
        if period != "AN":
            continue
        periods = [a for (_, c), a in out.items() if c == cat]
        if not periods:
            out[("AN", cat)] = yearly
        elif abs(sum(periods) - yearly) >= 1:
            flags.append(f"URSSAF ({CAT_LABEL.get(cat, cat)}) : {_eur(yearly)} pour l'année sur votre attestation, {_eur(sum(periods))} en additionnant vos déclarations. "
                         "Il manque peut-être une déclaration : à vérifier.")
            for key in [k for k in out if k[1] == cat]:
                del out[key]
            out[("AN", cat)] = yearly
    return out, flags


def _majority_activity(docs: list[Document]) -> str:
    """The issuer's activity as most documents state it (a credit note or a receipt may carry a weaker string)."""
    c = Counter(d.issuer.activity.strip() for d in docs if d.issuer.activity and d.issuer.activity.strip())
    if not c:
        return ""
    # prefer the longest among the most frequent: "Ostéopathe (BNC)" beats "Ostéopathe"
    top = max(c.values())
    return max((a for a, n in c.items() if n == top), key=len)


def _fold(s: str) -> str:
    """lowercase, accents stripped: bank labels are usually unaccented capitals."""
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch)).lower()


def _own_name_tokens(docs: list[Document]) -> set[str]:
    """Surname tokens of the issuer, to spot transfers from their own personal account."""
    toks = set()
    for d in docs:
        for t in re.split(r"[\s\-]+", d.issuer.name or ""):
            t = re.sub(r"[^\w]", "", t)
            if len(t) >= 4 and t.isupper():
                toks.add(_fold(t))
    return toks


def _activity_is_mixed(activity: str) -> bool:
    a = activity.lower()
    return "+" in a or ("vente" in a and ("prestation" in a or "main" in a or "service" in a))


def _activity_category(activity: str) -> str:
    """Category implied by the issuer's declared activity; UNKNOWN when mixed or unclear."""
    a = activity.lower()
    if _activity_is_mixed(a):
        return "UNKNOWN"
    if "bnc" in a or "libéral" in a or "liberal" in a:
        return "BNC"
    if "vente" in a:
        return "BIC_VENTES"
    if "prestation" in a or "service" in a:
        return "BIC_SERVICES"
    return "UNKNOWN"


def _dedupe_invoices(docs: list[Document]) -> tuple[list[Document], list[tuple[str, int]]]:
    """The same invoice dropped twice (two exports, a PDF and its scan) must count once. Same number, date, amount and
    kind = same invoice; an invoice without a number is never merged with another."""
    seen: set = set()
    kept, dups = [], Counter()
    for d in docs:
        inv = d.invoice
        num = inv.number.strip()
        key = (_fold(num), inv.date, round(abs(inv.total_ht), 2), bool(inv.is_credit_note)) if num else None
        if key is not None and key in seen:
            dups[num] += 1
            continue
        if key is not None:
            seen.add(key)
        kept.append(d)
    return kept, [(num, n + 1) for num, n in dups.items()]


def _bank_lines(docs: list[Document]) -> tuple[list[BankLine], int, int]:
    """Movements of every statement, minus balance / total lines, minus movements already seen in ANOTHER statement
    (monthly PDFs next to the yearly export, or the same file twice). A same-day repeat inside one statement is real
    (two identical card payments) and is kept. Only real statements feed the cash side: an extractor may hallucinate
    a "bank" block on an invoice whose footer says "Paiement par virement…", and that must never count as a receipt."""
    seen: dict = {}
    out, dup, undated = [], 0, 0
    for i, d in enumerate(docs):
        if not (d.bank and d.doc_type == "bank_statement"):
            continue
        for l in d.bank.lines:
            if NOT_A_MOVEMENT.search(l.label):
                continue
            if not is_iso_day(l.date):          # the schema already tried every known format: this one is unreadable
                undated += 1
                continue
            key = (l.date, _fold(l.label).strip(), round(l.amount, 2))
            if key in seen and seen[key] != i:
                dup += 1
                continue
            seen.setdefault(key, i)
            out.append(l)
    return out, dup, undated


def _document_summary(d: Document) -> dict:
    """What the récapitulatif says about each file: read as what, did it count. The tester sheet needs this list."""
    name = (d.file or "").replace("\\", "/").rsplit("/", 1)[-1] or "document"
    if d.doc_type in ("invoice", "credit_note") and d.invoice:
        inv = d.invoice
        kind = "Avoir" if (d.doc_type == "credit_note" or inv.is_credit_note) else "Facture"
        detail = f"n° {inv.number.strip() or '?'} · {inv.date or 'date ?'} · {_eur(inv.total_ht)} HT"
        used = True
    elif d.doc_type == "bank_statement" and d.bank:
        n = len(d.bank.lines)
        kind, detail, used = "Relevé bancaire", _plural(n, "mouvement"), n > 0
    elif d.urssaf:
        kind, detail, used = "Récapitulatif URSSAF", f"{d.urssaf.year or 'année ?'} · {_plural(len(d.urssaf.quarters), 'période')}", True
    elif d.doc_type == "expense":
        kind, detail, used = "Achat ou dépense", "hors chiffre d'affaires", False
    elif d.doc_type == "unread":
        kind, detail, used = "Non lu", "ce fichier n'a pas pu être lu", False
    else:
        kind, detail, used = "Non reconnu", "ni facture, ni relevé, ni récapitulatif URSSAF", False
    return {"file": name, "kind": kind, "detail": detail, "used": used, "notes": list(d.notes), "verified": list(d.verified), "confidence": d.confidence}


MAX_DOUBTS = 5       # beyond that the récapitulatif sends to the list of files


def _doubt_flags(documents: list[dict]) -> list[str]:
    """One point to check per file whose reading could not be confirmed. A file left out already has its own flag."""
    doubtful = [s for s in documents if s["used"] and s["confidence"] < DOUBTFUL]
    flags = [" ".join([f"Lecture à vérifier : « {s['file']} ».", *s["notes"][:3]]) for s in doubtful[:MAX_DOUBTS]]
    more = len(doubtful) - MAX_DOUBTS
    if more > 0:
        flags.append(f"{more} autre{'s' if more > 1 else ''} document{'s' if more > 1 else ''} à vérifier : voir les remarques dans « Documents lus ».")
    return flags


MAX_SUBSET_RECEIPTS, MAX_SUBSET_TARGET = 200, 200_000


def _subset_with_sum(receipts: list, target: float) -> list | None:
    """A subset of receipts whose amounts add up to `target` (±1 €), or None. Whole euros keep the search small."""
    if len(receipts) > MAX_SUBSET_RECEIPTS or target > MAX_SUBSET_TARGET:   # O(n × target) in time and memory: refuse to try
        return None
    reach = {0: []}
    cap = int(round(target)) + 1
    for r in receipts:
        a = int(round(r.amount_ht))
        for total, subset in list(reach.items()):
            t = total + a
            if t <= cap and t not in reach:
                reach[t] = subset + [r]
    for subset in reach.values():
        if subset and abs(sum(x.amount_ht for x in subset) - target) <= 1:
            return subset
    return None


def _apply_urssaf_split(res: Result, recap: UrssafRecap) -> None:
    """Mixed activity only. The per-line categories are the extractor's guess; the quarterly URSSAF declarations
    are the user's own split of the same turnover. When the year's receipts add up to what was declared but the
    split between categories differs, receipts are re-labelled to the declared split if a consistent re-labelling
    exists, and the flag says which ones moved. Otherwise the boxes are left alone and the user is told to check."""
    declared, cashed = defaultdict(float), defaultdict(float)
    for q in recap.quarters:
        declared[q.category] += q.amount
    for r in res.receipts:
        cashed[r.category] += r.amount_ht
    cats = sorted(c for c in declared if c in BOXES)
    if len(cats) < 2 or abs(sum(cashed.values()) - sum(declared.values())) >= 1:
        return
    if all(abs(cashed[c] - declared[c]) < 1 for c in set(cashed) | set(declared)):
        return
    split = lambda d: " / ".join(f"{_eur(d[c])} {CAT_LABEL[c]}" for c in cats)
    seen = f"Activité mixte : vos factures donnent {split(cashed)}, vos déclarations URSSAF {split(declared)} pour le même total. "
    by_amount = sorted(cats, key=lambda c: declared[c])
    assignment = {}
    remaining = [r for r in res.receipts if r.amount_ht > 0] if all(r.amount_ht > 0 for r in res.receipts) else []
    for c in by_amount[:-1]:
        subset = _subset_with_sum(remaining, declared[c]) if remaining else None
        if subset is None:          # credit notes in the mix, or no subset fits: nothing is guessed
            res.flags.append(seen + "Vérifiez la catégorie de chaque facture avant de déclarer.")
            return
        for r in subset:
            assignment[id(r)] = c
        remaining = [r for r in remaining if id(r) not in assignment]
    moved = []
    for r in res.receipts:
        new = assignment.get(id(r), by_amount[-1])
        if new != r.category:
            r.category = new
            moved.append(r.source.split(" · ")[0])
    res.flags.append(seen + f"Les cases suivent la répartition URSSAF ({', '.join(moved[:4])}{'…' if len(moved) > 4 else ''} "
                     f"reclassé{'s' if len(moved) > 1 else ''}) : vérifiez la nature de chaque facture.")


def compute(docs: list[Document], year: int, activity: str | None = None, vl: bool | None = None, person: int = 1) -> Result:
    """`activity` and `vl` are what the user tells us. They win over what the documents suggest; when the user
    says nothing (None), the documents decide and the récapitulatif says so. A user answer that contradicts the
    documents is applied, and flagged."""
    invoices, dup_invoices = _dedupe_invoices([d for d in docs if d.doc_type in ("invoice", "credit_note") and d.invoice])
    bank_lines, dup_bank, undated_bank = _bank_lines(docs)
    user_activity, doc_activity = activity, _majority_activity(docs)
    if activity is None:
        activity = doc_activity
    activity_source = "user" if user_activity is not None else ("documents" if doc_activity else "unknown")
    default_cat = _activity_category(activity)
    is_mixed = _activity_is_mixed(activity)
    if activity_source == "documents" and default_cat not in BOXES and not is_mixed:
        activity_source = "unknown"           # the documents name an activity the rules cannot place
    recap, recap_flags = _merge_recaps(docs, year, default_cat)

    if vl is None:
        vl = bool(recap.versement_liberatoire) if recap and recap.versement_liberatoire is not None else False
        vl_known = recap is not None and recap.versement_liberatoire is not None
    else:
        vl_known = True
    res = Result(year=year, versement_liberatoire=vl, activity=activity, activity_source=activity_source)
    res.documents = [_document_summary(d) for d in docs]
    if not vl_known:
        res.flags.append("Option versement libératoire inconnue : supposée NON. Vérifiez sur votre récapitulatif URSSAF.")
    unused = [s for s in res.documents if not s["used"]]
    if unused:
        res.flags.append(f"{_plural(len(unused), 'document')} non pris en compte : "
                         + ", ".join(f"{s['file']} ({s['kind'].lower()})" for s in unused[:6]) + ("…" if len(unused) > 6 else "")
                         + ". Si c'est une facture, un relevé ou un récapitulatif URSSAF, le fichier n'a pas été lu correctement : à vérifier.")
    res.flags.extend(_doubt_flags(res.documents))
    res.flags.extend(recap_flags)
    for num, n in dup_invoices:
        res.flags.append(f"{num} : déposée {n} fois, comptée une fois.")
    if undated_bank:
        res.flags.append(f"{_plural(undated_bank, 'mouvement bancaire')} à date illisible : ignoré{'s' if undated_bank > 1 else ''}. "
                         "Vérifiez le relevé si un encaissement manque.")
    if dup_bank:
        res.flags.append(f"{_plural(dup_bank, 'mouvement')} présent{'s' if dup_bank > 1 else ''} dans plusieurs relevés "
                         f"(périodes qui se recouvrent) : compté{'s' if dup_bank > 1 else ''} une fois.")
    if user_activity is not None and doc_activity:
        doc_cat = _activity_category(doc_activity)
        if doc_cat in BOXES and not is_mixed and doc_cat != default_cat:
            res.flags.append(f"Vous avez indiqué « {activity} » ; vos documents mentionnent « {doc_activity} » ({CAT_LABEL[doc_cat]}). "
                             "Les cases suivent votre réponse : vérifiez-la avant de déclarer.")
    unknown_used = False

    have_bank = bool(bank_lines)
    matched_bank_ids, taken = set(), set()
    claims: dict = defaultdict(list)          # id(bank line) -> invoices whose number its label carries
    if have_bank:
        for d in invoices:
            found, how = _find_bank_lines(d.invoice, bank_lines)
            if how == "number":
                for pl in found:
                    claims[id(pl)].append(d.invoice)
    platform_pair = _pair_platform_payouts([d.invoice for d in invoices], bank_lines, claims) if have_bank else {}
    shared_told = set()

    # 1. invoices and credit notes -> receipts, dated by the bank movement
    for d in invoices:
        inv = d.invoice
        undated = False
        if have_bank:
            paid, how = _find_bank_lines(inv, bank_lines, taken)
            if not paid and id(inv) in platform_pair and id(platform_pair[id(inv)]) not in taken:
                paid, how = [platform_pair[id(inv)]], "platform"
            if not paid:
                if inv.date[:4] <= str(year):
                    res.excluded.append(f"{inv.number} ({_fr_date(inv.date)}) : aucun encaissement trouvé sur le relevé {year} -> non déclarée en {year}")
                continue
            for pl in paid:
                matched_bank_ids.add(id(pl))
                taken.add(id(pl))
                others = claims.get(id(pl), [])
                if len(others) > 1 and id(pl) not in shared_told:
                    shared_told.add(id(pl))
                    exact = abs(sum(_expected_ttc(i) for i in others) - abs(pl.amount)) < TOL
                    res.flags.append(f"Virement du {_fr_date(pl.date)} « {pl.label} » ({_eur(pl.amount)}) : règle {len(others)} factures "
                                     f"({', '.join(i.number for i in others)}), " + ("réparti par facture." if exact else
                                     "montant différent du total des factures, réparti au prorata. À confirmer."))
            paid = [_share(pl, inv, claims) for pl in paid]
            in_year = [pl for pl in paid if pl.date[:4] == str(year)]
            if not in_year:
                res.excluded.append(f"{inv.number} : encaissée le {_fr_date(paid[0].date)}, hors {year}")
                continue
            if len(paid) > len(in_year):
                res.flags.append(f"{inv.number} : payée en plusieurs fois, seule la part encaissée en {year} est retenue.")
            # one synthetic movement = the sum received this year (instalments), dated at the last one
            line = BankLine(max(pl.date for pl in in_year), " + ".join(pl.label for pl in in_year), sum(pl.amount for pl in in_year))
            if len(in_year) > 1:
                res.flags.append(f"{inv.number} : {len(in_year)} virements ({', '.join(pl.date for pl in in_year)}), montants additionnés.")
            pay_date, inferred = line.date, False
        else:
            line = None
            pay_date, inferred = (inv.paid_date, False) if is_iso_day(inv.paid_date) else (inv.date, True)
            if not is_iso_day(pay_date):     # no statement to date it, and the invoice date could not be read
                undated = True
                res.flags.append(f"{inv.number} : date « {pay_date or 'absente'} » non reconnue ; comptée en {year}, à confirmer.")
        if pay_date[:4] != str(year) and not undated:
            res.excluded.append(f"{inv.number} : encaissée le {_fr_date(pay_date)}, hors {year}")
            continue
        sign = -1 if inv.is_credit_note else 1
        # A credit note's lines count negative whatever sign the reader gave them. An invoice's lines keep their
        # own sign, so a « Remise » or « Acompte déjà versé » line subtracts instead of adding.
        signed = (lambda a: -abs(a)) if sign < 0 else (lambda a: a)
        lines = list(inv.lines) or [type("L", (), {"label": "", "amount_ht": inv.total_ht, "category": "UNKNOWN"})()]
        # Cash basis: what counts is what the bank received. When the movement is matched by invoice
        # number, its amount (back to HT if VAT applies) is the truth; the invoice text is only a hint.
        # This also neutralises an amount misread by the extractor and handles partial payments.
        if have_bank and line is not None:
            cashed_ht = round(abs(line.amount) / (1 + inv.vat_rate / 100), 2)
            invoiced_ht = round(abs(sum(signed(l.amount_ht) for l in lines)) or abs(inv.total_ht), 2)
            names = sorted({_platform(pl.label) for pl in in_year})
            if (sign > 0 and all(names) and len(paid) == len(in_year) and abs(cashed_ht - invoiced_ht) >= 1
                    and _is_commission(invoiced_ht, cashed_ht)):
                # Net payout of a platform: the commission is a non-deductible expense, the invoice is the turnover.
                fee = round(invoiced_ht * (1 + inv.vat_rate / 100) - abs(line.amount), 2)
                res.flags.append(f"{inv.number} : versement {' + '.join(names)} de {_eur(line.amount)} le {_fr_date(line.date)}, soit {_eur(fee)} "
                                 f"de commission retenue par la plateforme. Le chiffre d'affaires se déclare avant commission : "
                                 f"montant facturé retenu ({_eur(invoiced_ht)} HT)."
                                 + (" Rapprochement fait sur le montant, sans numéro de facture dans le libellé : à confirmer." if how == "platform" else ""))
            elif abs(cashed_ht - invoiced_ht) >= 1:
                res.flags.append(f"{inv.number} : facture {_eur(invoiced_ht)} HT, encaissé {_eur(cashed_ht)} HT le {_fr_date(line.date)}. Montant encaissé retenu.")
                scale = cashed_ht / invoiced_ht if invoiced_ht else 0
                lines = [type("L", (), {"label": l.label, "amount_ht": (signed(l.amount_ht) * scale if invoiced_ht else cashed_ht * sign), "category": l.category})() for l in lines]
                signed = lambda a: a                 # already signed and scaled
        per_cat: dict = defaultdict(float)           # one receipt per category and invoice: discount lines net out
        for l in lines:
            # A single-activity issuer can only have one category: the declared activity wins over
            # the per-line guess. Only mixed activities (sales + services) rely on line classification.
            cat = default_cat if default_cat in BOXES else (l.category if l.category in BOXES else default_cat)
            if cat not in BOXES:
                cat = "BIC_SERVICES"
                if is_mixed:
                    res.flags.append(f"{inv.number} : catégorie inconnue, classée en prestations de services. À confirmer.")
                else:
                    unknown_used = True          # one sentence for the whole dossier, below, not one per invoice
            per_cat[cat] += signed(l.amount_ht)
        for cat, amt in per_cat.items():
            if abs(amt) < 0.005:
                continue
            res.receipts.append(Receipt(pay_date, amt, cat,
                                        f"{'avoir' if sign < 0 else 'facture'} {inv.number} · {'date facture' if inferred else ('virement ' if have_bank else 'payée le ') + pay_date}",
                                        inferred))
        if inv.vat_rate:
            res.flags.append(f"{inv.number} : TVA {inv.vat_rate:.0f} % retirée, montant HT retenu.")
    if any(r.inferred_date for r in res.receipts):
        res.flags.append("Aucun relevé bancaire : encaissement supposé à la date de facture. Ajoutez vos relevés pour vérifier.")

    # 2. bank credits not explained by an invoice
    own = _own_name_tokens(docs)
    net_payouts = []                              # platform payouts counted without an invoice: told once, below
    for l in bank_lines:
        if id(l) in matched_bank_ids or l.amount <= 0 or l.date[:4] != str(year):
            continue
        if NOT_TURNOVER.search(l.label):
            res.excluded.append(f"Relevé du {_fr_date(l.date)} « {l.label} » {_eur(l.amount)} : hors chiffre d'affaires (personnel, remboursement, épargne ou organisme)")
            continue
        if own and any(t in re.sub(r"[^\w ]", " ", _fold(l.label)).split() for t in own):
            res.excluded.append(f"Relevé du {_fr_date(l.date)} « {l.label} » {_eur(l.amount)} : virement à votre propre nom, considéré comme personnel. À confirmer.")
            continue
        cat = default_cat if default_cat in BOXES else "BIC_SERVICES"
        if default_cat not in BOXES and not is_mixed:
            unknown_used = True
        res.receipts.append(Receipt(l.date, l.amount, cat, f"relevé {l.date} « {l.label} »"))
        if _platform(l.label):
            net_payouts.append(l)
        elif invoices:
            res.flags.append(f"Virement du {_fr_date(l.date)} « {l.label} » ({_eur(l.amount)}) sans facture correspondante : compté, à confirmer.")
    if net_payouts:
        names = sorted({_platform(l.label) for l in net_payouts})
        res.flags.append(f"{_plural(len(net_payouts), 'versement')} de plateforme ({', '.join(names)}) sans facture correspondante, "
                         f"{_eur(sum(l.amount for l in net_payouts))} au total : chaque montant est reçu net de commission. "
                         "Le chiffre d'affaires se déclare avant commission : ajoutez vos factures ou le relevé de la plateforme, "
                         "puis vérifiez le montant brut.")
    if not invoices and have_bank:
        res.flags.append("Pas de factures : chiffre d'affaires reconstitué depuis le relevé. Vérifiez chaque ligne retenue.")

    # 3. totals -> boxes. Mixed activity: the URSSAF split is the user's own; it can re-label the receipts first.
    if default_cat not in BOXES and recap and recap.year == year:
        _apply_urssaf_split(res, recap)
    totals = defaultdict(float)
    for r in res.receipts:
        totals[r.category] += r.amount_ht
    for cat, amt in totals.items():
        code = BOXES[cat][1 if vl else 0]
        if amt < -0.005:
            # The boxes take "chiffre d'affaires brut" / "recettes brutes" (form 2042-C-PRO n°11222*28, revenus 2025,
            # rubriques 5KO/5KP/5HQ and 5TA/5TB/5TE): gross receipts, by nature >= 0. Refunds in excess of the year's
            # receipts are not a negative receipt; nothing goes in the box and the avoirs stay as proof
            # (URSSAF, "Déterminer mon chiffre d'affaires": CA encaissé; a refund after a declaration is corrected
            # by a déclaration rectificative, not by a negative amount). Re-check with the 2027 form.
            res.flags.append(f"Avoirs remboursés supérieurs aux encaissements ({_eur(amt)}) en {code} : aucun montant à déclarer dans cette case ; conservez les avoirs.")
        elif abs(amt) >= 0.005:
            res.boxes[code] = round(amt, 2)
    if vl:
        res.flags.append("Versement libératoire : montants placés en " + ", ".join(sorted(res.boxes)) + " (pas dans 5KO/5KP/5HQ).")
        res.flags.append("Versement libératoire : l'acompte de prélèvement à la source sur ces revenus n'est pas supprimé automatiquement. "
                         "À vérifier dans « Gérer mon prélèvement à la source » sur impots.gouv.fr (source : service-public F23267).")

    # 4. compare with URSSAF
    if recap and recap.year == year:
        inferred = any(r.inferred_date for r in res.receipts) or any(q.quarter == "AN" for q in recap.quarters)     # only the year can be compared
        decl_q, decl_tot = defaultdict(float), defaultdict(float)
        for q in recap.quarters:
            decl_q[(q.quarter, q.category)] += q.amount
            decl_tot[q.category] += q.amount
        if inferred:
            for cat in set(list(totals) + list(decl_tot)):
                if abs(totals[cat] - decl_tot[cat]) >= 1:
                    res.flags.append(f"URSSAF : {_eur(decl_tot[cat])} déclarés en {CAT_LABEL.get(cat, cat)} vs {_eur(totals[cat])} encaissés. Écart {_eur_signed(totals[cat] - decl_tot[cat])}.")
        else:
            cash_q = defaultdict(float)
            for r in res.receipts:
                if quarter(r.date):
                    cash_q[(quarter(r.date), r.category)] += r.amount_ht
            gaps = []   # (quarter, category, declared, cashed, diff), quarters in order
            for key in sorted(set(list(cash_q) + list(decl_q))):
                diff = cash_q[key] - decl_q[key]
                if abs(diff) >= 1:
                    gaps.append((key[0], key[1], decl_q[key], cash_q[key], diff))
            annual_ok = all(abs(totals[c] - decl_tot[c]) < 1 for c in set(list(totals) + list(decl_tot)))
            if gaps and annual_ok:
                # the year adds up but the quarters don't: usually a period misread (monthly history, late
                # declaration). Not an alarm, one line to say the split wasn't checked.
                res.flags.append("URSSAF : total annuel déclaré cohérent avec vos encaissements ; la répartition par trimestre n'a pas pu être vérifiée (périodes illisibles ou déclarations décalées).")
            else:
                # grouped per category: from GROUP_QUARTER_GAPS_FROM gaps, one line instead of a wall of amber
                for cat in sorted({g[1] for g in gaps}):
                    cat_gaps = [g for g in gaps if g[1] == cat]
                    if len(cat_gaps) >= GROUP_QUARTER_GAPS_FROM:
                        total_gap = sum(g[4] for g in cat_gaps)
                        res.flags.append(f"URSSAF : écart sur {len(cat_gaps)} trimestres ({', '.join(g[0] for g in cat_gaps)}) en {CAT_LABEL.get(cat, cat)}, total {_eur_signed(total_gap)}. "
                                         f"Détail : {' · '.join(f'{g[0]} {_eur_signed(g[4])}' for g in cat_gaps)}. À vérifier avant de déclarer.")
                    else:
                        for q, _, decl, cash, diff in cat_gaps:
                            res.flags.append(f"URSSAF {q} : {_eur(decl)} déclarés vs {_eur(cash)} encaissés ({CAT_LABEL.get(cat, cat)}). Écart {_eur_signed(diff)}, à vérifier avant de déclarer.")
    else:
        res.flags.append("Aucun récapitulatif URSSAF : impossible de vérifier la cohérence avec vos déclarations trimestrielles.")

    if unknown_used:
        res.flags.insert(0, "Activité non précisée et non lisible dans vos documents : montants classés en prestations de services "
                            "(5KP, ou 5TB avec versement libératoire). Indiquez votre activité en haut de la page si ce n'est pas la bonne.")
    res.flags.append("Case 5HY : ne rien y inscrire (réservée aux revenus non soumis aux cotisations).")
    return res
