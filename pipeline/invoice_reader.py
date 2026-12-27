"""Invoices and credit notes read by code alone, when what they print proves the reading. No model, no network.

What must hold, all of it:
- one title, one number and one issue date, each next to its label: a due date, an order number or the invoice that a
  credit note refers to never stand in for them, and a day that nothing explains could be the right one;
- totals that confirm each other: HT + TVA = TTC to the cent or, without VAT, the same total twice or lines that add up;
- a client: under « Client », « Facturé à »..., or the only party printed after the issuer's block;
- nothing that makes another amount due: a deposit, a remainder, another currency, an amount no label explains;
- nothing that makes it a purchase, which has the same layout with the micro-entrepreneur as the client.
One of them in doubt and read() returns None: the invoice goes to the model. Tests: pipeline/test_invoice_reader.py.
"""
from __future__ import annotations
import re, unicodedata
from itertools import takewhile
from typing import NamedTuple
from .checks import printed_dates
from .dates import parse_date
from .rules import _activity_category, _activity_is_mixed
from .schema import Document, Invoice, InvoiceLine, Issuer

MAX_TEXT, MAX_LINES = 100_000, 3_000                                # about 500 items printed one cell per line
GLUED = 100_000               # cents: from 1000.00 on, a printed amount may start with a quantity (« 1 150,00 € »: 1 at 150 €)
INDEMNITY = 4000              # cents: the 40 € of recovery costs that every invoice to a company has to mention

# --- from the text to labelled lines and priced items. Patterns are matched on _plain() text: lowercase, no accents ---

_NUM = r"-?(?:\d{1,3}(?:[ .,']\d{3}){1,4}|\d{1,12})"
_EUR = r" ?(?:eur\b|€)"
_AMOUNT = rf"(?:{_NUM}[.,]\d\d(?:{_EUR})?|{_NUM}{_EUR})"
_DAY = (r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2} ?[/.-] ?\d{1,2} ?[/.-] ?(?:\d{4}|\d{2})|\d{1,2}(?:er|st|nd|rd|th)? [a-z]{3,9}\.?,? \d{4}"
        r"|[a-z]{3,9}\.? \d{1,2}(?:st|nd|rd|th)?,? \d{4})")
_CODE = (r"(?P<code>(?=[^ ,;:]*\d)[a-z0-9](?:[^ ,;:]{0,38}[a-z0-9])?)"
         rf"(?:(?: [-–—|·]|,| du| en date du| date ?:)? (?P<on>{_DAY}))?(?: \(?page \d.*)?")          # « NH-07 · 28/01/2026 »
_KIND = (r"(?:(?P<credit>avoir|facture d'avoir|note de credit|credit note)"
         r"|(?:malt )?facture(?: d'acompte| de solde)?|invoice|note d'honoraires)")
_MARK = r"(?:n ?°|no(?=[ .:\d])\.?|numero|number|#)"
_TITLE = re.compile(rf"{_KIND}(?: ?{_MARK})?(?: ?:| [-–—])? ?(?P<v>{_CODE})?")
_HT = r"(?:h\.?t\.?|hors taxes?|excl(?:\.|uding) (?:vat|tax))"
_TTC = r"(?:t\.?t\.?c\.?|toutes taxes(?: comprises)?|incl(?:\.|uding) (?:vat|tax))"
_NAME = r".{1,200}"
_OFF = r"(?:remise(?! (?:en|a|au|aux|des|du)\b)|reduction|rabais|ristourne|discount)\b"                # not « remise en état »
_LABELS = {                   # kind: (label, value). The first kind that fits a whole line wins
    "number": (rf"{_KIND} ?{_MARK}|{_MARK} (?:de |d')?(?:la )?(?:facture|avoir)", _CODE),
    "mark": (_MARK, _CODE),
    "date": (r"date(?: d'(?:emission|edition)| (?:de )?facturation| (?:de )?(?:la )?facture)?|(?:facture )?(?:emise?|etablie?|editee?|creee?|facturee?) le|facture du"
             r"|emission|facturation|date of issue|issue date|invoice date|issued(?: on)?", _DAY),
    "le": (r"(?:(?:fait a )?[a-z'-]+(?: [a-z'-]+){0,3}, )?le", _DAY),                                  # « Antony, le 10 juin 2026 »
    "due_date": (r"(?:date (?:d')?)?(?:echeance|exigibilite)|date (?:limite )?de (?:paiement|reglement)|due date|date due"
                 r"|(?:a )?(?:payer|regler) avant le", _DAY),
    "paid_on": (r"(?:facture |deja )?(?:payee?|reglee?|acquittee?|(?:date )?paid|(?:paiement|reglement) recu)"
                r"(?: par [a-z]+(?: bancaire)?)?", rf"(?:le |on )?{_DAY}(?: par [a-z ]{{2,30}})?\.?"),
    "paid": (r"(?:montant |total |deja )?(?:regle|paye)e?|(?:amount )?paid", _AMOUNT),
    "ht": (rf"(?:montant )?(?:total|montant|net)(?: general| net)? {_HT}", _AMOUNT),
    "vat": (r"(?:dont |total |montant |montant total )?(?:de (?:la )?)?(?:t\.?v\.?a\.?|vat)"
            r"(?:(?: a)? ?\(?(?P<rate>\d{1,2}(?:[.,]\d{1,2})?) ?%\)?)?", _AMOUNT),
    "ttc": (rf"(?:montant )?(?:total|montant|net)(?: general| net)? {_TTC}", _AMOUNT),
    "due": (rf"(?:(?:net|total|montant|somme|reste|solde)(?: net| {_TTC})? )?a (?:payer|regler)(?: {_TTC})?"
            r"|(?:reste|solde|montant|total) du|(?:amount|balance|total) due", _AMOUNT),
    "total": (r"(?:grand )?total(?: general| net| facture| avoir| de la facture| de l'avoir)?"
              r"|montant (?:total|de la facture|de l'avoir)", _AMOUNT),
    "subtotal": (rf"sous[ -]total(?: {_HT})?|subtotal", _AMOUNT),
    "discount": (_OFF + r".{0,80}?", _AMOUNT),
    "client": (r"(?:client|destinataire|customer|facturee? a|adressee a|adresse de facturation|bill(?:ed)? to|invoiced? to)"
               r"(?= ?:|$)", _NAME),
    "attention": (r"a l'attention de", _NAME),
    "seller": (r"(?:emetteur|prestataire|vendeur|seller)(?= ?:|$)", _NAME),
    "other": (r"(?:n ?°|numero|code|ref(?:erence|\.)?) (?:de |du )?client|date de (?:livraison|commande|debut|fin|(?:la )?prestation)"
              r"|(?:(?:n ?°|numero|code|votre|notre) (?:de |du )?)?(?:(?:bon de )?commande|devis|contrat|dossier|ref(?:erence|\.)?|order)\b"
              r"(?: (?:n ?°|number))?|(?:objet|periode|conditions|mode)(?: de (?:paiement|reglement))?(?= ?:|$)", _NAME),
}
_LABELS["unread"] = ("acomptes?|avances?|arrhes|" + "|".join(_LABELS[k][0] for k in ("paid", "ht", "ttc", "due", "total")),
                     r"-?\d[\d .']*")                               # « Reste à payer : 900 »
_FIELDS = {kind: re.compile(rf"(?:{label})(?: ?\((?:en )?(?:€|eur|euros?)\)| en euros)? ?:? ?(?P<v>{value})?")
           for kind, (label, value) in _LABELS.items()}
_TOTALS = ("ht", "vat", "ttc", "due", "total", "subtotal")

# A table: a line that names what is sold and the header words under it, then for each item a text and the amounts that end its
# line or follow it one per line. Between two amounts of an item: nothing, a VAT rate, a quantity.
_WHAT = r"\b(?:designation|description|libelle|prestations?|articles?|produits?|items?|mission|detail|intitule|nature|services?)\b"
_PRICE = re.compile(r"\b(?:montants?|total|amount|prix|price|honoraires|tarif|ht|ttc)\b")
_COUNT = re.compile(r"\b(?:qte|quantites?|qty|quantity|nombre|nbr?e?|unites|units|jours?|heures?|hours|days)\b")
_WORDS = (rf"(?:(?:{_WHAT}|{_PRICE.pattern}|{_COUNT.pattern}"
          r"|(?:no?|ref|reference|unite?|unitaire|u|pu?|tva|vat|taux|rate|remise|date|de|la|en|par|hors|taxes?|net|tjm)\b)[^a-z\d\n]*)+")
_TABLE = re.compile(rf"^(?=.*{_WHAT}){_WORDS}(?:\n(?!.*{_WHAT}){_WORDS}){{0,12}}$", re.M)
_VAT_TABLE = re.compile(r"(?:taux|base|ventilation|detail)\b\D{0,60}\b(?:tva|base|ht)\b\D{0,60}")
_MONEY = re.compile(rf"(?<![\w.,'/-])(?:{_NUM}[.,]\d\d(?!\d|[.,/-]\d| ?%)(?:{_EUR})?|{_NUM}{_EUR})", re.I)
_GAP = r"(?:[ |\n]|\b(?:HT|TTC)\b|\d\d?(?:[.,]\d\d?)? ?%|(?<=\n)\d{1,4}(?=\n))+"
_CELLS = re.compile(rf"{_MONEY.pattern}(?:{_GAP}{_MONEY.pattern})*(?P<last>[ |]*(?:(?:HT|TTC)\b[ |]*)?$)?", re.I | re.M)
_QUANTITY = re.compile(r"(?:^|(?<=\s))(\d{1,6}(?:[.,]\d{1,3})?)(?: ?[^\W\d_]{1,12}[²³.]?)?$")


_CUT = re.compile(r"(?<!\d{4}) [-–—|·] |(?<=\d{4}) [-–—|·] (?!\d\d?[/. ])")           # not « 01/03/2026 - 11/03/2026 »


class _Line(NamedTuple):
    raw: str
    plain: str                # the same in lowercase and without accents, one character for one
    kind: str = ""            # the label it starts with, a key of _LABELS
    value: str = ""           # what is printed after that label, or under it


def _plain(s: str) -> str:
    return "".join(unicodedata.normalize("NFKD", c)[0] for c in s).lower().replace("’", "'")


def _labelled(raw: str) -> _Line:
    plain = _plain(raw)
    for kind, pattern in _FIELDS.items():
        if m := pattern.fullmatch(plain):
            return _Line(raw, plain, kind, raw[m.start("v"):] if m["v"] else "")
    return _Line(raw, plain)


def _lines(text: str) -> list[_Line]:
    """The printed lines, « a - b » cut in two. Nothing when they are too many to be an invoice."""
    if len(text) > MAX_TEXT or len(text.splitlines()) > MAX_LINES:
        return []
    text = re.sub(r"(?<=EUR)(?=[\d-])", " ", text)
    text = re.sub(r"(?<!\S)[-–−] ?(?=\d[\d .']{0,15}(?:[.,]\d\d(?![\d.,/-])| ?(?:EUR|€)))", "-", text)      # a minus, not a separator
    lines: list[_Line] = []
    for line in (_labelled(" ".join(printed.split()).strip(" |")) for printed in text.splitlines()):
        numbered = lambda l: l.kind in ("number", "mark") or _TITLE.fullmatch(l.plain)
        parts = [line] if numbered(line) else [_labelled(part.strip(" |")) for part in _CUT.split(line.raw, maxsplit=20)]
        two = len(parts) > 1 and numbered(parts[0]) and re.match(rf"(?!{_DAY})\S*\d", parts[1].plain)
        lines += [line] if two else parts                           # « N° 12 - 28/01/2026 » is understood, « N° F26 - 012 » is not cut
    return [l for l in lines if l.raw]


def _paired(lines: list[_Line]) -> list[_Line]:
    """The same with each label put back in front of the value printed under it. A column of labels goes with the lines below only
    when these are exactly as many values of the expected types, one name at most among them: else nothing says whose they are."""
    fits = lambda label, line: re.fullmatch(_LABELS[label.kind][1], line.plain) and (not line.kind or label.kind == "paid_on")
    out: list[_Line] = []
    i = 0
    while i < len(lines):
        n = 0
        while i + n < len(lines) and lines[i + n].kind and not lines[i + n].value:
            n += 1
        labels, values, after = lines[i:i + n], lines[i + n:i + 2 * n], lines[i + 2 * n:i + 2 * n + 1]
        typed = [l for l in labels if _LABELS[l.kind][1] != _NAME]
        if (labels and len(values) == n <= len(typed) + 1 and all(map(fits, labels, values))
                and not any(fits(l, a) for l in typed for a in after) and not (out and out[-1].raw.endswith(":"))):
            out += [_Line(f"{l.raw} {v.raw}", f"{l.plain} {v.plain}", l.kind, v.raw) for l, v in zip(labels, values)]
            i += 2 * n
        else:
            out += labels or [lines[i]]
            i += n or 1
    return out


def _table(lines: list[_Line]) -> tuple[list[_Line], str, list[_Line], bool]:
    """(lines above the table, its rows as printed, lines below, whether its header counts something). Without a table, what is
    printed above the first total is the head of the invoice."""
    text = "\n".join(l.plain for l in lines)
    m = next((m for m in _TABLE.finditer(text) if _PRICE.search(m[0])), None)
    top = text.count("\n", 0, m.start()) if m else 0
    first = top + m[0].count("\n") + 1 if m else 0
    ends = lambda l: l.kind in ("paid", *_TOTALS) or _VAT_TABLE.fullmatch(l.plain)
    end = next((i for i in range(first, len(lines)) if ends(lines[i])), len(lines))
    if not m:
        return lines[:end], "", lines[end:], False
    return lines[:top], "\n".join(l.raw for l in lines[first:end]), lines[end:], bool(_COUNT.search(m[0]))


def _cents(amount: str) -> int:
    digits = int(re.sub(r"\D", "", amount)) * (1 if re.search(r"[.,]\d\d(?!\d)", amount) else 100)
    return -digits if amount.startswith("-") else digits


def _rows(table: str) -> list[tuple[str, list[int]]]:
    """(text, amounts in cents) of each item, one line for each it was printed on. An amount with words after it belongs to the text."""
    rows, start = [], 0
    for m in _CELLS.finditer(table):
        if m["last"] is not None:
            rows.append((table[start:m.start()].strip(" |\n"), [_cents(a) for a in _MONEY.findall(m[0])]))
            start = m.end()
    return rows


def _multiplies(text: str, before: list[int], amount: int) -> bool:
    """Whether a price × a quantity = amount, the quantity being the last number of the text, a cell before the price, or glued to
    it (« 5350.00 »: 5 at 350.00)."""
    counts = [float(m[1].replace(",", ".")) for m in [_QUANTITY.search(text)] if m]
    glued = [divmod(price, GLUED) for price in before]
    apart = [(q, price) for i, price in enumerate(before) for q in counts + [c / 100 for c in before[:i]]]
    return any(abs(q * price - amount) < 0.51 for q, price in glued + apart)


def _columns(rows: list[tuple[str, list[int]]]) -> list[tuple[int, list[list[int]]]]:
    """(sum, cells) of the last, the second last and the third last amount of the rows: each cell ends with it, after what precedes it."""
    columns = [[amounts[-n - 3:max(1, len(amounts) - n + 1)] for _, amounts in rows] for n in (1, 2, 3)]
    return [(sum(c[-1] for c in cells), cells) for cells in columns]


def _items(rows: list[tuple[str, list[int]]], total: int, counted: bool) -> list[tuple[str, int]]:
    """[(text, cents)] when one column of amounts, the same in every row, adds up to the total without VAT, else []. When the
    table counts something, a large amount must also be its quantity × price: the total may be glued to a quantity as well."""
    fits: dict = {}
    for added, cells in _columns(rows):
        if added == total:
            fits.setdefault(tuple(c[-1] for c in cells), cells)
    if len(fits) != 1 or not all(text for text, _ in rows):          # no text: the amounts are printed above their labels
        return []
    (picked, cells), = fits.items()
    sure = not counted or all(abs(a) < GLUED or _multiplies(text, before, a) for (text, _), (*before, a) in zip(rows, cells))
    return [(_QUANTITY.sub("", text).strip() if counted else text, amount) for (text, _), amount in zip(rows, picked)] if sure else []


# --- the proof: which invoice, which amounts, which parties. Each function returns None as soon as something is in doubt ---

_EURO = re.compile(r"€|(?<![a-z])eur(?:os?)?\b")
_REFUSED = re.compile("|".join((
    r"[$£¥\u20a0-\u20ab\u20ad-\u20cf]|\b(?:devise|currency|monnaie)\b[ :]*(?!eur|€)\w",
    r"\b(?:usd|gbp|chf|cad|aud|nzd|jpy|cny|sgd|hkd|aed|sek|nok|dkk|pln|czk|huf|mad|dzd|tnd|xof|xaf|xpf|f ?cfa|dhs?|dollars?|sterling|francs?|dirhams?|dinars?)\b",
    r"\bcapital (?:social )?de\b|\bdebours\b|\bdepots? de garantie\b|\bcautions?\b",      # a company sells, or money that is not turnover
    r"pro[ -]?forma|brouillon|\bdraft\b|autofactur|annule et remplace|rectificati|facture (?:annulee|d'achat)|mise en demeure",
    r"^(?:devis|bon de (?:commande|livraison)|ticket|quittance|remboursement)$|^(?:relance|rappel)\b(?! ?:)|^(?:receipt|recu|specimen|releve(?! d'identite))\b",
    r"projet de facture|facture (?:provisoire|estimative)|sans valeur|(?:^|: ?)annulee?\b(?! (?:moins|dans|par|avant|sous))|^annulation (?:de (?:la )?)?facture",
    r"\bfacture\b[^.\n]{0,20}\bannulee?\b|\b(?:annule|remplace)(?:e|nt)? (?:et remplace(?:e|nt)? )?(?:la |l'|une |votre |notre )?facture\b",
    r"^(?:versements?|encaisse|solde|reste|retenue|pourboire)\b[^\d\n]{0,40}(?:\d\d?(?:/\d\d?/\d{2,4}| ?%)[^\d\n]{0,10})?\d{1,3}(?: ?\d{3})*$",       # « Solde : 700 »
    r"\d ?% ?(?:regle|paye|verse|recu|encaisse)",
    r"\b(?:acomptes?|avances?|arrhes|deposit)\b[^.\n]{0,40}\b(?:verse|recu|regle|paye|percu|encaisse|dedui|paid|received)",
    r"\bdeja (?:verse|facture|percu|encaisse)|\bdedu(?:ction|it) (?:de |d')?(?:l'|la |un )?(?:acompte|avance|avoir|facture)")), re.M)
_EXEMPT = re.compile(r"\b293 ?b\b|tva non applicable|exoner[^.\n]{0,30}\b(?:tva|art)|\btva[^.\n]{0,15} exoner|autoliquidation"
                     r"|reverse charge|vat not applicable")
_CHARGED = re.compile(r"\b(?:tva|vat)\b[^\d\n]{0,12}[1-9]\d?(?:[.,]\d{1,2})? ?%")                    # « dont TVA à 20 % »
_SHARE = re.compile(r"(?:tva ?)?(\d{1,2}(?:[.,]\d{1,2})?) ?%[\d .,€eur]*")                            # « 20 % 500.00 EUR 100.00 EUR »
_BARE = re.compile(r"(?!.*\b(?:page|code|cle|banque|guichet|compte)\b).*[a-z)] ?: ?-?\d{1,3}(?: ?\d{3})?")        # « Chèque cadeau utilisé : 100 »
_LATER = re.compile(r"^(?:reste|solde)\b.*\bsur le devis\b")          # what the quote still holds is not due here
_CREDIT = re.compile(r"\b(?:facture|note|bon) d'avoir\b|(?<!d')(?<!nous )\bavoirs?\b"
                     r"|\bcredit (?:note|memo|issued)\b|\ba rembourser\b")                  # not « merci d'avoir choisi »
_PARTIAL = re.compile(r"\b(?:acomptes?|avances?|arrhes|deposit|avoirs?|soldes?|restes?)\b")
_PAID = re.compile(r"^(?:facture )?(?:payee?|reglee?|acquittee?|paid)\b", re.M)
_STRAY_DAY = re.compile(rf"(?<![\d./-])(?:{_DAY}|\d\d?[.-][a-z]{{3,9}}[.-]\d{{4}}|\d{{4}}[/.]\d\d?[/.]\d\d?|\d\d?(?:er)? [a-z]{{3,9}}\.? \d\d)"
                        r"(?![./-]?\d)")                              # not the « 06.12.34 » of a telephone number
_OTHER_DAY = re.compile(r"\bperiode\b|\bdu \d.{0,20}? au \d|^(?!.*\b(?:factur(?:ation|ee?)|emi(?:se?|ssion))\b).*\b(?:livre\w*|livraison|commande|devis|contrat"
                        r"|prestations?|missions?|interventions?|seances?|formation|immatricul\w+)\b")
_NOT_A_NUMBER = re.compile(rf"(?:19|20)\d\d|\d\d?/\d\d?|\d{{14}}|fr\d{{11}}|{_DAY}")           # a year, page 1/2, a SIRET, a VAT number

_NOT_A_NAME = re.compile(r"[:@]|www\.|^.{100}|\d{5}|\d\d \d\d|^\d|\d(?: bis| ter)?,? [a-z]|^\S*\d\S*$"
                         r"|^(?:m|mr|mme|mlle|monsieur|madame)\.?$|\b(?:siret|siren|tva|vat|iban|facture|invoice|date|echeance|tel|page"
                         r"|total|montant|devis|commande|livraison|adresse|reference|objet|emetteur|prestataire|vendeur|contact"
                         r"|conditions|paiement|reglement|payee?|virement)\b")
_PARTY = re.compile(r"\b(?:client|destinataire|acheteur|customer|facturee? a|bill to)\b")
_ID = re.compile(r"\b(?:siret|siren)\b|^(?:n ?° ?|code )?(?:de )?(?:tva(?! non)|vat(?! not)|rcs|ape|naf)\b|^(?:\d ?){9}(?:(?:\d ?){5})?$")
_NOISE = re.compile(rf"[:@]|www\.|{_EURO.pattern}|^(?:payee?|reglee?|acquittee?)\b|\bpar (?:virement|cheque|carte)\b|^tel\b")
_SALE = re.compile(r"(?:^|[:(+,/&] ?|\b(?:et|bic|achat)[ -])ventes?\b")             # « Vente de bougies », not « Formation à la vente »
_WORK = re.compile(r"\bmain.d.(?:œ|oe)uvre|\bprestations? de services?\b")
_TAUGHT = re.compile(r"\b(?:formations?|ateliers?|cours|coaching|conseils?|stages?|accompagnement)\b")                # « Atelier : vente en ligne »
_ACTIVITY = re.compile(r"(?!.*\b(?:conditions|date|lieu|nature)\b).*(?:\bbnc\b|\bbic (?:prestations?|services?)\b|\bliberale?s?\b"
                       rf"|\bprestations? de services?\b|{_SALE.pattern})")
# These need the capitals: matched on the text as printed.
_COMPANY = re.compile(r"\b(?:S\.?A\.?R\.?L|[Ss]arl|SELARL|S\.?A\.?S\.?U?|SA|E\.?U\.?R\.?L|Eurl|SNC|SCI|SCP|SCOP|GmbH|AG|Ltd|LTD"
                      r"|Limited|LLC|Inc|PLC|B\.?V|S\.?r\.?l|(?:Association|ASSOCIATION)(?! (?i:agr)))\b")
_SOLE = re.compile(r"\bE\.?I\b\.?|\bEIRL\b|(?i:\bentrepreneu(?:r|se) individuel(?:le)?\b|\bentreprise individuelle\b|\b(?:micro|auto)[ -]?entrepr(?:eneur|eneuse|ise)\b)")
_COMMON_WORD = re.compile(r"(?<!\w)[a-zà-ÿ]{4}")                      # « Captation vidéo AG », « La gestion des micro-entrepreneurs »: a sentence, not a name
_FOR_THE_ISSUER = re.compile(r"\b(?:banque|bank|assur\w+|mutuelle)\b")                                   # their address follows the issuer's, they are not the client
_FULL_NAME = re.compile(r"[A-ZÀ-Ý][\w'’-]*(?: (?:d[eu] |l[ae] )*[A-ZÀ-Ý][\w'’-]*)+")            # « depuis 2019 » and « La gestion des » are no name
_PERSON = re.compile(r"[A-ZÀ-Ý][a-zà-ÿ]+(?:[ -][A-ZÀ-Ý][a-zà-ÿ]+)* [A-ZÀ-Ý][A-ZÀ-Ý' -]+")          # « Camille EXEMPLE »


def _day(printed: str, english: bool) -> str:
    """ISO day, "" when it is no date or has two readings: 03/04/2026 on an English invoice."""
    printed = re.search(_DAY, _plain(printed))[0]
    french = None if english else parse_date(re.sub(r" ?[/.-] ?", "/", printed))
    days = {french} if french else printed_dates(printed)[0]
    return days.pop() if len(days) == 1 else ""


def _identity(lines: list[_Line], around: list[_Line], whole: str) -> tuple[str, str, str, bool] | None:
    """(number, issue date, payment date or "", credit note or not), each printed once next to its label. `around`: the lines out of
    the table, where no other day may be left without an explanation."""
    titles = {i: m for i, l in enumerate(lines) if (m := _TITLE.fullmatch(l.plain))}
    natures = {bool(m["credit"]) for m in titles.values()}
    if len(natures) != 1 or natures == {False} and _CREDIT.search(whole):
        return None
    english = any(m[0].startswith(("invoice", "credit")) for m in titles.values())

    def days(kind: str, sure=lambda i: True) -> set[str]:
        return {_day(l.value, english) for i, l in enumerate(lines) if l.kind == kind and l.value and sure(i)}

    near = lambda i: {i - 2, i - 1, i + 1} & titles.keys()          # « Le 10 juin 2026 » means the invoice next to its title
    beside = lambda i: i - 1 in titles or lines[i - 1].value and near(i) or not i and 1 in titles         # and « N° 12 », when no « Contrat » is between
    town = lambda i: lines[i].plain.rpartition(", le ")[0].removeprefix("fait a ")
    here = lambda i: not town(i) or re.search(rf"\b\d{{5}},? {re.escape(town(i))}\b", whole)       # « Antony, le », not « Concert, le »
    happened = lambda i: not i or not re.search(r"\b(?:etre|non|pas|sera|doit)$", lines[i - 1].plain)
    codes = [(l.raw, titles.get(i) or _FIELDS[l.kind].fullmatch(l.plain)) for i, l in enumerate(lines)
             if i in titles or l.kind == "number" or l.kind == "mark" and beside(i)]
    numbers = {raw[m.start("code"):m.end("code")] for raw, m in codes if m["code"] and not _NOT_A_NUMBER.fullmatch(m["code"])}
    issued = days("date") | days("le", lambda i: near(i) and here(i)) | {_day(m["on"], english) for _, m in codes if m["on"]}
    paid = days("paid_on", happened)
    if len(numbers) != 1 or len(issued) != 1 or len(paid) > 1 or "" in issued | paid or any(day < min(issued) for day in days("due_date")):
        return None
    number, day, credit = numbers.pop(), min(issued), natures.pop()

    found_at = [i for i, l in enumerate(lines) if number in l.raw and (i in titles or l.kind in ("number", "mark"))]
    if all(i in titles and i > min(titles) + 2 for i in found_at):
        return None                                                 # « Facture » and, further down, « Facture d'acompte n° 14 »: a cited one
    known, year = issued | paid | days("due_date"), int(day[:4])
    for l in around:
        if l.kind in ("due_date", "paid_on", "other") or _OTHER_DAY.search(l.plain) or credit and "facture" in l.plain:
            continue
        for m in _STRAY_DAY.finditer(l.plain):
            spelt = re.sub(r"(?<=[a-z ] )(?=\d\d$)", "20", re.sub("[/.-]", " ", m[0])) if re.search("[a-z]", m[0]) else re.sub("[/.]", "-", m[0])
            readings = printed_dates(m[0])[0] | printed_dates(spelt)[0]
            if readings and not readings & known and any(abs(int(r[:4]) - year) < 2 for r in readings):
                return None                                         # it may be the issue date, or the day a cheque was cashed
    return number, day, "".join(paid), credit


def _amounts(lines: list[_Line], table: str, counted: bool, credit: bool, whole: str) -> tuple[int, int, float, list, str] | None:
    """(total without VAT, with VAT, rate, items, what was cross-checked). `lines`: those outside the table."""
    size = abs if credit else int                                   # a credit note prints its amounts with a minus sign, or without
    v = {kind: {size(_cents(l.value)) for l in lines if l.kind == kind and l.value} for kind in (*_TOTALS, "paid")}
    taxes = [(_FIELDS["vat"].fullmatch(l.plain)["rate"], size(_cents(l.value))) for l in lines if l.kind == "vat" and l.value]
    rated = {(float(rate.replace(",", ".")), cents) for rate, cents in taxes if rate}
    vat = sum(cents for _, cents in rated) if rated else max(v["vat"], default=0)
    discounts = [(l.raw[:-len(l.value)].strip(" :"), [_cents(l.value)]) for l in lines if l.kind == "discount" and l.value]
    cut = sum(abs(amount) for _, (amount,) in discounts)
    exempt = _EXEMPT.search(whole)
    agree = lambda net: (v["ht"] | v["subtotal"] <= {net, net + cut} and v["total"] <= {net, net + vat} and v["ttc"] <= {net + vat}
                         and v["due"] | v["paid"] <= {net + vat, 0}
                         and (not vat or net in v["ht"] | v["subtotal"] and net + vat in v["ttc"] | v["due"] | v["total"]))
    nets = {net for kind in _TOTALS for net in v[kind] if net > 0 and agree(net)}
    if len(nets) != 1 or not {cents for rate, cents in taxes if not rate} <= {vat}:                   # « Total TVA » next to the VAT of each rate
        return None
    net, = nets
    if (vat or any(_CHARGED.search(l.plain) for l in lines)) if exempt else not taxes or not 0 <= vat <= net * max([rate for rate, _ in rated] or [20]) / 100 + 5:
        return None                                                 # VAT on an exempt invoice, none and no reason given, or more than its rate allows
    taken_off = lambda text: _FIELDS["discount"].match(_plain(text))                                  # « Remise 75.00 EUR », with its minus sign or not
    rows = [(text, [abs(a) if credit else -abs(a) if taken_off(text) else a for a in amounts]) for text, amounts in _rows(table) + discounts]
    items = _items(rows, net, counted)
    if any(min(amounts) < 0 and not re.search(_OFF, _plain(text)) for text, amounts in rows) or rows and not (
            {added for added, _ in _columns(rows)} & {net, net + vat, net + cut}):
        return None                                                 # something is taken off, or is missing, and nothing says what
    explained = {0, net, vat, net + vat, net + cut, INDEMNITY if "indemnit" in whole else 0}
    partial = lambda text: not credit and _PARTIAL.search(_plain(text))
    unlabelled = [l.plain[:-len(l.value)] if l.value and l.kind in (*v, "discount") else l.plain for l in lines]
    amounts = {text: [abs(_cents(a)) for a in _MONEY.findall(text)] for text in unlabelled if not _LATER.search(text)}
    shares = {text: (max(found[:2]), min(found[:2])) for text, found in amounts.items() if len(found) > 1 and _SHARE.fullmatch(text)}
    if (any(cents not in ({net + vat} if partial(text) else explained) for text, found in amounts.items() if text not in shares for cents in found)
            or shares and [sum(column) for column in zip(*shares.values())] != [net, vat]):
        return None                                                 # a deposit, a remainder, fees, an option: something no total accounts for
    if (cut and not items and net + cut not in v["ht"] | v["subtotal"]                                # was the discount already counted?
            or 0 in v["due"] and net + vat not in v["paid"] and not _PAID.search(whole)):              # nothing is due, and nothing says it was paid
        return None
    proof = ["total HT + TVA = total TTC"] if vat else ["les totaux concordent"] if sum(net in v[kind] for kind in _TOTALS) > 1 else []
    proof += ["les lignes additionnées donnent le total" + (" HT" if vat else "")] if items else []
    rate = next((r for r, _ in rated if r and len(rated) == 1 and abs(net * r / 100 - vat) <= 10), round(vat / net * 100, 4))
    return (net, net + vat, rate, items, " et ".join(proof)) if proof else None


def _name(printed: str) -> str:
    """The name a line starts with, without « EI » nor the address after it; "" when it is not a name or nothing says where it ends."""
    name, *rest = _SOLE.sub("", printed[:300]).strip(" ,").split(", ", 1)
    endless = rest and not re.match(r"[^,]*\d", rest[0]) and not _COMPANY.search(name)
    return "" if endless or _NOT_A_NAME.search(_plain(name)) or not re.search(r"[^\W\d_]{2}", _COMPANY.sub("", name)) else name


def _client(lines: list[_Line], head: int) -> tuple[int, str] | None:
    """(line, name) of the client: under its label, else by its place. Two names that could be it are a doubt."""
    named = lambda i: 0 <= i < len(lines) and not lines[i].kind and _name(lines[i].raw)
    is_id = lambda i: _ID.search(lines[i].plain)
    loose = lambda i: not lines[i].kind and not _TITLE.fullmatch(lines[i].plain)
    for kind in ("client", "attention"):
        found = {i: _name(l.value) for i, l in enumerate(lines) if l.kind == kind}
        if found:                                                   # above « À l'attention de », or under a name: maybe the client, or a contact
            at, name = min(found.items())
            first = lambda i: kind == "client" or not i or is_id(i - 1) or not loose(i - 1)
            town = re.compile(rf"\b\d{{5}},? {re.escape(_plain(name))}$")
            sure = at < head and set(found.values()) == {name} != {""} and all(first(i) and (_COMPANY.search(name) or not named(i + 1)) for i in found)
            return (at, name) if sure and not any(town.search(l.plain) for l in lines) else None
    free = [i for i in range(head) if loose(i)]
    kept = [i for i in free if is_id(i) or not _NOISE.search(lines[i].plain)]
    block = list(takewhile(lambda i: not is_id(i), kept))
    block += takewhile(is_id, kept[len(block):])                     # the issuer, down to its SIRET or VAT number
    others = kept[len(block):]
    name = others and is_id(block[-1]) and named(others[0])
    if (not name or any(map(named, others[1:])) or any(_COMPANY.search(lines[i].raw) for i in block)
            or any(_PARTY.search(lines[i].plain) or i > block[-1] and _name(lines[i].raw.partition(":")[2].strip()) for i in free)):
        return None                                                 # « Client Date » side by side, « Pour : Studio Fictif »: not understood
    words = lambda text: set(re.findall(r"[a-z]{4,}", _plain(text)))
    titled = re.match(r"(?:m|mr|mme|mlle|monsieur|madame)\.? ", _plain(name))
    towns = lambda part: sum(bool(re.search(r"\b\d{5}\b", lines[i].plain)) for i in part if not is_id(i))
    person = (_SOLE.search(lines[block[0]].raw) and (titled or len(block) > 2)
              and not words(name) & words(" ".join(lines[i].raw for i in block)))                      # « Lina Fictive », not « Refonte du site »
    sure = (towns(others) and towns(block) < 2 and not _COMMON_WORD.search(name) and not _FOR_THE_ISSUER.search(_plain(name))
            and not any(name in l.raw for l in lines[head:]))       # who signs the footer is the seller
    return (others[0], name) if sure and (person or _COMPANY.search(name)) else None


def _issuer(lines: list[_Line], head: int, client: int) -> Issuer | None:
    """Who invoices: the name printed with « EI », under « Émetteur », or as « Camille EXEMPLE » above the SIRET. Else it stays empty.
    None when two people are named with « EI »."""
    marks = [i for i in range(head) if i != client and (lines[i].kind == "seller" or _SOLE.search(lines[i].raw))]
    ids = [i for i in range(head) if _ID.search(lines[i].plain) and (i < client or any(client < m <= i for m in marks))]
    end = ids[0] if ids else 0
    above = lines[max(end - 3, 0):end]
    near = lambda i: _SOLE.split(lines[i].raw) + [lines[i - 1].raw] * bool(i and i - 1 != client and _SOLE.match(lines[i].raw))      # « EI » under the name
    people = [part.strip(" ,") for i in marks if _SOLE.search(lines[i].raw) for part in near(i) if _FULL_NAME.fullmatch(part.strip(" ,"))]
    if any(set(_plain(a).split()).isdisjoint(_plain(b).split()) for a in people for b in people[:1]):
        return None
    names = people + [lines[i].value for i in marks if lines[i].kind == "seller"] + [l.raw for l in above if _PERSON.fullmatch(l.raw)]
    name = next(filter(None, map(_name, names)), "")
    block = lines[next((i for i in range(end) if name and name in lines[i].raw), max(end - 3, 0)):end]
    said = [l for l in block if _ACTIVITY.match(l.plain)]
    others = [l for l in block if l not in said and not l.kind and not (name and name in l.raw) and not re.search(r"\d|[:@]|^france$", l.plain)]
    activity = " · ".join(l.raw for l in said)[:200]
    if len(others) > (not name) and _activity_category(activity) == "BIC_VENTES" and "bic" not in _plain(activity):
        activity = ""                                               # « Plombier », then « Vente de pièces détachées »
    sirets = [re.sub(r"\D", "", m[1]) for i in ids if (m := re.search(r"(?:\bsire[nt]\b\D{0,9}|^)(\d[\d ]{7,16}\d)\b", lines[i].plain))]
    sirets = [s for s in sirets if len(s) in (9, 14)]
    return Issuer(name, activity, sirets[0] if len({s[:9] for s in sirets}) == 1 else "")


def _parties(lines: list[_Line], head: int, whole: str, vat: bool) -> tuple[str, Issuer] | None:
    """(client, issuer), unless this may be a purchase."""
    found = _client(lines, head)
    if not found:
        return None
    at, client = found
    issuer, sole = _issuer(lines, head, at), {i for i, l in enumerate(lines) if _SOLE.search(l.raw)}
    under = [i for i in takewhile(lambda i: not _name(lines[i].raw), range(at + 1, head))
             if _ID.search(lines[i].plain) or _SOLE.match(lines[i].raw)]
    words = lambda name: set(_plain(name).split())
    if not issuer or {at, *under} & sole or words(client) == words(issuer.name) or any(_COMPANY.search(l.raw) and client not in l.raw for l in lines):
        return None                                                 # the client is the sole trader, or the seller a company
    if vat and not lines[at].kind and not any(re.search(r"\b(?:tva|vat)\b", l.plain) for l in lines[:at]):
        return None                                                 # no label, and no VAT number above: the first block may be the client's
    small = sole or re.search(r"\b293 ?b\b", whole) or re.search(r"\b(?:bic|bnc)\b", _plain(issuer.activity))
    return (client, issuer) if _COMPANY.search(client) or small and issuer.name else None                  # without a name, nobody can tell a sale from a purchase


def _category(activity: str, item: str) -> str:
    """The category the activity names or, when it names two, the one this item names: all its text, and the line of its amounts by
    itself, since the text may start with the details of the item above."""
    if not _activity_is_mixed(activity):
        return _activity_category(activity)
    named = lambda text: [category for category, words in (("BIC_VENTES", _SALE), ("BIC_SERVICES", _WORK)) if words.search(_plain(text))]
    own = next((line for line in reversed(item.split("\n")) if re.search(r"[^\W\d_]{3}", line)), "")
    found = named(" ".join(item.split()))
    return found[0] if len(found) == 1 and named(own) == found and not _TAUGHT.search(_plain(item)) else "UNKNOWN"


def read(text: str, name: str) -> Document | None:
    """The invoice, or None as soon as something is not certain."""
    printed = _lines(text)
    whole = "\n".join(l.plain for l in printed)
    if _REFUSED.search(whole) or not any(_EURO.search(l.plain) and not re.search("indemnit|recouvrement", l.plain) for l in printed):
        return None                                                 # the 40 € of the law say nothing about the currency of the others
    lines = _paired(printed)
    head, table, foot, counted = _table(lines)
    around = head + foot
    if (any(l.kind == "unread" and l.value for l in lines) or any(not l.kind and _BARE.fullmatch(l.plain) for l in foot)
            # « Reste à payer : 900 », or a label whose value is somewhere else
            or any(l.kind in ("number", "mark", "date", "due", "paid") and not l.value for l in around)):
        return None
    identity = _identity(lines, around, whole)
    amounts = identity and _amounts(around, table, counted, identity[3], whole)
    parties = amounts and _parties(around, len(head), whole, amounts[0] != amounts[1])
    if not parties:
        return None
    (number, day, paid_on, credit), (net, gross, rate, items, proof), (client, issuer) = identity, amounts, parties
    lines_ht = [InvoiceLine(" ".join(item.split())[:200], amount / 100, _category(issuer.activity, item)) for item, amount in items]
    return Document(file=name, doc_type="credit_note" if credit else "invoice", confidence=1.0, issuer=issuer,
                    invoice=Invoice(number, day, client, lines_ht, net / 100, rate, gross / 100, credit, paid_on),
                    verified=[f"{'Avoir lu' if credit else 'Facture lue'} sans IA : {proof}."])
