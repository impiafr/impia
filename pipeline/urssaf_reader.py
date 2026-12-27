"""URSSAF documents of a micro-entrepreneur read by code alone, when the page itself proves the reading. No model, no network.

- attestation fiscale: one amount per category, for the year it names ("AN");
- récapitulatif of one declaration: one row per category, adding up to the printed total, for the month or quarter it names;
- historique of declarations: one row per period; a period not declared yet is said to the user, never counted as a zero.

urssaf_tables.py reads the figures. This module reads the words around them, and must know every one: the same table under « montants
provisoires », « cotisations calculées sur le chiffre d'affaires déclaré » or « cumul depuis janvier » means something else, and no
list of such traps is ever complete. The phrases come from public specimens of the real documents (2022 to 2026) and from testset/.
One unknown word and read() returns None: the document goes to the model, and checks.py says what could not be confirmed. When the
URSSAF changes a sentence of its letter, add it to _NEUTRAL.

Pages that only show contributions (payments, attestation de vigilance) come back as "other", with one sentence that says which
document to add instead. Tests: pipeline/test_urssaf_reader.py.
"""
from __future__ import annotations
import re, unicodedata
from collections import defaultdict
from .rules import MONTHS
from .schema import Document, Issuer, UrssafQuarter, UrssafRecap
from .urssaf_tables import AMOUNT, DATE, EUROS, MONTH, PERIOD, Table, cents, figures, only_contributions, period, tables

MAX_TEXT = 30_000              # characters: a real document is a few pages, and a hostile one stays quick
_DRAWN = re.compile(r"(<br ?/?>)|[|*_]|!\[img-\d+\.\w+\]\(img-\d+\.\w+\)")      # how the optical reading of a scan draws a line break, a table and a logo
_PRINTED = re.compile(r"https?://(?:[\w-]+\.){0,3}urssaf\.fr\S*(?: \d/\d)?"         # what a browser adds to each page it prints
                      r"|\d\d/\d\d/\d{4},? \d\d:\d\d(?: Historique de mes declarations)?")
_URSSAF = re.compile(r"\b(?:urssaf|micro.?social|cotisations)\b")


def _phrase(*wordings: str) -> re.Pattern:
    """Any of these wordings, wherever the lines break, with or without the commas."""
    return re.compile(rf"(?:{'|'.join(wordings)})(?!\w)".replace(", ", ",? ").replace(" ", r"\s"))


# --- the phrases that name or decide something, accents and capitals aside ---
_LETTER, _RECEIPT = "attestation fiscale", "recapitulatif de votre declaration"
_VL = "(?:versement|prelevement) (?:fiscal )?liberatoire(?: de l'(?:impot(?: sur le revenu)?|ir))?"
_BOXES = "(?:utilisez |reportez(?: ces montants|-les)? )?(?:en |les )?(?:cases? |lignes? )?5[a-z]{2}(?:(?:, | ou )5[a-z]{2})*"
_UNSETTLED = (rf"(?:(?:si|lorsque|ces montants vont en 5[a-z]{{2}}|(?:eligible|renonciation|droit|fin) (?:au|du))[ ,]+)*"
              rf"(?:vous (?:avez|n'avez pas) opte(?: pour le {_VL})?|(?:option (?:pour le )?)?{_VL}|cette option)"
              rf"(?:[ ,:.?/]*(?:oui|non(?: (?:communique|indique|disponible))?|sinon|a compter du {DATE}|jusqu'au {DATE}|prend effet au {DATE}|a pris fin le {DATE}"
              rf"|consultez notre site|{_BOXES}))*")
_SAYS = [_phrase(p) for p in (
    rf"(?P<title>{_LETTER}|{_RECEIPT}|historique de mes declarations|recapitulatif des chiffres d'affaires declares)(?: en ligne)?(?: urssaf)?(?: (?P<year>20\d\d))?",
    r"(?:(?:afin de vous aider a completer votre declaration fiscale, nous vous adressons le detail des )?recettes declarees a notre organisme"
    r"|montants de chiffre d'affaires ou de recettes declares) au titre de l'annee (?P<income>20\d\d)",
    rf"(?:regime micro.social simplifie|periode)[ :-]+(?P<period>{PERIOD})",
    r"(?P<year>20\d\d)",                                                        # chosen in the list above a history
    rf"(?:montant du )?{_VL}(?: paye)?[ :]*(?P<paid>{AMOUNT})",
    rf"vous (?:(?P<yes>avez)|(?P<no>n'avez pas)) opte pour le {_VL}(?= ?(?:\.|\n|$))",
    rf"(?:option (?:pour le )?)?{_VL} ?: ?(?:(?P<yes>oui)|(?P<no>non))(?=\.?(?:\n|$))",
    rf"(?P<unsettled>{_UNSETTLED}|{_BOXES})",
    r"(?:n[°o] )?siret[ :]*(?P<siret>\d{3} ?\d{3} ?\d{3} ?\d{5})",
    r"(?P<test>document synthetique - donnees fictives - test impia)",          # testset/: the only pages where a trade follows the name
)]
# --- the phrases that change nothing ---
_NEUTRAL = _phrase(
    # attestation fiscale, a letter
    r"urssaf", r"au service de notre protection sociale", r"micro-entrepreneur", r"regime micro.social simplifie", r"(?:pour )?nous contacter", r"tel\.? ?:? ?\d[\d\x20]{3,13}",
    r"(?:courriel ?: ?)?(?:www\.)?autoentrepreneur\.urssaf\.fr", r"references", r"n[°o] (?:de )?securite sociale(?: [\dab\x20]{5,25})?",
    r"rappeler ce numero de securite sociale pour toute correspondance", rf"n[°o] (?:ti|(?:de )?compte)[ :]*\d[\d\x20]{{5,25}}(?: actif depuis le {DATE})?",
    r"(?:page )?1/1", r"cadre legal", r"code de securite(?: [a-z\d]{8,20})?",
    r"la verification de l'authenticite et de la validite de ce document s'effectue sur urssaf\.fr/[a-z/. -]{10,70}\.html",
    r"madame", r"monsieur", r"mme", r"m\.", r"entreprise ?:? individuelle",
    r"nous vous precisons que les montants sont a declarer sous les rubriques du regime micro (?:bnc|bic|entreprise correspondant a votre activite de ventes, de prestations bic"
    r" ou de prestations bnc)",
    r"en effet, les rubriques micro-entrepreneurs concernent les personnes ayant opte pour le versement liberatoire de l'impot sur le revenu",
    r"nous vous rappelons que pour beneficier du versement liberatoire de l'impot, vous devez relever du regime micro fiscal et le revenu global de votre foyer fiscal"
    rf" ne doit pas depasser, en 20\d\d, {AMOUNT} par part de quotient familial",
    r"si vous ne remplissez pas ces conditions, le centre des finances publiques effectuera une regularisation, en deduisant du montant de l'impot calcule sur vos revenus"
    r" le montant dont vous etes redevable a l'urssaf",
    r"votre conseiller se tient a votre disposition pour tout renseignement complementaire",
    r"pour toute question fiscale, nous vous invitons a consulter www\.impots\.gouv\.fr(?: ou a prendre contact avec votre centre des finances publiques)?", r"cordialement",
    rf"nat ?/ ?[a-z\d-]{{4,15}} ?/ ?ae avec variables ?/ ?\d{{1,3}} ?/ ?{MONTH} 20\d\d",
    # récapitulatif of a declaration
    r"artisan", r"resume de la declaration et du paiement effectue", r"nous preleverons le montant de votre telepaiement a la date d'exigibilite de l'echeance",
    r"declaration de chiffre d'affaires", r"\(1\) cfp ?: contribution a la formation professionnelle\. elle est calculee sur le total du chiffre d'affaires declare",
    r"\(2\) taxe cci/cma ?: taxe chambre de commerce et d'industrie \(cci\) ?/ ?chambre de metiers et de l'artisanat \(cma\)(?:\. elle est calculee globalement)?",
    # historique, a web page
    r"accueil", r"gerer mon auto-entreprise", r"mes documents", r"mes attestations", r"bon a savoir", r"tout deplier", r"tout replier",
    rf"cette page tient compte des mouvements jusqu'au ?: {DATE}",
    r"pour chacun de vos comptes, vous retrouverez l'historique complet avec le chiffre d'affaires global ainsi que les cotisations et contributions payees pour chaque periode",
    # testset/
    r"\((?:fictif|fictive(?:, format de test)?)\)", r"ei", r"periodicite ?: mensuelle", r"document a conserver, a utiliser pour votre declaration de revenus",
    r"ces montants correspondent aux declarations effectuees\. ils sont a reporter dans la declaration complementaire de revenus \(2042-c-pro\), rubrique"
    r" « revenus industriels et commerciaux professionnels » ou « revenus non commerciaux professionnels » selon votre activite",
)
_BLANK = re.compile(r"[^\w€%?+()]*")                           # between two phrases: a space, a full stop, a bullet, a tick; not « ? » nor « + »

# --- the only free text: who the letter is for, where it was written and who signs it; the letter prints names and addresses in capitals ---
_NAME = r"[A-Z][A-Za-z'-]*(?: [A-Z][A-Za-z'-]*){1,7}"
_ADDRESS = r"(?:\n(?!.*\b20\d\d\b)[A-Z\d][A-Z\d ',.-]{0,60}){0,4}\n\d{5} [A-Z][A-Z '-]{1,40}(?: \d{1,2})?"
_WHO = re.compile(rf"(?:(?P<name>{_NAME})(?:{_ADDRESS}|(?=\n(?:Madame|Monsieur|Afin de vous aider)))|TSA \d{{5}}{_ADDRESS}"
                  rf"|A [A-Z][A-Z '-]{{1,40}}, le (?i:{DATE})|L[ea] [Dd]irect(?:eur|rice)(?:,?\s{_NAME})?)(?= ?(?:\n|$))")
_WHO_IN_A_FIELD = re.compile(r"(?i:nom(?: et prenom)?|titulaire) ?: ?(?P<name>[^\n:\d]{3,80})(?=\n|$)")
_WHO_IN_TESTS = re.compile(rf"(?P<name>{_NAME})(?: - [^\n]{{3,90}})?(?= ?(?:\n|$|·))")
_NOT_A_NAME = re.compile(r"\b(?:montant|chiffre|affaire|recette|revenu|declar|cotis|contribu|versement|paiement|impot|taxe|document|attestation|recapitul|historique"
                         r"|periode|trimestre|semestre|annee|annuel|mensuel|cumul|total|provisoire|simul|estim|prevision|projet|brouillon|annul|rejet|refus|rectif|remplac"
                         r"|supprim|corrig|valid|enregistr|transm|envo|attente|partiel|incompl|definit|limite|plafond|seuil|bareme|exercice|activite|prestation|service"
                         r"|donnee|calcul|compte|version|euros?\b|eur\b)")
_NO_NAME = re.compile(r"\b(?:a|au|aux|avant|apres|avec|depuis|en|et|hors|non|ou|par|pas|pour|sans|sauf|sous|sur)\b")


def _page(text: str) -> str:
    """The text as printed, without its accents, one space or one line break between two words."""
    text = unicodedata.normalize("NFKD", text.replace("’", "'"))
    text = _DRAWN.sub(lambda m: "\n" if m[1] else " ", "".join(c for c in text if not unicodedata.combining(c)))
    text = _PRINTED.sub(" ", text)
    return re.sub(r"\s*\n\s*", "\n", re.sub(r"[^\S\n]+", " ", text)).strip()


def _who(page: str, at: int, end: int, test: bool) -> re.Match | None:
    """The person, the address or the signature printed at `at`. « MONTANTS PROVISOIRES » and « EN COURS » have the shape of a name too."""
    m = _WHO_IN_A_FIELD.match(page, at, end) or (_WHO_IN_TESTS if test else _WHO).match(page, at, end)
    name = m and m.group("name") or ""
    if not m or _NO_NAME.search(name.lower()) or _NOT_A_NAME.search(name.lower() if m.re is _WHO_IN_TESTS else m.group().lower()):
        return None
    return m if not name or any(len(w) > 1 and w.isupper() for w in name.split()) else None


def _says(page: str, gaps: list[tuple[int, int]]) -> dict[str, set[str]] | None:
    """What the page says outside its tables: {"title": {...}, "income": {...}, "period": {...}...}. None as soon as a word is not known."""
    low, said = page.lower(), defaultdict(set)
    for at, end in gaps:
        while (at := _BLANK.match(low, at, end).end()) < end:
            m = next((m for phrase in (*_SAYS, _NEUTRAL) if (m := phrase.match(low, at, end))), None) or _who(page, at, end, bool(said["test"]))
            if not m:
                return None
            for what, words in m.groupdict().items():
                if words:
                    said[what].add(words.replace("\n", " "))
            at = m.end()
    named = _LETTER in said["title"] or said["test"]                            # the other pages print no name
    return said if len(said["title"]) == 1 and len(said["name"]) <= bool(named) else None


def _declared(text: str, page: str, flat: str, found: list[Table], name: str) -> Document | None:
    """The turnover of the page, or None as soon as something is not certain."""
    read = figures(flat, found)
    said = read and _says(page, read.gaps)
    if not said:
        return None
    declared, (title,) = read.declared, said["title"]
    named = [(int(year), "AN") for year in said["income"]] + [period(p) for p in said["period"]]
    if None in declared:                                                        # one amount per category: the page names the period, once
        if len(named) != 1 or (title, named[0][1] == "AN") not in ((_LETTER, True), (_RECEIPT, False)) or title == _RECEIPT and not read.summed:
            return None
        declared = {named[0]: declared[None]}
    elif named or title in (_LETTER, _RECEIPT):
        return None
    years = {year for year, _ in declared} | {int(year) for year in said["year"]}
    if len(years) != 1 or "?" in {when for _, when in declared}:
        return None
    (year,), total = years, sum(sum(amounts.values()) for amounts in declared.values())
    answers = {what for what in ("yes", "no", "unsettled") if said[what]}
    paid = [p for p in (read.option, *map(cents, said["paid"])) if p]
    if paid and ("no" in answers or max(paid) > total * 3 / 100 + 600 or sum(paid) < total / 200 - 600):        # it takes 1 %, 1.7 % or 2.2 % of the turnover
        return None
    if read.option == 0 and total:                                              # « vous avez opté », yet nothing was taken on this turnover
        answers.discard("yes")
    option = True if paid else {"yes": True, "no": False}.get(*answers) if len(answers) == 1 else None
    quarters = []
    for (_, when), amounts in declared.items():
        quarters += ([UrssafQuarter(when, category, amount / 100) for category, amount in amounts.items() if amount]
                     or [UrssafQuarter(when, next(iter(amounts)) if len(amounts) == 1 else "UNKNOWN", 0.0)])
    holder = re.search(r"^(?:nom(?: et pr[ée]nom)?|titulaire) ?: ?([^\n:|\d]{3,80})$", text, re.M | re.I)         # from the text, with its accents
    sirets = {re.sub(r"\D", "", siret) for siret in said["siret"]}
    issuer = Issuer(name=holder.group(1).strip() if holder else "", siret=sirets.pop() if len(sirets) == 1 else "")
    proof = "la somme est égale au total imprimé" if read.summed else "chaque montant est imprimé à côté de sa catégorie ou de sa période"
    doc = Document(file=name, doc_type="urssaf_recap", issuer=issuer, urssaf=UrssafRecap(year, option, quarters), confidence=1.0,
                   verified=[f"Chiffre d'affaires lu ligne par ligne : {proof}."])
    if read.waiting:
        names = ", ".join(f"{MONTHS[int(when[1:]) - 1] if when[0] == 'M' else when} {year}" for year, when in read.waiting)
        doc.notes.append(f"Pas de montant déclaré sur ce document pour {names} : non compté. Si la déclaration est faite depuis, ajoutez-la.")
    if read.cut:                                                                # not None: the model would read the same rows and say nothing
        doc.doubt("Tableau incomplet : l'attestation fiscale a quatre lignes (ventes, prestations BIC, prestations BNC, location de meublé), même à 0 €. "
                  "Fournissez la page entière.")
    return doc


_OTHER_PAPER = re.compile(r"\b(?:facture|devis|iban|solde)\b")
_TURNOVER = re.compile(r"\b(?:chiffres?|affaires|ca|recettes?|declar\w*|revenus?|assiette)\b")


def _without_turnover(flat: str, found: list[Table]) -> str:
    """One sentence on a page that only shows contributions; "" when an amount on it could be something else."""
    top, amounts = flat[:1000], len(re.findall(rf"\d{EUROS}", flat))
    if _OTHER_PAPER.search(flat):
        return ""
    if only_contributions(flat, found):
        return "Cette page donne vos cotisations par période, pas votre chiffre d'affaires."
    payments = re.search(r"\bmes (?:versements|paiements)\b.*\btelepaiement\b", top) or "urssaf" in top and re.search(r"\becheancier\b.*\bcotisations\b", top)
    if payments and not _TURNOVER.search(flat) and amounts == len(re.findall(rf"(?:{DATE}|\btotal)[ :]*{AMOUNT}", flat)):
        return "Ce document liste des paiements, pas votre chiffre d'affaires."
    if not amounts and all(words in top for words in ("urssaf", "attestation de ", "243-15")):
        return "Une attestation de vigilance ne donne pas votre chiffre d'affaires."
    return ""


def read(text: str, name: str) -> Document | None:
    """The turnover declared to the URSSAF, or None as soon as something is not certain."""
    page = _page(text) if len(text) <= MAX_TEXT else ""
    flat = page.lower().replace("\n", " ")
    if not flat or len(flat) > MAX_TEXT:                                        # one character can become eighteen
        return None
    found = tables(flat)
    if turnover := [t for t in found if "turnover" in t.columns]:
        return _declared(text, page, flat, turnover, name) if _URSSAF.search(flat) else None
    what = _without_turnover(flat, found)
    return Document(file=name, doc_type="other", confidence=1.0, notes=[
        what + " Ajoutez plutôt votre attestation fiscale ou le récapitulatif de chaque déclaration (autoentrepreneur.urssaf.fr)."]) if what else None
