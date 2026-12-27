"""Tax rules for the micro regime, applied to extracted documents. No LLM in here on purpose:
every euro in the output can be traced to a document, a date and a rule.

Rule set (see impia/research/2042-c-pro-rules.md):
- Declare the turnover CASHED between 1 Jan and 31 Dec of the year, excl. VAT, before abattement.
- Credit notes refunded in the year reduce turnover, in the box of what they cancel, even when they were deducted from the payment
  of something else. Supplier purchases and personal transfers never count.
- Category decides the box: sales -> 5KO, services (BIC) -> 5KP, BNC -> 5HQ; with versement libératoire -> 5TA/5TB/5TE.
  The form has one column of boxes per person of the household.
- A credit without an invoice: the URSSAF declarations of its period settle it when the invoices reach the declared amount alone, or with it. Failing
  that, who pays and why decides (_who_pays); what stays open is counted or left out as it is most likely, and said.
- Who decides the category and the versement libératoire: the user's answer, then the URSSAF documents of the year, then the
  words on the invoices, which are a guess. A contradiction is always said.
- Box 5HY is never used for micro-entrepreneur turnover.
- Cashed amounts are compared with the URSSAF recap (per quarter when payment dates are known).
- A payment platform (Stripe, PayPal, Malt…) pays out net of its commission; the commission is not deductible, so the
  invoiced amount is declared, not the payout (URSSAF, « Déterminer mon chiffre d'affaires », read 2026-12-21).
"""
from __future__ import annotations
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date, timedelta
from itertools import combinations, islice, product
from functools import lru_cache
from math import ceil, floor
from .dates import FR_MONTHS, is_iso_day, parse_date
from dataclasses import dataclass, field, replace
from .fr import eur as _eur, eur_signed as _eur_signed, fr_date as _fr_date, plural as _plural
from .schema import DOUBTFUL, Document, Invoice, InvoiceLine, Issuer, BankLine, UrssafRecap, UrssafQuarter, _num
from . import vocabulary

BOXES = {"BIC_VENTES": ("5KO", "5TA"), "BIC_SERVICES": ("5KP", "5TB"), "BNC": ("5HQ", "5TE")}
BOXES_BY_PERSON = {1: BOXES,                                                 # form 2042-C-PRO n° 11222*28: declarant 1, declarant 2, dependant
                   2: {"BIC_VENTES": ("5LO", "5UA"), "BIC_SERVICES": ("5LP", "5UB"), "BNC": ("5IQ", "5UE")},
                   3: {"BIC_VENTES": ("5MO", "5VA"), "BIC_SERVICES": ("5MP", "5VB"), "BNC": ("5JQ", "5VE")}}
TOL = 0.5  # euros
GROUP_QUARTER_GAPS_FROM = 3   # from this many quarter gaps (same category), one grouped flag instead of one per quarter
CAT_LABEL = {"BIC_VENTES": "ventes", "BIC_SERVICES": "prestations BIC", "BNC": "BNC", "UNKNOWN": "toutes catégories"}   # what the user reads in flags
SECOND_ACTIVITY_FROM = 0.05   # share of the declared turnover from which a second category is an activity and not a misread line, unless the invoices show the same amount

# A balance or total line of a statement: the word, then only dates, figures and statement words. « SOLDE MARIAGE AUBIN » and
# « TOTAL ENERGIES » are clients. extract_csv applies it to the label as the file writes it, hence the accents.
_STATEMENT_WORDS = """au en a à du de des d la le les l et fin d[ée]but initial final cr[ée]diteur d[ée]biteur cr[ée]dits? d[ée]bits? pr[ée]c[ée]dent
ant[ée]rieur interm[ée]diaire disponible comptable th[ée]orique r[ée]el report[ée] nouveau g[ée]n[ée]ral mensuel annuel trimestriel trimestre semestre mois
ann[ée]e p[ée]riode page compte cours courantes? op[ée]rations? mouvements? [ée]critures? colonnes? cl[ôo]ture ouverture d[ée]part euros? eur er ht ttc tva
recettes encaissements brought carried forward janvier f[ée]vrier mars avril mai juin juillet ao[ûu]t septembre octobre novembre d[ée]cembre"""
NOT_A_MOVEMENT = re.compile(r"^\W*(?:votre +)?(?:(?:ancien|nouveau) +solde|solde|(?:sous[ -]?)?tota(?:l|ux)|(?:[aà] +)?report(?:er)?|(?:(?:opening|closing) +)?balance)(?![^\W_])"
                            r"(?:[\W\d_]|(?<![^\W\d_])(?:" + "|".join(_STATEMENT_WORDS.split()) + r")(?![^\W\d_]))*$", re.I)

# Credits that are not turnover (matched on the folded label). A public body is sure only next to a word for an allowance or a refund:
# alone, it may be paying for a client (DGFiP for a town hall, CPAM for a patient, URSSAF for the « avance immédiate »).
_MONTH = r"(?:janv?(?:ier)?|fevr?(?:ier)?|mars|avr(?:il)?|mai|juin|juil(?:let)?|aout?|sept?(?:embre)?|oct(?:obre)?|nov(?:embre)?|dec(?:embre)?)\b"
_PERIOD_OF_PAY = rf"\W*(?:(?:de |du |d.)?(?:mois )?(?:de |d.)?{_MONTH}|(?:0?[1-9]|1[0-2])[ /.-]?(?:20)?\d\d(?![ /.-]?\d)|20\d\d[ /.-]?(?:0[1-9]|1[0-2])(?![ /.-]?\d))"
_BODIES = r"france ?travail|pole emploi|caf|msa|cnav|carsat|agirc|arrco|urssaf|dgfip|drfip|ddfip|impots?|tresor public|finances publiques"
_AID = (rf"(?=\W*$|\W+(?:\d|{_MONTH}|ref|dossiers? \d|(?:personnelle )?(?:(?:a la|au|aux|a l|de|d|pour|le) )*(?:logement|alimentaire|exceptionnelle|personnalisee|financiere|mobilite|embauche|rentree|retour|reprise|creation(?! atelier)|"
        r"urgence|permis|vacances|energie|garde d?.?enfants?|acre|fin d.annee|noel|demenagement|fonds de solidarite)\b))")      # the others pay a provider: « AIDE MENAGE », « AIDE AUX LOISIRS », « AIDE INDIVIDUELLE A LA FORMATION »
_PAYS_FOR_WORK = r"tiers payant|msa\b.*\btp|garantie(?! jeunes)|(?<!la )marche|chantier|clients?|avance immediate|sap"      # next to a public body: not an allowance
_REFUND = r"(?:avoir|remb(?:ours\w*|t)?|rbt|rmbt|rbst|annulation)"
SENT_BACK = re.compile(rf"(?<!suite )(?<!suite a )(?<!suite au )(?<!apres )\b(?:rejet(?:ee?s?|s)?|extourne\w*|retour (?:de |d.)?(?:vir\w*|prlv|prelevement|impaye)|"
                       rf"{_REFUND} (?:sur |de |du )?(?:cb|carte(?! (?:de )?(?:visite|voeux|menu|postale|fidelite|cadeau))|prlv|prelevement))\b")
# What a client pays again: « M PAUL GARNIER REMPLACE CHEQUE REJETE », « RATTRAPAGE PRLV REJETE ». Not a transfer: its first try may be on the statement as well.
PAID_AGAIN = re.compile(r"\b(?:remplac\w*|rattrap\w*|regul\w*)\W+(?:(?:du|de|le|la|d|l|un)\W+)*(?:(?:rejet\w*|impayee?s?)\W+(?:(?:du|de)\W+)?)?(?:cheques?|chq|prlv|prelevements?)\b")
# Pay without the word: the number of the payslip, « PIGES MARS BULLETIN 0381 », « VILLE DE … TRAITEMENT ». And the grants that name themselves.
_PAY_SLIP = (rf"(?:paie\d{{3,}}|guso|piges?\b.{{0,40}}\bbulletin(?=\W*(?:n\W*)?\d|{_PERIOD_OF_PAY})|(?:ville|mairie|commune|communaute|metropole|departement|region|rectorat|academie|ministere|prefecture|universite|hopital|hospitalier|chu)\b.{{0,40}}\btraitement"
             rf"(?=\W*$|{_PERIOD_OF_PAY}))")
_GRANT = rf"(?:gratifications? (?:(?:de|du) )?stage|crous\b.{{0,40}}\bbourses?|bourse (?:d\W?)?(?:enseignement|etude\w*|merite|lycee|college)|erasmus\b.{{0,40}}\b(?:bourse|mobilite)|mobili\W?jeune|loca\W?pass|interessement|interepargne|deblocage (?:pee|perco\w*)|cse\b.{{0,40}}\b(?:cheques?|subvention) vacances|asp\b.{{0,20}}\b(?:aide|prime)|aide unique|(?:departement\w*|metropole|collectivite)\b.{{0,40}}\brsa|ccas\b.{{0,40}}\baides?{_AID})"
# A loan by its full name, and the lenders of private people. « CREDIT AGRICOLE » is a bank, and « COFIDIS PAY » pays a shop.
_LOAN = (r"(?:micro\W?credits?|prets? (?:d\W?)?honneur|pret (?:personnel|perso|familial|etudiant|bancaire|pro|professionnel|relais|travaux|auto|immo\w*|conso\w*|creation|garanti)|credit (?:personnel|perso|conso\w*|renouvelable|revolving)|avance remboursable|"
         r"(?:deblocage|versement|realisation|decaissement|mise a disposition) (?:(?:de|du|des|d|fonds|votre|le)\W+)*(?:prets?|emprunt|credit(?! (?:agricole|mutuel|lyonnais|cooperatif|du nord))))")
_LENDS = r"(?:prets?(?! a porter)|te prete|(?:cofidis|sofinco|cofinoga|cetelem|younited)(?! pay| \dx))"
# The savings that a bank keeps beside the account, under a name that the user chose: « Depuis coffre Vacances », « From Japon to Main Account ».
_POCKET = (r"(?:(?:depuis|vers|retrait)\W+(?:(?:le|la|les|l|mon|ma|du|de)\W+)*(?:coffre|livret|(?:compte )?epargne|poche|pocket|vault|tirelire|enveloppe|sous\W?compte|espace(?! (?:clients?|pro|membres?)\b))|(?:pocket|vault) withdrawal|"
           r"^(?:de|du) (?:(?:la|ma|mon) )?(?:(?<!de )pocket|(?<!de )(?:coffre|tirelire))\b(?! (?:a|aux|d|de|des|fort)\b)|"
           r"(?:depuis|from) (?P<whence>.{1,40}) (?:vers|to) (?:(?:le|mon|votre|the|my|your) )?(?:compte (?:principal|courant)|main account))")
# The group that matched says how _is_what_it_says reads the rest of the label.
NOT_TURNOVER = re.compile(
    rf"\b(?:(?P<pay>salaires?|paie(?=\W*$|\W+(?:\d|du |de |ref|{_MONTH}))|(?:paye|sal)(?={_PERIOD_OF_PAY})|solde (?:de )?tout (?:compte|cpte)|loyer recu)|{_PAY_SLIP}|{_GRANT}|(?P<saved>interets (?:crediteurs|(?:du |de )?livret)|interets(?= (?:20)?\d\d\W*$)|livret (?:a|bleu|jeune|epargne)|(?:depuis|vers) mon|(?:vir|virement) interne|(?:vir|virement)(?: (?:recu|sepa|inst|instantane|de|du|depuis|votre))* compte cheques?)|"
    r"(?:top-?up by|recharge par) \*\d{4}|(?:from|to) eur\b.{0,40}\bpocket)\b|"
    rf"\b(?:(?P<lent>{_LOAN})|(?P<pocket>{_POCKET}))\b|"
    rf"^(?P<body>)(?!.*\b(?:{_PAYS_FOR_WORK})\b)(?=.*\b(?:{_BODIES}|amazon)\b)(?=.*\b(?:allocations?|are|aides?{_AID}|rsa|apl|prime|pension|(?<!maison de )retraite|{_REFUND}|degrevement|restitution|trop[ -](?:percu|verse))\b)")
# What follows « MUTUELLE … PRESTATIONS » when it buys something, « GRAPHISME », « REDACTION »: neither care nor a date.
_BOUGHT = rf"\W+(?!(?:sante|soins?|maladie|dentaires?|optique|lunettes|hospitalisation|pharmacie|medic\w*|complement\w*|invalidite|prevoyance|deces|obseques|ref\w*|mois|periode|adherent\w*|assure\w*|{_MONTH})\b)[a-z]{{5,}}"
# Left out as well, but said: these words also name payers, sales (Amazon, gift vouchers) or expenses billed to a client. A credit
# whose label starts like a card payment or a direct debit is a refund, or an amount read on the wrong side.
MAYBE_TURNOVER = re.compile(rf"\b(?:{_BODIES}|cpam|ameli|amazon|maman|papa|anniv\w*|(?<!bon )(?<!carte )(?<!cheque )cadeau|{_LENDS}|epargne|livret|paie|remuneration|apport(?! (?:d\W?)?affaires?\b)|"
                            rf"remb(?:ours\w*|t)?|indemni\w+|(?<!expertise )sinistre|depot (?:de )?garantie|trop[ -](?:percu|verse)|(?:mutuelle|mgen)\b.{{0,60}}\bprest(?:ations?)?(?!{_BOUGHT})|avoir)\b")
MONEY_OUT = re.compile(r"^(?:(?:paiement|achat|credit) )?(?:par )?(?:cb|carte|prlv|prelevement|retrait|cotisation|echeance)\b(?! cadeau)")
CARD_SALES = re.compile(r"^(?:(?:paiement|credit) )?(?:par )?(?:cb|carte)(?: bancaires?)?[\W\d]+(?:remises?(?! (?:de )?(?:fidelite|adherent|commerciale))|encaiss\w+|tpe|commercants?|clients?|commerce(?=[\W\d]*$))\b"
                        r"|^credit (?:cb|carte)(?: bancaire)?[\W\d]*$")      # what the terminal of the user cashed; « CB IKEA SERVICE CLIENT » is a shop that pays back
# Who pays a shop for the vouchers of its customers, and never pays anybody else: « ANCV REMBOURSEMENT CHEQUES VACANCES », « PASS CULTURE REMBOURSEMENT ».
VOUCHERS = re.compile(r"\b(?:ancv|pass ?culture|(?<!top.)up (?:coop\w*|france|remb\w*|titres?|cheques?)|edenred|swile|pluxee|sodexo pass|bimpli|conecs|crt|cr ?cesu|centre de remboursement (?:du |des )?(?:cesu|titres|cheques?))\b")
INVOICE_NAMED = re.compile(r"\b(?:fact(?:ure)?s?|honoraires|devis)\b")
# A label that holds nothing else is money of the user: family, savings, another account. Next to a name, it is what a client pays for.
OWN_MONEY = re.compile(r"\b(?:maman|papa|mamie|papi|papy|livret|ldds?|pel|cel|lep|epargne|moi|comptes? (?:a compte|joint|perso\w*|courant|pro))\b")
OWN_WORDS = frozenset("""maman papa mamie papi papy livret bleu jeune ldd ldds pel cel lep epargne compte comptes joint perso personnel courant pro depuis mon moi meme
cadeau anniv anniversaire noel joyeux bon merci""".split())
# What a bank or the user adds to a transfer of the user's own money, and an employer to a payslip: these words name nobody.
_PERIOD = frozenset("""janvier jan janv fevrier fev fevr mars avril avr mai juin juillet juil aout septembre sept sep octobre oct novembre nov decembre dec mois annee trimestre semaine er eme
mensuel mensuelle annuel annuelle""".split())
_ACCOUNT = frozenset("""compte comptes cpte cpt cav ccp livret livrets ldd ldds pel cel lep pea pee cto plan epargne assurance placement banque caisse bnp paribas agricole mutuel generale lcl lyonnais postale cic
boursorama boursobank bourso qonto shine revolut fortuneo hello hellobank monabanq ing hsbc nickel orange bforbank lydia sumeria wise paypal""".split())
_PLAIN = OWN_WORDS | _PERIOD | _ACCOUNT | frozenset("""societe populaire vie durable solidaire developpement logement titres auto automatique programme regulier ponctuel web internet mobile transfert transferts entre vers
retrait retour solde cloture ouverture interne interets provision reserve budget vacances travaux impots charges loyer courses alimentation approvisionnement avance tresorerie remuneration prive famille enfants precaution secours voiture""".split())
# How a bank words a transfer, before or after the name of who sends it.
_TRANSFER_WORDS = frozenset("""evi emis emise sortant sortante envoye envoyee sent received incoming out outgoing from transfer transfert trf vrt virt web payment money bank top up with motif iban bic bq cpt notprovided nom eur euro euros
re id date logitel internet occasionnel occasionnelle ligne instantanee refdo refben perm crediteur wero paylib""".split())
# Why somebody moves their own money, and the banks it comes from: next to their name or to « LIVRET A », still nobody.
_WHY = _PLAIN | frozenset("""telephone electricite gaz edf eau energie participation credit immo immobilier cfe tva urssaf achat materiel ordinateur decouvert capital complement alim appoint mariage cuisine maison appartement
taxe fonciere projet nouvel nouveau nouvelle tresorerie urgence plombier naissance rentree ecole etudes mutuelle essence carburant entretien reparation meubles demenagement anniversaires cadeaux frais test equilibre equilibrage regul
personnelle utilisation euro euros parents epoux conjoint famille ete hiver printemps automne ouverture remboursement depenses quotidien besoin fonds bloque aide salaire""".split())
_BANK = re.compile(r"\b(?:banque|bnp|credit (?:agricole|mutuel|lyonnais|cooperatif|du nord)|caisse d.epargne|societe generale|lcl|cic|boursobank|boursorama|fortuneo|hello ?bank|monabanq|revolut|n26|qonto|shine|arkea|trade republic|bforbank)\b")
_PAYSLIP = _PERIOD | frozenset("net brut acompte avance solde prime primes conges heures complement regularisation rappel cdd cdi matricule virement euros eur frais km charges indemnites indemnite vacation vacations transport repas".split())
_CIVIL = re.compile(r"\b(?:m|mr|mme|mlle|mle|melle|monsieur|madame|mademoiselle)\b(?! l[ea] (?:direct|tresor|compta))")
# What is sold with the word « salaire » or « paie », the companies called after it, and the trades and places that a public body pays for.
_PAY_SOLD = r"\b(?:logiciels?|externalis\w+|bulletins?|fiches?|audit|etudes?|simulat\w+|edition|saisie|guide|enquete|outils?|module|parametrage|affiches?|site)\b"
_OF_THE = r"\W+(?:(?:de|des|du|la|les|sur|d)\W+)*$"
_PAY_SOLD_BEFORE, _PAY_SOLD_AFTER = re.compile(rf"(?:{_PAY_SOLD}|\bet){_OF_THE}"), re.compile(_PAY_SOLD)
_PAY_TRADE = re.compile(r"\b(?:gestion|traitement|formations?|mission)" + _OF_THE)
_SELLS_PAY = re.compile(r"\b(?:paies?|salaires|gestion sociale)\b")
_PAID_OR_PAY = re.compile(rf"\b(?:paye|sal)(?={_PERIOD_OF_PAY})")
# Who pays the user each month and is no employer.
_EACH_MONTH = re.compile(r"\b(?:mme|mlle|melle|monsieur|madame|mademoiselle|seances?|cours|lecons?|consultations?|massages?|coaching|prestations?|soutien|menages?|repassage|jardinage|garde)\b")
_PAY_COMPANY = re.compile(r"(?:(?:conseils?|consulting|services|solutions|gestion|formations?|experts?|expertise)\b(?! (?:departemental|regional|general|municipal))|et\b(?! (?:primes?|frais|tickets?|indemnit\w+|conges|vacations?|rappel)))")
_TRADE = re.compile(r"\b(?:sarl|sas|sasu|eurl|cabinet|studio|agence(?!\W*$| comptable)|site|guide|brochure|affiche|atelier|formation|redaction|traduction|coaching)\b")
# What a client names of the work they pay for.
_SOLD = frozenset("""seance seances cours stage stages lecon lecons prestation prestations location photo photos reportage mission commande commandes site logo consultation massage reparation depannage installation
traduction redaction coaching shooting concert spectacle animation""".split())
# The offices of a public body and the pension groups, as written before its name.
_OFFICE = frozenset("""direction regionale departementale generale nationale caisse allocation allocations familiales retraite retraites pension pensions prime aide logement vieillesse assurance sante activite rsa apl are sip sie
tresorerie paierie ministere etat caf cpam msa directeur gestion prevoyance malakoff humanis klesia ag mondiale apicil btp audiens agrica ipsec ircem cicas irp cram emetteur tiers donneur""".split())
_PLACE = re.compile(r"\b(?:ehpad|college|lycee|ecole|universite|hopital|hospitalier|commune|mairie|atelier|musee|theatre|maison de retraite)\b")

# Payment platforms and marketplaces whose payouts arrive net of their commission (matched on the folded label). The second line also
# withholds the contributions since October 2026 (URSSAF, « Questions fréquentes », read 2026-12-22); every platform will in 2027.
PLATFORM = re.compile(r"\b(stripe|paypal|amazon(?= payments| services europe)|sumup|(?<!du )(?<!au )malt(?! (?:et|&) )|izettle|zettle|mollie|gocardless|payplug|stancer|shopify|etsy|fiverr|upwork|uber|deliveroo|comeup|"
                      r"bolt(?= (?:operations|services|food|technology|support))|heetch|free ?now|just ?eat|vinted|leboncoin|square(?= europe| inc)|squareup|adyen|viva wallet|mypos|ankorstore|manomano|planity|treatwell|klarna|gumroad|patreon|ebay|rakuten|momox|back ?market|"
                      r"extracadabra|sherpas|sherpadom|student ?pop|truckrs|wecasa|mon specialiste auto)\b")
_SELLS_GOODS = re.compile(r"\b(?:amazon|etsy|vinted|leboncoin|ebay|rakuten|momox|back ?market|manomano|ankorstore)\b")
_SECOND_HAND = re.compile(r"vinted|leboncoin|ebay|rakuten|momox", re.I)            # where everybody sells old things
_PLATFORM_NAMES = frozenset("bv nv uc oy ou ab limited ltd plc community payments europe ireland irlande international holdings technologies operations".split())       # around its name when it signs a contract
PLATFORM_FEE_MAX = 0.15       # a payout up to 15 % (+1 €) under the invoice is a commission; further below, a partial payment
USUAL_FEE = 0.05              # what a payment service keeps, foreign cards included: nothing to ask when the payout names the invoice
# Sales written by period (_sales_by_period): a document made out to everybody, and what the terminal, the cash box or the cheque book brings to the bank.
EVERYBODY = re.compile(r"^\W*(?:(?:les|nos|mes|vos) )?(?:clients|clientes|clientele|acheteurs|acheteuses|passagers|consommateurs|particuliers|visiteurs|convives|patients|patientes|divers|ventes|recettes|encaissements|caisse(?! (?:de|des|d)\b))\b")
TAKINGS = re.compile(r"\b(?:rem(?:ises?)?\W*(?:(?:de|d|\d+)\W+)*(?:cb|cartes?|tpe|cheques?|chq|especes)|remcb\d*|tpe|telecollecte|facturettes?|(?:encaissements?|credit) (?:cb|cartes?)|especes|(?:depot|vrst|verst|versement) (?:gab|esp))\b")

# An all-digit invoice number of up to 5 digits (« 12 », « 2026 ») is also a day, a street number or a year: in a bank
# label it only counts after an invoice word, or bare when the movement is exactly the invoice amount.
WEAK_NUMBER_DIGITS = 5
INVOICE_WORD = r"(?<![a-z0-9])(?:factures?|fact|fac|fa|f|invoice|inv|reference|ref|numero|num|no|n)\s*[.:#°º-]*\s*(?:n\s*[°º]\s*)?0*"


# Words that name nobody. The first ones surround a payer in a bank label, the others only say what a company is or does.
BANK_WORDS = frozenset("""vir virement virements sepa sct inst instantane recu recue recus emis permanent paiement paiements carte cb cheque cheques chq
remise versement depot especes credit debit prlv prelevement motif ref reference facture factures fact fac numero num de du des la le les au aux en et ou par
pour votre faveur client cliente clients europe mr mme mlle mle melle monsieur madame mademoiselle""".split())
COMPANY_WORDS = frozenset("""sarl sas sasu eurl eirl ei sa sci snc scop ste societe entreprise groupe association asso agence studio atelier cabinet conseil
conseils consulting service services boutique galerie garage mairie maison centre institut france""".split())
LEGAL_FORMS = frozenset("sarl sas sasu eurl eirl ei sa sci snc scop ste societe selarl selas scp gie sarlu ltd gmbh inc llc".split())
_NOT_MICRO = LEGAL_FORMS - {"ei", "eirl", "ste", "societe"}            # never a micro-entrepreneur; « Société Générale » is a bank


# An invoice writes in full the name of a public body that the bank writes in short, and « Pôle emploi » is France Travail.
_IN_FULL = re.compile(r"\b(?:(?:caisse (?:primaire |nationale )?)?(?:d\W)?(?:(?P<caf>allocations? familiales)|(?P<cpam>assurance maladie))|(?P<msa>mutualite sociale agricole)|pole emploi)\b")
_LETTERS = re.compile(r"[^\W\d_]{2,}")
_DOTTED = re.compile(r"\b([a-z])\.(?=[a-z]\b)")          # « C.P.A.M. »


def _words(text: str) -> list[str]:
    """The words of a label or a name that may name somebody, in order: « VIR SEPA MME CLARA EXEMPLAIRE » -> [clara, exemplaire]."""
    text = _fold(text)
    if "familiale" in text or "maladie" in text or "mutualite" in text or "pole emploi" in text:
        short = lambda m: m.lastgroup or "france travail"
        text = _IN_FULL.sub(lambda m: m.group() if re.search(rf"\b{short(m)}\b", text) else short(m), text, count=1)          # « CAF DU RHONE ALLOCATIONS FAMILIALES »: who pays, then why
    return [w for w in _LETTERS.findall(text) if w not in BANK_WORDS]


def _same_name(a: str, b: str) -> bool:
    """« EXEMPLAIRE Clara » is « Mme Clara Exemplaire EI ». A name that could not be read is nobody's."""
    x, y = set(_words(a)), set(_words(b))
    return bool(x and y) and (x <= y or y <= x)


def _client_in(client: str, text: str, whole: bool = False) -> bool:
    """The label names this client: every word of the name when `whole`, else one that says more than a trade or a legal form."""
    words, label = _words(client), set(_words(text))
    said = [w for w in words if w not in COMPANY_WORDS]
    if not said and re.search(r"\d|\b[a-ln-z]\b", _fold(client)):        # « H&M », « O2 Services »: as written, or not at all
        return bool(re.search(r"(?<!\w)" + re.escape(_fold(client).strip()) + r"(?!\w)", text))
    if whole or not said:
        return bool(words) and set(words) <= label
    long = [w for w in said if len(w) > 3]
    if not long:
        return bool(label & set(said))
    # « Rémi » is not in « REMISE », nor « Marc » in « SUPERMARCHE »; a bank cuts its labels, and sometimes drops the spaces
    return any(w in label or len(w) > 6 and w in text for w in long) or any(w.startswith(end) for end in re.findall(r"([^\W\d_]{4,})(?= \||$)", text) for w in long)


def _who(client: str) -> frozenset:
    """What two documents of one client have in common: the words of the name, or « H&M », « O2 » and « 42 » as written; empty when it says nobody."""
    return frozenset(_words(client)) or frozenset({_fold(client).strip()} if re.search(r"\d|\b[a-ln-z]\b", _fold(client)) else ())


def _platform(label: str) -> str:
    """'VIR STRIPE PAYOUT' -> 'Stripe'; '' when the label names no known platform."""
    m = PLATFORM.search(_fold(label))
    return m.group(1).capitalize() if m else ""


_VIA = re.compile(rf"\W*\b(?:via|par|sur|chez|c/o|mission|projet)\W+(?:{PLATFORM.pattern}).*")


def _is_client(client: str, label: str, whole: bool = False) -> bool:
    """The platform named by the label is this client: « Brasserie du Malt », « Uber France » and « Etsy Martin » pay their invoices themselves.
    « MALT COMMUNITY SA » is not the brewery. `whole`: the label also names the rest of the client, « UBER BV » may be paying for somebody else."""
    m, name = PLATFORM.search(_fold(label)), set(_words(_VIA.sub("", _fold(client))))            # « Verdoyance (via Malt) » is Verdoyance, that Malt pays for
    word, here = set(_words(m.group(1))) if m else set(), set(_words(label))
    if not word or not word <= name:                           # « PAUL MARTIN F-1 LEBONCOIN »: he pays, and says where he bought
        return bool(name and m) and name <= set(_words(_fold(label)[:m.start()]))
    return bool((name - word - COMPANY_WORDS) & here) or (name <= here if whole else not name - word - COMPANY_WORDS)


def _is_the_platform(client: str) -> bool:
    """« Uber BV » and « Malt Community SA » are the platform itself; « Brasserie du Malt » and « Etsy Martin » are not."""
    m = PLATFORM.search(_fold(client))
    return bool(m) and set(_words(client)) <= set(_words(m.group())) | COMPANY_WORDS | LEGAL_FORMS | _PLATFORM_NAMES


def _is_commission(invoiced: float, cashed: float, rate: float = PLATFORM_FEE_MAX) -> bool:
    return 0 < invoiced - cashed <= rate * invoiced + 1


@dataclass
class Receipt:
    date: str
    amount_ht: float
    category: str
    source: str              # e.g. "facture K-3 · virement 30/08/2026"
    inferred_date: bool = False
    proof: list = field(default_factory=list)         # [{"file", "text"}]: the invoice and the bank line it comes from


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
    aside: list = field(default_factory=list)          # the credits among `excluded`: [{"date", "label", "amount", "why", "said"}], said = the place of the sentence in `excluded`
    comparison: dict = field(default_factory=dict)     # {"rows": [...], "notes": [...]}: the URSSAF check, period by period (_comparison)

    def to_dict(self):
        return {"year": self.year, "versement_liberatoire": self.versement_liberatoire,
                "boxes": {k: round(v, 2) for k, v in self.boxes.items()},
                "receipts": [r.__dict__ for r in self.receipts], "excluded": self.excluded, "flags": self.flags, "info": self.info,
                "activity": self.activity, "activity_source": self.activity_source, "documents": self.documents,
                "aside": self.aside, "comparison": self.comparison}

    def set_aside(self, movements: list, sentence: str, why: str) -> None:
        """Money received that is not turnover of the year: one sentence, and what the list of the récapitulatif shows of each movement (« <year> » in the reason is the year of that movement)."""
        self.aside.extend({"date": l.date, "label": l.label, "amount": round(l.amount, 2), "why": why.replace("<year>", l.date[:4]), "said": len(self.excluded)} for l in movements)
        self.excluded.append(sentence)

    def take_back(self, movement: BankLine) -> None:
        """Turnover after all: out of what set_aside said, one sentence for this movement alone."""
        k = next(k for k, a in enumerate(self.aside) if (a["date"], a["label"], a["amount"]) == (movement.date, movement.label, round(movement.amount, 2)))
        said = self.aside.pop(k)["said"]
        del self.excluded[said]
        for a in self.aside:
            a["said"] -= a["said"] > said


MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")


def quarter(date: str) -> str | None:
    """'2026-08-30' -> 'T3'; None when the month cannot be read (the caller then compares the year only)."""
    m = re.match(r"^\d{4}-(\d{1,2})", date or "")
    return "T" + str((int(m.group(1)) - 1) // 3 + 1) if m and 1 <= int(m.group(1)) <= 12 else None


def _expected_ttc(inv: Invoice) -> float:
    return abs(inv.total_ttc if inv.total_ttc is not None else inv.total_ht * (1 + inv.vat_rate / 100))


def _adds_up(inv: Invoice) -> bool:
    """The rate read leads from the printed total without VAT to the printed total with VAT."""
    return abs(abs(inv.total_ht) * (1 + inv.vat_rate / 100) - _expected_ttc(inv)) < 1


def _without_vat(inv: Invoice, cash: float) -> float:
    """What a payment of this invoice is worth without VAT. The rate is one field for the whole invoice: when it does not lead back to the
    printed total, the two printed totals do (several rates, a rate that was not read, costs paid on behalf of the client)."""
    by_rate, ht, ttc = cash / (1 + inv.vat_rate / 100), abs(inv.total_ht), _expected_ttc(inv)
    return by_rate if abs(by_rate - ht) < 1 or not 0 < ht <= ttc <= 1.21 * ht else cash * ht / ttc


# « FACT 21 ET 22 »: the word stands before the first number only. « FACT 22 ET 6 PORTES » bills six doors.
_SAID_TOGETHER = INVOICE_WORD + r"\d{{1,5}}(?:\s*(?:,|;|\+|&|\bet\b)\s*0*\d{{1,5}})*?\s*(?:,|;|\+|&|\bet\b)\s*0*{num}(?=\W*(?:$|\||[,;+&] ?\d|(?:et \d|soldes?|merci|ref\w*|motif|notprovided)\b))(?![/.-]\d)"


def _number_in(inv: Invoice):
    """A test for the bank labels that carry the number of this invoice, whatever the capitals."""
    num, due = _fold(inv.number.strip()), _expected_ttc(inv)
    if num.isdigit() and len(num) <= WEAK_NUMBER_DIGITS:
        after_word = re.compile(INVOICE_WORD + num + r"(?![\w/-])(?![.,]\d)|" + _SAID_TOGETHER.format(num=num))
        bare = re.compile(r"(?<![\w/.,-])" + num + r"(?![\w/-])(?![.,]\d)")
        return lambda l: num in l.text and bool(after_word.search(l.text) or (bare.search(l.text) and abs(abs(l.amount) - due) < TOL))
    written, spaced = re.compile(r"(?<![\w-])" + re.escape(num) + r"(?![\w-])"), re.sub(r"[\W_]+", " ", num).strip()
    apart = " " in spaced and INVOICE_WORD + spaced + r"(?![\w/-])(?![.,]\d)"          # « FACT 26 015 » for 26-015
    if not apart:
        return lambda l: num in l.text and bool(num and written.search(l.text))
    return lambda l: num in l.text and bool(written.search(l.text)) or spaced in l.text and bool(re.search(apart, l.text))


_DATE = re.compile(r"\d{1,2}[/.-]\d{1,2}(?:[/.-](?:20)?\d\d)?|\d{1,2}[/.-]20\d\d|20\d\d(?:[/.-]\d{1,2}|(?P<s>[/.-]?)(?:0[1-9]|1[0-2])(?:(?P=s)(?:0[1-9]|[12]\d|3[01]))?)?")
# What is not the number of an invoice: that of a quote, of a client or of a bank, a day, an amount.
_NOT_A_NUMBER = re.compile(rf"\b(?:ref(?:do|ben)?|eref|e2e|id)\b\W*\d+(?![/-])\w*|(?:\b(?:devis|contrat|commande|cde|bc|rum)\b\W*(?:(?:n[°ºo]?|num|numero)\b)?\W*(?:[a-z]{{1,4}}[\W_]?)?|\b(?:clients?|cpt|compte|banque|bq|dossier|mission|projet|siret)\b\W*(?:(?:n[°ºo]?|num|numero)\b)?\W*)\d[\w/.-]*"
                           rf"|\b\d{{1,2}}(?:er)?\W+{_MONTH}|\d+(?:[.,]\d\d)? ?(?:eur|euros?|€)(?!\w)|\d+[.,]\d\d\b")


def _another_number(invoices: list[Invoice]):
    """A test for the movements that quote an invoice, and none of these: a number after « FACTURE », or one written like theirs (« F-7 » next to
    F-1). « 2026-004 », « F26004 » and « F-2026-0 », cut there, are the invoice F-2026-004. `named_only`: what a supplier writes, any number of
    three figures after the word."""
    bare, digits, parts = lambda n: re.sub(r"[\W_]", "", n), lambda n: re.sub(r"\D", "", n), lambda n: tuple(int(g) for g in re.findall(r"20\d\d(?=\d\d)|\d+", n)[-4:])
    shape = lambda n: re.sub(r"\d+", "0", re.sub(r"(?<=[a-z])[\W_]+(?=\d)", "", n))
    glued = lambda n: re.sub(r"\d", "0", bare(n))                    # « F2026007 » is written like F-2026-004
    numbers = [n for n in (_fold(i.number.strip()) for i in invoices) if re.search(r"\d", n)]
    ours, shapes, ends = {bare(n) for n in numbers}, {s for n in numbers for s in (shape(n), glued(n)) if s.strip("0")}, {p[k:] for p in map(parts, numbers) for k in range(len(p))}
    cut = {n[:k] for n in ours for k in range(5, len(n))} | {digits(n)[k:] for n in ours for k in range(len(digits(n)) - 3)}
    a_year, longest = not any(len(e) > 1 for e in ends), 1 + max((len(digits(n)) for n in numbers), default=0)      # « FR7612345000019 » is an account

    def is_ours(t: str) -> bool:
        p = parts(t)
        return bare(t) in ours | cut or digits(t) in cut or p in ends or a_year and len(p) > 1 and 2000 < p[0] < 2100 and not re.match("[a-z]", t) and p[1:] in ends

    def test(l: Movement, named_only: bool = False) -> bool:
        other, amount = False, {str(_cents(l)).lstrip("-"), str(abs(int(l.amount)))}
        for wording in l.text.split(" | "):
            wording = _NOT_A_NUMBER.sub(" x ", wording)
            tokens = lambda text: [t.strip("/.-") for t in re.findall(r"[\w/.-]*\d[\w/.-]*", text)]
            word = list(re.finditer(r"\bfact(?:ure)?s?\b", wording))[-1:]
            after = wording[word[0].end():] if word else ""
            next_to = re.match(r"\W*(?:n[°ºo]?|num|numero)?\W*([\w/.-]*\d[\w/.-]*)", after)
            quoted = tokens(next_to.group(1)) if next_to else []
            quoted += [t for t in tokens(after) if len(digits(t)) > 2] if named_only else [t for t in tokens(wording) if {shape(t), glued(t)} & shapes and len(digits(t)) <= longest]
            quoted = [t for t in quoted if not _DATE.fullmatch(t) and digits(t) not in amount or bare(t) in ours or parts(t) in ends]
            if any(map(is_ours, quoted)):
                return False
            other = other or bool(quoted)
        return other
    return test


def _deposit_said(inv: Invoice, before: int) -> list[tuple[float, str]]:
    """[(amount, year)] of the deposits that the invoice itself says were paid in a year before: « acompte de 400 EUR reçu le 12/12/2025 », « arrhes versées en décembre 2025 : 400 € »."""
    said = [m[1] for l in inv.lines for m in re.finditer(r"\b(?:acomptes?|arrhes|deja (?:regle|verse|paye|recu)e?s?)\b(.{0,60})", _fold(l.label))]
    return [(_num(a), y) for t in said for a in re.findall(r"(?<![\d/.,-])((?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d\d)?) ?(?:eur|€)", t) for y in re.findall(r"(?<!\d)20\d\d(?!\d)", t)[:1] if int(y) < before]


# « réglé le 30/12/2026 », « chèque remis le 30 décembre 2026 », « payé ce jour »: money, not a report handed over. « À ce jour » is not a day.
_PAID_ON = re.compile(r"\b(?P<how>(?:(?:paye|regle|acquitte|encaisse)e?s?|(?:cheques?|especes|liquide|virements?|paiements?|reglements?)\b[^;.,]{0,30}?\b(?:remis|recu)e?s?)\b[^;.]{0,40}?)"
                      r"\b(?:le (?P<day>\d\d?[/.-]\d\d?[/.-]\d{4}|\d\d?(?:er)? [a-z]{3,9}\.? \d{4})(?!\d)|le jour meme\b|(?<!a )ce jour\b)")
# Not paid yet, or a part of the price only.
_NOT_ALL_PAID = re.compile(r"\b(?:acomptes?|arrhes|cautions?|garanties?|reste|fois|dont|non|pas|jamais|sera|seront|etre)\b|\d{4},? (?:et|puis)\b")


def _paid_on(inv: Invoice, by_hand: bool = False) -> str:
    """The day (ISO) that the invoice itself gives for its payment, « réglé par chèque remis le 30/12/2026 », else "". `by_hand`: a cheque or cash, not a transfer.
    A deposit, a due date and the date written on a cheque are not that day."""
    said = [m for l in inv.lines for t in [_fold(l.label)] if not _NOT_ALL_PAID.search(t) for m in _PAID_ON.finditer(t)]
    if by_hand and any(re.search(r"\b(?:virements?|prelevements?|cb|cartes?)\b", m["how"]) for m in said):
        return ""
    days = {parse_date(m["day"]) if m["day"] else inv.date for m in said} - {None}
    return inv.paid_date if is_iso_day(inv.paid_date) else days.pop() if len(days) == 1 else ""


def _handed_over(paid_by: dict, invoices: list[Invoice]) -> list[tuple[list[Invoice], Movement, str]]:
    """A cheque or cash put on the account after New Year counts the day that all the invoices it pays give for it (BOI-BNC-BASE-20-10-10 § 20):
    [(invoices, movement, the day of the bank)]. The movement takes the day of the invoices."""
    pays, moved = defaultdict(list), []
    for i in invoices:
        for l in paid_by.get(id(i), ([],))[0]:
            pays[id(l)].append((i, l))
    for its in pays.values():
        l, days = its[0][1], {_paid_on(i, by_hand=True) for i, _ in its}
        day = max(days)
        if "" not in days and {"cash", "cheque"} & _paid_in(l.text) and l.amount > 0 and day[:4] < l.date[:4] and l.day - _day(day) <= 120:
            moved.append(([i for i, _ in its], l, l.date))
            l.date = day
    return moved


def _paid_by_debit(bills: list[tuple[str, Invoice]], lines: list[Movement]) -> set:
    """The bills that a debit of their amount paid, when it names the issuer or quotes the number: they were not kept back from a payment as well."""
    out = defaultdict(list)
    for l in lines if bills else ():
        if l.amount < 0:
            out[-_cents(l)].append(l)
    return {id(b) for issuer, b in bills if any(_client_in(issuer, l.text) or _number_in(b)(l) for l in out.get(round(100 * _expected_ttc(b)), ()))}


SEVERAL_CHEQUES = re.compile(r"\b(?:cheques|(?:rem)?chqs?)\b")          # « REMISE CHEQUE 0012 » is one cheque, « REM CHQ » may be several
HOW_MANY_CHEQUES = re.compile(r"(?<![\d/.-])0*(\d{1,2}) ?(?:cheques?|chqs?)\b|\bnb\w*\W*(?:(?:de\W+)?(?:cheques?|chqs?)\W*)?0*(\d{1,2})\b")


_NOT_KEPT = re.compile(r"\b(?:abonnements?|subscription|terminal|terminaux|lecteurs?|materiel)\b")         # what a platform sells besides, and does not take from the payouts


# What anybody who sells or cashes for the user keeps. « Frais de port », « frais de dossier » are a purchase.
_PAID_APART = re.compile(r"\b(?:apports?|(?:gestion|tenue) de comptes?|assurances?|vestiaires?|badges?|cotisations?|adhesions?)\b")          # what an ordinary client bills for something else than its sales
_FEE_ON_SALES = re.compile(r"\bcommissions?\b|\bfrais (?:de |d.|sur )*(?:service|gestion|ventes?|mise en vente|transactions?|paiements?|traitement|encaissements?|plateforme)\b|\b(?:service|transaction|processing|selling|payment|platform) fees?\b")


def _service(text: str) -> str:
    """« PayPal (Europe) - Zettle », « ZETTLE BY PAYPAL » and « VIR PAYPAL EUROPE ZETTLE » are Zettle; '' for no known platform."""
    names = [n.replace("izettle", "zettle") for n in PLATFORM.findall(_fold(text))]
    return next((n for n in names if n != "paypal"), names[0] if names else "")


def _months_said(text: str) -> list[int]:
    """[6, 7] for « SCI LES TILLEULS JUIN + JUILLET »."""
    return [next(k for start, k in FR_MONTHS if m.group().startswith(start)) for m in re.finditer(rf"\b{_MONTH}", text)]


_IN_ENGLISH = "january february march april may june july august september october november december".split()


def _what_it_covers(bill: Invoice, others: list[Invoice], then_pays: bool = False) -> tuple[int, int]:
    """The days that a bill of fees is about: the months or the year that it names, else those since the bill before, or with `then_pays` until the next one. `others`: all those of this issuer."""
    days = sorted({_day(i.date) for i in others})
    k = days.index(_day(bill.date))
    if then_pays:
        return days[k], days[k + 1] - 1 if k + 1 < len(days) else days[k] + (days[k] - days[k - 1] if k else 31) - 1
    text, year = _fold(" ".join(l.label for l in bill.lines)), int(bill.date[:4])
    months = _months_said(text) or [_IN_ENGLISH.index(m) + 1 for m in re.findall(rf"\b(?:{'|'.join(_IN_ENGLISH)})\b", text)]
    said = [int(y) for y in re.findall(r"(?<![\d/.-])20\d\d(?![\d/.-])", text)][-1:]
    quarter = re.search(r"\b([1-4]) ?(?:ere?|e|eme|nd)? ?trim|\b(?:trim\w*|t|q) ?([1-4])\b", text) if not months else None
    if quarter:
        months = [3 * int(quarter[1] or quarter[2]) - 2, 3 * int(quarter[1] or quarter[2])]
    if months:
        year = said[0] if said else year - (months[-1] > int(bill.date[5:7]))
        return date(year, months[0], 1).toordinal(), (date(year + months[-1] // 12, months[-1] % 12 + 1, 1)).toordinal() - 1
    if re.search(r"\bannuel|\bannee\b|\bannual\b", text) or said and len(others) == 1 and bill.date >= f"{said[0]}-12":
        return date((said or [year])[0], 1, 1).toordinal(), date((said or [year])[0], 12, 31).toordinal()
    return (days[k - 1] if k else days[0] - (days[1] - days[0] if len(days) > 1 else 31)) + 1, days[k]


# An amount as a bill writes it, French or English: « 1 625,00 », « 1159,35 », « 1,234.50 », and « 640 € » when it says that it is money. « 12,5 % » and « 2026 » are not.
_AMOUNT = re.compile(r"(?<![\w.,/-])(€ ?)?(\d{1,3}(?:[ .,]\d{3})+|\d+)(?:[.,](\d\d))?(?! ?%|\d|[.,/-]\d)( ?(?:€|eur))?")


# What somebody kept from a sale; the discount, the postage or the VAT of a purchase is not that.
_A_SHARE = re.compile(r"\b(?:commissions?|fees?|frais(?! (?:de |d.)?(?:port|livraison|transport|expedition|dossier|deplacement))|parts?|retenue?s?|gardee?s?|honoraires|marge)\b")


_WAS_SOLD = re.compile(r"\b(?:ventes?|vendue?s?|brute?s?|gross|sales|encaiss\w*|commandes|chiffre)\b")
_WAS_PAID = re.compile(r"\b(?:nets?|nette|(?:re)?vers\w+|vir(?:e|ee|es|ees|ement|ements)|solde|regle\w*|reglement|paye[es]*|paid|payout)\b")
_SENT_TO_BUYERS = re.compile(r"\b(?:remb\w*|retours?|annul\w*|avoirs?|refunds?|refunded)\b")
_SINCE = re.compile(r"\b(?:cumul\w*|depuis|annuel\w*|annee|dont|hors|precedent\w*|report\w*)\b")


def _sold_and_paid(bill: Invoice) -> set[tuple[int, int]]:
    """(480, 222) for « ventes 480,00, commission 168,00, séance photo 90,00, net versé 222,00 », in cents: a shop pays what it sold less all that it keeps, and all that it sold is turnover,
    less what went back to the buyers. The words say which amount is which; two amounts sold are added when that explains the payment to the cent."""
    parts = [f"{_fold(l.label)} {abs(l.amount_ht):.2f} eur" for l in bill.lines] + [f"net {bill.total_ht:.2f} eur"] if len({l.amount_ht > 0 for l in bill.lines}) > 1 else [p for l in bill.lines for p in re.split(r"[,;:.] | [-–·|/+=] ", _fold(l.label))]
    sold, paid, back, kept = [], set(), 0, 0
    for part in parts:
        amounts = [int(re.sub(r"\D", "", m[2]) + (m[3] or "00")) for m in _AMOUNT.finditer(part) if m[1] or m[3] or m[4]]
        if len(amounts) != 1:
            if amounts:
                return set()
            continue
        if _SENT_TO_BUYERS.search(part):
            back += amounts[0]
        elif _A_SHARE.search(part):
            kept += amounts[0]
        elif _WAS_PAID.search(part) and not _WAS_SOLD.search(part):
            paid.add(amounts[0])
        elif _WAS_SOLD.search(part) and not _WAS_PAID.search(part) and not _SINCE.search(part):
            sold.append(amounts[0])
        else:
            kept += amounts[0]
    if len(paid) != 1 or not sold or not kept:
        return set()
    net, all_sold = min(paid), sum(sold) - back
    return {(all_sold, net)} if all_sold > net > 0 and (len(sold) == 1 or all_sold - net == kept) else set()


def _gross_and_net(bill: Invoice) -> list[tuple[int, int]]:
    """What was sold and what was paid, in cents, when a paper gives what was sold and what was kept: « ventes 64,00 EUR, frais 3,78 EUR, viré 60,22 EUR », or without the last. What was kept is the
    total of the paper, or is named as a share when the reader took another amount for the total. Several readings are possible: the money received chooses."""
    said, shares, total = set(), set(), round(100 * _expected_ttc(bill))
    for part in (p for l in bill.lines for p in re.split(r"[,;] ", _fold(l.label))):
        amounts = {int(re.sub(r"\D", "", m[2]) + (m[3] or "00")) for m in _AMOUNT.finditer(part) if m[1] or m[3] or m[4]}
        said |= amounts
        shares |= amounts if _A_SHARE.search(part) else set()
    pairs = _sold_and_paid(bill) or {(g, n) for g in said for n in said if g > n > 0 and (g - n == total or total in (g, n) and g - n in shares)}
    return sorted(pairs or {(g, g - total) for g in said if g > total > 0 and any(_A_SHARE.search(_fold(l.label)) for l in bill.lines)}, key=lambda p: -p[1])


def _on_paper(bills: list[tuple[str, Invoice]], credits: list[Movement]) -> list[tuple[Invoice, list[Movement], float]]:
    """The payouts whose worth before the fee is written: [(bill, payouts, amount before the fee)]. What the bill says was paid is on the account to the cent, in one payout or in
    several in a row, from whoever issued it, or in the only one of this amount, for a company that holds the money of others: neither the words nor a list of names matter then."""
    found, taken = [], set()
    papers = [(issuer, b, pairs) for issuer, b in sorted(bills, key=lambda x: x[1].date) for pairs in [_gross_and_net(b)] if pairs]
    credits = sorted((l for l in credits if l.amount > 0), key=lambda l: l.day) if papers else []
    for issuer, b, pairs in papers:
        who, day = _service(issuer), _day(b.date)
        near = [l for l in credits if id(l) not in taken and day - 400 < l.day < day + 62]
        theirs = [l for l in near if (_service(l.text) == who if who else _client_in(issuer, l.text))]
        for gross, net in pairs:
            runs, upto, came = [], {0: 0}, 0
            for k, l in enumerate(theirs):
                came += _cents(l)
                if came - net in upto:
                    runs.append(theirs[upto[came - net]:k + 1])
                upto[came] = k + 1
            others = [l for l in near if _cents(l) == net and abs(l.day - day) < 45 and (_platform(l.text) or net % 100 and not _CIVIL.search(l.text))] if not runs else []
            if runs or len(others) == 1:
                run = min(runs, key=lambda r: abs(r[-1].day - day), default=others)
                taken.update(map(id, run))
                found.append((b, run, gross / 100))
                break
    return found


def _fees_billed(payouts: list[Movement], bills: list[Document], counted: list[tuple], debits: list[Movement]) -> tuple[dict, list]:
    """What a platform or a gallery kept from the payouts that no invoice explains, when its own bills say it: ({id(payout): its share}, [(bill used, how it was compared)]). The turnover is
    what came in and what was kept: to the cent when the bill gives both (_on_paper), else over the days that it covers, unless `debits` paid as much to them.
    `counted`: (payout, commission that an invoice already counts, or None when a journal gives the amount before the fee) of the others."""
    by_issuer, kept, used = defaultdict(list), {}, []
    for b, run, gross in _on_paper([(d.issuer.name, d.invoice) for d in bills], [*payouts, *{id(l): l for l, _ in counted}.values()]):
        of_run = {id(l) for l in run}
        fees, lines = [fee for l, fee in counted if id(l) in of_run], [l for l in payouts if id(l) in of_run]
        if None not in fees:
            fee, came = max(0.0, gross - sum(l.amount for l in run) - sum(fees)), sum(l.amount for l in lines)
            kept.update({id(l): fee * l.amount / came for l in lines})
            used.append((next(d for d in bills if d.invoice is b), "au centime"))
    proved = {id(d) for d, _ in used}
    for d in bills:
        text, name = _fold(" ".join(l.label for l in d.invoice.lines)), frozenset(_words(d.issuer.name)) - LEGAL_FORMS - _PLATFORM_NAMES
        if SERVICE_FEE.search(text) and not _NOT_KEPT.search(text) and (_service(d.issuer.name) or name - COMPANY_WORDS and _FEE_ON_SALES.search(text) and not _PAID_APART.search(text)):
            by_issuer[_service(d.issuer.name) or name].append(d)
    for who, its in by_issuer.items():
        theirs = lru_cache(maxsize=None)(lambda text: _service(text) == who if isinstance(who, str) else who <= set(_words(text)))
        left = [d for d in its if id(d) not in proved]
        out, dues = Counter(_cents(l) for l in debits if theirs(l.text)), {round(-100 * _expected_ttc(d.invoice)) for d in its}
        if -sum(a * n for a, n in out.items() if n < 3 or a in dues) / 100 > sum(_expected_ttc(d.invoice) for d in left) - 1:          # the same amount three times is a subscription
            continue
        ways = []
        for then_pays in (False, True):         # a platform bills what it paid, a shop often bills first: the way that explains more bills, or one less at a steadier rate
            spans, share, explained, rates = defaultdict(list), {}, [], []
            for d in left:
                spans[_what_it_covers(d.invoice, [x.invoice for x in its], then_pays)].append(d)
            for (first, last), some in sorted(spans.items()):
                lines = [l for l in payouts if first <= l.day <= last and id(l) not in share and id(l) not in kept and theirs(l.text)]
                already = [fee for l, fee in counted if first <= l.day <= last and theirs(l.text)]
                if lines and None not in already:
                    came, fee = sum(l.amount for l in lines), sum(_expected_ttc(d.invoice) for d in some) - sum(already)
                    if -1 < fee <= came and (fee >= 0.002 * came or already):           # beyond, it is about other payouts than these
                        share.update({id(l): max(fee, 0.0) * l.amount / came for l in lines})
                        explained += [(d, "par mois" if last - first < 45 else "par trimestre" if last - first < 100 else "sur l'année") for d in some]
                        rates.append(fee / came)
            ways.append((share, explained, max(rates) / max(min(rates), 0.0001) - 1 if len(rates) > 2 else 0))
        (share, explained, spread), (later, then, steadier) = ways
        if len(then) > len(explained) or len(then) == len(explained) - 1 and spread > 0.2 and steadier < spread / 2:
            share, explained = later, then
        kept.update(share)
        used += explained
    return kept, used


def _is_deposit(inv: Invoice) -> bool:
    return any("acompte" in _fold(t) for t in (inv.number, *(l.label for l in inv.lines)))


def _find_bank_lines(invoices: list[Invoice], bank_lines: list[Movement], aside: dict, foreign: set, me: list[str] = (), bills: list[tuple[str, Invoice]] = (), refused: list[Movement] = ()) -> tuple[dict, dict, dict, list]:
    """Which movements pay which invoice: ({id(invoice): (movements, how)}, {id(movement): the invoices its label names},
    {id(credit note, deposit invoiced on its own, or bill of who pays): the invoice whose payment it reduced}, the sales written by period).
    The clues go from the strongest to the weakest over the whole pile, so that no invoice takes the transfer that names another one:
    "number" (several movements = instalments), "amount" (the client's name and the amount, in one to three transfers or for up to three invoices), "period" (_sales_by_period, with
    the `bills` the user received, and the deposits `refused` by the bank, which compute() does not count), "rate" and "platform" (_pair_platform_payouts) and
    "guess" (same amount only: a cheque, a third party who pays), which the user is asked to confirm.
    A movement is never given to two invoices, unless its label names them both: compute() then splits it (_share)."""
    if not invoices:
        return {}, {}, {}, []
    order = sorted(invoices, key=lambda i: (i.date, i.number, i.total_ht, i.client))      # not the order in which the files were dropped
    named, claims, another = {}, defaultdict(list), _another_number(order)
    # what was bought by card or direct debit, or from somebody else, is not the refund of the credit note 12, nor of Mme Leroy (« CB LEROY MERLIN »)
    bought = lambda l: l.amount < 0 and not REFUND.search(l.text) and bool(MONEY_OUT.search(l.text) or NOT_A_TRANSFER.search(l.text) and not re.search(r"\b(?:cheques?|chq)\b", l.text))
    names = lambda inv, l: any(_goes_to([w for w in _party(t) if w not in _SOLD | _PERIOD], _party(inv.client), False, False) for t in l.text.split(" | "))

    words_of, names_a_client = lru_cache(maxsize=None)(lambda text: frozenset(_words(text))), lru_cache(maxsize=None)(lambda text: any(_client_in(i.client, text) for i in order))
    client_in = lru_cache(maxsize=None)(_client_in)          # emptied with this call, like the two above: no label of a user stays in memory

    def in_full(client, l) -> bool:
        """The label names all of the client, less the legal form that a bank often drops; « MME AUBIN » is not the SCI Aubin."""
        name = words_of(client) - LEGAL_FORMS
        if name - COMPANY_WORDS and not name <= words_of(l.text):
            return False
        return client_in(client, l.text, whole=True) or bool(name - COMPANY_WORDS) and (len(name) > 1 or not _CIVIL.search(l.text))

    def refunds(inv, l) -> bool:
        weak = inv.number.strip().isdigit() and len(inv.number.strip()) <= WEAK_NUMBER_DIGITS
        return not inv.is_credit_note or not bought(l) and (not weak or bool(REFUND.search(l.text)) or _client_in(inv.client, l.text) or abs(abs(l.amount) - _expected_ttc(inv)) < TOL)

    for inv in order:
        sign, has_number, due = -1 if inv.is_credit_note else 1, _number_in(inv), _expected_ttc(inv)
        # « SALAIRE 01/2026 » is not the payment of the invoice 01/2026, unless it is its exact amount
        pay = _like_a_date(inv.number) and re.compile(r"\b(?:salaires?|paie)\b")
        named[id(inv)] = [l for l in bank_lines if l.amount * sign > 0 and has_number(l) and refunds(inv, l) and (aside.get(id(l), "") != "label" and not (aside.get(id(l)) and pay and pay.search(l.text)) or abs(abs(l.amount) - due) < TOL)]
        for l in named[id(inv)]:
            claims[id(l)].append(inv)
    # « FACTURE 41 » cut to « FACTURE 4 » by an export: the invoice 41 has the amount and the client
    longer = defaultdict(list)
    for i in order:
        longer[round(_expected_ttc(i), 2)].append((_fold(i.number.strip()), i))
    for l in [l for l in bank_lines if id(l) in claims]:
        ends = [re.sub(r"^0+", "", e) for e in re.findall(r"([^\s:°#]+)(?= \||$)", l.text)]
        for inv in [i for i in claims[id(l)] if _fold(i.number.strip()) in ends and abs(abs(l.amount) - _expected_ttc(i)) >= TOL and not _client_in(i.client, l.text)]:
            num = _fold(inv.number.strip())
            if any(n != num and n.startswith(num) and _client_in(i.client, l.text) for n, i in longer[round(abs(l.amount), 2)]):
                claims[id(l)] = [i for i in claims[id(l)] if i is not inv]
                named[id(inv)] = [m for m in named[id(inv)] if m is not l]
    held = Counter()
    for l in bank_lines:                       # a numbering that starts again every year: the invoice of that amount, then of that client, then of that time, then one that has none
        for inv in claims.get(id(l), [])[:]:
            same = [i for i in claims[id(l)] if _fold(i.number.strip()) == _fold(inv.number.strip())]
            if inv is not min(same, key=lambda i: (abs(abs(l.amount) - _expected_ttc(i)) >= TOL, not _client_in(i.client, l.text), not _client_in(i.client, l.text, whole=True), abs(l.day - _day(i.date)), held[id(i)])):
                claims[id(l)] = [i for i in claims[id(l)] if i is not inv]
                named[id(inv)] = [m for m in named[id(inv)] if m is not l]
        held.update(id(i) for i in claims.get(id(l), []))
    # One transfer on invoices that their clients paid in part, before or after it: what is left of each, when these rests add up to it.
    for l in [l for l in bank_lines if 1 < len(claims.get(id(l), ())) < 5 and abs(sum(map(_expected_ttc, claims[id(l)])) - l.amount) >= TOL and not any(i.is_credit_note for i in claims[id(l)])]:
        rests = []
        for i in claims[id(l)]:
            others = [p for p in named[id(i)] if p is not l]
            more = [p for p in bank_lines if p.amount > 0 and not claims.get(id(p)) and not aside[id(p)] and p.day > _day(i.date) - 60 and in_full(i.client, p) and not another(p)]
            rests.append([(_expected_ttc(i) - sum(_share(p, i, claims).amount for p in lines), lines) for lines in ([others, [*others, *more]] if more else [others])])
        way = next((way for way in product(*rests) if min(rest for rest, _ in way) > 0 and abs(sum(rest for rest, _ in way) - l.amount) < TOL), ())
        if way and len({id(p) for _, lines in way for p in lines}) == sum(len(lines) for _, lines in way):
            for i, (rest, lines) in zip(claims[id(l)], way):
                claims[id(l), id(i)], named[id(i)] = rest, sorted([*lines, l], key=lambda p: p.date)
    for inv in order:
        lines, due = named[id(inv)], _expected_ttc(inv)
        if len(lines) > 1 and sum(abs(_share(l, inv, claims).amount) for l in lines) > max(due, abs(inv.total_ht) * (1 + inv.vat_rate / 100)) + 1:
            # one number on more transfers than the invoice is worth: a client who copies last month's label, a namesake of the number
            alone = sorted(lines, key=lambda l: len(claims[id(l)]))
            mine = [l for l in alone if abs(abs(l.amount) - due) < TOL][:1] or [l for l in lines if _client_in(inv.client, l.text)] or lines
            named[id(inv)] = mine
            for l in lines:
                if not any(l is m for m in mine):
                    claims[id(l)] = [i for i in claims[id(l)] if i is not inv]
    paid = {k: (lines, "number") for k, lines in named.items() if lines}
    # what is made out to everybody, or month after month to a platform, is paid by many movements: one that has the same amount is a coincidence
    platform = {id(l): _platform(l.text) for l in bank_lines}
    around = {w for name in {*platform.values()} for w in _words(name)} | _PLATFORM_NAMES | LEGAL_FORMS
    times = Counter(i.client for i in order if _is_the_platform(i.client) or _words(i.client) and set(_words(i.client)) <= around)
    for c in [c for c, n in times.items() if n > 2]:                 # « Uber France » pays its invoices one by one, to the cent: a client like another
        came = Counter(round(l.amount, 2) for l in bank_lines if l.amount > 0 and _client_in(c, l.text))
        due = Counter(round(_expected_ttc(i), 2) for i in order if i.client == c and not i.is_credit_note)
        if came and 2 * (came & due).total() >= min(came.total(), due.total()):
            times[c] = 1
    everybody = {c for c in {i.client for i in order} if EVERYBODY.search(_fold(c)) and not any(l.amount > 0 and not platform[id(l)] and not TAKINGS.search(l.text) and _client_in(c, l.text, whole=True) for l in bank_lines)}      # « Caisse des Ecoles » pays in its own name
    by_period = {id(i) for i in order if not i.is_credit_note and (times[i.client] > 2 if times[i.client] else i.client in everybody)}
    used = {id(l) for lines, _ in paid.values() for l in lines}

    alike, same_price = _same_price(order), defaultdict(list)
    for i in order:
        same_price[(_who(i.client), round(_expected_ttc(i), 2), i.is_credit_note)].append(i)

    def last_year_s(inv, l) -> bool:
        """The invoice of August 2025 does not take the payment of August 2026 when the one of 2026, same client and same price, waits for it."""
        return l.day - _day(inv.date) > 120 and inv.date[:4] < l.date[:4] and any(
            id(o) not in paid and o.date[:4] == l.date[:4] and _day(o.date) <= l.day for o in same_price[(_who(inv.client), round(_expected_ttc(inv), 2), inv.is_credit_note)])

    def another_month(inv, l) -> bool:
        """« SCI LES TILLEULS OCT » pays October, when it is open at the same price, not the month of June left open before it."""
        said = set(_months_said(l.text))
        return bool(said) and not said & _month_billed(inv) and any(
            id(o) not in paid and _day(o.date) <= l.day and said & _month_billed(o) for o in same_price[(_who(inv.client), round(_expected_ttc(inv), 2), inv.is_credit_note)])

    def part_of_the_name(inv, l) -> bool:
        """The label names the client in part and nobody else: « LEROY SEANCE MARS » is Mme Anne Leroy, « LEROY MERLIN » may not be."""
        if inv.is_credit_note:
            return bool(REFUND.search(l.text)) or names(inv, l)
        client = _words(inv.client)
        known = _WHY | _PAYSLIP | _SOLD | COMPANY_WORDS | _AROUND_A_NAME | {"dossier", "cpf"} | {w for x in inv.lines for w in _words(x.label)} | {w for n in me for w in _words(n) if not _CIVIL.search(_fold(inv.client)) or client[-1] in words_of(l.text)}          # « CLARA EXEMPLAIRE » is not Mme Clara Bonnefoy
        couple = re.search(r"\bou (?:m|mr|mme)\b", l.text)              # « M OU MME DUPONT PIERRE »: the last name first
        for said in (_words(re.split(r"\b(?:bic|iban)\b", t)[0]) for t in l.text.split(" | ") if _client_in(inv.client, t)):
            others = [w for w in said if w not in known and not any(c.startswith(w) or c in w for c in client)]
            family = len(others) == 1 and _CIVIL.search(_fold(inv.client))         # « ALICE GARNIER » pays for M. Paul Garnier
            if not others or family and (others != said[-1:] and said[said.index(others[0]) + 1] == client[-1] or couple and said == [client[-1], *others]):
                return True
        return False

    sizes = sorted((l.amount, k) for k, l in enumerate(bank_lines))
    worth = lambda amount: [bank_lines[k] for a, k in sorted(sizes[bisect_left(sizes, (amount - 1,)):bisect_left(sizes, (amount + 1,))], key=lambda s: s[1]) if abs(a - amount) < TOL]      # in the order of the bank

    def give(how, fits, room=True):
        for inv in order:
            due, day, sign = _expected_ttc(inv), _day(inv.date), -1 if inv.is_credit_note else 1
            if id(inv) in paid or due < TOL or id(inv) in by_period and how != "guess":
                continue
            free = [l for l in worth(due * sign) if id(l) not in used and fits(inv, l) and not last_year_s(inv, l) and not another_month(inv, l) and not (another(l) and not (inv.is_credit_note and REFUND.search(l.text)))]
            rivals = [i for i in alike.get(id(inv), ()) if id(i) not in paid] if free else []         # « AGENCE LUMEN REVISION » pays the repair, not the sale of the same price
            free = [l for l in free if not any(_tells(i, l) for i in rivals) or _tells(inv, l)]
            if free:
                best = min(free, key=lambda l: (l.day < day, abs(l.day - day)))      # the first one after the invoice; before it, a deposit
                paid[id(inv)] = [best], how
                used.add(id(best))
        for inv in order if how == "guess" and room else ():
            if id(inv) not in paid and beside(inv):
                first = beside(inv)[0]
                next((l for l in worth(_expected_ttc(inv)) if id(l) not in used and l.day < _day(inv.date) and (not aside.get(id(l)) or "urssaf" in l.text)
                      and fits(first, l) and not another(l) and make_room(inv, l, how)), None)

    give("amount", lambda i, l: client_in(i.client, l.text, whole=True) and refunds(i, l))
    give("amount", lambda i, l: not aside.get(id(l)) and client_in(i.client, l.text) and refunds(i, l) and part_of_the_name(i, l))      # « CLARA EXEMPLAIRE EPARGNE » is not the client Clara Bonnefoy
    own = {w for n in me for w in _words(n)}
    give("guess", lambda i, l: aside.get(id(l)) in ("label", "label?", "own?") and not i.is_credit_note and id(i) not in by_period and l.day >= _day(i.date) and _nearly_named(i.client, l.text, own), room=False)
    # One transfer for several invoices of a client, that it names in part (« FACTURES 7 ET 8 ») or not at all: their sum, to the cent, tells.
    waiting, ending = defaultdict(list), defaultdict(list)
    for i in order:
        if _who(i.client) and not i.is_credit_note and id(i) not in by_period:
            waiting[_who(i.client)].append(i)
            ending[re.sub(r"^.*\D|^0+", "", i.number.strip()).lstrip("0")].append(i)
    as_written = {who for who, invs in waiting.items() if not _words(invs[0].client)}          # « H&M »
    for l in bank_lines:
        named_here, words = claims.get(id(l), []), set(_words(l.text))
        rest = l.amount - sum(_expected_ttc(i) for i in named_here)
        if rest < 1 or id(l) in used and not named_here:
            continue
        for invs in [invs for who, invs in waiting.items() if who <= words or who in as_written and client_in(invs[0].client, l.text)]:
            free = [i for i in invs if id(i) not in paid and _day(i.date) <= l.day]
            if not free or another(l):
                continue
            ways, said = (g for n in range(1 if named_here else 2, 4) for g in combinations(free[:12], n) if abs(sum(_expected_ttc(i) for i in g) - rest) < TOL), set(_months_said(l.text))
            if said:                               # « JUIN + JUILLET »: these two, among the months of one price
                ways = sorted(ways, key=lambda g: set().union(*map(_month_billed, g)) != said)
            group = next(iter(ways), ()) or _in_a_row(free, rest)
            if group:
                claims[id(l)] = [*named_here, *group]
                paid.update({id(i): ([l], "amount") for i in group})
                used.add(id(l))
                break
        else:                                      # « PELLOUX TRADUCTIONS 003 004 005 »: the end of each number, and their sum
            ends = {t.lstrip("0") for t in re.findall(r"(?<![\w.,/-])\d{1,4}(?!\w|[.,/-]\d)", l.text)} if not named_here else ()
            group = [i for t in ends for i in ending.get(t, ()) if id(i) not in paid and _day(i.date) <= l.day and _client_in(i.client, l.text)] if len(ends) > 1 else ()
            if len(group) > 1 and len({_who(i.client) for i in group}) < 2 and abs(sum(map(_expected_ttc, group)) - rest) < TOL:
                claims[id(l)] = group
                paid.update({id(i): ([l], "amount") for i in group})
                used.add(id(l))
    # A deposit or a balance often drops the number, and a credit note, or a deposit that has its own invoice, is often deducted from the
    # next payment: what is still due on an invoice is looked for among the other transfers of the same client, and of the treasury that kept a guarantee back.
    kept_back = {id(l) for l in bank_lines if _TREASURY.search(l.text) and (_KEPT_BACK.search(l.text) or re.search(r"\brestitution\W*$", l.text))}
    deducted: dict = {}
    owed_to = [(issuer, b, _platform(issuer)) for spent in [_paid_by_debit(bills, bank_lines)] for issuer, b in bills if id(b) not in spent and not b.is_credit_note and b.total_ht > 0
               and not any(re.search(r"\b(?:paye|regle|acquitte)e?s?\b(?!.*\b(?:dedu|compens|reten|retir))", _fold(x.label)) for x in b.lines)]
    of_cents = defaultdict(list)
    for l in bank_lines if owed_to else ():
        if l.amount > 0 and not aside[id(l)]:
            of_cents[_cents(l)].append(l)
    about = lru_cache(maxsize=None)(lambda k: _fold(" | ".join(x.label for x in owed_to[k][1].lines)))
    billed_by = lru_cache(maxsize=None)(lambda client: [b for issuer, b, _ in owed_to if _same_name(client, issuer)])
    for inv in order:
        lines, how = paid.get(id(inv), ([], "amount"))
        due = _expected_ttc(inv) - sum(abs(_share(l, inv, claims).amount) for l in lines)
        if inv.is_credit_note or due < 1 or id(inv) in by_period:      # paid in full: 3,000 movements are not read again for it
            continue
        free = [l for l in bank_lines if 0 < l.amount < due + TOL and l.day > _day(inv.date) - 60 and id(l) not in used and (in_full(inv.client, l) or id(l) in kept_back and lines and abs(l.amount - due) < TOL and _PUBLIC.search(_fold(inv.client))) and not another(l)][:12]
        notes = [n for n in order if id(n) not in deducted and (id(n) not in paid if n.is_credit_note else n is not inv and id(n) in paid and n.date <= inv.date and _is_deposit(n))
                 and (_same_name(n.client, inv.client) or _who(n.client) == _who(inv.client) != frozenset())]
        credit = [n for n in notes if n.is_credit_note][:6]
        for minus in [(), *((n,) for n in notes), *(g for k in range(2, len(credit) + 1) for g in combinations(credit, k))]:
            rest = due - sum(_expected_ttc(n) for n in minus)
            parts = next((p for n in range(0 if lines else 1, 4) for p in combinations(free, n) if abs(sum(l.amount for l in p) - rest) < TOL), None)
            if parts is not None and (len(minus) < 2 or max(n.date for n in minus) <= max(l.date for l in [*lines, *parts])):      # several credit notes, all written before the payment
                paid[id(inv)] = sorted([*lines, *parts], key=lambda l: l.date), how
                used.update(id(l) for l in parts)
                deducted.update({id(n): inv for n in minus})
                break
        else:
            # Who pays kept back what they billed: the printer their own bill, the platform, the agency and the instalment service their share. To the cent, so the whole invoice is settled.
            near = sorted((b for b in billed_by(inv.client) if id(b) not in deducted and abs(_day(b.date) - _day(inv.date)) < 400), key=lambda b: abs(_day(b.date) - _day(inv.date)))[:8]
            left = round(100 * due)
            ways = [(g, p) for n in range(1, 4) for g in combinations(near, n) for p in [*([()] if lines else []), *((l,) for l in free)] if abs(sum(map(_cents, p)) + sum(round(100 * _expected_ttc(b)) for b in g) - left) <= 1]
            for k, (issuer, b, name) in enumerate(owed_to if not ways else ()):
                rest = left - round(100 * _expected_ttc(b))
                if id(b) in deducted or (rest if lines else rest not in of_cents) or abs(_day(b.date) - _day(inv.date)) > 400:
                    continue
                quoted = _number_in(inv)(Movement("", "", 0.0, text=about(k)))
                if lines and (name and {platform[id(l)] for l in lines} == {name} or quoted or any(_client_in(issuer, l.text) for l in lines)):
                    ways.append(((b,), ()))
                elif not lines and (name or quoted or _FEE_ON_SALES.search(about(k))):
                    ways += [((b,), (l,)) for l in of_cents[rest] if (platform[id(l)] == name if name else _client_in(issuer, l.text)) and l.day >= _day(inv.date) and id(l) not in used]
            if ways:
                minus, parts = ways[0]
                paid[id(inv)] = sorted([*lines, *parts], key=lambda l: l.date), how
                used.update(id(l) for l in parts)
                deducted.update({id(b): inv for b in minus})
    for l in [l for l in bank_lines if "urssaf" in l.text and l.amount > 0 and id(l) not in used and not _TO_A_PERSON.search(l.text) and not _BACK.search(l.text)]:
        # the other half of what private people owe for work at home comes from the URSSAF, for one invoice or for all of them
        for i in [i for i in order if id(i) not in paid and not i.is_credit_note and abs(_expected_ttc(i) - 2 * l.amount) < TOL]:       # « M LUC PERRIN 136 » pays half of n° 136
            if one := next((o for o in bank_lines if id(o) not in used and aside.get(id(o)) == "" and abs(o.amount - l.amount) < TOL and o.day >= _day(i.date) and _client_in(i.client, o.text)), None):
                paid[id(i)], claims[id(one)] = ([one], "amount"), [i]
                used.add(id(one))
        half = [i for i in order if id(i) in paid and paid[id(i)][1] in ("number", "amount") and len(paid[id(i)][0]) == 1 and not i.is_credit_note and abs(_expected_ttc(i) - 2 * _share(paid[id(i)][0][0], i, claims).amount) < TOL
                and _day(i.date) <= l.day <= paid[id(i)][0][0].day + 60]
        near = sorted(half, key=lambda i: abs(l.day - paid[id(i)][0][0].day))
        for some in ([i for i in near if abs(_expected_ttc(i) / 2 - l.amount) < TOL][:1], half):
            if some and abs(sum(_expected_ttc(i) for i in some) / 2 - l.amount) < TOL:
                paid.update({id(i): ([*paid[id(i)][0], l], "advance") for i in some})
                claims[id(l)] = some
                used.add(id(l))
                break
    rooms: dict = {}

    def beside(inv) -> list:
        """The invoices, by date, that this client paid one by one at this price, without naming them, and that count like this one, which is open."""
        key = _who(inv.client), round(_expected_ttc(inv), 2), False
        if key not in rooms:
            simple = lambda i, ls, how: how == "amount" and len(ls) == 1 and abs(ls[0].amount - _expected_ttc(i)) < TOL and ls[0].day >= _day(i.date)
            rooms[key] = [i for i in same_price[key] if id(i) in paid and simple(i, *paid[id(i)])] if key[0] else []
        return rooms[key] if id(inv) not in alike else []

    def make_room(inv, l, how) -> bool:
        """`l` is older than `inv`, the invoice left open, and nothing explains it: it pays an earlier one, when each transfer of this client may pay a later one."""
        group = beside(inv)
        pairs = _latest_before([inv, *group], [l, *(paid[id(i)][0][0] for i in group)])
        if not pairs or any(p is l and l.day - _day(i.date) > 120 for i, p in pairs):
            return False
        paid.update({id(i): ([p], how if p is l else "amount") for i, p in pairs})
        used.add(id(l))
        rooms.clear()
        return True

    # Who names the client or the invoice in other words, and one cheque of the amount, before any payout of a platform.
    contested = any(l.amount > 0 and id(l) not in used and platform[id(l)] for l in bank_lines)
    may_be = lambda i, l: contested and not i.is_credit_note and id(i) not in by_period and not aside[id(l)] and l.day >= _day(i.date) and not platform[id(l)]
    one_cheque = lambda i, l: ONE_CHEQUE.search(l.text) and l.day - _day(i.date) <= 120
    give("guess", lambda i, l: may_be(i, l) and (_says_which(i, l) or not by_period and one_cheque(i, l)), room=False)          # with a till, the cheques may be its takings
    from_client = _from_such_a_client(order)
    periods = _sales_by_period([i for i in order if id(i) not in paid and id(i) not in foreign], [l for l in [*bank_lines, *refused] if l.amount > 0 and id(l) not in used and not aside.get(id(l))], bills, _from_such_a_client(
        [i for i in order if not _is_the_platform(i.client) and id(i) not in by_period]), by_period, min((l.day for l in bank_lines), default=0), max((l.day for l in bank_lines), default=0))
    periods = [s for s in periods if not all(any(l is c for c in refused) for l in s.lines)]
    for s in periods:
        paid.update({id(i): (s.lines, "period") for i in s.invoices})
        claims.update({id(l): s.invoices for l in s.lines})
        used.update(id(l) for l in s.lines)
    give("guess", lambda i, l: may_be(i, l) and one_cheque(i, l), room=False)
    payouts, said = [l for l in bank_lines if id(l) not in used and not from_client(l)], {id(run[0]): gross for _, run, gross in _on_paper(bills, bank_lines) if len(run) == 1}
    for k, (l, how) in _pair_platform_payouts([i for i in order if id(i) not in paid and id(i) not in foreign and id(i) not in by_period], payouts, said).items():
        paid[k] = [l], how
        used.add(id(l))
    # a payout older than the invoice left open: as if this one were as old as the first that the client paid
    older = {id(o): (i, o) for i in order if id(i) not in paid and id(i) not in foreign and beside(i) for o in [replace(i, date=beside(i)[0].date)]} if any(id(l) not in used and platform[id(l)] for l in payouts) else {}
    for k, (l, how) in _pair_platform_payouts([o for _, o in older.values()], [l for l in payouts if id(l) not in used], said).items() if older else ():
        make_room(older[k][0], l, how)
    sent = lambda i: any(l.amount > 0 and l.day >= _day(i.date) and id(l) not in used and not aside[id(l)] and _client_in(i.client, l.text) for l in bank_lines)      # the client paid, less the fees: a gift of this amount is a gift
    any_client = lambda l, open_: [open_] if not any(_client_in(i.client, l.text) for i in open_) else []

    def one_client(l, open_) -> list:
        by_client = defaultdict(list)
        for i in open_:
            by_client[_who(i.client)].append(i)
        return [its for who, its in by_client.items() if who and len(its) > 1] if any_client(l, open_) else []

    def together(deposits: list, rests: dict, among=any_client, late: int = 120, sure: bool = False) -> None:
        """One payment for several invoices, a deposit of cheques most often: the only invoices left open that add up to it, or the first ones when there are other choices, to confirm. `rests`: {id: what
        is still due} of those paid in part, whose balance may be one of them, when nothing else adds up to the payment. `among`: the groups of invoices that it may pay. `sure`: nothing when there are other choices."""
        still = lambda i: id(i) in rests or id(i) not in paid
        waiting = [(i, max(p.day for p in paid[id(i)][0]) if id(i) in rests else _day(i.date)) for i in order if still(i) and (id(i) in rests or not i.is_credit_note and id(i) not in by_period and id(i) not in foreign)] if deposits else []
        for l, count in deposits:
            open_ = [i for i, since in waiting if 0 <= l.day - since <= late and still(i)] if id(l) not in used else []
            kind = lambda i: tuple(sorted((x.category, round(x.amount_ht / (i.total_ht or 1), 3)) for x in i.lines))          # five sessions at 60 € are worth the same
            owed = lambda i: rests.get(id(i), _expected_ttc(i))
            ways = [[its[k] for k in way] for its in among(l, open_) for way in _adding_up([(round(100 * owed(i)), kind(i)) for i in its], _cents(l), range(count, count + 1) if count else range(2, 7))]
            if ways and (rests or sure):
                if len(ways) < 2:
                    claims[id(l)] = ways[0]
                    for i in ways[0]:
                        lines, how = paid.get(id(i), ([], "amount"))
                        claims[id(l), id(i)], paid[id(i)] = owed(i), ([*lines, l], how)
                        rests.pop(id(i), None)
                    used.add(id(l))
            elif ways:
                claims[id(l)] = ways[0]
                paid.update({id(i): ([l], "amount" if len(ways) < 2 else "either") for i in ways[0]})
                used.add(id(l))

    cheques = [(l, int(count[1] or count[2]) if count else 0) for l in bank_lines if l.amount > 0 and id(l) not in used and not aside[id(l)] and SEVERAL_CHEQUES.search(l.text)
               for count in [HOW_MANY_CHEQUES.search(l.text)]]
    together([(l, count) for l, count in cheques if count > 1], {})
    may_pay = lambda l: aside[id(l)] in ("", "label?") and (bool(aside[id(l)]) + bool(_SAYS_WHAT.search(l.text) or _RENTS.search(l.text) or _BODY.search(l.text) and "urssaf" not in l.text) + bool(own & words_of(l.text))) < 2
    give("guess", lambda i, l: not i.is_credit_note and not (id(i) in by_period and platform[id(l)]) and abs(l.amount - _expected_ttc(i)) < 0.02 and l.day >= _day(i.date) and may_pay(l) and not (aside[id(l)] and sent(i))
         and (not names_a_client(l.text) or not aside[id(l)] and _client_in(i.client, l.text)))
    together([(l, 0) for l in bank_lines if l.amount > 0 and id(l) not in used and not aside[id(l)] and (ONE_CHEQUE.search(l.text) or any(c is l and count < 2 for c, count in cheques))], {}, one_client)          # one cheque has one payer
    together([(l, count) for l, count in cheques if not count], {})
    # An invoice paid in two, three or four equal cheques, or by a group on slips that say how many: « 6 CHQ » 570 € and « 3 CHQ » 285 € are nine at 95 €.
    # They are the only ones of this price since then, for the only invoice that they may pay.
    counted, slips, in_parts = {id(l): count for l, count in cheques if count}, [], []
    each = sorted(((l.amount / counted.get(id(l), 1), l.day, k) for k, l in enumerate(bank_lines) if l.amount > 0 and id(l) not in used and not aside[id(l)] and (id(l) in counted or ONE_CHEQUE.search(l.text))))
    for k, (price, _, n) in enumerate(each):
        slips = [*slips, []] if not k or price - each[k - 1][0] > 0.02 else slips
        slips[-1].append(bank_lines[n])
    slips = [ls for ls in slips if len(ls) > 1]
    for i in [i for i in order if id(i) not in paid and not i.is_credit_note and id(i) not in by_period and id(i) not in foreign] if slips else ():
        for ls in slips:
            parts = [l for l in ls if 0 <= l.day - _day(i.date) <= 120]
            in_parts += [(i, parts)] if 1 < len(parts) < 5 and abs(sum(l.amount for l in parts) - _expected_ttc(i)) < 0.005 else []
    shared = Counter(id(l) for _, parts in in_parts for l in parts)
    for i, parts in in_parts:
        if all(shared[id(l)] == 1 for l in parts):
            paid[id(i)] = parts, "guess"
            used.update(id(l) for l in parts)
    # What is left of the money of a client, against what is left of their invoices, whatever the bank kept of the name and whatever the motive says: « ACOMPTE » then « SOLDE », six instalments, the two
    # halves of a couple, one transfer for the quarter. To the cent, and when these credits pay nothing else of theirs as well.
    free = [l for l in bank_lines if l.amount > 0 and id(l) not in used and "urssaf" not in l.text and not another(l)]
    less = Counter()
    for n in order if deducted else ():
        less[id(deducted.get(id(n)))] += _expected_ttc(n)
    still_due = lambda: [(i, r) for i in order if (id(i) not in paid and id(i) not in by_period or id(i) in paid and paid[id(i)][1] in ("number", "amount") and not any(_platform(l.text) for l in paid[id(i)][0]))
                         and not i.is_credit_note and id(i) not in foreign
                         for r in [_expected_ttc(i) - sum(_share(l, i, claims).amount for l in paid.get(id(i), ((),))[0]) - less[id(i)]] if r >= 1] if free else []
    payer = lambda l: tuple([w for w in _party(l.text) if w not in _WHY][:2])
    credits, at, by_name = {}, defaultdict(dict), lambda i, l: in_full(i.client, l) or _named_in_short(i.client, l.text)
    for k, l in enumerate(free):
        for w in () if aside[id(l)] else (*words_of(l.text), payer(l), None):
            at[w][k] = l

    def credits_of(i) -> list:
        """[(credit, whether it names all of this client)]: who quoted the invoice once pays the rest of it, under another name too."""
        if id(i) not in credits:
            near, first, by_them = {k: l for w in words_of(i.client) or (None,) for k, l in at[w].items()}, _day(i.date) - 60, {payer(p) for p in named.get(id(i), ())} - {()}
            some = {**near, **{k: l for who in by_them for k, l in at[who].items()}}
            credits[id(i)] = [(l, full) for k, l in sorted(some.items()) if l.day > first and (not platform[id(l)] or _is_client(i.client, l.text)) and (not claims.get(id(l)) or any(c is i for c in claims[id(l)]))
                              for full in [k in near and by_name(i, l)] if full or k in near and _says_which(i, l) or by_them and payer(l) in by_them]
        return credits[id(i)]

    sums = {}
    for inv, rest in still_due():
        # the same package bought twice: the payment of September is for the second, and the two halves of spring were for the first
        first = next((o for o in same_price[(_who(inv.client), round(rest, 2), False)] if id(inv) not in paid and o.date < inv.date and id(o) not in alike
                      and paid.get(id(o), ([], ""))[1] == "amount" and len(paid[id(o)][0]) == 1 and paid[id(o)][0][0].day >= _day(inv.date) and id(paid[id(o)][0][0]) not in claims), None)
        for i in (inv, first) if first else (inv,):
            its = [l for l, _ in credits_of(i) if l.amount < rest + TOL]
            ways = _adding_up([(_cents(l), "") for l in its], round(100 * rest))
            if len(ways) == 1:
                if i is first:
                    paid[id(inv)] = paid.pop(id(first))
                sums[id(i)] = i, rest, [its[k] for k in ways[0]]
                break
    for inv, rest, parts in sums.values():
        rivals = [o for o, _, others in sums.values() if o is not inv and any(l is x for l in parts for x in others)]
        if not any(id(l) in used for l in parts) and all(abs(sums[id(o)][1] - rest) < TOL and id(o) not in alike for o in rivals):
            paid[id(inv)] = sorted([*paid.get(id(inv), ((),))[0], *parts], key=lambda l: l.date), "amount"
            used.update(id(l) for l in parts)
    open_ = [i for i in order if id(i) not in paid and not i.is_credit_note and id(i) not in by_period and id(i) not in foreign] if free else []
    private = {id(l) for l in free if l.text in _SURE} if open_ else ()
    whose = defaultdict(list)                       # {id(credit): [(invoice left open, whether it names all of this client)]}
    for i in open_:
        for l, full in credits_of(i):
            whose[id(l)].append((i, full))
    together([(l, 0) for l in free if id(l) not in used and len(whose[id(l)]) > 1], {}, lambda l, open_: [[i for i, _ in whose[id(l)] if any(o is i for o in open_)]], late=400, sure=True)
    # A client who sends less than the only invoice left open to them pays a part of it; the exact rest, later, from somebody that nothing names, may be theirs too.
    open_ = [i for i in open_ if id(i) not in paid]
    best = lambda l: [i for i, full in whose[id(l)] if full and any(o is i for o in open_)] or [i for i, _ in whose[id(l)] if any(o is i for o in open_)]
    for inv in open_:
        parts = [l for l, _ in credits_of(inv) if id(l) not in used and not MAYBE_TURNOVER.search(l.text) and id(l) not in private and any(i is inv for i in best(l))]
        if parts and sum(l.amount for l in parts) < _expected_ttc(inv) and all(len(best(l)) == 1 for l in parts):
            paid[id(inv)] = parts, "amount"
            used.update(id(l) for l in parts)
    rests = [(i, r) for i, r in still_due() if id(i) in paid]
    for inv, rest in rests:
        lines = paid[id(inv)][0]
        found = [l for l in free if id(l) not in used and not platform[id(l)] and abs(l.amount - rest) < TOL and l.day >= max(p.day for p in lines) and may_pay(l) and not any(_client_in(o.client, l.text) for o in order)]
        if len(found) == 1 and not any(o is not inv and abs(r - rest) < TOL for o, r in rests):
            paid[id(inv)] = [*lines, *found], "rest"
            used.add(id(found[0]))
    if rests:
        together([(l, count) for l, count in cheques if count != 1], {id(i): r for i, r in rests if paid[id(i)][1] != "rest"})
    return paid, claims, deducted, periods


_NAMESAKE = re.compile(r"\bimmo(?:bilier)?\b|\bleroy merlin\b")          # firms that bear the last name of a person
_KIND_OF_BODY = frozenset("syndic syndicat copropriete comite fete fetes club ecole banque caisse commune ville".split())


def _named_in_short(client: str, text: str) -> bool:
    """Every word of the client, or of one of a couple, is in the label, whole, cut or as an initial beside another: « DA SILVA NOGUEIRA P », « AG VAL DE BRENNE GESTIO », « M TANGUY REMI » for « Camille Jégo et Rémi Tanguy »."""
    joined = lambda t: _PARTICLE.sub(r"\1", _fold(t))
    name, label = re.sub(r"\(.*?\)|,.*", " ", joined(client)), joined(text)
    here = set(re.findall(r"[^\W\d_]+", label))
    split = [[w for w in _words(p) if w not in COMPANY_WORDS and w not in LEGAL_FORMS] for p in re.split(r"\bet\b|\bou\b|[&/+]", name)]
    ways = [[w for p in split for w in p], *([p if len(p) > 1 else [*p, *split[-1][1:]] for p in split] if len(split) > 1 else [])]
    for words in ways:
        whole = [w for w in words if w in here]
        beside = lambda w: any(re.search(rf"\b{o}\W+{w[0]}\b(?!\W?\d)|\b{w[0]}\W+{o}\b", label) for o in whole if len(o) > 3 and w[0] not in "mdl")
        if len(words) > 1 and whole and all(w in here or beside(w) or any(len(t) > 2 and w.startswith(t) for t in here) for w in words):
            return True
    return False


def _nearly_named(client: str, text: str, mine: set) -> bool:
    """« COMITE DES FETES DE ROYE » is the Comité des fêtes de Royer, cut by the bank; « M HUGO AUBIN » or « AUBIN DEBLOCAGE PRET » may pay for Mme Lea Aubin. When the user is an Aubin too, it takes a title and another first name."""
    name, label, person = _words(client), _words(text), _CIVIL.search(_fold(client))
    if _SAYS_WHAT.search(text) and not person or _RENTS.search(text):
        return False
    cut = len(name) > 1 and any(label[k:k + len(name) - 1] == name[:-1] and len(w) > 2 and name[-1].startswith(w) for k, w in enumerate(label[len(name) - 1:]))
    if person and (set(label) & COMPANY_WORDS or _NAMESAKE.search(text)):
        return False
    own_words = name[-1:] if person else [w for w in name if w not in COMPANY_WORDS | _KIND_OF_BODY]
    said = [w for w in own_words if _client_in(w, text)]
    return cut or bool(said and (said[0] == own_words[0] or len(said) > 1) and (set(said) - mine or _CIVIL.search(text) and not (mine - set(said)) & set(label) and not MAYBE_TURNOVER.search(text)))


def _replaced_by(inv: Invoice, paid: list[Invoice]) -> Invoice | None:
    """The invoice that was `paid` in the place of this one: a later version with its number, or the same work billed again within four days, to the same client (« Radio Drôme Libre » and its « Association »)."""
    alike, name = lambda i: sorted((_fold(l.label), round(l.amount_ht, 2)) for l in i.lines), _who(inv.client)
    same = lambda o: _fold(o.client) == _fold(inv.client) or len(name & _who(o.client)) == min(len(name), len(_who(o.client))) > 1
    return next((o for o in paid if o is not inv and not o.is_credit_note and o.date[:4] == inv.date[:4] and same(o)
                 and (inv.number.strip() and _fold(o.number.strip()) == _fold(inv.number.strip()) or 0 <= _day(o.date) - _day(inv.date) < 5 and inv.lines and alike(o) == alike(inv))), None)


def _latest_before(invoices: list[Invoice], payments: list[Movement]) -> list[tuple]:
    """Each payment on the last invoice billed before it, one each: [(invoice, payment)], or [] when a payment is older than what is left."""
    left, pairs = sorted(invoices, key=lambda i: i.date), []
    for l in sorted(payments, key=lambda l: l.day, reverse=True):
        k = next((k for k in reversed(range(len(left))) if _day(left[k].date) <= l.day), None)
        if k is None:
            return []
        pairs.append((left.pop(k), l))
    return pairs


def _in_a_row(invoices: list[Invoice], amount: float) -> tuple:
    """« FACTURES MARS », « F-1 A F-6 »: four invoices or more that follow each other and add up to the transfer, to the cent."""
    before, total = [0], 0
    for end, i in enumerate(invoices, 1):
        total += round(100 * _expected_ttc(i))
        for start in range(end - 3):
            if total - before[start] == round(100 * amount):
                return tuple(invoices[start:end])
        before.append(total)
    return ()


def _adding_up(items: list[tuple], target: int, sizes=range(1, 13), slack: int = 0) -> list[tuple]:
    """The ways to reach `target` with some of these (cents, kind), as tuples of places, the first ones first. Two at most, that differ by an amount or a kind:
    one is an answer, two are a question. Nothing when there are too many to try."""
    order = sorted(range(len(items)), key=lambda k: -items[k][0])
    after = [0]
    for k in reversed(order):
        after.append(after[-1] + items[k][0])
    after, found, left = after[::-1], [], 20000

    def go(n: int, rest: int, taken: tuple) -> None:
        nonlocal left
        if abs(rest) <= slack and len(taken) in sizes:
            found.append(taken)
            return
        tried = set()
        for j in range(n, len(order)):
            left -= 1
            if left < 0 or len(found) > 1 or after[j] < rest - slack or len(taken) + 1 >= sizes.stop:
                return
            if items[order[j]][0] <= rest + slack and items[order[j]] not in tried:
                tried.add(items[order[j]])
                go(j + 1, rest - items[order[j]][0], (*taken, order[j]))
    go(0, target, ())
    return [tuple(sorted(way)) for way in found] if left >= 0 else []


def _month_billed(inv: Invoice) -> set:
    """The months of the work, that the lines name, or the one of the invoice."""
    return set(_months_said(_fold(" ".join(x.label for x in inv.lines)))) or ({int(inv.date[5:7])} if is_iso_day(inv.date) else set())


def _same_price(invoices: list[Invoice]) -> dict:
    """{id(invoice): the other invoices of this client at this price}, when they do not count alike: a sale and a repair go in two boxes, and 60 € are 50 € once there is VAT."""
    groups = defaultdict(list)
    for i in invoices:
        if not i.is_credit_note:
            groups[(round(_expected_ttc(i), 2), _who(i.client))].append(i)
    return {id(i): [o for o in g if o is not i] for g in groups.values() if len({l.category for i in g for l in i.lines}) > 1 or len({round(i.total_ht) for i in g}) > 1 for i in g}


def _tells(inv: Invoice, l: Movement) -> bool:
    """The label holds a word of what this invoice bills."""
    return bool({w for x in inv.lines for w in _words(x.label) if len(w) > 3 and w not in COMPANY_WORDS} & set(_words(l.text)))


def _says_which(inv: Invoice, l: Movement) -> bool:
    """A credit of the amount of this invoice that names it, or its client, in other words than theirs: « LR2602 » for 2602, « COMMUNE DE KERLOUAN »
    for Kerlouan-sur-Mer, « MME LACOSTE VIRGINIE » for « Mme Lacoste, pour Jules », « ETUDE TARDIEU TRADUCTION » for the translation of Me Solange Tardieu."""
    bare = lambda n: re.sub(r"^[a-z]+|[\W_]", "", n)
    quoted = [t.strip("/.-") for t in re.findall(r"[\w/.-]*\d[\w/.-]*", _NOT_A_NUMBER.sub(" ", l.text))]
    number, client = bare(_fold(inv.number.strip())), _fold(inv.client.split(",")[0])
    if len(number) > 2 and number in {bare(t) for t in quoted if not _DATE.fullmatch(t)}:
        return True
    after_word, glued = rf"{INVOICE_WORD}{number.lstrip('0')}(?![\w/-])(?![.,]\d)", re.sub(r"[\W_]", "", _fold(inv.number))
    if number.strip("0") and (re.search(after_word, _NOT_A_NUMBER.sub(" x ", l.text)) or glued != number and glued in quoted):      # « FACT 14 » and « LR7 » for F-14 and LR-7
        return True
    joined = lambda text: _words(_PARTICLE.sub(r"\1", text))          # « DA SILVA » is one word of a name
    own, here, man = [w for w in joined(client) if w not in COMPANY_WORDS | LEGAL_FORMS], {*joined(l.text), *_words(l.text)}, lambda text: {t in ("m", "mr", "monsieur") for t in _CIVIL.findall(text)}
    named, billed = [w for w in own if w in here], {w for x in inv.lines for w in _words(x.label) if len(w) > 3 and w not in COMPANY_WORDS} - set(own)
    if len(named) > 1 and own[-1] in named or named and billed & here or named == own != [] and man(client) == man(l.text) != set():
        return True
    if re.search(r"\bavance immediate\b", l.text) and not set(_words(client)) & (COMPANY_WORDS | LEGAL_FORMS):      # the URSSAF pays the whole invoice of a private client
        return True
    # a firm, in full or, with the amount, by its last word: « LA CRYPTE SASU » for Escape Game La Crypte, « CLG J TUSSAUD » for the Collège Jeanne-Tussaud
    by_last = len(own) > 1 and len(own[-1]) > 4 and own[-1] in named and abs(l.amount - _expected_ttc(inv)) < TOL and not re.search(rf"\bd(?:e|u|es)?\W+(?:la |l\W)?{own[-1]}", client)      # « de Valbrune » is a town
    if not _CIVIL.search(client) and not _CIVIL.search(l.text) and (by_last or len(_words(client)) > 1 and here.issuperset(_words(client))):
        return True
    whole = re.findall(r"[^\W\d_]+", client)                  # the bank cut the name, after two words of it at least
    return any(len(_words(" ".join(whole[:k]))) > 1 and re.search(rf"\b{' '.join(whole[:k])}(?= \||$)", l.text) for k in range(2, len(whole)))


def _from_such_a_client(invoices: list[Invoice]):
    """A test for the movements whose label names a client of the pile called like a platform (_is_client). There is nearly never one."""
    clients = [c for c in dict.fromkeys(i.client for i in invoices) if _platform(c)]
    return lambda l: any(_is_client(c, l.label, whole=True) for c in clients)


_FIXED_FEES = (0, 25, 30, 35)          # in cents, what a payment site keeps on each payment besides its rate


def _one_rate(prices: set[int], payouts: list[Movement]):
    """« 65,00 € less 1,75 % »: the price, in cents, that each payout pays at the only rate that explains most of the `payouts` of a platform to the cent, three different prices
    at least; else None. The first sixty tell the rate, in hundredths of a percent."""
    found, some = defaultdict(dict), payouts[:60]
    for l in some:
        for price in [p for p in prices if _is_commission(p / 100, l.amount)]:
            for fixed in _FIXED_FEES:
                fee = price - _cents(l) - fixed
                for rate in range(max(1, ceil((fee - 0.51) * 10000 / price)), floor((fee + 0.51) * 10000 / price) + 1) if fee > 0 else ():
                    found[fixed, rate][id(l)] = price
    fixed, rate = best = max(found, key=lambda k: len(set(found[k].values())), default=(0, 0))
    if not found or len(set(found[best].values())) < 3 or 2 * len(found[best]) <= len(some):
        return None
    paid = defaultdict(list)
    for p in prices:
        paid[round(p - fixed - p * rate / 10000)].append(p)
    return lambda l: next((ps[0] for ps in [[p for c in (-1, 0, 1) for p in paid.get(_cents(l) + c, ()) if abs(p - fixed - p * rate / 10000 - _cents(l)) < 0.52]] if len(ps) == 1), None)


def _pair_platform_payouts(unpaid: list[Invoice], bank_lines: list[Movement], said: dict = {}) -> dict:
    """Payouts whose label names a platform but no invoice (« STRIPE PAYMENTS UK »), paired with invoices that nothing else pays, oldest first.
    The rate of the platform tells the price (_one_rate), else only one price fits the payout (less a plausible commission, not dated before the invoice) and that price has an
    invoice for each of its payouts: forty sessions at 60 € are worth 60 € each, whichever pays which. `said`: {id(payout): its amount before the fee}, when a paper gives it: no
    other price fits then. Returns {id(invoice): (bank line, "rate" or "platform")}."""
    after = lambda l, i: (not is_iso_day(i.date) or l.date >= i.date) and not _is_client(i.client, l.label)
    fits = lambda price, l: _is_commission(price, l.amount) and abs(said.get(id(l), price) - price) < TOL
    pairs: dict = {}
    for l in bank_lines if unpaid else ():               # « MALT COMMUNITY MISSION VERDOYANCE »: the platform says whose invoice it pays
        its = [i for i in unpaid if not i.is_credit_note and fits(_expected_ttc(i), l) and id(i) not in pairs and after(l, i) and _client_in(_VIA.sub("", _fold(i.client)), PLATFORM.sub(" ", l.text))] if _platform(l.text) else []
        if len({round(_expected_ttc(i), 2) for i in its}) == 1:
            pairs[id(its[0])] = l, "platform"
    theirs, named = defaultdict(list), {id(l) for l, _ in pairs.values()}
    for l in bank_lines if unpaid else ():
        if l.amount > 0 and id(l) not in named and _platform(l.text):
            theirs[_platform(l.text)].append(l)
    for lines in theirs.values():
        open_ = defaultdict(list)
        for i in unpaid:
            if not i.is_credit_note and id(i) not in pairs:
                open_[round(100 * _expected_ttc(i))].append(i)
        price_of = _one_rate(set(open_), lines) if len(lines) > 2 and len(open_) > 2 else None
        for l in lines if price_of else ():
            first = next((i for i in open_.get(price_of(l), ()) if id(i) not in pairs and after(l, i) and fits(_expected_ttc(i), l)), None)
            if first:
                pairs[id(first)] = l, "rate"
    unpaid, named = [i for i in unpaid if id(i) not in pairs], {id(l) for l, _ in pairs.values()}
    bank_lines = [l for l in bank_lines if id(l) not in named]
    prices, payouts, fitting = defaultdict(list), defaultdict(list), Counter()
    for i in unpaid:
        if not i.is_credit_note:
            prices[round(_expected_ttc(i), 2)].append(i)
    for l in bank_lines:
        for price in [p for p, invs in prices.items() if l.amount > 0 and fits(p, l) and _platform(l.text) and any(after(l, i) for i in invs)]:
            payouts[price].append(l)
            fitting[id(l)] += 1
    for price, lines in payouts.items():
        if len(lines) <= len(prices[price]) and all(fitting[id(l)] == 1 for l in lines):
            for l in lines:
                first = next((i for i in prices[price] if id(i) not in pairs and after(l, i)), None)
                if first:
                    pairs[id(first)] = l, "platform"
    return pairs


@dataclass
class _Sales:
    """What was sold over a period, and the movements that pay it: the amounts printed count, not what a platform left of them."""
    who: str                 # the platform; "" for a till
    invoices: list
    lines: list
    sure: bool               # the papers give the movements to the cent
    part: float = 1.0        # share of the amounts printed that is counted: less when some payouts are not on these statements, more when a till holds less than the bank


class _Journal:
    """The documents of one platform or of the till, `step` days each, next to the movements that may pay them. In cents. `cuts`: which movements fall in
    which period, for each number of days that the money may take to come. `first`, `last`: the periods that may be paid in part on another statement."""

    def __init__(self, sales: list[Invoice], notes: list[Invoice], bills: list[Invoice], pool: list[Movement], till: bool, step: float, first_day: int, last_day: int):
        self.pool, self.till, self.step, self.ends = pool, till, step, sorted({_day(i.date) for i in sales})
        self.at, self.notes = ([[] for _ in self.ends] for _ in range(2))
        self.sold, self.fee, self.back = ([0] * len(self.ends) for _ in range(3))
        many = len(self.ends) > 1
        self.first, self.last = ([k for k, end in enumerate(self.ends) if many and test(end)] for test in (lambda end: end < first_day + step / 2, lambda end: end > last_day - 28))
        cents = lambda i: round(100 * _expected_ttc(i))
        for i, kept, sums in [(i, self.at, self.sold) for i in sales] + [(i, self.notes, self.back) for i in notes] + [(b, None, self.fee) for b in bills]:
            k = min(range(len(self.ends)), key=lambda k: abs(self.ends[k] - _day(i.date)))
            if -45 <= self.ends[k] - _day(i.date) < 1.2 * step:
                sums[k] += -cents(i) if kept is None and (i.is_credit_note or i.total_ht < 0) else cents(i)
                if kept is not None:
                    kept[k].append(i)
        moved, self.total = [l.day for l in pool], [0]
        for l in pool:
            self.total.append(self.total[-1] + _cents(l))
        starts = [self.ends[k - 1] if k and end - self.ends[k - 1] < 1.5 * step else end - step for k, end in enumerate(self.ends)]        # a month without a document leaves its payments out
        cut = lambda late, early: tuple((bisect_right(moved, a + (-step / 5 if early and not k else late)), bisect_right(moved, b + late)) for k, (a, b) in enumerate(zip(starts, self.ends)))
        self.cuts = list(dict.fromkeys(cut(late, early) for early in (False, True) for late in range(11 if till else 36)))         # `early`: nothing was sold before the first period

    def came(self, cut: tuple, k: int) -> int:
        return self.total[cut[k][1]] - self.total[cut[k][0]]

    def exact(self, whole: bool = False):
        """(periods, cut, the credit notes are deducted, a movement foreign to the till) when what came in is, to the cent, what these periods sold less what the
        platform billed: all of them, those that were paid, or those between the two ends of the statements."""
        amounts, hits = {_cents(l): n for n, l in enumerate(self.pool)} if self.till else {}, []
        for cut in self.cuts:
            on = [k for k, (a, b) in enumerate(cut) if b > a]
            left = [on[first:len(on) - last] for first, last in ((1, 0), (0, 1), (1, 1)) if first <= (on[0] in self.first) and last <= (on[-1] in self.last)] if len(on) > 1 else []
            for less, ks in enumerate([list(range(len(cut)))] if whole else [list(range(len(cut))), on, *left]) if on else ():
                came, sold, fee, back = (sum(s) for s in ([self.came(cut, k) for k in ks], *([x[k] for k in ks] for x in (self.sold, self.fee, self.back))))
                due = next((due for due in ((sold - fee, sold - fee - back, sold) if self.till or fee else (sold - back,) if back else ()) if abs(came - due) <= (100 if len(cut) == 1 and due != sold else 2)), None)
                if ks and due is not None:
                    hits.append((-len(on), less, self.off(cut, ks), ks, cut, bool(back) and due not in (sold, sold - fee), None))
                elif len(ks) > 1 and any(a <= amounts.get(came - sold, -1) < b for a, b in map(cut.__getitem__, ks)):
                    hits.append((-len(on), 9, self.off(cut, ks, amounts[came - sold]), ks, cut, False, self.pool[amounts[came - sold]]))
        near = 1.25 * min(map(self.off, self.cuts)) + 0.01         # whole euros meet by chance: not when each period is far from its own sum
        return min((h for h in hits if h[1] == 0 and not self.till or h[2] <= near), key=lambda h: h[:3], default=(None,) * 3)[3:]

    def spread(self, cut: tuple) -> int:
        """How much the share that came in changes from one period to the other, in steps of 5%: the best sign of the delay when no bill gives the commission."""
        on = [k for k, (a, b) in enumerate(cut) if b > a]
        r = [self.came(cut, k) / self.sold[k] for k in [k for k in on if k not in self.first and k not in self.last] or on]
        return round(20 * (max(r) - min(r) if len(r) > 1 else abs(0.9 - r[0]))) if r else 999

    def off(self, cut: tuple, ks: list | None = None, foreign: int = -1) -> float:
        """How far these movements are, period by period, from what was sold less the commission: the one of the bills, else the same share everywhere."""
        on = [k for k, (a, b) in enumerate(cut) if b > a]
        on = ks or [k for k in on if k not in self.first and k not in self.last] or on
        came, sold = [self.came(cut, k) - (_cents(self.pool[foreign]) if cut[k][0] <= foreign < cut[k][1] else 0) for k in on], [self.sold[k] - self.fee[k] for k in on]
        share = 1.0 if self.till or all(self.fee[k] for k in on) else min(1.0, sum(came) / max(sum(sold), 1)) if len(on) > 1 else 0.9
        return sum(abs(c - share * s) for c, s in zip(came, sold)) / max(sum(sold), 1) if on else 9.0


# The kinds of money, as a register or a bank writes them: « Ventes au comptant (espèces) » holds neither the cards nor the cheques of the month.
_TENDER = {"cash": re.compile(r"\b(?:especes|liquide|gab|esp)\b"), "cheque": re.compile(r"\b(?:cheques?|chqs?|remchq)\b"), "card": re.compile(r"\b(?:cb|cartes?|tpe|remcb|telecollecte|facturettes?)(?=\b|\d)")}


def _paid_in(text: str) -> frozenset:
    return frozenset(k for k, words in _TENDER.items() if words.search(text))


# They cash the sales of any shop, for a few percent. A marketplace keeps more, and brings its own sales.
_CASHES = frozenset("Stripe Paypal Sumup Izettle Zettle Mollie Gocardless Payplug Stancer Shopify Square Squareup Adyen Mypos Klarna".split())


def _sales_by_period(unpaid: list[Invoice], credits: list[Movement], bills: list[tuple[str, Invoice]], from_client, by_period: set, first_day: int, last_day: int) -> list[_Sales]:
    """« Clients Etsy, ventes de mars », « Clientèle du salon, caisse de mai »: documents for the sales of a period, paid by many movements, or by none that
    has their amount. All those of one platform, or of the till, are read together: their sum, less what the platform bills, is what came in for these
    months. A terminal and a cash box give the whole amount. Then the invoices of named clients, that a platform pays one or several at a time, in turn."""
    pools, wordings = defaultdict(list), defaultdict(list)
    for l in sorted(credits, key=lambda l: l.day):
        name = _platform(l.text)
        taking = not name and (TAKINGS.search(l.text) or CARD_SALES.search(l.text))
        (pools[name] if name and not from_client(l) or taking else wordings[re.sub(r"[\W\d]+", " ", l.text)]).append(l)
    # a terminal whose bank writes another name: one wording that comes back several times each month
    terminals = {w: ls for w, ls in wordings.items() if len(ls) > 3 and len(ls) >= 2 * len({l.date[:7] for l in ls})}
    monthly = [w for w, ls in wordings.items() if len(ls) > 2 and w not in terminals]            # cash, vouchers: only the sums, to the cent, can tell
    if not pools and not terminals:
        return []
    word = lambda name, text: bool(re.search(rf"\b{re.escape(name.lower())}\b", _fold(text)))
    labels = lambda i: " ".join(l.label for l in i.lines)
    groups, named, notes = defaultdict(list), [], defaultdict(list)
    for i in unpaid:
        if is_iso_day(i.date) and _expected_ttc(i) >= 1:
            who = next((n for text in (i.client, f"{i.number.replace('_', ' ')} {labels(i)}") for n in sorted(pools) if n and word(n, text)), "") or _platform(i.client)
            if i.is_credit_note:
                notes[who].append(i)
            elif id(i) in by_period or who and _is_the_platform(i.client):
                groups[who, id(i) in by_period].append(i)
            else:
                named.append(i)
    # an invoice to somebody, that one cheque pays to the cent, is not in the till
    price, held = Counter(round(_expected_ttc(i), 2) for i in named), set()
    for i in named:
        its = [l for l in pools[""] if abs(l.amount - _expected_ttc(i)) < 0.005 and 0 <= l.day - _day(i.date) <= 120]
        held |= {id(its[0])} if len(its) == 1 == price[round(_expected_ttc(i), 2)] else set()
    done, used, free = [], set(), [n for n in sorted(pools) if n and not any(n == who for who, _ in groups)]
    everything = {**wordings, **pools}
    said = lambda names: " et ".join(n for n in names if n and n in pools)

    def journals(names: tuple, sales: list, some: list, without=frozenset()) -> list[_Journal]:
        taken = used | without
        kinds = frozenset().union(*(_paid_in(_fold(f"{i.client} {labels(i)}")) for i in sales)) if "" in names else ()
        pool = sorted((l for n in names for l in everything.get(n, ()) if id(l) not in taken and not (n == "" and kinds and _paid_in(l.text) and not kinds & _paid_in(l.text))), key=lambda l: l.day)
        dates = defaultdict(set)
        for i in sales:
            dates[i.client].add(_day(i.date))
        steps = sorted(b - a for days in dates.values() for a, b in zip(sorted(days), sorted(days)[1:]))
        due = [b for issuer, b in bills if any(n in pools and n and word(n, f"{issuer} {labels(b)}") for n in names)]
        return [_Journal(sales, some, due, pool, "" in names or not said(names), step, first_day, last_day) for step in ([steps[len(steps) // 2]] if steps else (31, 92, 366))] if pool else []

    tills = lambda more=(): [("",), *((n,) for n in [*free, *terminals]), *(("", n) for n in [*free, *terminals, *more])]
    for (who, everybody), sales in sorted(groups.items(), key=lambda g: (not g[0][0], not g[0][1])):
        recap = max(sales, key=_expected_ttc)
        if len(sales) > 2 and abs(sum(map(_expected_ttc, sales)) - 2 * _expected_ttc(recap)) < 1:            # the total of the year, next to its months
            sales = [i for i in sales if i is not recap]
        tries = [(who,), *((who, n) for n in free)] if who and pools.get(who) else tills(monthly)
        hits = ([(names, j, *h) for without in ([held] if held else []) + [frozenset()] for j in journals(names, sales, notes[who], without) for h in [j.exact()] if h] for names in tries)
        hit = max(next(filter(None, hits), ()), key=lambda h: len(h[2]), default=None)          # the way that leaves the fewest periods open; the invoice of the cheque first
        found = []
        if hit:
            names, j, ks, cut, noted, foreign = hit
            waiting = []                             # a period without a movement of its own: its money came with the next one
            for k in ks:
                lines = [l for l in j.pool[slice(*cut[k])] if l is not foreign]
                waiting += j.at[k] + (j.notes[k] if noted else [])
                if lines:
                    found.append(_Sales(said(names), waiting, lines, True))
                    waiting = []
            if waiting:
                found[-1].invoices.extend(waiting)
            rest = [k for k, (a, b) in enumerate(cut) if b > a and k not in ks]
        else:
            share = lambda js: sum(l.amount for l in js[0].pool if js[0].ends[0] - 1.2 * js[-1].step < l.day <= js[0].ends[-1] + 35) / sum(map(_expected_ttc, sales)) if js else 0.0
            if who and pools.get(who):
                alone = share(journals((who,), sales, []))
                more = [names for names in tries[1:] if alone < 1 - PLATFORM_FEE_MAX and set(names) <= _CASHES and share(journals(names, sales, [])) <= 1]
                names = max(more, key=lambda names: share(journals(names, sales, [])), default=(who,))
            else:
                names = min(tills(), key=lambda names: abs(1 - share(journals(names, sales, [], held))))
            ways = [(j.spread(cut) if said(names) else round(j.off(cut), 2), n, k, j, cut) for n, j in enumerate(journals(names, sales, [], held)) for k, cut in enumerate(j.cuts) if any(b > a for a, b in cut)]
            if not ways:
                continue
            j, cut = min(ways, key=lambda w: w[:3])[3:]
            early = ((j.cuts[-1][0][0], cut[0][1]), *cut[1:])
            if not j.till and not any(j.fee) and len(cut) > 1 and early != cut and j.came(early, 0) - j.came(cut, 0) < j.sold[0] / 2:         # sales of before, paid now: as much as those of the end, paid later
                cut, j.last = early, []
            rest = [k for k, (a, b) in enumerate(cut) if b > a]
        used |= {id(l) for s in found for l in s.lines}
        inside = lambda l: j.ends[0] - 1.2 * j.step < l.day <= j.ends[-1] + 35
        taken = {id(l) for a, b in cut for l in j.pool[a:b]}
        others = [l for ls in (j.pool, *(ls for w, ls in wordings.items() if w not in names)) for l in ls if inside(l) and id(l) not in taken and l.text not in _SURE]
        done += found + _likely(said(names), j, cut, rest, bool(hit), sum(l.amount for l in others), everybody)
        used |= {id(l) for s in done for l in s.lines}
    # « Ticket Z », « Client de passage »: a name that says nothing, and sums that tell, to the cent
    alike = defaultdict(list)
    for i in named:
        alike[re.sub(rf"\b{_MONTH}|\d+", "", _fold(i.client)).strip()].append(i)
    singly = {_cents(l) for l in credits}
    for sales in alike.values():
        if len(sales) > 1 and not any(round(100 * _expected_ttc(i)) in singly for i in sales):
            hit = next(((names, j, *h) for names in tills(monthly) for j in journals(names, sales, []) for h in [j.exact(whole=True)] if h), None)
            if hit and all(b > a for a, b in hit[3]):
                names, j, ks, cut, *_ = hit
                done += [_Sales(said(names), j.at[k], j.pool[slice(*cut[k])], True) for k in ks]
                used |= {id(l) for s in done for l in s.lines}
    for n in free:
        paid = {id(i) for s in done for i in s.invoices}
        left, payouts = [i for i in named if id(i) not in paid], [l for l in pools[n] if id(l) not in used]
        if len(_pair_platform_payouts(left, payouts)) < len(payouts):
            done += _in_turn(n, left, payouts, sum(_expected_ttc(b) * (-1 if b.is_credit_note or b.total_ht < 0 else 1) for issuer, b in bills if word(n, f"{issuer} {labels(b)}")))
            used |= {id(l) for s in done for l in s.lines}
    return done


def _likely(who: str, j: _Journal, cut: tuple, ks: list[int], proved: bool, others: float, everybody: bool) -> list[_Sales]:
    """The periods that nothing settles to the cent, kept when what came in is a plausible share of what was sold. They count in full, but for the first and
    the last one, whose payouts may be on another statement; and a till is never counted next to the `others`, credits that may be its missing cash."""
    periods, waiting = [], []                       # [(what was sold, billed for it, received, the documents, the movements)]
    for k in range(len(cut)):
        if k in ks:
            here = [k]
            if waiting and j.came(cut, k) > 1.1 * j.sold[k]:       # what was sold since the last deposit
                here = [*waiting, k]
            periods.append((sum(j.sold[x] for x in here) / 100, sum(j.fee[x] for x in here) / 100, j.came(cut, k) / 100, [i for x in here for i in j.at[x]], j.pool[slice(*cut[k])], here))
            waiting = []
        elif cut[k][0] == cut[k][1]:
            waiting.append(k)
    if not periods:
        return []
    sold, _, came = (sum(p[x] for p in periods) for x in range(3))
    amounts = [_cents(l) for l in j.pool]
    if not proved and (not (0.5 <= came / sold <= 1 + 1 / sold if who else 0.3 <= came / sold <= 1.5) or not everybody and max(len(p[4]) for p in periods) < 2       # an invoice to « Uber France », paid once, is not a period
                       or not who and not everybody and len(j.sold) > 1 and 2 * sum(s in amounts for s in j.sold) >= len(j.sold)):       # nor are invoices that are each paid by one cheque
        return []
    first, last = periods[0][5][0] in j.first, periods[-1][5][-1] in j.last
    if who or proved:
        middle = periods[first:len(periods) - last] or periods
        usual = sum(p[2] for p in middle) / sum(p[0] for p in middle) if len(periods) > 2 else max(p[2] / p[0] for p in periods)
        usual = 1.0 if not who else min(usual, 1.0) if not proved else 1 - USUAL_FEE
        due = [p[0] - p[1] if p[1] else usual * p[0] for p in periods]
        got = [p[2] for p in periods]
        if last and all(p[1] for p in periods):                    # a payout may straddle two months: only the sums tell what the last one still waits for
            got[-1] = max(0.0, got[-1] + sum(got[first:-1]) - sum(due[first:-1])) if len(got) > 1 else got[-1]
        open_ends = {k for k, edge in ((0, first), (len(periods) - 1, last)) if edge}
        part = [g / d if not who and g > d else min(1.0, g / d) if k in open_ends and g < (0.999 if proved and (p[1] or not who) else 0.9) * d else 1.0 for k, (g, d, p) in enumerate(zip(got, due, periods))]
        return [_Sales(who, p[3], p[4], False, x) for p, x in zip(periods, part)]
    counted = came if came >= sold or len(j.ends) < 2 else max(came, sold - others)
    kept = (counted - came) / (sold - came) if abs(sold - came) >= 0.01 else 1.0            # how much of the missing cash counts
    exact = lambda p: everybody and not who and abs(p[2] - p[0]) < 0.005         # this month is not the one to ask about
    return [_Sales(who, p[3], p[4], exact(p), p[2] / p[0] + (1 - p[2] / p[0]) * kept) for p in periods]


def _in_turn(who: str, invoices: list[Invoice], payouts: list[Movement], billed: float = 0.0) -> list[_Sales]:
    """Every payout of a platform pays the next invoices, one or several, less a commission. Nothing is said unless each payout finds its own: with all the
    invoices taken, the total is theirs, whichever pays which. `billed`: the commission, when the bills of the platform say it."""
    if not 3 <= len(payouts) <= min(len(invoices), 400):
        return []
    days, due = [_day(i.date) for i in invoices], [_expected_ttc(i) for i in invoices]
    for rate, skips in ((USUAL_FEE, 2), (PLATFORM_FEE_MAX, 0)):
        reach: dict = {0: (0, None)}            # {invoices passed: (how many were left aside, (the way there, first invoice, end))}
        for l in payouts:
            new: dict = {}
            for k, (aside, way) in reach.items():
                for s in range(k, min(k + skips + 1, len(due))):
                    total = 0.0
                    for e in range(s, min(s + 8, len(due))):
                        total += due[e]
                        if days[e] > l.day or total - l.amount > rate * total + 0.5 * (e - s + 1):
                            break
                        if total - l.amount > -0.005 and aside + s - k < new.get(e + 1, (99,))[0]:
                            new[e + 1] = aside + s - k, (way, s, e + 1)
            reach = new
        ends = [(aside + sum(d <= payouts[-1].day for d in days[k:]), -k, way) for k, (aside, way) in reach.items()]
        left, _, way = min(ends, key=lambda x: x[:2], default=(99, 0, None))
        if left <= max(1, len(invoices) // 10) * bool(skips):
            found = []
            for l in reversed(payouts):
                way, s, e = way
                found.append(_Sales(who, invoices[s:e], [l], not left and rate == USUAL_FEE))
            if billed and abs(sum(_expected_ttc(i) for s in found for i in s.invoices) - sum(l.amount for l in payouts) - billed) < 0.02:
                found = [replace(s, sure=True) for s in found]
            return found[::-1]
    return []


def _notes_apart(invoices: list[Document], paid_by: dict, deducted: dict, foreign: set, place: _Placement, year: int) -> tuple[dict, dict]:
    """The credit notes deducted from the payment of an invoice of another category. The client paid that invoice in full, partly with the credit
    note: it counts in full, and the credit note lowers the category of what it cancels, on the day of the payment that was short.
    Returns ({id(invoice): [(credit note, {category: amount excl. VAT}, place of that payment)]}, {id(credit note): why nothing can be told}).
    What it cancels is what its lines read as, else the invoice it names. When nothing tells, the payment counts as received and the user is asked."""
    apart, ask = defaultdict(list), {}
    by_id, nature = {id(d.invoice): d for d in invoices}, place.nature
    numbers = [(x, _number_in(x.invoice)) for x in invoices if not x.invoice.is_credit_note] if deducted else []
    notes = [(d, by_id[id(deducted[id(d.invoice)])]) for d in invoices if d.invoice.is_credit_note and id(d.invoice) in deducted]
    several = bool(notes) and len({c for d in invoices for c in nature(d)[0]} | ({"BIC_VENTES", "BNC"} if place.mixed else set())) > 1
    for d, target in notes if several else ():
        note, inv, paid = d.invoice, target.invoice, paid_by[id(target.invoice)][0]
        if {id(note), id(inv)} & foreign or not any(l.date[:4] == str(year) for l in paid):
            continue
        amounts, read = nature(d, paid[-1].date)
        text = Movement("", "", 0.0, text=" | ".join(_fold(t) for t in (note.number, *(l.label for l in note.lines))))
        named = [nature(x) for x, number_in in numbers if number_in(text)]
        kinds = {c for cats, sure in named for c in cats} if all(sure for _, sure in named) else set()
        if len(kinds) == 1 and not read:
            amounts, read = {next(iter(kinds)): sum(amounts.values())}, True
        if not read or kinds and not set(amounts) <= kinds:
            ask[id(note)] = "catégorie non lisible" if not read else "sa ligne et la facture qu'il cite ne disent pas la même chose"
            continue
        if len(set(amounts) | set(nature(target, paid[-1].date)[0])) == 1:
            continue
        cancelled = next((x.invoice for x, _ in numbers if abs(x.invoice.total_ht - note.total_ht) < 1 and id(x.invoice) not in paid_by and _same_name(x.invoice.client, note.client)), None)
        short = [k for k, l in enumerate(paid) if l.date >= note.date] or [len(paid) - 1]      # a payment older than the credit note was not reduced by it
        years = {paid[k].date[:4] for k in short}
        if cancelled:
            ask[id(note)] = f"annule peut-être {cancelled.number or 'une facture sans numéro'}, sans encaissement trouvé"
        elif len(years) > 1:
            ask[id(note)] = f"facture payée en {' et '.join(sorted(years))}"
        elif years == {str(year)}:
            apart[id(inv)].append((d, amounts, short[0]))
    return apart, ask


def _share(pl: BankLine, inv: Invoice, claims: dict) -> BankLine:
    """One transfer whose label names several invoices pays each of them its own amount when the sum matches,
    its share otherwise, or what was left of it (_find_bank_lines). Never more in total than the transfer itself."""
    invs = claims.get(id(pl), [])
    if (id(pl), id(inv)) in claims:
        return BankLine(pl.date, pl.label, claims[id(pl), id(inv)])
    if len(invs) <= 1:
        return pl
    exp = {id(i): _expected_ttc(i) for i in invs}
    total = sum(exp.values())
    if abs(total - abs(pl.amount)) < TOL:
        part = exp[id(inv)]
    else:
        part = abs(pl.amount) * exp[id(inv)] / total if total else abs(pl.amount) / len(invs)
    return BankLine(pl.date, pl.label, part if pl.amount >= 0 else -part)


def _read_two_ways(docs: list[Document], year: int) -> tuple[str, str, dict]:
    """(category kept, category dropped, {category: files}) when some URSSAF documents of the year read as BNC and others as
    BIC services, none as both: one activity, read in two ways. BNC is kept unless the invoices say BIC: a reader finds BNC
    where it is written, and takes any « prestations de services » for BIC. ("", "", {}) when the documents agree."""
    files: dict = defaultdict(list)
    for d in docs:
        if d.urssaf and (d.urssaf.year or year) == year:
            if {"BNC", "BIC_SERVICES"} <= {q.category for q in d.urssaf.quarters}:
                return "", "", {}
            for cat in {q.category for q in d.urssaf.quarters if q.category in ("BNC", "BIC_SERVICES") and q.amount >= 1}:
                files[cat].append(d.file)
    if len(files) < 2:
        return "", "", {}
    kept = "BIC_SERVICES" if _activity_category(_majority_activity(docs)) == "BIC_SERVICES" else "BNC"
    return kept, "BNC" if kept == "BIC_SERVICES" else "BIC_SERVICES", files


def _merge_recaps(docs: list[Document], year: int, as_cat: str = "") -> tuple:
    """Every URSSAF document of the year, as one récapitulatif: four quarterly PDFs equal one annual one, an attestation
    next to the historique does not double anything. `as_cat`: one activity, one category, whatever the wording of the
    documents; "" keeps what they print. Returns (recap or None, flags, {(period, category): what the documents do not agree on})."""
    same = [d for d in docs if d.urssaf and (d.urssaf.year or year) == year]
    undated = [d.file for d in same if not d.urssaf.year and d.urssaf.quarters]
    flags = [f"Année non lue sur {', '.join(undated[:3])}{'…' if len(undated) > 3 else ''} : supposée {year}, à vérifier."] if undated else []
    kept, dropped, _ = _read_two_ways(docs, year)
    read: dict = defaultdict(list)
    for r in (d.urssaf for d in same):
        mine: dict = defaultdict(float)          # « BNC » and « BNC Cipav » add up; the same line printed twice is one line
        for period, cat, amount in dict.fromkeys((q.quarter, q.category if q.category in BOXES else "UNKNOWN", q.amount) for q in r.quarters):
            mine[(period, as_cat or (kept if cat == dropped else cat))] += amount
        for key, amount in mine.items():
            if all(abs(a - amount) >= TOL for a in read[key]):
                read[key].append(amount)
    unsettled: dict = {}
    for (period, cat), values in read.items():
        if len(values) > 1:                      # often a history printed before the declaration: 0 € there, the amount elsewhere
            flags.append(f"URSSAF {_period_label(period)} ({CAT_LABEL[cat]}) : {'deux' if len(values) == 2 else len(values)} montants différents dans vos documents, "
                         f"{' et '.join(_eur(a) for a in sorted(values))} ; {_eur(max(values))} retenu, à vérifier.")
            unsettled[(period, cat)] = (f"{f'{_period_label(period)} : v' if period[0] == 'M' else 'V'}os documents donnent {'deux' if len(values) == 2 else len(values)} {'totaux annuels' if period == 'AN' else 'montants'}, "
                                        f"{' et '.join(_eur(a) for a in sorted(values))} : {_eur(max(values))} retenu, à vérifier.")
    amounts, more, against = _by_quarter({key: max(values) for key, values in read.items()})
    return (UrssafRecap(year, None, [UrssafQuarter(q, c, a) for (q, c), a in sorted(amounts.items())]) if same else None), flags + more, {**unsettled, **{k: " ".join(filter(None, (unsettled.get(k), t))) for k, t in against.items()}}


def _declared_periods(docs: list[Document], year: int) -> list[UrssafQuarter]:
    """The lines of the URSSAF documents of the year, as printed: months stay months."""
    return [q for d in docs if d.urssaf and (d.urssaf.year or year) == year for q in d.urssaf.quarters]


def _missing_period(date: str, periods) -> str:
    """The declaration that covers this day when the dossier does not hold it ('T4', or 'M12' for someone who declares
    monthly), else ''. A date that cannot be read is not missing: only the year can be compared."""
    if not is_iso_day(date) or "AN" in periods or {quarter(date), f"M{int(date[5:7])}"} & set(periods):
        return ""
    return f"M{int(date[5:7])}" if any(p[0] == "M" for p in periods) else quarter(date)


def _comparable(receipts: list, recap: UrssafRecap, periods) -> tuple[list, dict]:
    """(receipts to compare with the declarations, {period that is not in the dossier: € cashed}). When the whole year adds
    up, everything was declared, whatever the period: nothing is missing."""
    missing: dict = defaultdict(float)
    if abs(sum(r.amount_ht for r in receipts) - sum(q.amount for q in recap.quarters)) < 1:
        return receipts, missing
    kept = []
    for r in receipts:
        period = _missing_period(r.date, periods)
        if period:
            missing[period] += r.amount_ht
        else:
            kept.append(r)
    return kept, missing


def _declared_option(docs: list[Document], names: list[str], year: int, answer: bool | None) -> tuple[bool, str]:
    """(versement libératoire applied, start of the sentence to check about it or ""). The answer, then the documents of the
    year, then the latest of another year: the option runs until it is cancelled (service-public F23267). A reader may send
    back anything else than yes or no: that says nothing."""
    read = [(d.urssaf.year or year, d.urssaf.versement_liberatoire, name) for d, name in zip(docs, names)
            if d.urssaf and isinstance(d.urssaf.versement_liberatoire, bool)]
    files = {o: [name for y, option, name in read if y == year and option is o] for o in (True, False)}
    word = {True: "« oui »", False: "« non »"}
    latest, last, name = max(read, key=lambda r: r[0], default=(year, None, ""))
    if answer is not None:
        when, against = (year, files[not answer]) if files[True] or files[False] else (latest, [name] if last is (not answer) else [])
        if not against:
            return answer, ""
        return answer, (f"Versement libératoire : vous avez indiqué {word[answer]}, URSSAF {when} indique {word[not answer]} ({', '.join(against[:3])}). "
                        "Les cases suivent votre réponse ; sinon")
    yes, no = len(files[True]), len(files[False])
    option = yes >= max(no, 1)                   # it holds for a whole calendar year, that of the creation as well (CGI, art. 151-0, IV)
    if yes and no:
        return option, (f"Versement libératoire : vos documents URSSAF {year} indiquent {yes} fois « oui » et {no} fois « non ». {word[not option]} vient de {', '.join(files[not option][:3])}, "
                        f"{word[option]} est retenu ; sinon")
    if yes or no:
        return option, ""
    if read:
        return last, f"Versement libératoire {word[last]} : lu sur un document URSSAF de {latest} ({name}), rien pour {year}. L'option peut changer au 1er janvier ; dans ce cas"
    return False, "Option versement libératoire inconnue : supposée NON. Avec l'option"


def _period_label(period: str) -> str:
    return "total annuel" if period == "AN" else MONTHS[int(period[1:]) - 1] if period[0] == "M" else period


def _by_quarter(amounts: dict) -> tuple[dict, list[str], dict]:
    """{(T1..T4, category): amount} from what was declared by quarter, by month or for the year. Months add up to
    their quarter; a quarter declared as such wins over its months. The yearly total of an attestation stays ("AN")
    when it is all there is, or when it contradicts the periods. Third: {(period, category): the two figures that do not agree}."""
    out: dict = {}
    against: dict = {}
    months: dict = defaultdict(float)
    held: Counter = Counter()
    for (period, cat), amount in amounts.items():
        if period[0] == "M":
            months[(f"T{(int(period[1:]) - 1) // 3 + 1}", cat)] += amount
            held[(f"T{(int(period[1:]) - 1) // 3 + 1}", cat)] += 1
        elif period != "AN":
            out[(period, cat)] = amount
    flags = []
    for key, amount in months.items():
        quarterly = out.setdefault(key, round(amount, 2))
        if amount - quarterly >= 1 or (held[key] == 3 and quarterly - amount >= 1):       # under it with a month missing: that month may hold the rest
            against[key] = f"{_eur(quarterly)} pour le trimestre, {_eur(amount)} en additionnant ses mois ; {_eur(quarterly)} retenu, à vérifier."
            flags.append(f"URSSAF {key[0]} ({CAT_LABEL.get(key[1], key[1])}) : {against[key]}")
    for (period, cat), yearly in amounts.items():
        if period != "AN":
            continue
        periods = [a for (_, c), a in out.items() if c == cat]
        if not periods:
            out[("AN", cat)] = yearly
        elif abs(sum(periods) - yearly) >= 1:
            flags.append(f"URSSAF ({CAT_LABEL.get(cat, cat)}) : {_eur(yearly)} pour l'année sur votre attestation, {_eur(sum(periods))} en additionnant vos déclarations. "
                         "Il manque peut-être une déclaration : à vérifier.")
            against[("AN", cat)] = f"{_eur(yearly)} pour l'année, {_eur(sum(periods))} en additionnant vos déclarations : c'est le total annuel qui est comparé, à vérifier."
            for key in [k for k in out if k[1] == cat]:
                del out[key]
            out[("AN", cat)] = yearly
    return out, flags, against


def _majority_activity(docs: list[Document]) -> str:
    """The user's activity as most invoices state it (a credit note or a receipt may carry a weaker string). Failing that, an
    URSSAF document or a statement counts when its text settles the category: its header may name the URSSAF or the bank.
    A supplier's receipt never counts."""
    settles = lambda a: _activity_category(a) in BOXES or _activity_is_mixed(a)
    for kinds, counts in ((("invoice", "credit_note"), bool), (("urssaf_recap", "bank_statement", "receipts_ledger"), settles)):
        c = Counter(a for a in ((d.issuer.activity or "").strip() for d in docs if d.doc_type in kinds) if counts(a))
        if c:
            # prefer the longest among the most frequent: "Ostéopathe (BNC)" beats "Ostéopathe"
            top = max(c.values())
            return max((a for a, n in c.items() if n == top), key=len)
    return ""


def _fold(s: str) -> str:
    """lowercase, accents stripped: bank labels are usually unaccented capitals."""
    if s.isascii():
        return s.lower()
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch)).lower()


# A bank or an office read as the « issuer » of a statement or of an URSSAF paper: not the name of its holder.
OFFICE = re.compile(r"\b(?:banques?|bank|bnp|credit|caisse|societe|cic|lcl|hsbc|bourso\w*|qonto|shine|revolut|fortuneo|urssaf|autoentrepreneur|paypal|stripe|sumup)\b")


def _own_name_tokens(docs: list[Document]) -> tuple[list[str], list[Document]]:
    """The user's names, and the invoices they received. Every file is read alone, so a supplier's bill comes as « invoice » like the user's own:
    only the whole pile tells them apart. A name is the user's when it holds a statement or an URSSAF paper, or when it invoices somebody outside
    the pile; an invoice addressed to one of these names by anybody else is a purchase."""
    holders = [d.issuer.name for d in docs if (d.bank or d.urssaf) and len(_words(d.issuer.name)) > 1 and not OFFICE.search(_fold(d.issuer.name))]
    sent = [d for d in docs if d.invoice and d.doc_type in ("invoice", "credit_note")]
    is_one_of = lambda client, names: any(_same_name(client, n) and (len(_words(client)) > 1 or len(_words(n)) == 1) for n in names)
    pile = list(dict.fromkeys(holders + [d.issuer.name for d in sent]))
    names = list(dict.fromkeys(holders + [d.issuer.name for d in sent if d.issuer.name.strip() and not is_one_of(d.invoice.client, pile)]))
    return names, [d for d in sent if is_one_of(d.invoice.client, names) and not any(_same_name(d.issuer.name, n) for n in names)]


def _issuers(invoices: list[Document]) -> list[tuple[str, int, float]]:
    """(name, invoices, total excl. VAT) of each issuer: a trade name and a civil name with the same SIREN are one person."""
    groups: list = []
    for d in invoices:
        siren, amount = re.sub(r"\D", "", d.issuer.siret)[:9], abs(d.invoice.total_ht) * (-1 if d.invoice.is_credit_note else 1)
        mine = ([d.issuer.name.strip()], {siren} - {""}, 1, amount)
        for g in [g for g in groups if g[1] & mine[1] or any(_same_name(d.issuer.name, n) and _same_party(d.issuer.name, n) for n in g[0])]:
            groups.remove(g)
            mine = (g[0] + mine[0], g[1] | mine[1], g[2] + mine[2], g[3] + mine[3])
        if mine[0] != [""]:
            groups.append(mine)
    return [(names[0], n, total) for names, _, n, total in groups]


# The user as the one who receives, and what announces the payer after them. « En votre faveur » is followed by the payer.
_PAID_TO = re.compile(r"\b(?:pour|en faveur de|beneficiaire|benef|destinataire)\b")
_PAID_BY = re.compile(r"[\W_]*(?:de|du|par|from|emetteur|emis par|donneur d.ordre)\b")


# Where friends and clients pay by phone: its transfer to the bank names the user, and holds what both have paid.
_WALLET = re.compile(r"\b(?:lydia(?: solutions)?|sumeria|wise(?: europe| payments)?(?: sa| ltd)?)\b")


def _from_oneself(text: str, names: list[str]) -> str:
    """"own" when the sender of a transfer is the user, first name and last name in any order; "own?" when the label holds nothing but a part of
    their name, or their name and somebody else's word (« CLARA EXEMPLAIRE DUPONT »): a relative, a client with the same name, or themselves.
    « VIR MARIE LEROY » is not Marie Exemple, and what the sender wrote about the payment (« HONORAIRES C EXEMPLAIRE ») names the user without
    coming from them. « POUR CLARA EXEMPLAIRE DE AGENCE LUMEN » comes from Agence Lumen."""
    if set(_words(text)).isdisjoint(w for n in names for w in _words(n)):
        return ""
    ends = r"\b(?:motif|honoraires|factures?|fact|ref|reference|objet|libelle|notprovided|bic|iban)\b"
    said = re.split(ends, text)[0]
    wallet = _WALLET.search(said)
    if wallet and not set(_words(said[:wallet.start()])) - _TRANSFER_WORDS and not set(_words(said[wallet.end():])) - {w for n in names for w in _words(n)}:      # who pays is written in the reason, or nowhere
        said = _WALLET.sub(" ", re.split(ends, re.sub(r"\bmotif\b", " ", text))[0])
        who = set(_words(said)) - _TRANSFER_WORDS
        return "own?" if who and any(who <= set(_words(n)) for n in names) else ""
    holders = re.split(r"\bou (?=(?:m|mr|mme|mlle|monsieur|madame)\b)", said)
    if len(holders) > 1 and any(len(set(_words(n))) > 1 and set(_words(h)) == set(_words(n)) for h in holders for n in names):      # a joint account
        return "own"
    to = _PAID_TO.search(said)
    if to and not set(_words(said[:to.start()])) - _PLAIN:
        for name in names:
            person, end = set(_words(name)) - COMPANY_WORDS, to.end()
            for m in re.finditer(r"[^\W\d_]+", said[to.end():]):
                if not person or m.group() not in person and m.group() not in BANK_WORDS:
                    break
                person.discard(m.group())
                end = to.end() + m.end()
            if not person and len(_words(name)) > 1:
                payer = said[end:]
                if _words(payer) and set(_words(payer)) <= _PLAIN:
                    return "own"
                if not _PAID_BY.match(payer) or not _words(payer):
                    return "own?"
                said = payer
                break
    words = _words(said)
    while words and words[0] in _TRANSFER_WORDS:                # « VIREMENT WEB CLARA EXEMPLAIRE », « Received money from Clara Exemplaire »
        words.pop(0)
    people = [w for w in words if w not in COMPANY_WORDS]
    for name in names:
        full, person = set(_words(name)), set(_words(name)) - COMPANY_WORDS
        first = len(person) > 1 and person <= set(people[:len(person)])
        if first or len(full) > 1 and full <= set(words[:len(full)]):
            bank = _BANK.search(said)                          # « BANQUE POPULAIRE GRAND OUEST »: what follows is the name of the bank
            here = set(_words(said[:bank.start()])) if bank else set(words)
            others = ((here - COMPANY_WORDS if first else here) | set(words) & _NOT_MICRO) - (_WHY | _TRANSFER_WORDS).union(*(_words(n) for n in names))
            return "own?" if others or re.search(r"\b(?:fact(?:ure)?s?|devis)\b", text) else "own"
    by_phone = re.search(r"\b(?:wero|paylib)\b", said)          # « PAYLIB RECU DE THEO P » writes the first name of anybody
    return "own?" if people and people == words and not by_phone and any(set(people) <= set(_words(n)) for n in names) else ""


def _is_what_it_says(text: str, m: re.Match, names: list[str]) -> bool:
    """The word found by NOT_TURNOVER is what the transfer is: pay, savings, an allowance. False when it belongs to a longer description or to
    the name of a company: « SALAIRE MARS SARL MARTIN » is pay, « CABINET GESTION SALAIRES SARL » may be a client."""
    before, after = text[:m.start()], re.split(r"\bref\w*\b|\bnotprovided\b", text[m.end():])[0]
    mine = {w for n in names for w in _words(n)}
    first = not set(_words(before)) - _PLAIN - _TRANSFER_WORDS - mine            # nobody is named before the word
    rest = _words(after)
    if m.group("saved"):
        if "mon" in m.group() and not (not rest or _ACCOUNT & set(rest[:2])):      # « depuis mon compte », cut there by some banks, but not « depuis mon site »
            return False
        if m.group("saved").startswith("livret") and "depuis" not in before:
            return first and set(rest) <= _WHY | mine
        somebody = set(rest) - _WHY - mine                     # « INTERNE GALERIE DU PORT »: two words that are neither a reason nor the user
        return first and not set(rest) & _NOT_MICRO and not (names and somebody and (_CIVIL.search(after) or len(somebody) > 1 and "livret" not in m.group()))
    if m.group("pay"):
        dated = re.match(_PERIOD_OF_PAY, after)
        if _PAY_SOLD_BEFORE.search(before) or not dated and _PAY_SOLD_AFTER.search(after):
            return False
        said = _words(before)                                  # « SEANCES PAYE MARS » and « MME DURAND PAYE MARS »: somebody who has paid
        if m.group() in ("paye", "sal") and (_SOLD & set(said) or any(w[0] not in mine for c in _CIVIL.finditer(before) if (w := _words(before[c.end():])))):
            return False
        if dated:                                              # « BETA FORMATION PAIE MARS » pays its employee, « FORMATION PAIE MARS » is sold
            trade = m.group() in ("salaires", "paie") and _PAY_TRADE.search(before)
            return not trade or bool(set(_words(before[:trade.start()])) - _PLAIN - COMPANY_WORDS - mine)
        trade = _PAY_COMPANY.match(after.lstrip(" -/:&+")) and not set(said) - _PLAIN - COMPANY_WORDS - mine         # « CFA DES METIERS SALAIRE FORMATION » pays its teacher
        if m.group() in ("salaires", "paie"):
            return not (_PAY_TRADE.search(before) or trade or first and rest and set(rest) <= _NOT_MICRO) and (
                first or set(rest) <= _PAYSLIP | mine or bool(re.match(r"\W*(?:de )?" + _CIVIL.pattern, after)))
        return first or set(rest) <= _PAYSLIP | mine or not trade and not re.match(r"\W*(?:de la|de l|des|du)\W+(?!mois\b)[a-z]", after)      # « LE SALAIRE DE LA PEUR »
    if m.group("body") is not None:
        payer = text[:re.search(rf"\b(?:{_BODIES}|amazon)\b", text).start()]
        who = _words(payer)[:2]                                # « DELMAS DOSSIER RETRAITE CNAV »: a client, helped with a pension
        named = set(who) - COMPANY_WORDS and not _BACK.search(payer) and not set(who) & (_PLAIN | _OFFICE | _AROUND_A_NAME | mine)
        for_whom = _CIVIL.split(text)[-1] if _HELPS[2][0].search(text) and _CIVIL.search(text) else ""         # « FRANCE TRAVAIL AIDE PERMIS B M DIOP »
        return not named and not _TRADE.search(payer) and not _PLACE.search(text) and not (_CIVIL.search(payer) and set(_words(payer)) - mine) and not set(_words(for_whom)) - mine
    return first if m.group("pocket") else not (m.group("lent") and (_TRADE.search(text) or re.search(r"\b(?:commission|courtage)\b", text)))


def _set_aside(text: str, names: list[str], in_pile=lambda text: False) -> str:
    """Why a credit is not turnover when no invoice explains it: "label", "label?" (to be said), "own", "own?" (idem), or "" when it counts.
    When two files word it differently, a doubt in one of them (« Studio Pavot, livret d'accueil ») gives way to the name of a client in the other.
    `in_pile` tells whether a label names a client or an invoice of the pile: then no word leaves the credit out in silence, and it counts unless
    the word says what the money is (pay, a refund, a card payment read on the wrong side, a public body that is also a client)."""
    def reason(wording: str) -> str | None:
        payer, payout = set(_words(wording)), _platform(wording)
        found = list(islice(NOT_TURNOVER.finditer(wording), 4))
        said = [m for m in found if _is_what_it_says(wording, m, names)]
        sure = said or OWN_MONEY.search(wording) and payer <= OWN_WORDS
        back = SENT_BACK.search(wording)
        again = back and PAID_AGAIN.search(wording)
        if again and not MONEY_OUT.search(wording) and "emis" not in wording and set(_words(wording[:again.start()])) - _WHY:
            back = None
        weak = [m for m in said if m.group().endswith("traitement") or m.group() in ("paye", "sal") and set(_words(wording[:m.start()])) - _PLAIN and not set(_words(wording)) & _NOT_MICRO]      # « LEA AUBIN PORTRAIT PAYE MARS » has paid
        mine = _from_oneself(wording, names) if payer else ""
        if back or sure and not INVOICE_NAMED.search(wording):
            # « GALERIE DU PORT REMPLACE VIR REJETE » may be the payment, sent again; « PRLV TELECOM ALPHA REJETE » is the user's own money
            again = back and re.match(r"\W*vir", wording) and "rejet" in back.group() and "emis" not in wording and set(_words(wording[:back.start()])) - _WHY
            why = "label?" if again or not back and weak == said != [] else "label"
        elif (mine != "own" or "apport" in wording) and (found or sure or MAYBE_TURNOVER.search(wording) and payout != "Amazon" and not VOUCHERS.search(wording) or MONEY_OUT.search(wording) and not CARD_SALES.search(wording) and not payout):
            why = "label?"
        else:
            why = mine or (None if not payer else "")
        if not why or back and not set(_words(wording[:back.start()])) - _PLAIN or not in_pile(text):
            return why
        if why == "own" or said and why == "label":           # « La Maison » is a client, and « LIVRET A TRAVAUX MAISON » does not name it
            plain = _WHY | _PAYSLIP if any(m.group("pay") for m in said) else _WHY
            bare = re.sub(r"[^\W\d_]+", lambda w: " " if w[0] in plain and not any(m.start() <= w.start() < m.end() for m in said) else w[0], wording)
            if not in_pile(text.replace(wording, bare)):
                return why
        kept = back or _BACK.search(wording) or MONEY_OUT.search(wording) or _LENT.search(wording) or any(m.group("pay") for m in said) or _BODY.search(wording) and not in_pile(_BODY.sub(" ", text))
        return "label?" if kept and why.startswith("label") else ""
    reasons = [reason(w) for w in text.split(" | ")]
    return next((r for r in ("label", "own", "", "label?", "own?") if r in reasons), "")


def _every_month(bank_lines: list[Movement], aside: dict, names: list[str], in_pile, sold: bool) -> dict:
    """What one label leaves in doubt, three months of one payer settle: « HYPER VALBRUNE PAYE MARS » is an employer, « MARTIN FORMATION SALAIRES » too,
    and « LOURMEL ARRCO RETRAITE » a pension. So is a client of the pile who writes « SALAIRE SEPT 2026 », once hired; « CABINET GESTION SALAIRES » and « MME DURAND SEANCES PAYE MARS » are still asked.
    `sold`: the user lives from payroll, and what may be payroll work is always asked about."""
    trade, hired = lambda text: _PAY_TRADE.search(re.split(r"\b(?:salaires|paie)\b", text)[0]), lambda text: re.search(rf"\bsalaire(?={_PERIOD_OF_PAY})", text) and not _EACH_MONTH.search(text)
    if sold:
        return {id(l): "label?" for l in bank_lines if aside.get(id(l)) == "label" and _PAID.search(l.text) and not SENT_BACK.search(l.text) and (trade(l.text) or _SELLS_PAY.search(l.text))}

    def plainly(text: str) -> str:
        """The label without what left the doubt; "" when coming back every month proves nothing."""
        body = re.search(rf"\b(?:{_BODIES})\b", text)
        if _PAID_OR_PAY.search(text) or re.search(r"\btraitement\b", text):
            return "" if _EACH_MONTH.search(text) else "salaire mars"
        if body:
            tail = re.sub(rf"\b(salaires?|paie)\b(?!{_PERIOD_OF_PAY})", r"\1 mars", text[body.start():])           # « DRFIP OCCITANIE - PAIE UT3 012026 »
            return "" if any(r.search(text[:body.start()]) for r in (_TRADE, _PLACE, _CIVIL)) else tail
        return re.sub(r"\b(salaires|paie)\b", r"\1 mars", text) if trade(text) or re.search(rf"\bpaie\W+{_CIVIL.pattern}", text) else text if hired(text) else ""      # « CENTRE HOSP PAIE MME VASSEUR »
    same = defaultdict(list)
    for l in bank_lines:
        if aside.get(id(l)) == "label?" and (not in_pile(l.text) or hired(l.text)):
            same[frozenset(_words(l.text)) - _PERIOD].append(l)
    months = lambda ls: len({l.date[:7] for l in ls})
    paid = defaultdict(list)                     # « AGENCE KELTIA PAYE AVRIL », once or twice among the other payments of a client
    for l in bank_lines:
        if aside.get(id(l)) == "label?" and _PAID_OR_PAY.search(l.text):
            paid[frozenset(_words(l.text)) - _PERIOD - {"paye", "sal"}].append(l)
    others = Counter(who for l in bank_lines if paid and l.amount > 0 and (who := frozenset(_words(l.text)) - _PERIOD) in paid)
    return {id(l): "label" for ls in same.values() if months(ls) > 2 for l in ls if _set_aside(" | ".join(map(plainly, l.text.split(" | "))), names) == "label"} | {id(l): "" for who, ls in paid.items() if months(ls) < 3 and others[who] > len(ls) for l in ls}


# How the State pays the invoices of a town hall, a school or a hospital, and the words of what it pays to a person instead.
_TREASURY = re.compile(r"\b(?:dgfip|drfip|ddfip|tresor public|finances publiques|tresorerie (?:de|d|municipale|principale|generale)|sgc|paierie)\b")
_PUBLIC = re.compile(r"\b(?:mairie|commune|ville d\w*|college|lycee|ecole|universite|hopital|hospitalier|chu|ccas|departement|conseil (?:departemental|regional)|region|metropole|agglomeration|communaute|syndicat|prefecture|rectorat|ministere|musee|mediatheque|bibliotheque|conservatoire|ehpad|crous)\b")
_TO_A_PERSON = re.compile(rf"\b(?:impots?|taxes?(?! experts?)|crous|tva|cfe|degrevement|trop[ -]percu|{_REFUND}|remb\w*|salaires?|paie|paye|traitements?|remuneration|pensions?|retraites?|primes?|alloc(?:ations?|s)?|familial\w*|cmg|complements?|aides?|indemn\w*|bourses?|capital|soins|journ\w*|ij(?:ss)?|invalidite|maternite|paternite|conges?|arrets?)\b")
_SAYS_WHAT = re.compile(r"\bcredit d?\W?impots?\b|\bimpots? (?:sur )?(?:le )?revenus?\b|\bindemn\w* journ\w*\b|\bpension alimentaire\b|\bsuccession\b|\bdeblocage (?:d\w+ )?(?:pret|credit)\b|\bremb\w* (?:de )?soins\b|\btrop[ -]percu\b")      # it pays no invoice, whatever its amount
_RENTS = re.compile(r"\b(?:cautions?|depots? de garantie|loyers?|allocations?)\b")          # nor do these, unless the invoice says so
_AGREED = re.compile(r"psycholog|infirmi|orthophon|orthopt|audioprothes|orthoprothes|sage\W?femme|kine(?:si|\b)|medecin|dentiste|podolog|pedicure")          # the health insurance has an agreement with them
_HEALTH = re.compile(rf"{_AGREED.pattern}|psychotherap|psychomotric|osteopath|ergotherap|dieteti")
_INSURANCE, _FOR_A_PATIENT, _KEPT_BACK = (re.compile(rf"\b(?:{words})\b") for words in ("cpam|cnam|ameli|msa", "tiers payant|tp", "retenue (?:de )?garantie"))


_PARTICLE = re.compile(r"\b(le|n|o|el|al|ben|bel|van|von|der|den|dos|das|da|di|ait|st|saint|mac|mc)[\W_]+(?=[^\W\d_])")          # « de » and « la » are words of the bank as well


def _whole_names(text: str) -> list[str]:
    """The words of a payer, with what belongs to a last name: « M VAN DER BERG JAN » -> [vanderberg, jan], « N'Guessan » and « LE GOFF » -> nguessan, legoff."""
    return [w for w in _words(_PARTICLE.sub(r"\1", _fold(text))) if w not in _TRANSFER_WORDS]


# Last names that are first names or everyday words as well: « THOMAS LEROUX » is not of the family of Julie Thomas, « ANNE THOMAS » is.
_FIRST_NAMES = frozenset("""adam adele adrien agathe agnes ahmed aicha aime alain albert alexandra alexandre alexis alice aline amandine amelie amina ana anais andre andree angele anna anne annick annie anthony antoine antonio apolline armand arnaud arthur aurelie aurelien
aurore axel baptiste beatrice benjamin benoit bernadette bernard bertrand brigitte bruno camille carine carlos carmen carole caroline catherine cecile cedric celia celine chantal charles charlotte chloe christelle christian christiane christine christophe claire clara claude claudine
clemence clement colette corentin corinne cyril damien daniel danielle david deborah delphine denis denise diane didier dominique dylan edith edouard eliane elisabeth elise elodie eloise emeline emile emilie emilien emilienne emma enzo eric estelle etienne eugene eva evelyne fabien fabienne fabrice
fanny fatima fatou fernand fernando flavien flora florence florent florian francine francis francisco franck francois francoise frederic gabriel gaelle gaston gautier genevieve geoffrey georges georgette gerald gerard germain germaine ghislaine gilbert gilles gisele gregory guillaume guy
hamid hassan helene henri henriette henry herve hugo hugues huguette ibrahim ines irene isabelle ivan jacqueline jacques jean jeanne jeannine jeremy jerome jessica joao joel joelle johan jonathan jordan jose josette josiane joseph josephine josephe juan jules julia julie julien
juliette justine karim karine kevin khaled lamine laetitia laura laure laurence laurent laurine lea leila lena leo leon leonie lila lily lionel lola loic louane louis louise luc lucas lucette lucie lucien lucienne ludovic luis lydia lydie madeleine magali malika mamadou manon manuel marc
marcel marcelle margaux margot marguerite maria mariam marie marina marine marion marius marthe martin martine mathias mathieu mathilde mathis matteo matthieu maud maurice maxime melanie melissa michel micheline michele mickael miguel mireille mohamed monique morgane mouna mourad moussa
muriel mustapha myriam nabil nadege nadia nadine nathalie nathan nicolas nicole nina noe noel noemie odette odile olga olivia olivier omar oscar oceane pascal pascale patrice patricia patrick paul paule paulette pauline pedro philippe pierre pierrette quentin rachel rachid raphael
raymond raymonde regine regis remi remy rene renee richard robert roberte robin rodolphe roger roland romain romane rosa rose roselyne roxane sabine sabrina said salome samir samuel sandra sandrine sarah sebastien serge severine simon simone solange solene sonia sophie stephane stephanie
sylvain sylvie tanguy teresa theo therese thibault thierry thomas timothee tom valentin valentine valerie vanessa veronique victor victoire vincent virginie viviane walid william xavier yacine yann yannick yasmine yoann yohan youssef yves yvette yvonne zoe petit grand""".split())
_TRADE_NAME = re.compile(r"\w{4,}erie$|(?:immo|autos?$|automob|assuranc|batiment|btp$|media|energi|construct|distribut|diffus|product|edition|design|architect|avocat|notair|informati|travaux)")      # and those of _CRAFTS


def _last_names(names) -> set[str]:
    """What a relative shares with the user: « Clara Exemplaire », « EXEMPLAIRE Clara », « Deniz Yildirim-Caron », « M EXEMPLAIRE OU MME CARON »; not the first name, nor « Da » or « Ben ».
    « MME EXEMPLAIRE CLARA » does not say which word is the last name: the one that another paper gives, else the one that is no first name, else both."""
    family, unsure = set(), []
    for name in names:
        holders = re.split(r"\b(?:ou|et)\b(?=\s+(?:m|mr|mme|mlle|mle|monsieur|madame|mademoiselle)\b)", name, flags=re.I)
        for holder in holders:
            said = [w for w in holder.split() if set(_words(w)) - LEGAL_FORMS - _ONLY_A_REGIME]
            if not said or set(_words(" ".join(said))) & COMPANY_WORDS or len(said) == 1 and not _CIVIL.search(_fold(name)):
                continue
            capitals = [w for w in said if w.isupper()]
            words = [w for w in _whole_names(holder) if len(w) > 2]
            if len(said) > 1 and len(capitals) == len(said):
                particle = {w for w in words if w not in _words(holder)}
                unsure.append({w for w in {*words, *_words(holder)} if any(p.endswith(w) for p in particle)} or set(words) - _FIRST_NAMES or set(words))
                continue
            last = {w for word in capitals or said[-1:] for w in _words(word)}
            family |= last | {w for w in words if w.endswith(tuple(last))}
    for words in unsure:
        family |= set() if words & family else words
    return family


def _a_relative(payer: str, titled: bool, family: set[str]) -> bool:
    """The payer signs « PAPA », or bears the last name of the user, before or after the first name. Not a trade, « LE GOFF MACONNERIE »; and « THOMAS LEROUX » may be called Leroux."""
    name = [w for w in _whole_names(payer) if len(w) > 2][:2]
    if name[:1] and name[0] in ("papa", "maman", "mamie", "papi", "papy"):
        return True
    if not titled and any(_CRAFTS.match(w) or _TRADE_NAME.match(w) for w in name if w not in family):
        return False
    first = not titled and name[:1] and name[0] in _FIRST_NAMES and not set(name[1:]) & _FIRST_NAMES and not re.search(r"\w ou \w", _fold(payer))
    return bool(set(name[1:] if first else name) & family)


def _receiver(names: list[str]) -> re.Pattern:
    """« VERS: CLARA EXEMPLAIRE », « POUR MME EXEMPLAIRE CLARA DE GALERIE DU PORT »: the user as the one who receives."""
    mine = [rf"(?:\b(?:{'|'.join(w)})\b\W*){{{len(w)}}}" for w in (set(_words(n)) for n in names) if len(w) > 1]
    return re.compile(rf"\b(?:vers|pour|en faveur de|benef\w*|destinataire)\b\W*(?:{_CIVIL.pattern})?\W*(?:{'|'.join(mine) or '(?!)'})")


def _of_this_trade(l: Movement, health: bool, agreed: bool, sells: bool, mine: set) -> bool:
    """A credit that the label leaves in doubt, and that reads like the sales of this person: the health insurance pays a nurse, not a dietician unless it names a patient, « VIR MME AUBIN CADEAU NOEL » a jeweller (but one gives money for a wedding, or a share of the present),
    the « avance immédiate » whoever works in private homes, and the State releases the 5 % kept back on a building site."""
    if _KEPT_BACK.search(l.text):                # nobody keeps a guarantee back from a person
        return True
    if re.search(r"\bavance immediate\b|\burssaf\b.*\bsap\b", l.text):
        return not _TO_A_PERSON.search(l.text)
    given = re.search(r"\bcadeaux?(?: (?:pour|de|d))? ([a-z]+)", l.text)
    a_present = re.search(r"\bcadeaux?\b(?! (?:de |pour (?:le |votre |ton )?)?mariage| commun)", l.text) and not re.search(r"\b(?:participation|part|partage)\b", l.text) and _CIVIL.search(l.text) and not (given and given[1] in _FIRST_NAMES and not _OCCASION.match(given[1])) and not mine & set(_words(l.text)) and not MAYBE_TURNOVER.search(l.text.replace("cadeau", " "))
    return bool(sells and a_present or health and _INSURANCE.search(l.text) and (_FOR_A_PATIENT.search(l.text) or agreed and not _TO_A_PERSON.search(l.text)))


_LIKE_A_CARD = re.compile(r"(?P<vir>vir\w*\W+(?:(?:sepa|inst|instantane|recu|de)\W+)*)?(?P<name>(?P<word>cb|carte|retrait|cotisation|echeance|rejet)(?! (?:bancaire|bleue|visa|du|de|vir\w*|prlv|prelevement|cheques?|chq)\b)(?: [^\W\d_][\w&'-]*)+)")
_A_COMPANY = re.compile(r"\w+(?: [^\W\d_]+){1,3} (?:" + "|".join(sorted(_NOT_MICRO)) + r")\b")


def _called_so(bank_lines: list[Movement], aside: dict, invoices: list[Invoice]) -> dict:
    """« CB CONSTRUCTION », « CARTE BLANCHE SAS » and « VIR REJET ZERO SAS » are names, not a card payment nor a transfer that came back: a client of
    the pile is called so, or a company is, without a date nor a card number. Never when the same amount left the account in the weeks before, nor in a bank
    that writes its card payments this way. « VIR REJET GALERIE DU PORT » is at least asked about."""
    credits = [(l, m) for l in bank_lines if (aside.get(id(l)) or "").startswith("label") and (m := _LIKE_A_CARD.match(l.text))]
    if not credits:
        return {}
    ends = r"\W+(?:" + "|".join(sorted(_NOT_MICRO)) + r")\W*$"
    clients = {re.sub(ends, "", c) for c in {_fold(i.client).strip() for i in invoices} if re.match(r"(?:cb|carte|retrait|cotisation|echeance|rejet) \w", c)} - {"cb", "carte", "retrait", "cotisation", "echeance", "rejet"}
    found, spent, written = {}, defaultdict(list), set()
    for l in bank_lines:
        if l.amount < 0 and not BOUNCED.search(l.text):
            spent[-_cents(l)].append(l.day)
            m = _LIKE_A_CARD.match(l.text)
            written |= {m["word"]} if m and not m["vir"] else set()
    for l, m in credits:
        if any(0 <= l.day - day <= 60 for day in spent[_cents(l)]):
            continue
        rejected, others = m["word"] == "rejet", l.text[m.start("name") + len(m["word"]):]
        if any(r.search(others) for r in (NOT_TURNOVER, MAYBE_TURNOVER, SENT_BACK, _BACK)) or not rejected and m["vir"]:
            continue
        company = m["word"] not in {*written, "cotisation", "echeance"} and _A_COMPANY.match(m["name"]) and (rejected or INVOICE_NAMED.search(l.text) or not re.search(r"\d", l.text))
        if any(re.match(re.escape(c) + r"(?!\w)", m["name"]) for c in clients) or company and (m["vir"] or not rejected):
            found[id(l)] = ""
        elif rejected and (company or m["vir"] and set(_words(others)) - _WHY):
            found[id(l)] = "label?"
    return found


def _bounced(bank_lines: list[Movement], aside: dict, year: int) -> list[tuple]:
    """[(a deposit, the debit that takes it back)]: a cheque, or a direct debit of the user on a client, that the bank refused within 60 days, to the cent. It
    never was a receipt. The same number first, else the last deposit before the debit."""
    pairs, put, kinds = [], defaultdict(list), [re.compile(r"\b(?:cheques?|chq)\b"), re.compile(r"\b(?:prlv|prelevements?)\b")]
    kind = lambda l: next((k for k, r in enumerate(kinds) if r.search(l.text)), None)
    back = [l for l in bank_lines if l.amount < 0 and l.date[:4] == str(year) and (BOUNCED.search(l.text) or "sans provision" in l.text) and not _FEE_OF_A_REFUSAL.search(l.text)]
    for l in bank_lines if back else ():
        if l.amount > 0 and l.date[:4] == str(year) and not aside.get(id(l)) and kind(l) is not None and not PAID_AGAIN.search(l.text):
            put[_cents(l)].append(l)
    for l in back:
        here = [c for c in put[-_cents(l)] if 0 <= l.day - c.day <= 60 and kind(c) == kind(l)]
        if here:
            figures = set(re.findall(r"\d{3,}", l.text))
            pairs.append((max(here, key=lambda c: (bool(figures & set(re.findall(r"\d{3,}", c.text))), c.day)), l))
            put[-_cents(l)] = [c for c in put[-_cents(l)] if c is not pairs[-1][0]]
    return pairs


def _names_the_pile(invoices: list[Invoice], names: list[str]):
    """A test for the labels that name a client of the pile in full, whatever its legal form, or an invoice number that cannot be a date. The name
    of the user, or a part of it, names nobody else."""
    mine = {w for n in names for w in _words(n)}
    clients = defaultdict(list)                  # by one of their words: a pile may hold hundreds
    for c in {frozenset(_words(i.client)) - _NOT_MICRO for i in invoices}:
        if c - COMPANY_WORDS - mine or not c - COMPANY_WORDS and c - mine:
            clients[max(c, key=lambda w: (len(w), w))].append(c)
    numbers = sorted({_fold(i.number.strip()) for i in invoices if i.number.strip() and not _like_a_date(i.number)})
    number = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, numbers)) + r")(?![\w-])") if numbers else None

    def test(text: str) -> bool:
        words = set(_words(text))
        return any(c <= words for w in words if w in clients for c in clients[w]) or bool(number and number.search(text))
    return test


def _like_a_date(number: str) -> bool:
    """« 12 », « 03/2026 », « 202603 » and « 2026-03 » number invoices, and date a payslip as well."""
    return bool(re.fullmatch(r"\W*(?:\d{1,5}|\d{1,2}[ /.-]\d{2,4}|\d{4}[ /.-]\d{1,2}|20\d\d(?:0[1-9]|1[0-2])|(?:0[1-9]|1[0-2])20\d\d)\W*", number))


_BODY = re.compile(rf"\b(?:{_BODIES}|cpam|ameli|amazon)\b|{_IN_FULL.pattern}")
_BACK = re.compile(rf"\b(?:{_REFUND}|remb\w*|degrevement|restitution|trop[ -]percu)\b")
_PAID = re.compile(rf"\b(?:{_PAY_SLIP}|solde (?:de )?tout (?:compte|cpte)|salaires?|paie|paye|remuneration|sal(?={_PERIOD_OF_PAY}))\b")
_SAVED = re.compile(rf"\b(?:livret|epargne|ldds?|pel|cel|lep|(?:depuis|vers) mon|interne|pocket|{_POCKET}|comptes? (?:a compte|joint|perso\w*|courant|pro))\b")
_LENT = re.compile(rf"\b(?:{_LOAN}|{_LENDS})\b")


# The bodies that pay an allowance or a refund to nearly everybody, and the work that each of them pays for.
_HELPS = [(re.compile(rf"\b(?:{body})\b"), re.compile(rf"\b(?:{work})")) for body, work in (
    (r"cpam|ameli|msa|mgen|(?:[^\W\d_]+ ){0,2}mutuelle", r"infirmi|osteo|kine|orthophon|orthopt|orthes|\w*prothes(?!\w* ongul)|\w*psy|sage\W?femme|medec|(?:materiel|cabinet) medical|(?:profession\w*|centre|maison) (?:de )?(?:la )?sante|dentiste|podo|pedicure|dietet|nutrition|ergotherap|\w*therap|optic|pharmac|ambulanc|taxi|vtc|transports? (?:sanitaire|medical|de (?:personne|malade|patient))|aide a domicile"),
    ("caf|msa", r"enfan|creche|parent|matern|periscol|famil|mediat|social|jeun|animat|formation|formateur|formatrice"),
    ("france ?travail|pole emploi", r"ressources humaines|rh\b|\w+ professionnelle|vae\b|formation|formateur|formatrice|coach|bilan|insertion|emploi|recrut|carriere|auto\W?ecole"))]
# What replaces lost income has rules of its own, and what a body buys says so. An aid that is not in _AID pays a provider.
_NOT_JUST_HELP = re.compile(rf"\b(?:aides?|ij(?:ss)?|indemni\w*|journalieres?|maternite|paternite|arret|{_PAYS_FOR_WORK}|formations?|ateliers?|animations?|prestations? de service|honoraires?|fact(?:ure)?s?|devis|mandat)\b")


# What says the regime of the user, and not what they do.
_ONLY_A_REGIME = frozenset("""activite activites profession professions liberal liberale liberales prestation prestations service services bic bnc micro auto entreprise entreprises entrepreneur entrepreneuse
individuel individuelle independant independante freelance commerciale commerciales artisanale artisanales diverses divers""".split())
# Money that somebody had paid as a person: care, an insurance, the guarantee of a flat.
_OWN_COSTS = re.compile(rf"\b(?:(?:{_REFUND}|remb\w*|restit\w*|trop[ -]percu)\W+(?:(?:de|du|des|d|sur|frais)\W+)*(?:(?P<care>soins|sante)|cotisations?|depot (?:de )?garantie|caution)|(?P<paid>soins|sante) (?:{_REFUND}|remb\w*))\b")
# Who sells to every home. « EDF REMBOURSEMENT FRAIS DE MISSION » is a client.
_EVERY_HOME = re.compile(r"\b(?:edf|engie|total ?energies|veolia|suez|saur|sfr|orange|free|bouygues telecom|sosh|sncf|ouigo|trainline|eurostar|flixbus|air france|tap air|easyjet|ryanair|transavia|vueling)\b(?!.*\b(?:frais|missions?|deplacements?)\b)")
_CARE = re.compile(r"\bmutuelle\b.*\b(?:soins|dentaires?|optique|lunettes|hospitalisation|pharmacie)\b")
CARE_PAID_BACK = 500          # what a health insurance pays a person back in a year without saying why: beyond, it may be paying for patients


def _purchases_given_back(bank_lines: list[Movement], in_pile) -> list[tuple[Movement, Movement]]:
    """[(credit, purchase)]: « MOBIPARTS LYON AVOIR RETOUR ECRAN » gives back a part of what « CB MOBIPARTS LYON » had taken in the year before. Not what somebody of the pile or the tax office gives back, nor a transfer that the user made."""
    refunds = [(l, m) for l in bank_lines if l.amount > 0 and (m := re.search(rf"{_BACK.pattern}|\brembt\b", l.text)) and not re.search(r"\b(?:frais|missions?|deplacements?)\b", l.text) and not re.search(rf"\b(?:{_BODIES})\b", l.text) and not in_pile(l.text)]
    bought = [(l, set(_words(l.text))) for l in bank_lines if l.amount < 0 and not re.search(r"\bvir\w*\b", l.text)] if refunds else []
    said = _TRANSFER_WORDS | _PLAIN | _PERIOD | BANK_WORDS
    found = []
    for l, m in refunds:
        shop = [w for w in _words(l.text[:m.start()]) if w not in said] or [w for w in _words(l.text[m.end():]) if w not in said]
        paid = next((p for p, words in bought if 0 <= l.day - p.day <= 366 and -p.amount >= l.amount - 0.005 and shop and set(shop[:2]) <= words), None)
        found += [(l, paid)] if paid else []
    return found


def _pays_a_person(invoices: list[Document], activity: str, credits: list[Movement]):
    """A test for the labels of a public body or a « mutuelle » that can only be paying the user as a person: their header says what the user does, this
    body pays nobody for that, and no invoice of the pile is addressed to it. Whoever gives back what a person pays (_OWN_COSTS, _EVERY_HOME) is one of them. `credits`: those left in doubt."""
    does = " | ".join(_fold(t) for t in {activity, *(d.issuer.activity or "" for d in invoices)})
    clients = {w for d in invoices for w in _words(d.invoice.client)}
    bodies = [(body, work.search(does)) for body, work in _HELPS]
    insured = sum(l.amount for l in credits if _INSURANCE.search(l.text) and not _OWN_COSTS.search(l.text))

    def helps(wording: str) -> bool:
        costs = _OWN_COSTS.search(wording)
        if _NOT_JUST_HELP.search(wording.replace(costs.group(), " ") if costs else wording):
            return False
        if costs and not _CIVIL.search(wording) and not set(_words(wording[:costs.start()])) & clients - COMPANY_WORDS:
            return not ((costs["care"] or costs["paid"]) and bodies[0][1])
        home = _BACK.search(wording) and not _CIVIL.search(wording) and _EVERY_HOME.search(wording)
        if home and not set(_words(_BACK.sub(" ", wording[:home.start()]))) - _TRANSFER_WORDS and not set(_words(home.group())) & clients:
            return True
        found = [(m, works) for body, works in bodies if (m := body.search(wording))]
        return (bool(found) and not (insured > CARE_PAID_BACK and _INSURANCE.search(wording) and not costs)
                and not any(works or _words(m.group())[-1] in clients or set(_words(wording[:m.start()])) - _PLAIN - _OFFICE - _TRANSFER_WORDS - {"part"} for m, works in found))      # « SOPHIE DELMAS DOSSIER CAF »: somebody pays for help
    return lambda text: bool(set(_words(does)) - _ONLY_A_REGIME) and all(map(helps, text.split(" | ")))


# What is nobody's turnover: its name in the sentence that says so, its words, and the trades that live from exactly that (« ^$ »: a trade that nobody names may be one of them).
_DEPOSIT = r"(?:(?<!sans )(?<!hors )(?<!sans la )cautions?|depots? (?:de )?garantie|garantie locative|(?:restitution|retour|remb\w*) (?:du )?dg)"
_VEHICLES = r"(?:clio|twingo|megane|scenic|kangoo|golf|polo|fiesta|punto|panda|yaris|corsa|peugeot|renault|citroen|dacia|opel|voiture|auto|vehicule|moto|scooter|mobylette|remorque|caravane|camping\W?car|velos?|trottinette|bateau|utilitaire|fourgon|camionnette)"
_FURNITURE = (r"(?:canapes?|buffet|armoire|commode|lits?|matelas|tables?|chaises?|meubles?|frigo\w*|refrigerateur|congelateur|lave\W?(?:linge|vaisselle)|machine a laver|cuisiniere|televiseur|television|tele|tv|ordinateur|pc|macbook|iphone|telephone|smartphone|console|"
              r"playstation|nintendo|poussette|siege auto|berceau|tondeuse)")
_FOR_SALE = r"(?:achats?|ventes?|vendue?s?|cession|rachat|leboncoin|le bon coin|lbc|occasion|occaz)"
_ADVERT = re.compile(r"\b(?:vendue?s?|leboncoin|le bon coin|lbc|occasion|occaz)\b")
_WITH_A_PLATE = re.compile(rf"\b(?:achats?|ventes?|vendue?s?|cession|rachat)\b.{{0,20}}\b(?:{_VEHICLES}|camion|van|minibus|quad|voiturette|tracteur)\b.{{0,30}}\b(?:[a-z]{{2}}[ -]?\d{{3}}[ -]?[a-z]{{2}}|\d{{1,4}} ?[a-z]{{2,3}} ?\d[\da-b])\b")
_SOLD_THINGS = lambda thing: rf"{_FOR_SALE}\W+(?:(?:d|de|du|des|l|la|le|les|un|une|[mts]a|[mts]on|[mts]es|votre|vos|\d\d?)\W+)*{thing}|{thing}\b(?:(?!\b{thing}).){{0,20}}{_ADVERT.pattern}"      # not « ACHAT HOUSSE CANAPE »
_CHILD = r"(?:colo\w*|ortho\w*|cantine|garde|ecole|scolarite|creche|centre aere|permis|activites?)"
_REPAIRS = r"\b(?:vitr|pare\W?brise|plomb|carross|garag|mecani|couvr|macon|parquet|carrel|electric|serrur|menuis|repar|depann|renov|peint\w* (?:en )?(?:batiment|interieur)|batiment|nettoy|plaqu|platr|toutes mains|piscin|expert|assur|sinistre)"
_MAKERS = r"\b(?:repar|depann|informatique|meuble|menuis|ebenist|tapiss|ferronn|metalli|soud|maroquin|sellier|cordonn|coutur|bijou|joaill|horlog|ceram|poter|sculpt|artiste|plastici|peintre(?! en)|illustrat|encadre|reli(?:eur|ure))"          # they sell a thing they made, or put right
_NOT_INCOME = [(said, re.compile(rf"\b(?:{words})\b"), re.compile(trades)) for said, words, trades in (
    ("caution", _DEPOSIT, r"(?!)"),
    ("prime de votre banque", rf"{_BANK.pattern}.{{0,20}}\b(?:prime|offre|bonus) (?:de )?(?:bienvenue|parrainage)", r"(?!)"),
    ("héritage ou donation", r"succession|heritage|soulte|donation", r"\b(?:genealog|notari|succession|patrimoine|heritage|debarras)"),
    ("pension", r"(?:pensions?|retraites?) (?:de )?(?:l.?etat|civile|militaire|retraite|reversion|(?:d.?)?invalidite|alim\w*|complementaire|(?:(?:des|les|pour|de mes|d) )*enfants?)|cnracl|ircantec|contribution (?:a l.?)?(?:education|entretien|enfants?)", r"\bretraite"),
    ("pension", rf"pension|(?:moitie|1/2|part) (?:(?:de|du|la|des|d) )*{_CHILD}|garde alternee", r"\b(?:anima|chien|chat|cheva|equi|ecurie|canin|felin|pet\b|veterin|enfan|scolaire|creche|periscol|orthodont)|pension|^$"),
    ("vente d'un bien personnel", _SOLD_THINGS(_VEHICLES), r"\b(?:achats?|ventes?|negoce|revente|commerce|depot).{0,30}\b(?:auto|vehicul|voiture|moto|cycle|velo|scooter|bateau)|\b(?:repar\w*|atelier).{0,20}\b(?:velo|cycle)|\b(?:occasion|marchandises)|^$"),
    ("vente d'un bien personnel", rf"{_SOLD_THINGS('(?:terrain|parcelle)')}|acquisition (?:(?:d.?|du |de la )?)(?:terrain|parcelle)", r"immobil|terrain|terrass|geometr|foncier|lotiss|paysag|jardin|agricol|born|topograph|architect|drone|photo|diagnost|\b(?:occasion|marchandises)|^$"),
    ("vente d'un objet personnel", _SOLD_THINGS(_FURNITURE), r"\b(?:(?:decorat|architect)\w* d.?interieur|jardin|paysag|brocant|antiqu|occasion|seconde main|vide|debarras|depot\W?vente|meuble|mobilier|menuis|ebenist|tapiss|ferronn|metalli|electromenager|smartphone|telephon|reconditionn|informatique|puericult|marchandises)|^$"))]
_LEFT = re.compile(rf"\b{_DEPOSIT}\b")
_JOINED = r"(?:\+|\bet\b|\bplus\b|\bavec\b|&|\bcompris\w*|\binclu\w*)"


_A_VEHICLE = "vente d'un véhicule"


def _work_on_things(does: str, work: set[str]) -> set[str]:
    """What a craftsman does on a thing that somebody bought second-hand, « REVISION VELO OCCASION », and what a maker says of a thing that he sells, « BUFFET RESTAURE »."""
    return work - {"commande", "site"} | (_IS_WORK | {"controle", "transport"} if _CRAFTS.search(does) else set()) | ({"restaure", "restauree", "reconditionne", "reconditionnee", "original", "originale", "mesure", "main"} if re.search(_MAKERS, does) else set())


def _not_income(does: str, work: set[str], in_pile, goods: bool):
    """A test for the wordings that say what the money is, and that it is nobody's turnover: "caution", or "". Not when the user, who `does` that, may live from it, nor when what names
    an invoice, the work or a client of the pile may be paying for it; but a client also leaves a deposit, and pays the pension of a child. Who sells `goods` may sell a table."""
    def test(text: str) -> str:
        if not INVOICE_NAMED.search(text) and not in_pile(text):
            if _WITH_A_PLATE.search(text) and not re.search(r"\b(?:achats?|ventes?|negoce|revente|commerce)\b.{0,30}\b(?:auto|vehicul|voiture|moto|camion|utilitaire|occasion)", does):
                return _A_VEHICLE                # who lets vans sells one of them
        for said, words, trades in _NOT_INCOME if not INVOICE_NAMED.search(text) else ():
            if not (m := words.search(text)) or trades.search(does) or goods and "objet" in said and not _ADVERT.search(text):
                continue
            before, rest = set(_words(text[:m.start()])) - _TRANSFER_WORDS - _PERIOD, text[:m.start()] + " " + text[m.end():]
            if m.group() == "pension" and (not before or before & (COMPANY_WORDS | _NOT_MICRO)) or "héritage" in said and set(_words(text)) & (_NOT_MICRO | {"ass", "asso", "association"}) - {"scp"}:
                continue                         # « PENSION LES GLYCINES », « HERITAGE CONSEIL SARL »
            if said == "caution" and _BACK.search(text) and in_pile(text):
                continue                         # a client gives something back
            if {_one(w) for w in _words(rest)} & (work - {"enfant", "ecole"} if said == "pension" else _work_on_things(does, work) if said.startswith("vente") else work) and (said != "caution" or re.search(_JOINED, rest)) or said not in ("caution", "pension") and in_pile(text):
                continue
            return said
        return ""
    return test


# Money of the lists of vocabulary.BODIES that pays for no work: its name in the sentence, the trades that may live from it, whether that holds for the words of the motive too (else
# for the payer alone: an aid of the CAF is an aid for a childminder as well), and what a payer that says nothing more proves.
_SENT = {
    "benefits": ("une aide ou une allocation", r"enfan|creche|parent|matern|periscol|famil|mediat|social|jeun|animat|format|aide a domicile|artist|auteur|ecriv", False, "asked"),
    "renovation_aid": ("une prime de rénovation", r"renov|isol|chauff|fenetr|menuis|photovolt|solaire|couvr|plomb|electric|climatis|pompe|batiment|macon|\bpoeles?\b|rampe|douche|borne", True, ""),
    "work": ("un salaire, une prime ou un avantage d'employeur", r"ressources humaines|\brh\b|recrut|format|coach|bilan|insertion|emploi|carriere|auto\W?ecole", False, "asked"),
    "health": ("un remboursement de santé ou une indemnité d'arrêt", rf"{_HEALTH.pattern}|assuranc|prevoyance|mutuelle", False, "care"),
    "retirement": ("une pension", r"format|yoga|bien\W?etre|sophro|animat|senior", False, "asked"),
    "insurance": ("une indemnité ou un remboursement d'assurance", rf"{_REPAIRS}|courti|taxi|veterin|\bmarchandises", True, ""),
    "tax": ("un impôt ou une cotisation rendus", r"(?!)", False, ""),
    "investments": ("un placement", r"patrimoine|courti|financ|bourse|invest", True, "asked"),
    "crypto": ("une vente de crypto-actifs", r"crypto|web3|blockchain|bitcoin|\bnft", True, "sure"),
    "own_money": ("votre propre argent", r"(?!)", False, ""),
    "loans": ("un prêt", r"format|consult|conseil|accompagn|courti|financ|vente|commerce|negoce|renov|couvr|chauff|plomb|menuis|cuisin|isol|photovolt|solaire|electric|macon|piscin", True, "asked"),
    "shops_giving_back": ("le remboursement d'un achat", r"(?!)", False, ""),
    "justice_and_notary": ("un héritage, la vente d'un bien ou une décision de justice", r"notari|genealog|traduc|interpret|diagnost|juri|avocat|expert|immobil|succession|patrimoine|heritage|courti|apport\w* d.?affaires?|geometr|formalit|debarras", True, ""),
    "games": ("un gain de jeu", r"tabac|presse|jeux|anima|music|magi|spectacl|artist|\bdj\b", True, "sure"),
    "private_buyers": ("la vente d'un objet personnel", r"repar|telephon|garag|mecani|brocant|antiqu|install|ferraill|debarras|informatique", True, "sure"),
    "own_training": ("le remboursement de votre propre formation", r"format|enseign|pedagog|cours\b", True, "sure"),
    "shared_costs": ("des frais partagés", r"(?!)", True, "sure")}
# What a notary pays the seller of a house or of land: « VENTE MONTCHARMONT/ADELINE SOLDE PRIX », with the names of the two sides.
_OF_A_DEED = re.compile(r"\b(?:ventes?|vte|prix|compromis|promesse|vendeurs?|acquereurs?|acquisition|achat|biens?|immeubles?|immo\w*|maisons?|pavillons?|villas?|appart\w*|appt|terrains?|parcelles?|bois|garages?|parking|"
                        r"partages?|parts?|cessions?|sequestres?|heritiers?|actif|deblocage|consignation)\b")
_TWO_SIDES = re.compile(r"\b([a-z]{3,})\s?/\s?([a-z]{3,})\b")
_ON_A_SITE = re.compile(r"\b(?:travaux|ravalement|facades?|toitures?|renov\w*|isolation|terrasses?|charpente|salle de bains?|sdb|acompte|situation \d+)\b")
_AN_ORDER = re.compile(r"\b(?:sous\W?traitance|missions?|interventions?|commandes?|commissions?|livraisons?)\b")
_FOR_CARE = re.compile(r"\b(?:sante|prevoyance)\b")
# « les subventions reçues constituent des recettes professionnelles imposables au titre de l'année de leur encaissement »: BOI-BNC-BASE-20-20, II-A § 110 (19/08/2026), for the liberal trades only.
# For a trade or a craft, BOI-BIC-DECLA-10-10-20, I § 1, only says that they are not in the turnover compared with the limits of the regimes; it says nothing of the turnover that is taxed.
# That is why Impia leaves them apart and asks. Never what replaces a wage or helps a household.
_A_GRANT = re.compile(r"\bsubv\w*|\baides? (?:(?:a|au|aux|de|du|d|l|la|le)\W+)*(?:creation|installation|demarrage|lancement|reprise|projets?|developpement)\b")
_GRANTED_BY = re.compile(r"\b(?:chambre (?:regionale |departementale )?(?:de|des) (?:metiers?|commerce)|conseil (?:regional|general|departemental)|etat|regions?|regionale?|departement\w*|metropole|drac|communes?|communaute|agglo\w*|ville|mairie|agefiph|bpifrance|bpi|cnl|centre national|ministere|prefecture|drfip|ddfip|cma|cci|feder|fse|ademe)\b")
# « AIDE METIERS D ART », « PRIME ARTISANS »: the name of a trade after the aid says who may have it, not what was sold. A town that orders, or that says how many, buys.
_AID_TO_A_TRADE = r"\b(?:aides?|primes?|dispositifs?|soutiens?|bourses?|concours|dotations?|fonds)\b(?:\W+(?:a|au|aux|de|des|du|d|l|la|le|les|pour|regionale?s?|departementale?s?|economique)\b)*\W+(?:metiers?|artis\w+|createurs?|creatrices?|commerc\w+|entrepr\w+|independant\w*|\w+istes?|(?!ecoliers|collegiens|particuliers|mineurs|majeurs|joueurs|visiteurs)\w{{3,}}(?:iers|iens|eurs)|{})\b"
_BUYS = re.compile(r"\b(?:commandes?|bdc|achats?|fournitures?|livraisons?|locations?|prestations?|interventions?|ateliers?|animations?|stages?|spectacles?)\b|(?<![\d/.-])\b(?!20\d\d\b)\d{1,3} ?(?:x ?)?(?!aides|primes|bourses|metiers|artis|mois)[a-z]{3,}s\b")
_A_TOWN = re.compile(r"\b(?:communes?|communaute|agglo\w*|ville|mairie|metropole)\b")
_FOR_A_HOUSEHOLD = re.compile(r"\b(?:arce|are|aref|rsa|apl|allocations?|alloc|france travail|pole emploi|caf|cpam|msa|crous|bourses?|logement|loyer|mobilite|velos?|vehicules?|conversion|permis|scolaires?|scolarite|etudes|cantine|energie|energetique|"
                              r"renov\w*|habitat|isolation|chauffage|enfants?|garde|famille|handicap|prets?|avances?|remboursables?|apprenti\w*|embauche|salaires?)\b")
A_FORTUNE = 3000               # from here, money that nothing explains and that dwarfs the rest of the year is no ordinary price
_STAYS_ASKED = ("benefits", "work", "health", "retirement", "tax", "own_money", "loans", "shops_giving_back", "private_buyers")        # when _set_aside leaves such a wording out with a question
# What clients write as well, or a part of a name: it proves something next to a payer of its list, or to another word of it.
_NEEDS_A_PAYER = re.compile(r"accidents?|intemperies|secheresse|incendie|grele|indem\w*|indeminite|idemnite|resiliation\w*|prorata|vetuste|obseques|compensations?|dommages?|succ|decomptes?|gains?|prize|poker|casinos|lotos?|lotto|bingo|tombolas?|jeux? concours|"
                            r"paie|paye|regul\w*|solde vente|prix de vente|vente bien|produit (?:de )?(?:la )?vente|acte de vente|actif net|solde de provision|provision sur frais|victimes?|transactionnel|.{1,3}|i j")
# Words of the work that an aid, a care or a wage is printed with too, or that name a broker, « COURTAGE BOURSIVA », or a notary, « ETUDE GOBERT ».
_OF_AN_AID_TOO = re.compile(r"prest\w*|dossiers?|doss|lots?|actes?|soins?|formations?|stages?|missions?|forfaits?|suivi|accompagn\w*|courtage|etude|vacations?|tp|am[oc]|pec|p e c|prises? en charge|cours|commissions?|bilans?|evaluations?|travaux|bordereaux?|exercice|exer|budget|siret")
_ACTS = re.compile(r"tiers ?pa\w+|trs payant|tp[gi]?|am[oc]|part (?:obligatoire|complementaire|r[oc])|noemie|lots?|teletrans\w*|fses?|actes?|(?:paiement |flux |prestations? )?ps|rosp|mon ?soutien ?psy|soutien psy|transports? .*|vsl")
_ADVANCE = re.compile(r"(?:urssaf )?(?:avances? imm?ed\w+.*|aici)|urssaf (?:ai|sap|services? a la personne)")
_CLUBS = frozenset("ass asso association associations club amicale comite cooperative".split())
_DU_LOT = re.compile(r"\b(cpam|msa|caf|d[dr]fip|urssaf|departement|prefecture) (?:du lot(?: et garonne)?|(?:de )?lot et garonne)\b")          # the department, and no lot of acts
_TWO_ACCOUNTS = re.compile(r"entre comptes|own account|equilibrage\b.* comptes?")
_OWN_CARD = frozenset("apple google samsung pay carte by".split())


def _from_a_body(lines: list[Movement], aside: dict, trades: str, theirs: vocabulary.Words, goods: bool, in_pile, to_me, mine: set[str], owed, person) -> dict:
    """What institutions, firms and one's own accounts send, {id(credit): ("sale", "")} when the wording says what it pays for, or ("sure" or "asked", what it is) when it is no price of work.
    `trades`: what the user does, "" when nothing says it, `theirs`: what the clients of it write. Without a trade the health insurance may be paying for care, and a word that some trade sells needs its payer next to it.
    Not for what a person pays, nor for a client or an invoice of the pile, nor for the price that a client owes (`owed`) when the payer names them: « NOTAIRES SUCC POUPARD »."""
    theirs = theirs if trades else vocabulary.of_category("")

    def test(text: str, asked: bool, family: bool, large: bool) -> tuple[str, str]:          # `asked`: _set_aside leaves it out already, with a question; `family`: it names the user; `large`: far above the other credits
        text = _DU_LOT.sub(r"\1", text)
        found = vocabulary.bodies(text)
        if not found or VOUCHERS.search(text) or (titled := _CIVIL.search(text)) and not set(_words(text[:titled.start()])) - _TRANSFER_WORDS:
            return "", ""
        said = lambda k, side: found.get(k, ([], []))[side]
        for_work = said("body_pays_work", 1) + said("public_payer", 1)
        work, acts = [w for w in for_work if not _OF_AN_AID_TOO.fullmatch(w)], said("health", 0) and any(map(_ACTS.fullmatch, for_work))
        sells = theirs.found(text)
        back = _BACK.search(text) or any(said(k, 1) for k in ("benefits", "work", "health", "retirement", "tax", "shops_giving_back"))
        treasury = _TREASURY.search(text)
        treasury = treasury and not _TO_A_PERSON.search(text) and (work or len(said("public_payer", 0)) > (treasury.group() != "dgfip") or any(not _OF_AN_AID_TOO.fullmatch(w) for w in sells))
        if not back and (treasury or any(map(_ADVANCE.fullmatch, work)) or acts and (not trades or _HELPS[0][1].search(trades)) or said("work", 0) and work):
            return "sale" if work or acts else "sale?", ""
        if INVOICE_NAMED.search(text) or work or acts or in_pile(text):
            return "", ""
        printed = {w for sides in found.values() for x in (*sides[0], *sides[1]) for w in x.split()}
        named = trades and [w for w in sells if not _OF_AN_AID_TOO.fullmatch(w) and not set(w.split()) & printed]          # « ASSUREUR DU PORT FLYER ASSURANCE VIE »
        flat = " ".join(re.findall(r"[^\W_]+", text))
        if said("insurance", 0) and not said("insurance", 1) and "health" not in found and _FOR_CARE.search(flat):
            found["health"] = said("insurance", 0), []          # « AXA FRANCE IARD SANTE »
        for k, (what, trades_of, words_too, alone) in _SENT.items():
            if k not in found and not (k in ("benefits", "work") and "public_payer" in found):
                continue
            own, why, lives = said(k, 0) + (said("public_payer", 0) if k in ("benefits", "work") else []), said(k, 1), re.search(trades_of, trades)
            by_name = k in ("shops_giving_back", "shared_costs") or k == "justice_and_notary" and own          # a shop, a notary: what they are called decides
            if not (own or why) or asked and k in _STAYS_ASKED or lives and words_too and not (k == "justice_and_notary" and family) or k == "private_buyers" and goods or named and not by_name:
                continue
            if k == "own_money" and any(map(_TWO_ACCOUNTS.match, why)):
                return "sure", what
            before = set(_words(flat[:min(flat.find(w) for w in own + why)])) - _TRANSFER_WORDS - _PLAIN - _OFFICE - mine - printed
            if k != "work" and not by_name and before & (COMPANY_WORDS | _NOT_MICRO | _CLUBS | {"dossier", "aide", "cours"}):
                continue                         # « SOPHIE DELMAS DOSSIER RETRAITE CNAV »: somebody pays for help
            if k == "retirement" and not own and person(text):
                continue                         # « COLETTE BAJARD - RETRAITE JURA »: a week of yoga
            if k == "retirement" and not own and not before and set(_words(flat[flat.find(why[0]) + len(why[0]):])) - _PLAIN - _PERIOD - mine:
                continue                         # « PENSION LES GLYCINES » is called so
            if k == "own_money" and set(_words(text)) - {x for w in why for x in w.split()} - _WHY - _TRANSFER_WORDS - _PLATFORM_NAMES - LEGAL_FORMS - mine - _OWN_CARD:
                continue                         # somebody is named, who pays
            # « DEPART RETRAITE » is a buffet; « PRIME ENERGIE », from who pays it, is no session of « energie »
            sold = {w for w in why if any(set(w.split()) <= set(x.split()) for x in sells) or trades and not own and w in theirs}
            why = set(why) - (sold if trades and not (k == "justice_and_notary" and family) else set())
            weak = {w for w in why if _NEEDS_A_PAYER.fullmatch(w) or w in sold}
            if why - weak or weak and not asked and (own or len(weak) > 1):
                unsure = k in ("work", "shops_giving_back") and not own or any(w.startswith("subv") for w in why) or not trades and (why == weak or k in ("insurance", "loans", "justice_and_notary", "private_buyers"))
                return "asked" if unsure else "sure", what
            if k == "justice_and_notary" and own and (large and not trades or not any(not _OF_AN_AID_TOO.fullmatch(w) and not set(w.split()) & printed and not _OF_A_DEED.search(w) for w in sells)) and (
                    large or _OF_A_DEED.search(text) or any(not {*m.groups()} & (_PLAIN | _TRANSFER_WORDS) for m in _TWO_SIDES.finditer(text))):
                return "asked", what             # a house was sold, unless the notary owes a price for work
            if said(k, 0) and alone and not lives and not before and (not any(not set(w.split()) & printed for w in sells) if trades and k != "shared_costs" else k not in ("private_buyers", "health")):
                other = {w for w in _words(text) if len(w) > 2} - printed - _TRANSFER_WORDS - _PLAIN - LEGAL_FORMS - mine          # « KRAKEN STUDIO » is another firm, perhaps
                if k == "health" and other - (set() if said("insurance", 1) else _OFFICE | {"prevoyance", "complementaire", "iard", "france", "frais", "soins"}) and not re.search(r"\bmutuelle d(?:u|es?|e la)?\b", flat):
                    continue                     # « AESIO STUDIO » is a client, « MUTUELLE DU PHARE » an insurance
                return "asked" if other and k not in ("shared_costs", "health") or not trades and k not in ("crypto", "games", "shared_costs") else alone, what
        return "", ""
    found, months, care = {}, defaultdict(set), 0
    first, second = (sorted((l.amount for l in lines if l.amount > 0), reverse=True) + [0, 0])[:2]
    for l in lines:
        if l.amount > 0 and aside[id(l)] in ("", "label?"):
            how, what = test(to_me.sub(" ", l.text), aside[id(l)] == "label?", bool(mine & set(_words(l.text))),
                             l.amount >= A_FORTUNE and l.amount > 3 * (second if l.amount == first else first))
            if how and (how.startswith("sale") or aside[id(l)] or not owed(l)):
                who = frozenset(_words(l.text)) - _PERIOD
                found[id(l)] = l, how, what, who
                months[how, who].add(l.date[:7])
                care += l.amount if how == "care" else 0
    # « DRFIP ACADEMIE DE NICE » pays an invoice once, and a teacher every month: then it keeps its question. « HARMONIE MUTUELLE » gives care back, up to a sum, and buys at a round price.
    doubt = lambda l, how, who: how == "sale?" and len(months[how, who]) > 2 or how == "care" and (care > CARE_PAID_BACK or l.amount >= 100 and l.amount % 1 == 0)
    return {k: ({"sale?": "sale", "care": "sure"}.get(how, how), what) for k, (l, how, what, who) in found.items() if not doubt(l, how, who)}


def _beside(bank_lines: list[Movement], invoices: list[Invoice], work: set[str]) -> list[tuple[Movement, str]]:
    """[(a credit, "caution" or "loyer")]: what somebody pays with the price and that is no turnover. The label says how much, « LOCATION 210 + CAUTION 300 », or the invoice,
    « caution de 200 EUR en plus », or the transfer that gives it back, or the rent that the same person pays the other months. The credit keeps the rest, and Movement.beside the other part."""
    credits = [l for l in bank_lines if l.amount > 0]
    words = rf"\b(?P<what>{_DEPOSIT}{'' if 'loyer' in work else '|loyers?'})\b"
    figure = r"(?<![\d,.])(?!20\d\d\b)(?P<sum>\d{1,3}(?: \d{3})+|\d+)(?P<cents>[.,]\d\d)?(?![\d/.,-])"
    worth = lambda m: float(m["sum"].replace(" ", "") + (m["cents"] or "").replace(",", "."))
    who, rents, found = lambda l: frozenset(_whole_names(l.text)[:2]), defaultdict(Counter), []
    for l in credits:
        if "loyer" in l.text and not re.search(_JOINED, l.text):
            rents[who(l)][l.amount] += 1
    back = [(set(_words(_LEFT.sub(" ", l.text))) - _TRANSFER_WORDS, l) for l in bank_lines if l.amount < 0 and _LEFT.search(l.text)]
    told = [(i, _expected_ttc(i) + worth(m), worth(m)) for i in invoices for x in i.lines if (m := re.search(rf"{words}\W*(?:de )?{figure}(?!.*\b(?:cheques?|empreinte|especes)\b)", _fold(x.label)))]
    for l in credits:
        m = re.search(words, l.text)
        what, part = "loyer" if m and "loyer" in m["what"] else "caution", 0.0
        if m and (said := re.search(rf"{words}\W*(?:de )?{figure}", l.text)):
            part = worth(said)
        elif what == "loyer" and re.search(_JOINED, l.text) and rents[who(l)] and (INVOICE_NAMED.search(l.text) or set(_whole_names(l.text)[2:]) - _PERIOD - {"loyer", "charges"}):
            part = rents[who(l)].most_common(1)[0][0]
        else:
            part = next((part for i, whole, part in told if abs(l.amount - whole) < 0.005 and _client_in(i.client, l.text)), 0.0)
            if m and not part and what == "caution":
                part = next((-b.amount for words_of, b in back if b.day >= l.day and len(words_of & set(_words(l.text))) > 1), 0.0)
        if 0 < part < l.amount - 1:
            l.amount, l.beside, l.text = round(l.amount - part, 2), part, re.sub(words, " ", l.text)
            found.append((l, what))
    return found


# What a label set aside may be: in the list of the récapitulatif, and in the sentence that asks about it.
_KINDS = {"pay": ("salaire ou paie", ["un salaire"]), "back": ("remboursement ou paiement annulé", ["un remboursement personnel"]),
          "lent": ("prêt ou crédit", ["un prêt"]),
          "saved": ("virement de votre épargne ou d'un autre de vos comptes", ["votre épargne"]), "": ("argent personnel ou versé par un organisme", ["une allocation", "un remboursement personnel"])}


def _kind(text: str) -> str:
    """Which of the lists of words of _set_aside a label belongs to."""
    return "back" if SENT_BACK.search(text) or _BACK.search(text) else "saved" if _SAVED.search(text) else "lent" if _LENT.search(text) else "pay" if _PAID.search(text) else ""


def _label_says(text: str, sure: bool) -> str:
    """The reason of a "label" or "label?" of _set_aside, in words."""
    kind = _kind(text)
    return f"{_KINDS['' if sure and kind == 'pay' else kind][0]}, d'après le libellé" + ("" if sure else " : à vérifier")


def _does_not_count(texts: list[str], said: list[str]) -> str:
    """The end of the question about credits set aside: only what these labels may be, or what _from_a_body has `said` of them."""
    here = {_kind(t) for t in texts}
    what = list(dict.fromkeys([w for k in _KINDS if k in here for w in _KINDS[k][1]] + said))
    what = (", ".join(what[:-1]) + " ou " if len(what) > 1 else "") + what[-1]
    return f"{what[0].upper()}{what[1:]} ne compte pas ; ce qui paie vos prestations ou vos ventes compte{' (organisme client, tiers payant, plateforme)' if '' in here else ''} : à vérifier."


# A word of an activity text counts where one of its parts starts: « Vente et pose de cuisines » does two things,
# « Formateur en techniques de vente » sells nothing. « Prestations » or « services » alone never mean BIC: the URSSAF, and
# people, use them for both BIC and BNC.
_PARTS = re.compile(r"\s[-–—]\s|[,;:/+&()|·•]|\b(?:et|ou)\b")
_LEAD = r"[\s'’-]*(?:(?:activites?|entreprise|boutique|atelier|commerce|site|magasin|prestations?|services?|travaux|micro|bic|bnc|de|des|du|d|la|le|les)\b[\s'’-]*)*"
_SERVICE = r"(?:prestation|service|formation|cours\b|coaching|conseil)"
_SALE = re.compile(_LEAD + r"(?:achats?[\s-]+)?(?:re)?ventes?\b(?! (?:de |d['’])?" + _SERVICE + ")")
_WORK = re.compile(_LEAD + r"(?:ventes? )?(?:de |d['’])?(?:(?!conseil)" + _SERVICE + r"|ateliers\b|montage)")
_CRAFT = re.compile(_LEAD + r"(?:repar|pose\b|install|depann|entretien|maintenance(?! (?:de |d['’]|des |du )?(?:sites?\b(?! indus)|applications?|logiciels?))|location|main.{0,3}(?:oe|œ)uvre)")

_SUPPLIED = re.compile(r"(?<!sans )(?<!hors )\bfournitures?\b.*\b(?:poses?|install\w*|montage)\b|\b(?:poses?|install\w*|montage)\b.*(?<!sans )(?<!hors )\bfournitures?\b")      # « fourniture et pose »: goods and labour


def _activity_words(activity: str) -> set[str]:
    """What an activity text says, among "sale", "work", "BIC" and "BNC". Repairs, fitting and craft are BIC (URSSAF)."""
    text = _fold(activity).replace("_", " ")          # « BIC_VENTES »
    said = {name for name, words in (("BIC", r"\bbic\b"), ("BNC", r"\bbnc\b|\bliberal")) if re.search(words, text)}
    for part in _PARTS.split(text):
        craft = _CRAFT.match(part)
        if craft or _WORK.match(part):
            said.add("work")
        elif _SALE.match(part):
            said.add("sale")
        if (craft or re.search(r"\bartisan(?!at\b)", part)) and "BNC" not in said:
            said.add("BIC")
    return said | ({"sale", "work", "BNC" if "BNC" in said else "BIC"} if _SUPPLIED.search(text) else set())


def _activity_is_mixed(activity: str) -> bool:
    said = _activity_words(activity)
    return "sale" in said and bool(said & {"work", "BNC"})


def _activity_category(activity: str) -> str:
    """Category implied by an activity text; UNKNOWN when mixed or unclear."""
    said = _activity_words(activity)
    if _activity_is_mixed(activity) or {"BIC", "BNC"} <= said:
        return "UNKNOWN"
    return "BNC" if "BNC" in said else "BIC_VENTES" if "sale" in said else "BIC_SERVICES" if {"BIC", "work"} <= said else "UNKNOWN"


_NOT_A_THING = re.compile(r"\W*(?:cessions? (?:de |des )?droits?|droits? d|licences?|location|cours|stages?|seances?|lecons?|formation|consultation|suivi)\b")


_MADE = re.compile(r"\b(?:sur[ -]mesures?|personnalis\w*|fabrication|fournitures?)\b")          # the maker brings the cloth or the wood


def _kind_of_line(line: InvoiceLine, activity: str) -> str:
    """The category that a reader gave to this line, or the one that its words cannot miss: what is made to order, or cooked, by who only sells is a sale, and rights or lessons are no goods."""
    label, header = _fold(line.label), _activity_words(activity)
    if line.category == "BIC_VENTES" and _NOT_A_THING.match(label):
        return "BNC" if "BNC" in header else "BIC_SERVICES"
    if line.category in ("BIC_SERVICES", "BNC") and "sale" in header and not header & {"work", "BNC"} and (_MADE.search(label) or _SELLS_FOOD.search(_fold(activity)) and not ACCESSORY.match(label)):
        return line.category if {_one(w) for w in _words(label)} & (_IS_WORK - {"prestation"}) else "BIC_VENTES"
    return line.category


def _as_printed(d: Document) -> tuple[Document, str]:
    """A copy of the invoice that adds up, and what had to be chosen for it. The printed total is what the client owes, the lines only split it:
    a line that was not read, or a sub-total read as a line, must not change the amount. A credit note is one by its type, its flag or its
    negative total, and a VAT rate of 0.2 is 20 %."""
    inv, credit = d.invoice, d.invoice.is_credit_note or d.doc_type == "credit_note" or d.invoice.total_ht < 0
    rate = inv.vat_rate * 100 if 0 < inv.vat_rate < 0.3 else inv.vat_rate
    add = lambda ls: abs(sum(-abs(l.amount_ht) if credit else l.amount_ht for l in ls))
    lines, total, ttc, said = inv.lines or [InvoiceLine("", inv.total_ht)], abs(inv.total_ht), abs(inv.total_ttc or 0), ""
    parts = [l for l in lines if not re.match(r"\W*(?:sous[ -]?)?total\b", _fold(l.label))]
    if parts and abs(add(parts) - total) < 1:
        lines = parts
    read = add(lines)
    if total and abs(read - total) >= 1:
        # the lines, when they were read, win over a total that the document does not print, or when they lead to the total with VAT
        by_lines = read >= 1 and (any(n.startswith("Total HT lu") for n in d.notes) or abs(read * (1 + rate / 100) - ttc) < 1)
        if (read < 1 or abs(read - ttc) >= 1) and not any(n.startswith(("Total HT lu", "Lignes lues")) for n in d.notes):
            said = f"{inv.number or d.file} ({_eur(read)} en additionnant les lignes, {_eur(total)} au total, {_eur(read if by_lines else total)} retenus)"
        if by_lines:
            total = read
        else:
            lines = [replace(l, amount_ht=l.amount_ht * total / read) for l in lines] if read >= 1 else [replace(lines[0], amount_ht=total)]
    elif not read:
        lines = lines[:1]
    lines = [replace(l, category=_kind_of_line(l, d.issuer.activity or "")) for l in lines]
    return replace(d, invoice=replace(inv, lines=lines, total_ht=total or read, vat_rate=rate, total_ttc=ttc or None, is_credit_note=credit)), said


_MISREAD = str.maketrans("l1|053", "iiiose")      # what an optical reading takes for one another, with « rn » for « m » and « vv » for « w »


_SHORT = {"ste": "societe", "ets": "etablissements", "etablissement": "etablissements", "etbs": "etablissements", "assoc": "association", "asso": "association", "cie": "compagnie", "dr": "docteur"}
_TOWN = re.compile(r"\b(?:commune|ville)(?= d[eu']| d’)")            # « Commune de » and « Mairie de » are one client


def _named(text: str) -> tuple[list[str], set[str], set[str]]:
    """The words of a name, its initials and its figures. A name made of single letters or figures only (« H&M », « Client 2 ») keeps them as words."""
    text = re.sub(r"\b[a-z]{2,13}\b", lambda m: _SHORT.get(m[0], m[0]), _TOWN.sub("mairie", _fold(text)))
    text = re.sub(r"(?<=[^\W\d_])[0135](?=[^\W\d_])", lambda m: m[0].translate(_MISREAD), text)
    words = _words(text) or [w for w in re.findall(r"[^\W_]+", text) if w not in BANK_WORDS and w != "m"]
    initials = set(re.findall(r"(?<![\w.'’&])[a-z](?=\.?(?:\s|$))", text)) - {"m"}          # « M. Martin » is monsieur
    return [w.translate(_MISREAD).replace("rn", "m").replace("vv", "w") if len(w) > 2 else w for w in words], initials, set(re.findall(r"\d+", text))


_COMPANY, _LEGAL = ({w for name in names for w in _named(name)[0]} for names in (COMPANY_WORDS | LEGAL_FORMS, LEGAL_FORMS))


def _one_letter_apart(a: str, b: str) -> bool:
    """« lumen » and « lumfn », « martn », « lumeen »: short words are too close to one another (« lea », « leo »)."""
    k = next((k for k, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return min(len(a), len(b)) > 3 and (a[k + 1:] == b[k + 1:] or a[k:] == b[k + 1:] or a[k + 1:] == b[k:])


def _same_party(a: str, b: str) -> int:
    """How surely two readings of a name are one client or one issuer. 3: the same name, give or take a legal form or a trade (« Agence Lumen »,
    « LUMEN SAS »). 2: one of them says less (« Martin » and « Jean Martin ») or could not be read. 1: near names, which may be two people
    (« Martin » and « Marlin », « SARL Martin » and « SAS Martin », « M. Martin » and « Mme Martin », « C. Martin » and « Paul Martin »).
    0: two names; a legal form, a trade or a first name in common is not enough."""
    (x, initials_x, figures_x), (y, initials_y, figures_y) = _named(a), _named(b)
    if not x or not y:
        return 3 if x == y else 2
    if initials_x and initials_y and not initials_x & initials_y:
        return 0
    sure = _same_words(x, y, figures_x, figures_y)
    civil = [{"m" if t.startswith("m") and t in ("m", "mr", "monsieur") else "f" for t in _CIVIL.findall(_fold(n))} for n in (a, b)]
    first = lambda letters, theirs, ours: letters and set(theirs) - set(ours) and not any(w[0] in letters for w in set(theirs) - set(ours))
    if all(civil) and not civil[0] & civil[1] or first(initials_x, y, x) or first(initials_y, x, y):
        return min(sure, 1)
    return sure


def _same_words(x: list[str], y: list[str], figures_x: set, figures_y: set) -> int:
    """_same_party for the words and the figures of two names."""
    if "".join(w for w in x if w not in _LEGAL) == "".join(w for w in y if w not in _LEGAL) != "":
        left, right, common, near = set(x) & _LEGAL, set(y) & _LEGAL, {"all"}, False
        left, right = left - right, right - left
    else:
        left, right = set(x) - set(y), set(y) - set(x)
        common, near = (set(x) & set(y)) - _COMPANY, False
        for w in sorted(left):
            twin = next((v for v in sorted(right) if _one_letter_apart(w, v)), "")
            if twin:
                left, right = left - {w}, right - {twin}
                if not {w, twin} & _COMPANY:
                    common, near = common | {w}, True
    if not common:                               # nothing but trades and legal forms in common
        return 0 if left and right else 1 if (left | right) - _LEGAL else 3
    if left - _COMPANY and right - _COMPANY:
        return 0
    if near or figures_x and figures_y and not figures_x & figures_y:
        return 1
    if left and right and not (left <= _LEGAL and not right & _LEGAL and right <= _COMPANY or right <= _LEGAL and not left & _LEGAL and left <= _COMPANY):
        return 1
    return 2 if (left | right) - _COMPANY else 3


def _same_issuer(a: Issuer, b: Issuer) -> int:
    """_same_party for issuers: a SIREN read on both sides, to one figure, settles it."""
    name, (x, y) = _same_party(a.name, b.name), (re.sub(r"\D", "", i.siret)[:9] for i in (a, b))
    if len(x) == len(y) == 9 and x.strip("0") and y.strip("0"):
        return 3 if sum(m != n for m, n in zip(x, y)) < 2 else 1 if name == 3 else 0
    return name


def _same_invoice(a: Document, b: Document, several: bool) -> tuple[int, tuple]:
    """For two readings with the same number: 0 two invoices, 1 nobody can tell, 2 one, but a name could not be read, 3 one; and the names to show.
    `several`: the pile has several issuers, so an issuer that was not read, or only in part, may be any of them."""
    issuer, client = _same_issuer(a.issuer, b.issuer), _same_party(a.invoice.client, b.invoice.client)
    blank = any(not _named(d.issuer.name)[0] and not _named(d.invoice.client)[0] for d in (a, b)) and (issuer, client) != (3, 3)
    whose = client > 1 and (issuer < 2 or several and issuer == 2)
    alike = whose and _fold(a.issuer.name.strip()) == _fold(b.issuer.name.strip()) != ""       # only their SIRET tells them apart
    names = tuple((d.issuer.name + (f", SIRET {d.issuer.siret}" if alike else "") if whose else d.invoice.client).strip() or ("émetteur non lu" if whose else "client non lu") for d in (a, b))
    return (0 if not issuer or not client else 1 if blank or 1 in (issuer, client) or several and issuer == 2 else min(issuer, client)), names


def _both_paid(a: Invoice, b: Invoice, credits: dict, priced: dict) -> bool:
    """Two papers under one number, for the same client on the same day, that share no word: the sessions and the shop of the same trade, when the client paid their sum,
    or each of them. `priced`: {cents: the numbers of the invoices of this price}, that the same credit may pay."""
    said = [{w for l in i.lines for w in _words(l.label) if len(w) > 3} for i in (a, b)]
    if not all(said) or said[0] & said[1] or a.is_credit_note or a.currency != b.currency:
        return False
    each = [round(100 * _expected_ttc(i)) for i in (a, b)]
    paid = lambda cents: sum(_day(l.date) >= _day(a.date) and (_client_in(a.client, _fold(l.label)) or bool(ONE_CHEQUE.search(_fold(l.label)))) for l in credits.get(cents, [])) > len(priced[cents] - {_fold(a.number.strip())})
    return paid(sum(each)) or each[0] != each[1] and all(map(paid, each))


def _dedupe_invoices(docs: list[Document], credits: dict | None = None) -> tuple[list[Document], list[str], list[str], list[tuple]]:
    """The same invoice dropped twice (two exports, a PDF and its scan) must count once: same number, kind, issuer and client, and the same amount
    to the euro. A number may start again every year, and one of a few digits every month: it also needs the same date. The same number and day
    with another amount is a corrected version: the larger one is kept, whatever the order of the files. When the names leave a doubt, one is
    kept and the pile says so. An invoice without a number is never merged with another. `credits`: {cents: what was received of this amount}, None
    without a statement: they tell which copy read the VAT and the currency well, and that both papers were paid. Returns (invoices, what to
    check, what was done, [(the reading kept, a copy that was left out)])."""
    read = [_as_printed(d) for d in docs]
    several = any(not _same_party(a[0], b[0]) for a, b in combinations(_issuers([d for d, _ in read]), 2))
    kept: dict = defaultdict(list)               # {(number, credit note?): [the readings of one invoice, the one that counts first]}
    twice, other_day, versions, doubts, gone, copies = Counter(), {}, [], [], set(), []
    # the copy kept is the one that was read best: its names, its day of payment, its amounts, its categories, its activity; then any order but the one of the files
    received = lambda d: credits is not None and round(100 * _expected_ttc(d.invoice)) in credits
    priced, both = defaultdict(set), []
    for d, _ in read:
        priced[round(100 * _expected_ttc(d.invoice))].add(_fold(d.invoice.number.strip()))
    abroad = lambda d: d.invoice.currency != "EUR"
    unread = lambda d: (not received(d), abroad(d) == (credits is None or received(d)), not _named(d.invoice.client)[0], not _named(d.issuer.name)[0], not is_iso_day(d.invoice.paid_date or ""), not _adds_up(d.invoice), not d.invoice.vat_rate, any(l.category not in BOXES for l in d.invoice.lines), not (d.issuer.activity or "").strip())
    for d, _ in sorted(read, key=lambda r: (-abs(r[0].invoice.total_ht), not is_iso_day(r[0].invoice.date), r[0].invoice.date, *unread(r[0]), -len(r[0].invoice.client + r[0].issuer.name), repr((r[0].invoice, r[0].issuer)))):
        inv, num = d.invoice, d.invoice.number.strip()
        groups, found = kept[(_fold(num), inv.is_credit_note)], []
        for group in groups if num else []:
            other = group[0].invoice
            same_day = inv.date == other.date
            same_year = inv.date[:4] == other.date[:4] or not (is_iso_day(inv.date) and is_iso_day(other.date))
            same_amount = abs(inv.total_ht - other.total_ht) < 1 and (same_day or same_year and not (num.isdigit() and len(num) <= WEAK_NUMBER_DIGITS))
            if same_amount or same_day:
                sure, names = min((_same_invoice(o, d, several) for o in group), key=lambda s: s[0])      # one reading without a name does not join two clients
                if sure and same_day and credits and _both_paid(other, inv, credits, priced):
                    both.append((num, other, inv))
                elif sure:
                    found.append((sure, same_amount, same_day, names, group))
        if not found:
            groups.append([d])
            continue
        both = [b for b in both if b[2] is not inv]          # a copy of one of the two
        sure, same_amount, same_day, names, group = max(found, key=lambda f: f[:3])
        other, key = group[0].invoice, id(group)
        if sure == 1 or sure == 2 and not same_amount:
            days = [""] * 2 if same_day else [f", {_fr_date(i.date)}" for i in (other, inv)]
            doubts.append((f"{num} ({names[0]}{days[0]}, {_eur(other.total_ht)} et {names[1]}{days[1]}, {_eur(inv.total_ht)})", same_amount))
        elif not same_amount:
            versions.append(f"{num} ({_eur(other.total_ht)} retenus, {_eur(inv.total_ht)} écartés)")
        else:
            twice[key] += 1
            if not same_day:
                other_day[key] = f"{num} ({_fr_date(other.date)} et {_fr_date(inv.date)}, {_eur(inv.total_ht)})"
        copies.append((group[0], d))
        group.append(d)
        gone.add(id(d))
    said = lambda g, read_as: f"{g[0].invoice.number.strip()} ({' et '.join(dict.fromkeys(map(read_as, g)))})"
    unsure = [g for groups in kept.values() for g in groups if len(g) > 1 and not received(g[0])]
    money = [said(g, lambda d: d.invoice.currency) for g in unsure if len({d.invoice.currency for d in g}) > 1]
    vat = [said(g, lambda d: f"TVA à {_percent(d.invoice.vat_rate)}" if d.invoice.vat_rate else "sans TVA") for g in unsure if credits is not None and len({bool(d.invoice.vat_rate) for d in g}) > 1]
    done = [f"{g[0].invoice.number.strip()}{f' ({g[0].invoice.client.strip()})' if len(groups) > 1 and g[0].invoice.client.strip() else ''} : déposée {twice[id(g)] + 1} fois, comptée une fois."
            for groups in kept.values() for g in groups if twice[id(g)] and id(g) not in other_day]
    done += [f"{num} : deux factures différentes sous ce numéro, {_eur(a.total_ht)} et {_eur(b.total_ht)}, payées toutes les deux et comptées toutes les deux." for num, a, b in both]
    check = []
    if other_day:
        check.append(f"Même numéro, même client et même montant à deux dates, comptés une fois : {_listed(list(other_day.values()))}. Si ce sont deux ventes, il en manque une : à vérifier.")
    if versions:
        check.append(f"Deux montants différents pour le même numéro, le même jour et le même client : {_listed(list(dict.fromkeys(versions)))}. Le plus élevé est retenu : à vérifier.")
    if doubts:
        check.append(f"Même numéro, mais un nom ou un SIRET qui diffère ou n'a pas été lu : {_listed([text for text, _ in doubts])}. Peut-être un seul document lu deux fois : compté une fois"
                     + ("" if all(same for _, same in doubts) else ", le montant le plus élevé est retenu") + ". Si ce sont deux documents, il en manque un : à vérifier.")
    if money:
        check.append(f"Même facture, lue dans deux monnaies : {_listed(money)}. Ce qui se déclare est le montant reçu en euros : à vérifier.")
    if vat:
        check.append(f"Même facture, TVA lue sur un seul exemplaire : {_listed(vat)}. L'exemplaire avec TVA est retenu ; sans TVA, le montant encaissé compte en entier : à vérifier.")
    gaps = [text for d, text in read if text and id(d) not in gone]
    if gaps:
        check.append(f"Lignes et total qui ne concordent pas : {_listed(gaps)} : à vérifier sur l'original.")
    return [d for d, _ in read if id(d) not in gone], check, done, copies


def _like_credit_notes(sales: list[Invoice]) -> list[Invoice]:
    """Invoices that say « avoir », or whose number starts like one (AV-1) when the others start differently."""
    short = {id(i) for i in sales if re.match(r"(?:av|nc|cn)(?![a-z])", _fold(i.number.strip()))}
    return [i for i in sales if any(re.match(r"\W*avoirs?\b", _fold(t)) for t in (i.number, *(l.label for l in i.lines))) or id(i) in short and len(short) < len(sales)]


def _doubts_without_statement(invoices: list[Document]) -> list[str]:
    """Without a statement every invoice counts: what looks like the same sale twice is said, never dropped."""
    docs = sorted(invoices, key=lambda d: (d.invoice.date, d.invoice.number))
    blank = {id(d): not _named(d.invoice.client)[0] for d in docs}

    def pair(a: Document, b: Document, who=lambda d: "") -> str:
        return " et ".join(f"{d.invoice.number or 'sans numéro'} ({who(d).strip() + ', ' if who(d).strip() else ''}{_eur(d.invoice.total_ht)})" for d in (a, b))

    def same_client(a: Document, b: Document, days: int) -> bool:
        numbered = bool(a.invoice.number.strip() and b.invoice.number.strip())
        if blank[id(a)] or blank[id(b)]:                     # a copy without a client nor a number
            return not numbered and days == 0
        return _same_name(a.invoice.client, b.invoice.client) or _same_party(a.invoice.client, b.invoice.client) > (1 if numbered else 0)
    same_number, same_amount, deposits, copied = [], [], [], False
    for k, d in enumerate(docs):
        for e in docs[k + 1:]:
            a, b = d.invoice, e.invoice
            equal, days = abs(a.total_ht - b.total_ht) < TOL, abs(_day(b.date) - _day(a.date))
            letters = [re.sub(r"\d", "", _fold(i.number)) for i in (a, b)]
            if a.is_credit_note != b.is_credit_note:
                continue
            if a.number.strip() and _fold(a.number.strip()) == _fold(b.number.strip()):
                issuer, client = _same_issuer(d.issuer, e.issuer), _same_party(a.client, b.client)
                # two issuers who each number their invoices: « plusieurs émetteurs » says it, unless everything else is the same
                if issuer or not (d.issuer.name.strip() and e.issuer.name.strip()) or equal and days == 0 and client:
                    copied |= equal and days == 0
                    same_number.append(pair(d, e, (lambda x: x.issuer.name) if not issuer else (lambda x: x.invoice.client) if not client else lambda x: ""))
            elif a.is_credit_note:
                continue
            elif equal and (days == 0 or days <= 60 and letters[0] != letters[1]) and same_client(d, e, days):
                same_amount.append(pair(d, e))
            elif (a.total_ht < b.total_ht and _same_name(a.client, b.client) and _is_deposit(a)
                  and not any(l.amount_ht < 0 or "acompte" in _fold(l.label) for l in b.lines)):
                deposits.append(pair(d, e))
    return ([f"Même numéro sur des factures différentes, toutes comptées : {_listed(same_number)}{'. Un même document lu deux fois compterait deux fois' if copied else ''} : à vérifier."] if same_number else []) \
        + ([f"Factures du même client et du même montant : {_listed(same_amount)}. "
            "Si l'une est un devis, une pro forma ou un doublon, elle est comptée en trop : à vérifier."] if same_amount else []) \
        + ([f"Facture d'acompte suivie d'une facture plus élevée qui ne le déduit pas : {_listed(deposits)}. "
            "Si l'acompte est compris dans la seconde, il est compté deux fois : à vérifier."] if deposits else [])


@dataclass
class Movement(BankLine):
    """A bank line as the rules use it: a copy, so that the documents given are never modified."""
    doc: int = 0             # which document it comes from
    text: str = ""           # its label, folded, plus the other wording when two statements hold the same movement
    day: int = 0             # its date as a number of days
    seen: int = 1            # how many statements hold it
    only_tie: bool = False   # it is the only movement that these statements share
    other: "Movement | None" = field(default=None, compare=False, repr=False)      # the same credit, on another account of the user
    beside: float = 0.0      # what its label or an invoice says of it is a deposit or a rent: no longer in the amount


def _day(iso: str) -> int:
    """A date as a number of days, to measure how far apart two dates are; 0 when it cannot be read."""
    try:
        return date.fromisoformat(iso).toordinal()
    except ValueError:
        return 0


def _cents(l: BankLine) -> int:
    return round(l.amount * 100)


def _alike(a: Movement, b: Movement) -> tuple[int, int]:
    """How well two labels of the same day and amount describe one movement: 3 the same text, 2 the same people (« VIR SEPA RECU /DE AGENCE LUMEN
    /MOTIF F-1 » and « AGENCE LUMEN F-1 »), 1 one of them names nobody (« VERSEMENT ») or they share a name, 0 two different people.
    Then the figures they share, which tell F-1 from F-2, or -1 when each has a number of its own written the same way (2026-009, 2026-010)."""
    numbers = [set(re.findall(r"[\w/-]*\d[\w/-]*", re.sub(r"\b\d\d?[/.-]\d\d(?:[/.-]\d+)?\b", " ", l.text))) for l in (a, b)]      # without the dates
    shape = lambda ns: {re.sub(r"\d", "0", n) for n in ns}
    figures = -1 if shape(numbers[0] - numbers[1]) & shape(numbers[1] - numbers[0]) else len(set(re.findall(r"\d+", a.text)) & set(re.findall(r"\d+", b.text)))
    if a.text in b.text.split(" | "):
        return 3, figures
    x, y = set(_words(a.text)), set(_words(b.text))
    if x and y and (a.text.startswith(b.text) or b.text.startswith(a.text)):          # an export that cuts its labels
        return 2, figures
    return (2 if x and y and (x <= y or y <= x) else 1 if not x or not y or x & y else 0), figures


def _two_payments(a: Movement, b: Movement, named, one_account: bool) -> bool:
    """Two credits that quote two invoices (not one number cut by an export), or two parts of one invoice in two files that do not overlap; and an
    invoice next to a salary, even in two files that look like one account."""
    x, y = named(a.text), named(b.text)
    if bool(x) != bool(y) and NOT_TURNOVER.search((b if x else a).text) and not _alike(a, b)[0]:
        return True
    if one_account or not x or not y:
        return False
    if not {id(i) for i in x} & {id(i) for i in y}:
        return not (a.text.startswith(b.text) or b.text.startswith(a.text))
    return a.day != b.day and len(x) == len(y) == 1 and a.amount + b.amount <= _expected_ttc(x[0]) + TOL


def _twins(new: list[Movement], old: list[Movement], both: tuple[int, int], named=lambda text: (), passed_on=lambda a, b: False) -> list[tuple[Movement, Movement, bool]]:
    """The movements of one statement that another one already holds: [(movement, its twin, certain?)], each used once.
    `both` = first and last day that the two files cover. When nearly everything they hold on these days is the same, they are two exports
    of one account and the wording no longer matters. One file may also be up to three days ahead: the value date, a register of receipts.
    `named`: the invoices of the pile whose number a label quotes. `passed_on`: one of the two is money sent on to the other account that day."""
    common = [Counter((l.day, _cents(l)) for l in f if both[0] <= l.day <= both[1]) for f in (new, old)]
    shared = sum((common[0] & common[1]).values())
    one_account = shared > 1 and shared >= 0.8 * min(sum(c.values()) for c in common)
    around = 3 if both[1] - both[0] > 7 else 0          # two monthly statements only touch: a client may pay again two days later
    at = defaultdict(list)
    for l in old:
        at[(l.day, _cents(l))].append(l)
    near = {id(f): Counter((l.day + n, _cents(l), l.text) for l in f for n in range(-3, 4)) for f in (new, old)}
    lone = lambda l, near=[*near.values()]: all(c[(l.day, _cents(l), l.text)] < 2 for c in near)
    found = []
    for days, least in (((0,), 3), ((0,), 2), ((0,), 0 if one_account else 1), ((1, -1, 2, -2, 3, -3), 0 if one_account else 2)):
        rest = []
        for l in new:
            options = []
            for n in days:
                for k, r in enumerate(at.get((l.day + n, _cents(l)), ())[:50]):      # more on one day is not a real account
                    alike = _alike(l, r)
                    edge = around or (1 if abs(n) == 1 and alike[0] == 3 and both[0] < both[1] and lone(l) and lone(r) else 0)      # one file by operation date, the other by value date
                    if alike[0] >= least and not (l.amount > 0 and (_two_payments(l, r, named, one_account) or passed_on(l, r))) and (n == 0 or (one_account or alike[1] >= 0) and (alike[1] > 0 or both[0] - edge <= min(l.day, r.day) <= max(l.day, r.day) <= both[1] + edge)):
                        options.append((-abs(n), alike, -k, n))
            if options:
                _, alike, k, n = max(options)
                found.append((l, at[(l.day + n, _cents(l))].pop(-k), n == 0 and (alike[0] > 0 if one_account else alike[0] > 1 and alike[1] >= 0)))
            else:
                rest.append(l)
        new = rest
    return found


def _by_value_date(new: list[Movement], old: list[Movement]) -> list[tuple[Movement, Movement, bool]]:
    """The movements of two exports of one account, by operation date and by value date: nearly every line of the shorter file is in the other one,
    with the same words, as many days later (one to three). Three lines at least: two lines may be a client who pays the same price twice."""
    same = lambda l, r: any(w.startswith(l.text) or l.text.startswith(w) for w in r.text.split(" | "))      # or cut by one of the exports
    at, found = defaultdict(list), {}
    for r in old:
        at[(r.day, _cents(r))].append(r)
    for n in (0, 1, -1, 2, -2, 3, -3):
        found[n], used = [], set()
        for l in new:
            r = next((r for r in at.get((l.day + n, _cents(l)), ())[:50] if id(r) not in used and same(l, r)), None)
            if r:
                used.add(id(r))
                found[n].append((l, r, True))
    n = max(found, key=lambda n: len(found[n]))
    return found[n] if n and len(found[n]) > 2 and len(found[n]) >= 0.8 * min(len(new), len(old)) else []


# What a bank writes in its labels. A register of receipts or a payment platform also says « virement », « chèque » or « CB », not this way.
BANK_WRITES = re.compile(r"^(?:vir|prlv|retrait|remise (?:de )?ch\w*|virements? (?:sepa|emis|permanent|(?:en|a) votre faveur))\b|\btenue de compte\b")
BANK_TAKES = re.compile(r"\b(?:frais|cotisations?|commissions?|agios|interets?)\b")      # the same amount on the same day on every account of a bank


def _accounts(f: list[Movement], g: list[Movement]) -> str:
    """Do two statements that hold the same credit describe one account? "one", "two", or "unsure", from what each holds on the days that both
    cover: two exports of one account hold the same movements, two accounts have each their own, and a debit that both hold says one account.
    A file whose every movement is in the other is an excerpt of it. A register has no debits, and may hold cash: only its credits are compared,
    and it is never a second account without a question."""
    first, last = max(f[0].day, g[0].day), min(f[-1].day, g[-1].day)
    if first > last:
        return "one"
    at = defaultdict(list)
    for r in g:
        at[(r.day, _cents(r))].append(r)
    pairs, left = [], f
    for n in (0, 1, -1, 2, -2, 3, -3):         # a value date, as in _twins: on a few days in common, the same words are needed too
        rest = []
        for l in left:
            here = at.get((l.day + n, _cents(l)))
            if here and (n == 0 or (last - first > 7 or first < last and here[-1].text == l.text) and _alike(l, here[-1])[0]):      # two names a few days apart are two clients
                pairs.append((l, here.pop()))
            else:
                rest.append(l)
        left = rest
    others, mine = defaultdict(list), []
    for r in (r for rs in at.values() for r in rs):
        others[r.day].append(r)
    for l in left:                             # the same words on the same day with another amount: one line, misread in one of the files
        few = others[l.day] if len(left) <= 20 and not BANK_TAKES.search(l.text) else []          # more is not a slip of the reader
        misread = next((k for k, r in enumerate(few[:50]) if _alike(l, r)[0] > 1), None)
        if misread is None:
            mine.append(l)
        else:
            others[l.day].pop(misread)
    alone = mine, [r for rs in others.values() for r in rs]
    if not all(alone):
        return "one"
    received = [all(l.amount > 0 for l in x) for x in (f, g)]
    book = [r and not any(BANK_WRITES.search(l.text) for l in x) for r, x in zip(received, (f, g))]
    within = lambda l: first <= l.day <= last and (l.amount > 0 or received[0] == received[1])
    same = sum((within(l) or within(r)) and not BANK_TAKES.search(l.text) for l, r in pairs)
    own = [sum(map(within, x)) for x in alone]
    if book[0] != book[1]:
        return "unsure" if own[book.index(True)] >= max(same, 1) else "one"
    if first == last:                          # two monthly statements that touch, unless each has something else on that day
        return "unsure" if all(own) else "one"
    if all(own):
        spent = lambda ls: any(l.amount < 0 and not BANK_TAKES.search(l.text) for l in ls)
        if spent([l for l, _ in pairs]):
            return "unsure" if same < 4 * min(own) else "one"
        return "two" if same < 4 * min(own) else "unsure" if all(any(l.amount < 0 for l in x) for x in alone) else "one"
    return "unsure" if max(own) >= max(same, 1) else "one"


def _bank_lines(docs: list[Document], names: list[str], in_pile, kind: str = "bank_statement", named=lambda text: ()) -> tuple[list[Movement], list[str], list[str], int, list, list]:
    """Movements of every statement, minus balance / total lines, minus movements already seen in ANOTHER statement
    (monthly PDFs next to the yearly export, or the same file twice). A same-day repeat inside one statement is real
    (two identical card payments) and is kept. Only real statements feed the cash side: an extractor may hallucinate
    a "bank" block on an invoice whose footer says "Paiement par virement…", and that must never count as a receipt.
    Returns (movements by date, what to check about the same money in two files, what was done, movements without a readable date, credits counted
    once although the files may be two accounts: [(credit, its twin)], the movements of each file)."""
    files, undated = [], 0
    for i, d in enumerate(docs):
        if not (d.bank and d.doc_type == kind):
            continue
        lines = []
        for l in d.bank.lines:
            if NOT_A_MOVEMENT.search(l.label):
                continue
            if not is_iso_day(l.date):          # the schema already tried every known format: this one is unreadable
                undated += 1
                continue
            lines.append(Movement(l.date, l.label, l.amount, i, _DOTTED.sub(r"\1", _fold(l.label)).replace(" | ", " - "), _day(l.date)))      # « | » is what stands between two wordings of one movement
        if lines:
            files.append(sorted(lines, key=lambda l: (l.date, l.amount, l.text)))
    files.sort(key=lambda f: [(l.date, l.amount, l.text) for l in f])      # not the order in which the files were dropped
    # an excerpt (the first quarter beside the year) is only compared with the file that holds it: it says nothing about the other accounts
    lines_of = [Counter((l.day, _cents(l), l.text) for l in f) if len(files) > 1 else {} for f in files]
    whole = {k: next((j for j, h in enumerate(lines_of) if j != k and (len(files[j]), -j) > (len(files[k]), -k) and c <= h), None) for k, c in enumerate(lines_of)}
    order = sorted(whole, key=lambda k: (whole[k] is not None, -len(files[k]) if whole[k] is not None else 0, k))
    files, whole = [files[k] for k in order], [None if whole[k] is None else order.index(whole[k]) for k in order]
    held: list = []                              # for each file already seen, the movements kept that it holds
    dup, unsure, unsettled = 0, [], []
    for k, f in enumerate(files):
        mine, new = [], f
        for g, theirs in zip(files[:k], held) if whole[k] is None else [(files[whole[k]], held[whole[k]])]:
            taken = {id(l) for l in mine}
            both = max(f[0].day, g[0].day), min(f[-1].day, g[-1].day)
            sent = lambda l, file: any(o.day == l.day and _cents(o) == -_cents(l) for o in file)
            own = lambda l: _from_oneself(l.text, names) == "own" or bool(OWN_MONEY.search(l.text)) and set(_words(l.text)) <= _WHY
            passed_on = lambda l, r: own(l) != own(r) and (sent(r, g) and not sent(l, f) if own(l) else sent(l, f) and not sent(r, g))
            free = [l for l in theirs if id(l) not in taken]
            shifted = _by_value_date(new, free) if both[0] - 3 <= both[1] else []
            paired = {id(x) for l, r, _ in shifted for x in (l, r)}
            twins = shifted + _twins([l for l in new if id(l) not in paired], [l for l in free if id(l) not in paired], both, named, passed_on)
            # nobody pays one invoice twice in full: the same number for the amount of the invoice, in both files, is one account
            proof = lambda l, r: len(named(l.text)) == 1 and abs(_expected_ttc(named(l.text)[0]) - l.amount) < TOL and named(l.text)[0] in named(r.text)
            accounts = "one" if shifted or not any(l.amount > 0 for l, _, _ in twins) or any(l.amount > 0 and proof(l, r) for l, r, _ in twins) else _accounts(f, g)
            if accounts == "two":              # both count, and compute() asks about the ones that end up in a box
                for l, twin, _ in twins:
                    if l.amount > 0 and _alike(l, twin)[0]:
                        l.other = twin
                continue
            for l, twin, sure in twins:
                if not sure and l.amount > 0:
                    unsure.append(f"« {twin.label} » et « {l.label} » ({_eur(l.amount)})")
                elif accounts == "unsure" and l.amount > 0 and not _set_aside(l.text, names, in_pile):
                    unsettled.append((l, twin))
                elif sure:
                    dup += 1
                    twin.only_tie = l.amount > 0 and len(twins) == 1 and len(f) + len(g) > 2
                pay, more = bool(_PAID.search(twin.text)), bool(_PAID.search(l.text))
                if twin.text in l.text:                        # cut by one of the exports: the whole label decides alone
                    twin.label, twin.text = l.label, l.text
                elif l.text in twin.text:
                    pass
                elif pay == more or named(twin.text) or named(l.text):
                    twin.text += " | " + l.text
                elif more:                                     # an export that leaves out « SALAIRE » proves nothing
                    twin.label, twin.text = l.label, l.text
                twin.seen += 1
                mine.append(twin)
            gone = {id(l) for l, _, _ in twins}
            new = [l for l in new if id(l) not in gone]
        held.append(mine + new)
    kept = {id(l): l for lines in held for l in lines}
    check, done = [], []
    if dup:
        done.append(f"{_plural(dup, 'mouvement')} présent{'s' if dup > 1 else ''} dans plusieurs relevés "
                    f"(périodes qui se recouvrent) : compté{'s' if dup > 1 else ''} une fois.")
    if unsure:
        check.append(f"{_plural(len(unsure), 'crédit')} du même montant dans deux relevés, avec un autre libellé ou à quelques jours près, "
                    f"compté{'s' if len(unsure) > 1 else ''} une fois : {_listed(unsure)}. Si ce sont deux paiements, il en manque un : à vérifier.")
    return sorted(kept.values(), key=lambda l: (l.date, l.amount, l.text)), check, done, undated, unsettled, files


def _same_money(docs: list[Document], files: list[list[Movement]], counted: list[tuple]) -> list[str]:
    """A register read as a statement, or an export whose labels say nothing: the credits of one file come back in the others a few days apart
    under other names. Two accounts may do the same by chance, so nothing is dropped, and one sentence names the files. `counted`: (credit, its
    invoice or None); two invoices, or two names in two banks, are two payments."""
    span = {f[0].doc: (f[0].day, f[-1].day) for f in files}
    a_bank = {f[0].doc: any(BANK_WRITES.search(l.text) for l in f) for f in files}
    within = lambda l, doc: span[doc][0] <= l.day <= span[doc][1]
    credits = list({id(l): l for l, _ in counted if l.amount > 0 and l.seen == 1}.values())
    explained = {id(l): inv for l, inv in counted if inv}
    two = lambda l, r: id(l) in explained and id(r) in explained and explained[id(l)] is not explained[id(r)] or a_bank[l.doc] and a_bank[r.doc] and _alike(l, r)[0] == 0
    worst: tuple = (0.0,)
    for f in files:
        doc, others, again = f[0].doc, defaultdict(list), []
        for l in credits:
            if l.doc != doc:
                others[_cents(l)].append(l)
        for l in credits:
            near = [r for r in others[_cents(l)] if r.other is not l and l.other is not r and abs(r.day - l.day) <= 7 and not two(l, r) and (within(l, r.doc) or within(r, doc))] if l.doc == doc else []
            if near:
                others[_cents(l)].remove(near[0])
                again.append((l, near[0]))
        received, alone = sum(l.amount > 0 for l in f), sum(l.doc == doc for l in credits)
        same = received - alone + len(again)          # with the ones already recognised in another file
        if again and same >= min(2, received) and 2 * same >= received:
            total = sum(l.amount for l, _ in again)
            worst = max(worst, (total, len(again), [_file_name(docs[i]) for i in dict.fromkeys([doc] + [r.doc for _, r in again])]))
    return [f"Mêmes montants à quelques jours près dans {_listed([f'« {n} »' for n in worst[2]])} : {_plural(worst[1], 'crédit')}, {_eur(worst[0])} au total. "
            "Si ces fichiers décrivent le même argent, il est compté deux fois : retirez l'un des deux, à vérifier."] if len(worst) > 1 else []


# Money that went back to a client or was taken back by the bank or a payment service. A loan is the user's own.
_TAKEN_BACK = r"trop[ -]?percus?|refund(?:s|ed)?|charge ?backs?|litiges?|disputed?|reversal"
REFUND = re.compile(rf"^(?!.*\b(?:pret|credit|echeance|emprunt)\b).*\b(?:{_REFUND}|rembt|trop[ -]?(?:verses?|payee?s?)|restitu\w*|annulee?s?|(?<!compte )(?<!comptes )rendus?|{_TAKEN_BACK})\b")
A_MISTAKE = re.compile(r"\b(?:annul\w*|erreur|trop|double|doublon|restitu\w*)\b")      # an invoice paid by mistake is not the bill of a supplier
BOUNCED = re.compile(r"\b(?:impayes?|rejet\w*|contre-?passation)\b")
_FEE_OF_A_REFUSAL = re.compile(r"^\W*(?:commissions?|frais)\b|\bfrais (?:de |sur |pour )*(?:rejet|impaye|cheque)")
ONE_CHEQUE = re.compile(r"^(?!.*(?:(?<!\d)(?:[2-9]|[1-9]\d) ?(?:cheques?|chq)|\bnb\W*(?:[2-9]|[1-9]\d))\b).*\b(?:cheques?|(?:rem)?chq)\b")      # « REMISE DE CHEQUES (2 CHQ) » holds two payments
BY_CHEQUE_OR_CARD = re.compile(r"\b(?:cheques?|(?:rem)?chq|cb|cartes?|tpe)\b")
# Next to a refund, a sale without the name of its client; and the payment of a purchase, whoever sells it.
OF_A_SALE = re.compile(r"\b(?:clients?|clientes?|commandes?|factures?|seances?|ventes?)\b|\bremb\w*\W+(?:\+|et)\W+frais\b")
A_PURCHASE = re.compile(r"\b(?:achats?|sans contact|card payment|honoraires|expertise|cantine)\b")
NEARLY = 0.05                 # a refund less a fee is still the refund of that credit note
A_DISCOUNT = re.compile(r"\b(?:ristournes?|rabais|remises?(?! (?:de )?(?:cheque|chq|cb|carte|espece)| en (?!fin)| a (?:neuf|niveau|jour|plat))|fidelite|gestes? commercia(?:l|ux))\b")
NO_DISCOUNT_IN_BNC = "En BNC, une ristourne accordée à un client ne se déduit pas des recettes"      # BOI-BNC-DECLA-20-10 § 80
SERVICE_FEE = re.compile(r"\b(?:frais|fees?|commissions?)\b")
# A label that says nothing but one of these is written by a payment service, in the export of its own movements.
SERVICE_REFUND = re.compile(rf"\b(?:{_TAKEN_BACK})\b")
# What a transfer to a client pays when it is not a refund, however little they paid before.
_A_TRANSFER = re.compile(r"vir|transf(?:er|ert)\b|trf\b|(?:payment )?to\b|sent\b")
NOT_A_REFUND = re.compile(rf"\b(?:{_BODIES}|loyers?|bail|permanent|pret(?! a porter)|emprunt|echeances?|mensualites?|taxes?|tva|cfe|cotisations?|adhesion|abonnement|salaires?|paie)\b")
# Around the name of the other side of a transfer: how the bank words it, then why the user sends it.
_AROUND_A_NAME = _TRANSFER_WORDS | frozenset("""vers to for beneficiaire ben cie co ltd inc llc gmbh trop percu percus verse verses regle refund refunds refunded charge chargeback chargebacks back litige litiges dispute disputed reversal
europeen annulation annule annulee annules annulees restitution rendu rendus paye payee rbt rmbt rbst avoir geste commercial erreur double doublon solde acompte retour suite compte comptes depuis
regul regularisation reprise correction indemnite indemnites indemnisation dedommagement compensation retrocession penalite penalites""".split())
_SENT_BACK_GOODS = re.compile(r"\b(?:retour|reprise|echange) (?:de |d.|sur |taille\b ?)?(?:marchandises?|colis|commandes?|articles?|produits?|materiel)?(?!\w)")
_BANK_CODE = re.compile(r"\bchez\W+[a-z]{4}(?:fr|be|lu|de|es|it|ie|nl|gb|lt|ch|mc)[a-z\d]{2}(?:[a-z\d]{3})?\b")      # « CHEZ: BNPAFRPP », not « Chez Lulu »
_NO_TRADE = LEGAL_FORMS - {"sci"} | {"entreprise", "groupe", "france"}            # words that tell no business from another; « SCI Aubin » is a landlord, not Mme Aubin


_AS_LETTERS = str.maketrans("0123456789", "αβγδεζηθικ")


def _names_with_figures(names: list[str]) -> re.Pattern:
    """« O2 », « M6 » and « Web2Com », as written in a label: every other word with a figure is a reference."""
    found = {w for n in names for w in re.findall(r"\w+", _fold(n)) if len(w) > 1 and re.search(r"\d", w) and (re.search(r"[^\W\d_]", w) or not _words(n))}
    return re.compile(r"(?<!\w)(?:" + "|".join(sorted(found)) + r")(?!\w)") if found else re.compile(r"(?!)")


def _party(text: str, own: tuple = (), figures: re.Pattern = re.compile(r"(?!)")) -> list[str]:
    """The words of a label or of a name that may name the other side of a transfer, in order: neither a reference, nor a refund, nor the user.
    « H&M » is one word, and so are the names of `figures`. `own`: the names of the user, each a set of words; « Luc Royer » is not Luc Modele."""
    text = re.sub(r"(?<![^\W_])([^\W\d_])\s?&\s?([^\W\d_])(?![^\W_])", r"\1\2", figures.sub(lambda m: m.group().translate(_AS_LETTERS), _BANK_CODE.sub(" ", _fold(text))))
    words = [w for w in _words(re.sub(r"[\w-]*\d[\w-]*", " ", _SENT_BACK_GOODS.sub(" ", text))) if w not in _AROUND_A_NAME and not w.startswith("remb")]
    mine = {w for name in own if name <= set(words) or set(words) <= name for w in name}          # « C EXEMPLAIRE » is the user, or a relative
    return [w for w in words if w not in mine]


def _goes_to(label: list[str], name: list[str], from_label: bool, refund: bool) -> bool:
    """A transfer out goes to this client. Stricter than _client_in: « GARAGE MARTIN » is not « Mme Martin », nor is « PAUL MARTIN ». A last name
    alone is enough when nothing else is written, or when the label says it is a refund. `from_label`: the name is the label of a payment, whose
    first words name the payer and the others say what was paid."""
    if refund:                                                 # « COURS ANNULE REMBOURSEMENT MME DUPONT »
        label, name = (ws if _SOLD.isdisjoint(ws) else [w for w in ws if w not in _SOLD] or ws for ws in (label, name))
    said, named = [[w for w in ws if w not in COMPANY_WORDS] for ws in (label, name)]
    if not said or not named:
        return bool(label) and set(label) == set(name)
    lead = lambda ws: set(ws[:next(k for k, w in enumerate(ws) if w not in COMPANY_WORDS) + 1])      # « Agence Lumen », with the trade word that comes first
    if any(ws[0] in COMPANY_WORDS and lead(ws) <= set(other) for ws, other in ((label, name), (name, label))) or len(set(named)) > 1 and set(named) <= set(said):
        return True
    trades = set(label) & COMPANY_WORDS - _NO_TRADE
    if refund and from_label and len(said) > 1 and set(said[:2]) == set(named[:2]):          # « MME DUPONT ANNE BLESSURE » and « MME DUPONT ANNE CARNET »
        return True
    return refund and set(named) <= set(said) or (refund or trades <= set(name)) and set(said) <= set(named[:len(set(said))] if from_label else named)


class _Paid:
    """What one client (or one payment service) paid, by date: a debit is only compared with what came before it."""

    def __init__(self, pays: list[tuple], without_vat):
        self.pays = sorted(pays, key=lambda p: (p[0].date, p[0].text, p[1].number if p[1] else ""))
        self.days, self.sums, self.rates, seen, ttc, ht = [l.day for l, _ in self.pays], [(0.0, 0.0)], {}, set(), 0.0, 0.0
        for l, inv in self.pays:
            if id(l) not in seen:                 # a transfer for two invoices is one payment; a payout is worth the invoice, before commission
                seen.add(id(l))
                amount = max(l.amount, _expected_ttc(inv)) if inv and _platform(l.text) and not _is_client(inv.client, l.label) else l.amount
                ttc, ht = ttc + amount, ht + without_vat(amount, inv)
            self.sums.append((ttc, ht))
            self.rates.setdefault((inv.vat_rate, None if _adds_up(inv) else id(inv)) if inv else None, (l.day, inv))

    def by(self, day: int) -> tuple[float, float]:
        """(with VAT, without VAT) paid by that day."""
        return self.sums[bisect_right(self.days, day)]

    def invoices(self, day: int) -> list:
        """One invoice for each VAT that a refund made that day may have: None for a payment without an invoice."""
        return [i for d, i in self.rates.values() if d <= day] or [i for _, i in self.rates.values()] or [None]


def _money_back(debits: list[Movement], counted: list[tuple], invoices: list[Invoice], me: list[str] = (), bills: list[Document] = (), rate: float = 0.0, year: int = 0, boxes_of=lambda inv: ()) -> list[str]:
    """The question about debits that may take back a payment counted as turnover, when no credit note says so: at most one sentence for those
    that look like a refund, one for the other transfers to a client, who may also be a supplier, and one for each other year they concern.
    `counted`: (movement, its invoice or None); `bills`: the invoices the user received, or what is known of them; `rate`: the VAT of a payment
    without an invoice; `boxes_of`: the boxes an invoice is in, () when the year has only one. An invoice number alone proves nothing: suppliers
    number theirs the same way."""
    mine = tuple(n for n in (frozenset(_words(n)) - COMPANY_WORDS for n in me) if n)
    own = frozenset().union(*mine)
    wordings, figures = lambda l: l.text.split(" | "), _names_with_figures([i.client for i in invoices])
    party = lambda text: _party(text, mine, figures)
    without_vat = lambda x, i: _without_vat(i, x) if i else x / (1 + rate / 100)
    by_amount, by_service, by_invoice, parties, by_word = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(set)
    for pay in counted:
        l, inv = pay
        by_amount[_cents(l)].append(pay)
        by_service[_platform(l.text)].append(pay)
        by_invoice[id(inv)].append(pay)
        for name, from_label in ([(inv.client, False)] if inv else []) + [(w, True) for w in wordings(l)]:
            who = tuple(party(name))
            if who and not (from_label and PLATFORM.match(" ".join(who))):
                parties[(who, from_label)].append(pay)
    for who in parties:
        for w in who[0]:
            by_word[w].add(who)
    numbers = [(_number_in(i), i) for i in invoices]
    a_number = re.compile("|".join(re.escape(n) for n in sorted({_fold(i.number.strip()) for i in invoices} - {""})) or r"(?!)")      # most labels hold none: not one test per invoice
    clients = {w for i in invoices for w in party(i.client) if w not in COMPANY_WORDS | own and len(w) > 2}      # next to the word « remboursement », one of them is enough
    services = {s: _Paid(pays, without_vat) for s, pays in by_service.items() if s}
    known: dict = {}

    def payments_of(texts: list[str], day: int, refund: bool) -> _Paid | None:
        """What the client that a transfer goes to paid, when they had paid by then."""
        labels = tuple(tuple(party(w)) for w in texts)
        if (labels, refund) not in known:
            found = {who for label in labels for who in {p for w in label for p in by_word.get(w, ())} if _goes_to(list(label), list(who[0]), who[1], refund)}
            known[(labels, refund)] = _Paid(list({(id(l), id(i)): (l, i) for who in found for l, i in parties[who]}.values()), without_vat)
        return known[(labels, refund)] if known[(labels, refund)].by(day)[0] else None

    bare = lambda number: re.sub(r"[\W_]", "", _fold(number))
    ours = {bare(i.number): i for i in invoices if re.search(r"[^\W\d_]", i.number)}
    another = _another_number(invoices)
    written = lambda text: [bare(w) for w in re.findall(r"[\w/.-]*\d[\w/.-]*", text)]            # « F1 » is F-1
    writes_vir = {l.doc for l in [*debits, *(c for c, _ in counted)] if l.text.startswith("vir")}
    again, by_debit, each_month = Counter((l.doc, l.text) for l in debits), Counter((l.doc, l.amount) for l in debits), defaultdict(set)
    for l in debits:
        each_month[(tuple(party(l.text)), l.amount)].add(l.date[:7])
    nobody = _Paid([(c, i) for c, i in counted if not i and not set(party(c.text)) - {"tpe", "terminal", "espece"}], without_vat)       # a card terminal, cheques, cash

    def for_something_else(l: Movement, paid: _Paid) -> bool:
        """A purchase: its words, the number of an invoice that is not ours, the same amount in three months, or a card payment in a file where the transfers say « VIR »."""
        names, transfer = {w for _, i in paid.pays if i for w in _words(i.client)}, _A_TRANSFER.match(l.text)
        return bool((NOT_A_TRANSFER.search(l.text) or l.doc in writes_vir and again[(l.doc, l.text)] > 1) and not transfer
                    or COMMISSION.search(l.text) or another(l, named_only=True) and not A_MISTAKE.search(l.text)
                    or len(each_month[(tuple(party(l.text)), l.amount)]) > 2) or any(not set(re.findall(r"\w+", m.group())) <= names for r in (NOT_A_REFUND, A_PURCHASE) for m in r.finditer(l.text))

    def to_oneself(l: Movement) -> bool:
        return _from_oneself(l.text, me) == "own" or bool(OWN_MONEY.search(l.text)) and set(_words(l.text)) <= _WHY | own

    def billed(l: Movement) -> bool:
        """The bills of this supplier explain the debit: one of them, or several together. Each is used once; one whose amount is not known is only mentioned."""
        theirs = [b for b in owed if any(_goes_to(party(w), b[0], False, True) for w in wordings(l))][:12]
        found = next((g for n in (1, 2, 3) for g in combinations([b for b in theirs if b[1] is not None], n) if abs(sum(b[1] for b in g) + l.amount) < 1), ())
        if not found:
            unread.update(b[2] for b in theirs if b[1] is None)
        for b in found:
            owed.remove(b)
        return bool(found)

    def of_a_sale(l: Movement) -> bool:
        """A refund that names no client, but a client, an order, an invoice; or somebody, when some payments name nobody."""
        who = [w for w in party(OF_A_SALE.sub(" ", l.text)) if w not in own]
        return not any(r.search(l.text) for r in (NOT_A_REFUND, NOT_A_TRANSFER, OWN_MONEY)) and (bool(OF_A_SALE.search(l.text)) and not who or bool(who) and not service and -l.amount < nobody.by(l.day)[0] + TOL)

    owed, unread = [(party(d.issuer.name), _expected_ttc(d.invoice) if d.invoice else None, _file_name(d)) for d in bills], set()
    back, told, sent = [], set(), defaultdict(list)            # [(debit, the payments it may take back, the invoice it names)], {the first payment of a client: the same}
    for l in debits:
        service, refund = _platform(l.text), bool(REFUND.search(l.text))
        if not refund and to_oneself(l):
            continue
        names = [i for n, i in numbers if n(l) and (refund or _client_in(i.client, l.text))] if a_number.search(l.text) else []
        names = names or [ours[w] for w in written(l.text) if w in ours] if refund else names
        its = next((i for i in names if id(i) in by_invoice), None)
        bounced = [p for p in by_amount.get(-_cents(l), ()) if p[0].day <= l.day and (BOUNCED.search(l.text) or _same_name(l.text, p[0].text))]
        if not bounced and BOUNCED.search(l.text) and not _FEE_OF_A_REFUSAL.search(l.text):      # one cheque of a deposit, fees included, or a payout net of its fee
            bounced = [p for p in counted if p[0].day <= l.day and (_platform(p[0].text) == service if service else BY_CHEQUE_OR_CARD.search(l.text) and BY_CHEQUE_OR_CARD.search(p[0].text))]
        if refund and not bounced and not names:                # the same amount, and a word of the name: the other words are the bank's
            here = {w for wording in wordings(l) for w in party(wording)} - COMPANY_WORDS - _SOLD
            bounced = [p for p in by_amount.get(-_cents(l), ()) if p[0].day <= l.day and here & set(party(p[0].text))]
        # « PRLV STRIPE PAYMENTS » of 228 €, after a payment of 208 € through Stripe: a sale contested by the client, and its fee (15 or 20 €). Once: a subscription comes back
        contested = not refund and not names and service in services and service not in ("Paypal", "Amazon") and set(_words(l.text)) <= {service.lower()} | _PLATFORM_NAMES | LEGAL_FORMS and by_debit[l.doc, l.amount] == 1 and next(
            (i for p, i in services[service].pays if i and 0 <= l.day - p.day <= 120 and _expected_ttc(i) > 20 and round(-l.amount - _expected_ttc(i), 2) in (0, 15, 20)), None)
        its = contested or its
        taken = services.get(service) if refund and service and service in services and services[service].by(l.day)[0] else None
        if service and SERVICE_FEE.search(l.text) and not its and not bounced and not (refund and OF_A_SALE.search(l.text)):
            continue
        paid = payments_of(wordings(l), l.day, refund) or (payments_of([its.client], l.day, True) if its else None)
        old = next((i for i in names if is_iso_day(i.date) and i.date[:4] < l.date[:4] and not i.is_credit_note), None) if refund and not its else None      # « REMBOURSEMENT F-0 », paid before the files begin
        if old:
            back.append((l, _Paid([(Movement(old.date, "", _expected_ttc(old), day=_day(old.date)), old)], without_vat), old))
            continue
        first = [w for w in party(l.text[:m.start()]) if w not in _SOLD] if (m := re.search(rf"\b(?:{_REFUND}|{_TAKEN_BACK})", l.text)) else []      # « SOPHIE REMBOURSEMENT RESTAURANT » goes to Sophie
        if (bounced or taken or contested and not billed(l) or refund and (names or paid or not clients.isdisjoint(first or _words(l.text)) or of_a_sale(l) or any(_same_name(l.text, c.text) for c, _ in counted if c.day <= l.day))
                or names and not NOT_A_TRANSFER.search(l.text)
                or SERVICE_REFUND.search(l.text) and not service and not any(party(w) for w in wordings(l))
                and any(c.day <= l.day and (c.doc == l.doc or not {c.doc, l.doc} & writes_vir) for c, _ in counted)):
            told |= {id(paid.pays[0][0])} if paid else set()
            back.append((l, _Paid(by_invoice[id(its)] if its else bounced, without_vat) if its or bounced else paid or taken or _Paid([], without_vat), its))
        elif paid and l.date[:4] <= str(year or l.date[:4]) and -l.amount < paid.by(l.day)[0] + TOL and not for_something_else(l, paid) and not billed(l):
            sent[id(paid.pays[0][0])].append((l, paid, None))

    def lowers(moves: list) -> tuple[float, float]:
        """By how much the turnover falls if these are refunds: the least and the most, when the payments do not all have the same VAT."""
        worth = [[round(without_vat(min(-l.amount, _expected_ttc(its)) if its else -l.amount, i), 2) for i in paid.invoices(l.day)] for l, paid, its in moves]
        return sum(min(w) for w in worth), sum(max(w) for w in worth)

    def falls(least: float, most: float, moves: list) -> str:
        boxes = sorted({b for l, paid, i in moves for x in ([i] if i else {id(i): i for p, i in paid.pays if p.day <= l.day}.values()) for b in boxes_of(x)})
        return f"le montant à déclarer baisse de {_eur(most)}" + (" au plus" if most - least >= 0.01 else "") + (f" en {' ou '.join(boxes)}" if boxes else "")

    cite = lambda l, _, i=None: _cite(l)[:-1] + (f", facture {i.number})" if i else ")")
    total = lambda moves: _eur(sum(l.amount for l, *_ in moves))
    s = lambda moves: "s" if len(moves) > 1 else ""
    # money given back in another year than the payment: the two rules read do not agree, and none is about these boxes
    said, over = [], defaultdict(list)
    for moves in (back, *sent.values()):
        for m in moves[:]:
            years = {p.date[:4] for p, _ in m[1].pays if p.day <= m[0].day} or {m[0].date[:4]}
            if year and m[0].date[:4] not in years or m[0].date[:4] > str(year or 9999):
                moves.remove(m)
                if m[0].date[:4] == str(year) or str(year) in years:
                    over[(m[0].date[:4], max(years), all(p.label for p, _ in m[1].pays))].append(m)
    sent = {k: g for k, g in sent.items() if g}
    for (given, cashed, paid_here), moves in sorted(over.items()):
        here = given == str(year)
        said.append(f"Argent rendu ou envoyé en {given} {'à un client qui a payé en' if paid_here else 'pour une facture de'} {cashed}, non déduit : {_listed([cite(*m) for m in moves])}. Si c'est un remboursement, l'Urssaf demande de rectifier la période de la vente{'' if here else f', et {falls(*lowers(moves), moves)}'} ; "
                    f"la règle générale de l'impôt retient l'année où l'argent est rendu{f', et {falls(*lowers(moves), moves)}' if here else ''}. Aucun texte ne le dit pour ces cases : à vérifier.")
    if back:
        same = [m for k in [k for k in sent if k in told] for m in sent.pop(k)]      # one question about one client
        said.append("Argent rendu ou repris, non déduit : " + (f"{len(back)} mouvements, {total(back)} au total, " if len(back) > 1 else "") + _listed([cite(*m) for m in back], 5 if len({l.text for l, *_ in back}) < len(back) else 8)
                    + (f", et {len(same)} autre{s(same)} virement{s(same)} vers le même client ({total(same)}{'' if len(same) > 3 else ' : ' + ', '.join(cite(*m) for m in same)})" if same else "")
                    + f". Si cela annule {'des paiements comptés' if len(back) > 1 else 'un paiement compté'}, {falls(*lowers(back), back)}"
                    + (f", ou de {_eur(lowers(back + same)[1])} si le reste est aussi un remboursement" if same else "") + " : à vérifier.")
    if sent:
        groups, least, most = list(sent.values()), 0.0, 0.0
        for g in groups:
            low, high = lowers(g)
            cap = g[-1][1].by(g[-1][0].day)[1]                     # a refund is never more than what they paid
            least, most = least + (low if high <= cap + TOL else 0), most + min(high, cap)
        moves = [f"{len(g)} virements du {_fr_date(g[0][0].date)} au {_fr_date(g[-1][0].date)}, dont « {g[0][0].label} » ({total(g)} au total)" if len(g) > 3 else ", ".join(cite(*m) for m in g) for g in groups]
        refunds, purchases = ("ce sont des remboursements", "ce sont des achats") if sum(map(len, groups)) > 1 else ("c'est un remboursement", "c'est un achat")
        said.append(f"Argent envoyé à {'des clients qui vous ont payé' if len(groups) > 1 else 'un client qui vous a payé'} : {_listed(moves)}. "
                    f"Si {refunds}, {falls(least, most, [m for g in groups for m in g])} ; si {purchases}, rien ne change : à vérifier."
                    + (f" Dans votre dossier, montant non lu : {_listed([f'« {n} »' for n in sorted(unread)])}." if unread else ""))
    return said


def _proved_refunds(lines: list[Movement], invoices: list[Invoice], paid_by: dict, claims: dict, aside: dict, matched: set, me: list[str], year: int) -> list[tuple]:
    """Money given back that the documents prove: the name of a client, the number of an invoice they paid this year, a word that says refund, and no more
    than what they paid. [(debit, the invoice, the second payment of this invoice when that is what goes back, else None)], added to `matched`."""
    figures, this_year = _names_with_figures([i.client for i in invoices]), lambda l: l.date[:4] == str(year) and id(l) not in matched
    mine, proved, left = tuple(n for n in (frozenset(_words(n)) - COMPANY_WORDS for n in me) if n), [], {}
    numbers = [(_number_in(i), i, paid_by[id(i)][0]) for i in invoices if not i.is_credit_note and id(i) in paid_by and all(p.date[:4] == str(year) for p in paid_by[id(i)][0])]
    names = lambda i, l: any(_goes_to(_party(w, mine, figures), _party(i.client, mine, figures), False, True) for w in l.text.split(" | "))
    for l in [l for l in lines if l.amount < 0 and this_year(l) and REFUND.search(l.text) and not MONEY_OUT.search(l.text)]:
        its = [(n, i, paid) for n, i, paid in numbers if n(l) and names(i, l) and all(p.day <= l.day for p in paid)]
        said = " ".join(w for w in re.findall(r"\w+", l.text) if not any(w in _words(i.client) for _, i, _ in its))
        if len(its) != 1 or any(r.search(said) for r in (NOT_A_REFUND, A_PURCHASE, A_DISCOUNT, SERVICE_FEE)):
            continue
        (number_in, i, paid), back = its[0], -l.amount
        again = next((c for c in lines if _cents(c) == -_cents(l) and c.day <= l.day and this_year(c) and not aside[id(c)] and names(i, c) and (number_in(c) or A_MISTAKE.search(l.text))), None)
        received = left.setdefault(id(i), max(sum(_share(p, i, claims).amount for p in paid), _expected_ttc(i) if any(_platform(p.text) for p in paid) else 0))
        if again or back <= received + TOL:
            left[id(i)] -= 0 if again else back
            matched |= {id(l), id(again)}
            proved.append((l, i, again))
    return proved


# What the user paid in the name and for the account of a client, and asks back at its price.
_OUTLAY = re.compile(r"debours|\b(?:avance|regle|paye)e?s?\b.{0,30}\bpour (?:votre|le) compte\b")
_IN_THEIR_NAME = re.compile(r"\bvotre (?:nom|compte)\b|\b(?:nom|compte) (?:de|du|des|d)\b")
_OF_ANY_OUTLAY = frozenset("debours facture factures frais votre compte client pour nom regle reglee regles reglees paye payee payes payees avance avancee avances avancees achat achats".split())


def _outlays(invoices: list[Invoice], lines: list[Movement], bills: list[Document], me: list[str]) -> dict[int, Movement | None]:
    """{id(line of an invoice that says an outlay): the debit that proves it, or None}. Three things make it no turnover: the line says it was paid in the name of the client, the account shows
    this very sum, and it went to the supplier that the line names. One debit proves one outlay, and a bill made out to the user is a cost of theirs."""
    found, spent = {}, set()
    for inv, line in ((i, l) for i in sorted(invoices, key=lambda i: (i.date, i.number)) if not i.is_credit_note for l in i.lines if l.amount_ht > 0 and _OUTLAY.search(_fold(l.label))):
        text, client = _fold(line.label), set(_words(inv.client))
        named = {w for w in _words(text) if len(w) > 3} - client - _OF_ANY_OUTLAY
        numbers = [n for n in re.findall(r"(?<!\d)\d{3,}(?!\d)", text) if not re.fullmatch(r"20\d\d", n)]
        theirs = lambda l: bool(named & set(_words(l.text))) or any(re.search(rf"(?<!\d){n}(?!\d)", l.text) for n in numbers)
        mine = any(d.invoice and abs(_expected_ttc(d.invoice) - line.amount_ht) < TOL and named & set(_words(d.issuer.name)) and any(_same_name(d.invoice.client, n) for n in me)
                   and not _client_in(inv.client, _fold(" ".join(l.label for l in d.invoice.lines))) for d in bills)
        found[id(line)] = next((l for l in lines if _cents(l) == -round(100 * line.amount_ht) and id(l) not in spent and l.day < _day(inv.date) + 60 and theirs(l)), None) if _IN_THEIR_NAME.search(text) and not mine else None
        spent.add(id(found[id(line)]))
    return found


_ORDERED = {"commande", "seance", "vente"}                    # who pays for one of them on a site or by card is not named by the bank
_NOT_DUE = re.compile(r"\bindus?\b")
# Why goods come back. When nothing says the trade, « REMB BAGUE TROP PETITE » is a sale undone and « REMB PIZZAS » a friend paid back.
_A_SALE_UNDONE = re.compile(r"\b(?:trop (?:petit|grand|court|long|large|etroit|serre)\w*|cass\w+|abim\w+|dechir\w+|perdue?s?|defaut|defectueu\w+|avoir|annul\w*|(?:ma |votre |sa )?commande n\w* \d+|echange|taille|pointure|retours?|colis|erreur|jamais recue?s?|non (?:recue?|conforme|livree?)s?)\b")
_COMES_BACK = re.compile(r"\bretours?\b(?! (?:de )?(?:vir\w*|prlv|prelevement|impaye|cheque|chq|pret|caution|vacances|week))")
_OF_THE_USER = re.compile(r"\b(?:commande|seance|vente)s?\W*(?:$|(?:n|no|numero)?\W*\d|annul|perdu|colis|retour)")          # « COMMANDE 1187 », not « COMMANDE FNAC »


_ADVANCED = re.compile(r"\bremb\w* (?:(?:de|des|du|la|le|les|l|frais|billets?|note|notes|vos|tes) )*(repas|restaurant|resto|hotel|parking|peages?|essence|carburant|courses|train|avion|taxi)\b")          # what a client had paid for the user


# Why money goes to somebody with the word of a refund when it is not a sale undone: it was lent, shared, kept as a guarantee, or paid for the user by a friend or a supplier.
_NOT_A_BUYER = re.compile(r"\b(?:prets?|prete\w*|emprunt\w*|avances?|avancee?s?|dettes?|dois|devais|cadeaux?|anniv\w*|(?:de|du|pour) noel|parts?|moitie|partag\w*|communs?|communes?|collecte|cagnotte|pot|groupee?s?|ensemble|cautions?|garantie|achats?|achetee?s?|commandee? pour|"
                          r"fournisseurs?|fournitures?|matieres?|materiel|outils?|outillage|merci|bisous?|bises|frais|courses|notes?)\b")


def _refunds_of_sales(debits: list[Movement], counted: list[tuple], work: set[str], me: list[str], works_on: vocabulary.Words, sold=lambda text: (), others: list[str] = (), goods=lambda l: False) -> list[tuple]:
    """Money given back whose wording says the sale (an order, sessions, a word of the work), to somebody who had paid at least as much, or whose order, or work called off, was paid
    through a site, a card terminal or in cash; and what a body that pays the user takes back (« RECUPERATION INDU »). [(debit, the payment that it lowers, its invoice or None)].
    `sold`: the goods of the user in a text (« REMBOURSEMENT BAGUE TROP PETITE »): the site or the shop named no buyer, so the sales without an invoice fall. `others`: labels and names of
    those who are something else for the user, they lent, deposited, billed or are paid. `goods`: this payment is a sale of goods."""
    refunds = [l for l in debits if _NOT_DUE.search(l.text) or (REFUND.search(l.text) or _COMES_BACK.search(l.text) and sold(l.text)) and not any(r.search(l.text) for r in (NOT_A_REFUND, NOT_A_TRANSFER, A_PURCHASE, A_DISCOUNT, SERVICE_FEE, OWN_MONEY))]
    if not refunds:
        return []
    mine, about, found, given = tuple(n for n in (frozenset(_words(n)) - COMPANY_WORDS for n in me) if n), work | _ORDERED | _IS_WORK, [], Counter()
    who = lambda party: set([w for w in party if w not in COMPANY_WORDS and _one(w) not in about][:2])         # a name comes first, then the reason
    payers = [(c, i, set(said), who(said), set(_words(i.client)) - LEGAL_FORMS if i else set()) for c, i in sorted(counted, key=lambda p: p[0].date) for said in [_party(c.text, mine)]]
    elsewhere = [_party(o, mine) for o in others]
    for l in refunds:
        party = _party(l.text, mine)
        name, words = who(party), set(party)
        theirs = [p for p in payers if p[0].day <= l.day and (name and name <= p[2] | p[4] or p[3] and p[3] <= words or p[4] and p[4] <= words)]
        said, trade = {_one(w) for w in words if not any(w in p[4] for p in theirs)}, set(map(_one, works_on.found(" ".join(party)))) if re.search(r"\bannul", l.text) else set()
        about |= trade
        if not theirs and not _NOT_DUE.search(l.text) and not _NOT_A_BUYER.search(l.text) and (things := {_one(w) for t in sold(l.text) for w in t.split()} & {_one(w) for w in party} - _ORDERED) and not any(o == name or len(o) > 1 and o <= words for o in map(who, elsewhere) if o):
            theirs = [p for p in payers if p[0].day <= l.day and not p[1] and goods(p[0])]
            said, about = said | things, about | things
        if not theirs and (_OF_THE_USER.search(l.text) or said & work - _ORDERED and (said & _ORDERED or "annul" in l.text) or said & trade) and not _NOT_DUE.search(l.text) and "groupee" not in l.text:
            theirs = [p for p in payers if p[0].day <= l.day and not p[1] and (_platform(p[0].text) or p[2] <= {"tpe", "terminal", "espece"})]
        advanced = _ADVANCED.search(l.text)
        if theirs and (said & about and not (advanced and _one(advanced[1]) not in work) or _NOT_DUE.search(l.text)) and sum(p[0].amount for p in theirs) + l.amount - given[id(theirs[0][0])] > -TOL:
            given[id(theirs[0][0])] -= l.amount
            found.append((l, *theirs[-1][:2]))
    return found


def _given_back(lines: list[Movement], invoices: list[Invoice], aside: dict, matched: set, me: list[str], bills: list[Document]) -> list[tuple[Movement, Movement]]:
    """Money received without an invoice, then its exact amount sent to the same person: an advance, a deposit, a mistake, whatever the words. Neither is
    turnover. [(credit, debit)]. A purchase is something else: it has its bill, its number, comes back, or a card and a cheque pay it."""
    figures, another = _names_with_figures([i.client for i in invoices]), _another_number(invoices)
    mine = tuple(n for n in (frozenset(_words(n)) - COMPANY_WORDS for n in me) if n)
    who = lambda l: [w for w in _party(l.text, mine, figures) if w not in COMPANY_WORDS | _SOLD]
    same = lambda a, b: bool(a and b) and a[0] in b and b[0] in a or any(n <= set(a) and n <= set(b) for n in names)
    names = {frozenset(w for w in _party(c, mine, figures) if w not in COMPANY_WORDS) for c in {i.client for i in invoices}} - {frozenset()}
    often = Counter((l.amount, tuple(who(l))) for l in lines if l.amount < 0)
    billed, found = {round(_expected_ttc(d.invoice), 2) for d in bills if d.invoice}, []
    credits = defaultdict(list)
    for c in lines:
        if c.amount > 0 and id(c) not in matched and not aside[id(c)] and not _platform(c.text):
            credits[_cents(c)].append(c)
    for l in lines:
        if l.amount < 0 and credits.get(-_cents(l)) and id(l) not in matched and round(-l.amount, 2) not in billed and often[l.amount, tuple(who(l))] < 3 and not another(l) and not any(r.search(l.text) for r in (NOT_A_TRANSFER, NOT_A_REFUND, A_PURCHASE)):
            its = next((c for c in reversed(credits[-_cents(l)]) if c.day <= l.day and c.date[:4] == l.date[:4] and (same(who(c), who(l)) or REFUND.search(l.text) and set(who(c)) & set(who(l)))), None)
            if its:
                credits[-_cents(l)] = [c for c in credits[-_cents(l)] if c is not its]
                found.append((its, l))
    return found


def _wages_in_advance(credits: list[Movement], lines: list[Movement], me: list[str]) -> list[tuple[Movement, Movement]]:
    """A client who becomes the employer: a transfer without a reason, and the next pay of this payer is lower than two others by this amount, to the cent. [(credit, that pay)]."""
    mine, pays = tuple(n for n in (frozenset(_words(n)) - COMPANY_WORDS for n in me) if n), defaultdict(list)
    who = lambda l: frozenset(_party(_PAID.sub(" ", l.text), mine)) - _PAYSLIP - _NO_TRADE
    for l in lines:
        if l.amount > 0 and _PAID.search(l.text) and who(l):
            pays[who(l)].append(l)
    following = lambda c: min((p for p in pays.get(who(c), ()) if p.day >= c.day), key=lambda p: p.day, default=None) if pays and not _PAID.search(c.text) else None
    return [(c, p) for c in credits for p in [following(c)] if p and p.day - c.day <= 45 and sum(_cents(o) == _cents(p) + _cents(c) for o in pays[who(c)]) > 1]


# A movement between two accounts of the same person, and the words of a payment that is not one.
BETWEEN_ACCOUNTS = re.compile(r"\b(?:interne|comptes?|depuis|transferts?|payouts?|epargne|livret|remuneration)\b")
_NOBODY = frozenset("bancaire bancaires depot general approvisionnement alimentation fonds bank deposit to pp account".split())
_FUNDS = re.compile(r"\b(?:virement|depot|deposit|approvisionnement|alimentation|recharge|fonds)\b")      # what the export of a platform calls the money that its user sends to it
_MOVED = frozenset("interne transfert transferts payout payouts remuneration professionnel sent received".split())
COMMISSION = re.compile(r"\bfrais (?:de )?(?:paypal|stripe|sumup|etsy|shopify|vinted|transaction|paiement)\b|\b(?:commissions?|fees?)\b(?! (?:d\W?intervention|de (?:change|mouvement)))")      # kept by a platform on each sale
NOT_A_TRANSFER = re.compile(r"\b(?:cb|carte|prlv|prelevement|cheques?|chq|retrait|dab|frais|cotisation|especes)\b")


def _own_transfers(bank_lines: list[Movement], names: list[str], docs: list[Document], in_pile, from_client) -> tuple[list[Movement], list[Movement], list[tuple], dict]:
    """Money that only changed accounts: a credit whose amount left another statement of the pile in the days before, like the payout of a
    platform next to the platform's own export of the sales. Returns (credits to leave out, credits to ask about, those to leave out and ask about:
    [(credit, the debit)], {id(payout): the file that may be the export it left}). It takes a label that says so on one side and nobody else's name
    on the other; equal amounts alone are a coincidence between two accounts in use, and two files that do not overlap may be one account. A payout is money of clients: only the export of its platform makes it a transfer, whatever left a bank account that week.
    `in_pile`: the label names a client or an invoice of the pile (_names_the_pile), whatever else it says. `from_client`: that client is called
    like a platform (« Brasserie du Malt »), and is a client like any other."""
    mine = {w for n in names for w in _words(n)}

    def says(l: Movement) -> int:
        """3: a transfer of one's own; 1: nobody is named; 0.5: somebody is, next to « compte » or « épargne »; 0: somebody else."""
        if l.amount > 0 and (from_client(l) or in_pile(l.text)):
            return 0
        if _from_oneself(l.text, names) or l.amount < 0 and "versement" in l.text:
            return 3
        if BETWEEN_ACCOUNTS.search(l.text):
            return 3 if l.amount < 0 or set(_words(_BANK.sub(" ", l.text))) <= _WHY | mine | _MOVED else 0.5
        return 0 if set(_words(l.text)) - _NOBODY or not _words(l.text) and _party(l.text) else 1           # « H&M » is somebody
    payout = lambda c: _platform(c.text) if c.amount > 0 and not from_client(c) and _from_oneself(c.text, names) != "own" else ""
    credits, content = defaultdict(list), defaultdict(list)
    for l in bank_lines:
        content[l.doc].append(l)
        if l.amount > 0 and not NOT_A_TRANSFER.search(l.text):
            credits[_cents(l)].append(l)
    months = {i: (min(l.date[:7] for l in ls), max(l.date[:7] for l in ls)) for i, ls in content.items()}
    overlap = lambda a, b: months[a][0] <= months[b][1] and months[b][0] <= months[a][1]           # a savings account may hold one line a month
    bare = re.compile(r"\W*retrait(?: (?:initie|bancaire|vers|sur|to|par l.utilisateur)\b.*)?\W*")
    # a debit that says nothing (« Virement bancaire », « Retrait ») is only looked at next to a payout: 0
    out = [(0 if NOT_A_TRANSFER.search(l.text) else says(l), l) for l in bank_lines if l.amount < 0 and -_cents(l) in credits and (not NOT_A_TRANSFER.search(l.text) or bare.fullmatch(l.text))]
    close = lambda c, l: c.doc != l.doc and -2 <= c.day - l.day <= 7
    wording = lambda l: re.sub(r"\d+", "#", l.text)              # an export cut into months writes its payouts the same way in each file
    arrived = Counter((k, p) for sure, l in out if sure for p in {payout(c) for c in credits[-_cents(l)] if close(c, l)} for k in (l.doc, wording(l)))
    a_bank = {i: any((BANK_WRITES.search(l.text) or l.amount < 0 and MONEY_OUT.search(l.text)) and not bare.fullmatch(l.text) for l in ls) for i, ls in content.items()}
    takes_fees = {i: any(l.amount < 0 and COMMISSION.search(l.text) for l in ls) for i, ls in content.items()}
    fees_of = {i: {_platform(l.text) for l in ls if l.amount < 0 and COMMISSION.search(l.text) and not MONEY_OUT.search(l.text)} for i, ls in content.items()}
    called = lambda doc, name: name in (_platform(re.sub(r"[\W_]+", " ", _file_name(docs[doc]))), _platform(docs[doc].issuer.name), *fees_of[doc])

    def export(l: Movement, name: str) -> str:
        """Is the file of this debit the platform's own export of the sales? "yes", "maybe" or "": its name or the debit says the platform, it holds
        commissions, or several of its debits are payouts of that platform elsewhere; a bank, or money sent to « compte perso », says the contrary."""
        named = name == _platform(l.text) or called(l.doc, name)
        if a_bank[l.doc] and name not in fees_of[l.doc] or OWN_MONEY.search(l.text) or _from_oneself(l.text, names):      # an account that keeps « Frais SumUp » may also have a card
            return "maybe" if named else ""
        other = _platform(l.text)
        return "" if other and not named else "yes" if named or takes_fees[l.doc] or max(arrived[(l.doc, name)], arrived[(wording(l), name)]) > 1 else "maybe"

    moved, ask, left, maybe = [], [], [], {}
    for sure, l in sorted(out, key=lambda x: (-x[0], x[1].date, x[1].text)):
        near = []
        for k, c in enumerate(credits[-_cents(l)]):
            if close(c, l) and (sure or payout(c)):
                name = payout(c)
                known = export(l, name) if name else ""
                if known == "maybe":
                    maybe[id(c)] = l.doc
                if known == "yes" or not name and (says(c) == 3 or overlap(c.doc, l.doc)):
                    near.append((2 if name else says(c), -abs(c.day - l.day), -k))
        if near and max(near)[0] + sure > 1.5:
            best = max(near)
            c = credits[-_cents(l)].pop(-best[2])
            if best[0] == 1 and sure == 3:
                left.append((c, l))
            else:
                (moved if best[0] > 1 else ask).append(c)
    gone, funds = {id(c) for c in moved}, defaultdict(list)
    for c in bank_lines:
        if c.amount > 0 and not a_bank[c.doc] and id(c) not in gone and _FUNDS.search(c.text) and not NOT_A_TRANSFER.search(c.text) and set(_words(c.text)) <= _WHY | _NOBODY:
            funds[_cents(c)].append(c)
    for l in bank_lines:                       # the bank pays a purchase made with PayPal: the export of PayPal, and no other file, shows the money that comes in for it
        if l.amount < 0 and a_bank[l.doc] and _platform(l.text):
            for c in [c for c in funds[-_cents(l)] if close(c, l) and abs(c.day - l.day) <= 3][:1]:
                funds[-_cents(l)].remove(c)
                (moved if called(c.doc, _platform(l.text)) else ask).append(c)
        elif l.amount < 0 and not names and not NOT_A_TRANSFER.search(l.text):      # the holder was not read: one name on both sides may be theirs
            for c in [c for c in credits[-_cents(l)] if close(c, l) and c.day >= l.day and not in_pile(c.text) and len(set(_party(l.text)) & set(_party(c.text)) - COMPANY_WORDS) > 1][:1]:
                credits[-_cents(l)].remove(c)
                ask.append(c)
    return moved, ask, left, maybe


# What a person writes next to a payment: the words are in vocabulary.py, private whatever the trade, or unless the trade sells it.
_SURE, _MAYBE = vocabulary.private("*", True), vocabulary.private("*", False)
_HOUSE_BILL = re.compile(r"\bfact\w* (?:de |d.)?(?:edf|engie|eau|gaz|elec\w*|internet|telephone)\b")
_RENT = re.compile(r"\bloyers?\b")
_BY_HAND = re.compile(r"\b(?:especes|cheques?|chq|remises?|rem|cb|cartes?|tpe)\b|\bremcb")
_BY_PHONE = re.compile(r"\b(?:inst|instantane|wero|paylib|lydia)\b")
_ASKED_FOR = _SOLD - {"location", "concert"} | {"acompte", "acomptes", "arrhes"}
_CROWD = re.compile(r"(?:clients?|clientes?|clientele|passagers|patients?|particuliers|acheteurs|eleves|familles)\b")
# What a family writes from abroad, in the languages most spoken by those who send money to France, and the French words that the other rules know.
_ABROAD = [(re.compile(rf"\b(?:{words})\b"), french) for words, french in (
    ("prezent|regalo|prenda de (?:natal|anos)|cadou (?:de|pentru)|geschenk|prenda (?=mana|filh\\w+|avo)|(?:birthday|wedding|xmas|christmas) gift|hediye", "cadeau"), ("od taty|from dad", "papa"), ("od mamy|from mum", "maman"), ("od (?:babci|dziadka|cioci|wujka|rodzicow|siostry|brata)", "aide famille"),
    ("czynsz|aluguel|aluguer|alquiler|affitto|chirie|miete|(?:room|flat|house|my|your|monthly) rent|rent for", "loyer"), ("urodzin\\w*|parabens|cumple\\w*|feliz aniversario|compleanno|la multi ani|geburtstag|happy birthday|dogum gunu", "anniversaire"),
    ("swieta|swiateczn\\w*|(?:feliz|bom) natal|feliz navidad|(?:buon|di) natale|craciun|weihnachten|merry christmas|iyi bayramlar|bayramin\\w*|aid (?:mabrouk|moubarak|el fitr|el kebir)|auguri", "joyeux noel"),
    ("para (?:os|as|los|las|el|la|o|a) (?:meninos?|meninas?|criancas|filhos?|filhas?|netos|ninos?|ninas?|hijos?|hijas?|nietos)|per (?:i|le|il|la) (?:bambini?|nipoti|figli[ao]?)|pentru copii|dla (?:dzieci|syna|corki|wnukow)|fur die kinder|for the (?:kids|children)|cocuklar icin", "argent de poche"),
    ("beijos|beijinhos|besitos|bacioni", "gros bisous"), ("(?:miet)?kaution|fianza|fianca|caucao|caparra|kaucja|(?:rent|rental|security|tenancy) deposit", "caution"), ("krankenkasse|krankenversicherung", "mutuelle"),
    ("(?:beitrags|rueck|ruck)?erstattung", "remboursement cotisations"), ("mesada|kieszonkowe|taschengeld|pocket money|harclik", "argent de poche"))]
_SOMEBODY = re.compile(r"\b(?:club|comite|cse|amicale|ligue|federation|foyer|hotel|restaurant|cafe|bar|brasserie|cinema|festival|compagnie|cie|residence|office|syndicat|union|theatre|domaine|chateau|village)\b")
_KITTY_OF_BUYERS = re.compile(r"\b(?:ulule|kisskiss\w*|tipeee|patreon)\b")
_A_FIRM = _NOT_MICRO - {"sa"} | {"sl", "srl"}      # « BESOS DISENO SL », wherever the name was cut; « SA PART » is no company
_A_SNACK = re.compile(r"(?:pizza|resto|covoit)\w*")          # « PIZZA ROMA », « MARIO PIZZA »: a shop, when no reason follows
_A_PLACE = re.compile(r"(?:campings?|bowling|gites?|piscine|sushi|snack|traiteur)\b")
_THEN = r"\bmotif\b|\bref\w*\b|\s[-–|]\s"            # what comes after the payer in a label
# The trades whose clients are companies. Any other one, or one that nobody names, may work for private people.
_FOR_COMPANIES = re.compile(r"\b(?:redac|redig|relect|copywrit|journalis|web|sites?\b|internet|informati|logiciel|developpe|communication|marketing|community|referencement|seo\b|graphi|identite visuelle|ressources humaines|rh\b)")
_FOR_PEOPLE = re.compile(r"\b(?:cours|lecons?|soutien|domicile|particuliers?|mariages?|depannage|initiation)\b")
_SAYS_NO_TRADE = frozenset("bnc bic freelance independant independante activite liberale prestation prestations service services vente ventes marchandise marchandises mixte micro entrepreneur entreprise auto".split())
_one = lambda w: w.rstrip("sx")
# A header says who does the work, and a client what is done: « graphiste » and « GRAPHISME », « peintre » and « PEINTURE », « musicien » and « MUSIQUE ».
_DOER = re.compile(r"(?:is[tm]e|eu(?:r|se)|rice|i(?:er|ere|en|enne)|re|ue|e)$")
_DONE = "age ement ure ion isme ite erie ie e".split()
_SHORT_TRADES = {"dj", "vtc", "web", "seo"}
_ANY_WORK = {_one(w) for w in _SOLD - {"mission", "stage", "stages"}} | {"gateau", "atelier", "formation", "audit", "commission"}        # when nobody says what the user does


_A_NAME = re.compile(r"\b(?:à|au|aux|avec|chez|de|des|du|pour|d['’]) ?(?:M\.|Mme)? ?[A-ZÀ-Þ][\w'’-]+")


def _what_is_done(header: set[str]) -> set[str]:
    """« graphiste » -> « graphisme », with the endings that it does not have."""
    roots = {_DOER.sub("", w) for w in header if len(w) > 6 and _DOER.search(w)}
    return {r + end for r in roots for end in _DONE} | {r[:-1] + "que" for r in roots if r.endswith("c")}


def _work_words(activities: list[str], invoices: list[Document], trade: vocabulary.Words) -> set[str]:
    """The words of the work, from the header, the answer of the user and the lines billed, whole or cut (« MATHS », « TRAD »); « cours » is not « courses ».
    A line also says where and for whom: « Mission à Rennes », « Portrait de Bastien », « Affiche maison de quartier »; what is private for most people is not the work because one line says it."""
    billed = {w for t in {l.label for d in invoices for l in d.invoice.lines} for w in _words(_A_NAME.sub(" ", t))}
    header = {_one(w) for w in _words(" ".join(activities))}
    work = {_one(w) for w in {*_words(" ".join(activities)), *(w for w in billed if w not in _MAYBE or w in trade)} if (len(w) > 3 or w in _SHORT_TRADES) and w not in _PERIOD | OWN_WORDS | _SAYS_NO_TRADE}
    return work and (work | _what_is_done(header & work) | {w[:k] for w in work for k in range(4, len(w))} | {w for w in ("loyer", "course", "traitement", "anniversaire", "sinistre", "succession") if w in trade} | {"atelier" for w in work if w.startswith("format")}) - {"part"}


def _trade_of(activities: list[str], invoices: list[Document], credits: list[Movement]) -> tuple[vocabulary.Words, bool]:
    """(what the clients of this person write, do the papers say it?), by the printed activity and by the lines of a quarter of the invoices: a word on one of them says less. Without a trade in the activity, by what three payers
    name, and a third of them: « DJ », « yoga »; without any of these, by any line."""
    lines, by, payers = Counter(t for d in invoices for t in {_fold(l.label) for l in d.invoice.lines}), defaultdict(dict), set()
    if not vocabulary.headers(" | ".join(map(_fold, activities))):
        for l in credits:
            name, *why = _whole_names(l.text) or [""]
            payers.add(name)
            for w in vocabulary.headers(" ".join(why)):
                by[w].setdefault(name, l)
    told = [*map(_fold, activities), *(t for t, n in lines.items() if 4 * n >= len(invoices))]
    told = told if vocabulary.headers(" | ".join(told)) else list(lines)
    by_payers = [w for w, of in by.items() if len(of) > 2 and 3 * len(of) >= len(payers) and _over_time(of.values())]
    return vocabulary.of_trades((*told, *by_payers)), bool(vocabulary.headers(" | ".join(told)))


def _works_for_companies(activities: list[str], invoices: list[Document]) -> bool:
    """Everything that this person says they do is work for companies: « Rédaction web et cours de yoga » is not, and « BNC » says nothing."""
    parts = lambda texts: [p for t in texts for p in _PARTS.split(_fold(t)) if set(_words(p)) - _SAYS_NO_TRADE]
    does = parts(activities) or parts({l.label for d in invoices for l in d.invoice.lines})
    return bool(does) and all(_FOR_COMPANIES.search(p) and not _FOR_PEOPLE.search(p) for p in does)


# Words that leave a doubt on a credit, and that a sale may be about.
_MAY_BE_SOLD = re.compile(r"\b(?:anniv\w*|cadeau|maman|papa|sinistre|succession|indemni\w+(?! (?:de )?stage)|remuneration|paie|apport|traitement)\b")


def _bought_for(text: str) -> bool:
    """« M ROCHAS PAUL COLLIER ANNIVERSAIRE », « THEIERE CADEAU »: a thing stands between the payer and the birthday or the present, and it is no meal nor share."""
    who, *why = re.split(_THEN, re.split(r"\b(?:cadeaux?|anniv\w*)\b", text)[0])
    return bool({*_whole_names(who)[2:], *_words(" ".join(why))} - _TRANSFER_WORDS - _WHY - OWN_WORDS
                - set("argent budget cagnotte cheque commun commune depense depenses entre fete frais ma part partage pour participation petit pot proches repas resto restaurant soiree son sa ses ton ta tes week end weekend".split()))


def _names_a_sale(text: str, work: set[str], trade: set[str], to_user: bool, header: str = "", says: str = "") -> bool:
    """A label left in doubt that also proves a sale: « PAIE FACILE SARL FACTURE 12 », « GATEAU ANNIVERSAIRE » for a pastry cook, « TRAITEMENT » for somebody who treats wood.
    `trade`: the words of the `header` alone, for the bodies that pay everybody. `to_user`: it names the user, whose birthday it may be. `says`: what _Wordings reads in it, when a person pays."""
    if says == "always" and not INVOICE_NAMED.search(text) or any(r.search(text) for r in (_BACK, SENT_BACK, _SAVED, _HOUSE_BILL, MONEY_OUT)):
        return False
    if says != "work" and vocabulary.bodies(text).get("shared_costs", ([],))[0] and not INVOICE_NAMED.search(text):
        return False                             # « LEETCHI CADEAU FERDINAND »: what friends collected
    if _BODY.search(text):                   # « MUTUELLE DU PHARE PRESTATIONS REDACTION » for a writer
        said = {_one(w) for w in set(_words(text)) - _OFFICE}
        trains = _HELPS[2][0].search(text) and _HELPS[2][1].search(header) and (not to_user and _CIVIL.search(text) or not _TO_A_PERSON.search(re.sub(r"\baif\b", " ", text)) and said & trade - {"prestation"})          # « FRANCE TRAVAIL AIDE FORMATION MME ROLLET » pays for her
        return bool(trains) or not _TO_A_PERSON.search(text) and bool(said & trade - {"prestation"} or not _INSURANCE.search(text.replace("msa", "")) and said & {"atelier", "seance"})      # « CAF DU VAR PRESTATIONS » is what it calls an allowance
    rest = re.sub(_LOAN, " ", _MAY_BE_SOLD.sub(" ", text))
    return bool(INVOICE_NAMED.search(text) or not MAYBE_TURNOVER.search(rest) and not NOT_TURNOVER.search(rest)
                and (says == "work" or {_one(w) for w in set(_words(rest)) - _PAYSLIP - {"conseil"}} & work or re.search(r"\bprestations?\b", rest) or not to_user and any(w in work and w in text for w in ("traitement", "sinistre", "succession"))
                     or "sinistre" in text and not to_user and _CIVIL.search(text) and re.search(_REPAIRS, header)          # the damage of somebody else
                     or (any(w in work and w in text for w in ("cadeau", "anniversaire") if w == "cadeau" or "cadeau" not in text) or re.search(r"\b(?:cadeau(?! (?:de|d|du|pour)\b)|anniversaire)\b", text) and _bought_for(text)) and not to_user and not re.search(r"\b(?:joyeux|bon|bisous?)\b", text)))


def _explains_the_year(invoices: list[Document], paid_by: dict, year: int) -> bool:
    """Three invoices of the year or more, half of them paid, and no number missing between them: one may be, when there are six. The year is not the
    number, wherever it stands: « FA-009/2026 »."""
    billed = [d.invoice for d in invoices if d.invoice.date[:4] == str(year)]
    sales = [i for i in billed if not i.is_credit_note]
    series = defaultdict(list)
    for i in billed:
        if found := re.findall(r"\d+", i.number):
            series[re.sub(r"\d+", "#", i.number)].append([int(n) for n in found])
    missing = 0
    for numbers in series.values():
        counts = [c for c in zip(*numbers) if set(c) not in ({year}, {year % 100})] or [(0,)]
        missing += max(counts[-1]) - min(counts[-1]) + 1 - len(numbers) if len(set(counts[-1])) > 1 or len(counts) < 2 else 0
    return len(sales) > 2 and 2 * sum(id(i) in paid_by for i in sales) >= len(sales) and bool(series) and missing <= len(billed) // 6


_OCCASION = re.compile(r"(?:bon |joyeux )?(?:anni|aniv|mariage|bapteme|communion|naissance|noel|evjf|evg|fete|soiree|retraite|noces|\d+ ans)")          # when, not what
_SHARE = re.compile(r"\b(?:moitie|moit|1/2|demi|parts?|participation|partages?|coloc\w*)\b")
_OF_A_PRICE = re.compile(r"\b(?:acomptes?|soldes?|arrhes|devis|mensualites?|\d+ sur \d+|x ?\d+|main d.?oeuvre|(?:sans|hors) (?:la )?cautions?)\b")
_OF_AN_ORDER = re.compile(r"\b(?:merci|echeance|pour \d+|\d+ ?p(?:ers\w*)?|\d+ couverts|\d+(?:eme?|e|er|ere)? (?:fois|versement)|rdv|rendez vous|heures?|\d+ ?h|jours?|journees?|commandes?|cde|cmde)\b")
_AN_OLD_THING = re.compile(rf"{_ADVERT.pattern}|\b(?:achat|vente|revente|rachat|vinted|brocante)\b")
_NAMES_NOTHING = _PERIOD | BANK_WORDS | _ACCOUNT | OWN_WORDS | _TRANSFER_WORDS | frozenset("""pour par sur avec sans et ou mon ma mes ton ta tes son sa ses notre nos votre vos ce cette ces un une il elle je tu on nous vous est suite selon ok oui stp svp
hier demain samedi dimanche lundi mardi mercredi jeudi vendredi matin midi soir bonjour bonsoir cordialement ci joint comme convenu merci beaucoup reglement regler paye payer total montant somme argent achat achats vente ventes""".split())
A_TRIP = 300                   # beyond, what is private for most people is asked, not only said
A_MEAL = 100                   # the share of a meal or of a day out: beyond, « RESTO » or « WEEK END » may be what the user worked for, when nobody says the trade
_A_BILL = re.compile(r"(?:loyers?|charges|edf|elec\w*|gaz|eau|chauffage|internet|fibre|forfait|abonnements?|assurance|mutuelle|garage|maison|appart\w*|(?:credit|pret) \w+)$")      # of a house, or of a workshop
_OUR_SHARE = re.compile(r"(?:ma|ta|sa|notre|nos|mes) (?:cote |quote )?parts?\b|on (?:partage|divise)")
_GIFT = frozenset("argent bon beau belle enveloppe cheque petit petite gros grand super organisation orga preparation liste urne famille voila voici gros".split())
_A_PRESENT = re.compile(r"\b(?:cadeaux?|kdo|cado)\b")
_A_VOUCHER = re.compile(r"\b(?:bons?|cartes?|cheques?|chq) (?:d.)?(?:cadeaux?|kdo)\b")      # sold by a shop, a masseuse, a teacher
_SEASON = re.compile(r"\bnoel$|bonnes? (?:et heureuse )?(?:annee|fetes)|joyeu\w* (?:noel|fete)|bon (?:noel|reveillon)|meilleurs? voeux")      # what clients write as well
_THEIR_OWN = re.compile(r"\b(?:pour|pr|de|a|chez) (?:ma|mon|mes|notre|nos) (?:petits?[ -]|petites?[ -]|grands?[ -]|belles?[ -]|beaux?[ -])?(?:filles?|fils|enfants?|puce|grande?|petite?|bebe|garcons?|mari|femme|mere|pere|maman|papa|parents|copains?|copines?|amie?s?|freres?|soeurs?|compagn(?:on|e)|conjointe?|epou(?:x|se)|niece|neveu)\b|\b(?:ma|mon) (?:fille|fils)\b(?! \w*cheri)")      # « COURS DE GUITARE POUR MA FILLE »: of the payer
_A_STAY = re.compile(r"(?:location|loc|sejour|sortie|voyage|vacances) \w")            # « CHLOE MARCON LOCATION ANNECY »: a friend, and where they went; « MARTIN LOCATION » is a firm
_JOINED_TO_A_NAME = frozenset("et ou le el al ben bel van von der den dos das da di ait st saint mac mc".split())


_some_work = lambda words: [w for w in words if not re.match(r"loyers?$|courses?$", w) and w not in _OUTINGS]          # half of the gas is billed by a plumber, half of the shopping by nobody
_a_business = lambda w: w in COMPANY_WORDS - {"maison"} or any(r.match(w) for r in (_SOMEBODY, _CRAFTS, _TRADE_NAME, _A_PLACE))


_A_REFERENCE = re.compile(rf"\b(?!(?:{'|'.join(vocabulary.numbers())})\b)\d{{3,}}")      # not « PEUGEOT 208 »


class _Wordings:
    """What the wording of a credit says, by the words that people write (vocabulary.py), in this order: "always" private, whatever the trade, unless the thing that was sold stands beside it ("doubt": some trade sells what stands beside it); "work", what the clients of this
    trade write; "private", unless the trade sells it; "asks", something that is none of these; "" for nothing. When neither the activity nor the lines of the invoices name the trade, what any trade of the `category` sells leaves a doubt."""

    def __init__(self, names: list[str], does: list[str], invoices: list[Document], work: set[str], trade: vocabulary.Words, told: bool, category: str, goods: bool):
        self.to_me, self.mine = _receiver(names), {w for n in names for w in _words(n)}
        self.trade = trade
        self.work, self.goods, self.known = work, goods, told
        self.anybody = None if told else vocabulary.of_category(category)
        self.header, does = {_one(w) for a in does for w in _words(a)}, _fold(" ".join(does))
        self.done = _DONE_ON - {"location", "animation"} if _CRAFTS.search(does) else set()
        self.billed = {_one(w) for t in {l.label for d in invoices for l in d.invoice.lines} for w in _words(t)} - _ACCOUNT - _PERIOD
        self.cuts, self.seen = {}, {}

    def payer(self, text: str) -> tuple[str, str, bool, bool]:
        """(who, why, a title says that it is a person, a word says that it is a business). « VIR SEPA M ET MME JACOB RENE TABLEAU » -> « … jacob rene », « tableau »: two words name somebody, or one after a title when
        the next one is a word that people write. « VIR GRAND OCEAN CAMPING » and « LE GOFF PLOMBERIE » are whole names; « INST INES CHABROL BOWLING » is not."""
        text = _A_REFERENCE.sub("000", text)     # each transfer has its own and none is read here: the same words are read once
        if text not in self.cuts:
            parts = re.split(_THEN + r"|\s:\s", text.replace("de la part de", ""))
            while len(parts) > 1 and not set(_words(parts[0])) - _TRANSFER_WORDS:      # « VIREMENT EN VOTRE FAVEUR - MME DURAND - LOYER »
                parts.pop(0)
            who, title, named, end = parts[0], _CIVIL.search(parts[0]), [], 0
            titled = bool(title) and not set(_words(who[:title.start()])) - _TRANSFER_WORDS - _ACCOUNT and not set(_words(text)) & _NOT_MICRO
            opens = lambda rest: any(words.found(rest, first=True) for words in (_SURE, _MAYBE, self.trade or self.anybody))
            for m in re.finditer(r"(?!(?<=\d)[a-z]\b)[^\W\d_]+", who):       # not the « S » of a reference
                w, after = m.group(), who[end:]
                if titled and m.start() < title.end() or w in _TRANSFER_WORDS or w in BANK_WORDS or w in _JOINED_TO_A_NAME or w in ("d", "l", "o") or w == "m" and not named or _CIVIL.fullmatch(w) and w != "m":
                    continue
                if len(named) > 1 and (w in _FIRST_NAMES or re.match(rf"\W+(?:et|ou)\W+{w}\b", after)):
                    end = m.end()
                    continue
                if (len(named) > 1 or len(w) > 1 and named and (title or "," in after) and w not in _FIRST_NAMES and (w in _ASKED_FOR or w in self.done or opens(who[m.start():]))) and (title or _BY_PHONE.search(who) or self.mine & {*named} and (w in self.done or _one(w) in self.work) or self.known and named[0] in _FIRST_NAMES and _A_STAY.match(who, m.start()) or not _a_business(w)):
                    parts[:1] = who[:end], after
                    break
                named.append(w)
                end = m.end()
            who = parts[0]
            first = [w for w in re.findall(r"[^\W\d_]+", who) if w not in _TRANSFER_WORDS and (w not in BANK_WORDS or w in ("la", "les"))][:2]
            company = not titled and bool(_A_SCHOOL.found(who) or set(_words(who)) & (COMPANY_WORDS | _NOT_MICRO | {"syndic", "copropriete"}) - {"maison"} or set(_words(text)) & _A_FIRM or first[:1] < first and first[0] in ("la", "les", "aux", "chez") and not any(first[1] in words for words in (_RELATIVES, _ABOUT_PEOPLE)) or any(r.search(who) for r in (_PUBLIC, _SOMEBODY, _KITTY_OF_BUYERS)) or RENTAL_PAYOUT.match(" ".join(first)) or any(_a_business(w) for w in named[1:] if w not in self.mine) or len(parts) == 1 and not _BY_PHONE.search(who) and any(map(_A_SNACK.fullmatch, (*named[:1], *named[-1:]))))
            why = " ".join(parts[1:])
            if len(first) == 1 and not why and not titled and first[0] in _MAYBE:      # « VIR SEPA COURSES » names nobody
                who, why, company = "", who, False
            self.cuts[text] = who, why, titled, company
        return self.cuts[text]

    def says(self, text: str, amount: float = float("inf")) -> str:
        key = _A_REFERENCE.sub("000", text), amount <= A_MEAL
        if key not in self.seen:
            self.seen[key] = self._read(self.to_me.sub(" ", key[0]), amount <= A_MEAL)
        return self.seen[key]

    def of_a_person(self, text: str, amount: float) -> str:
        """What it says when a person pays: an insurer that writes « GARAGE » is no client of a body shop, and « PME ATLAS PAIE MME VASSEUR » may be a salary for who does the pay of others."""
        who, _, titled, company = self.payer(text)
        return "" if company or not titled and (_A_BODY.found(who) or _PAID.search(text)) else self.says(text, amount)

    def somebody(self, text: str) -> bool:
        """A first and a last name, then a reason."""
        who, reason, titled, company = self.payer(text)
        return not company and bool(reason) and (titled or bool(set(_words(who)) & _FIRST_NAMES))

    def sells(self, reason: str) -> bool:
        return any(w not in _ACCOUNT for w in self.trade.found(reason)) or bool({_one(w) for w in _words(reason)} & self.billed)

    def first(self, text: str, amount: float) -> bool:
        """Counted, because no paper says the trade, and to check before the others: what no client writes."""
        says, reason = self.says(text, amount), self.payer(text)[1]
        return says == "asks" or not says and not self.payer(text)[3] and bool(_MAYBE.found(reason)) and not self.sells(reason)

    def _bought(self, reason: str) -> bool:
        """Something that nobody shares nor wishes stands before the occasion."""
        before = next((reason[:m.start()] for m in re.finditer(r"[a-z]+", reason) if _OCCASION.match(m.group()) or _A_PRESENT.match(m.group())), "")
        return any(w not in _NAMES_NOTHING and w not in _FIRST_NAMES and w not in _MAYBE and w not in _GIFT for w in re.findall(r"[a-z]{3,}", before))

    def _read(self, text: str, small: bool) -> str:
        who, reason, titled, company = self.payer(text)
        if VOUCHERS.search(text) and not titled:
            return ""
        body = not titled and who in _A_BODY     # neither a friend at the restaurant, nor somebody whose reason tells nothing
        reason, whole = (_THEIR_OWN.sub(" ... ", t) for t in (reason, text))
        always, maybe = ([], []) if company else (_SURE.found(reason if titled else whole), _MAYBE.found(reason))
        # « AIDE MENSUELLE » is what the clients of a home help write, and « MOITIE ELECTRICITE » those of an electrician; half of a rent stays private
        always = [g for g in always if " " not in g or not any(w == g or _SHARE.match(g) and not _RENT.match(w) for w in self.trade.found(g))]
        inside, soft = {w for group in always for w in group.split()}, {x for w in maybe for x in (w, *w.split())}
        said = reason if titled else " ".join(w for w in text.split() if w not in _FIRST_NAMES)          # « M CARLIER JEAN LOYER » buys no jeans
        sold = [w for w in [*self.trade.found(said), *(w for w in re.findall(r"[a-z]{4,}", said) if _one(w) in self.work and w not in _PERIOD and w not in BANK_WORDS)] if not set(w.split()) <= inside]
        if always:                               # « SOIN VISAGE CADEAU MAMAN » is a sale; not « ANNIVERSAIRE PAPA » for a caterer, nor « MOITIE LOYER ET COURSES » for a sports coach
            shared = any(w not in _ABOUT_PEOPLE for w in always)
            beside = lambda found: any(not _OCCASION.match(w) and not (w in soft and (shared or w in _OUTINGS)) and not set(w.split()) <= inside for w in found)
            ours = any(map(_OUR_SHARE.match, always))          # « MA PART DU DJ » pays the DJ
            return "work" if (any(_one(w) in self.header for w in sold) if ours else beside(sold)) else "doubt" if self.anybody and not shared and beside(self.anybody.found(reason)) and not ours else "always"
        if sold:                                 # « COURS PIANO DE LOUISE MOITIE »: each word of the trade is also one of a family that shares
            return "private" if not company and all(w in soft for w in sold) and (_SHARE.search(reason) and not (_some_work(sold) and all(w in sold or _SHARE.match(w) for w in maybe)) or (_A_PRESENT.search(reason) or self.mine & set(_words(text))) and all(_OCCASION.match(w) for w in sold)) else "work"
        if company or not body and _A_VOUCHER.search(whole):
            return "" if company else "work"
        perhaps = [w for w in self.anybody.found(reason) if not _OCCASION.match(w) and not _RENT.match(w)] if self.anybody else []
        rest = [w for w in re.findall(r"\b[a-z]{2,}\b", _SEASON.sub(" ", reason)) if w not in _NAMES_NOTHING]
        if maybe and (set(re.findall(r"[a-z]+", reason)) - soft) & (_ASKED_FOR | self.done) and not _SHARE.search(reason):
            return ""                            # « COURS PIANO », and « REMPLACEMENT TABLEAU » for a craftsman
        if maybe and all((_OCCASION.match(w) or _A_PRESENT.match(w)) and w != "retraite" for w in maybe) and self._bought(reason):
            return ""                            # « THEIERE CADEAU », « CHIGNON BAPTEME », « SOLDE MARIAGE »: the thing, then the occasion
        if maybe and not self.goods and _ADVERT.search(reason):
            return "private"                     # « GUITARE YAMAHA LBC »: nobody sells services there
        if maybe and not (self.anybody and _OF_A_PRICE.search(reason)) and not all(map(_SEASON.match, maybe)):
            alone = any(map(_RENT.match, maybe)) or (_AN_OLD_THING.search(reason) and not self.goods if all(w in _THINGS for w in maybe) else small and not body or any(w in _RELATIVES for w in maybe))
            share = _SHARE.search(reason)
            if not perhaps or all(w in soft for w in perhaps) and (alone or share) or share and all(set(w.split()) & soft for w in perhaps):
                return "private"
            return ""
        return "asks" if rest and not body and not perhaps and not any(r.search(reason) for r in (_OF_A_PRICE, _OF_AN_ORDER)) and reason not in _BUSINESS else ""


_A_SCHOOL = vocabulary.Words(vocabulary.BODIES["public_payer"][0])          # towns, schools and their cooperatives
_A_BODY = vocabulary.Words(*(vocabulary.BODIES[k][0] for k in ("benefits", "renovation_aid", "work", "health", "retirement", "insurance", "tax", "loans", "public_payer")))
_THINGS, _RELATIVES, _BUSINESS = vocabulary.private("sold", False), vocabulary.private("relation", False), vocabulary.Words(vocabulary.BODIES["body_pays_work"][1])
_OUTINGS = vocabulary.private("outings", False)
_ABOUT_PEOPLE = vocabulary.Words(*(vocabulary.PRIVATE[k][0] for k in ("relation", "wishes")))


WAGE_VARIES, A_WAGE = 0.025, 1000


def _who_pays(me: list[str], invoices: list[Document], paid_by: dict, bills: list[Document], activities: list[str], work: set[str], wording: _Wordings, sells_goods: bool, year: int, in_pile, credits: list[Movement], paid: list[tuple[Movement, bool]]):
    """What a credit without an invoice is, from who pays and why. 4: it names a client or an invoice; 3: something says trade, or the payer is a
    company, or it is money paid in by hand; 2: nothing says why. These count. 1: a person, when the pile explains the year and the user works for
    companies, or what looks like a wage; 0: private money, a purchase between people, a relative, a supplier who gives back, an employer. `credits`: those without an invoice; `paid`: those whose label says pay, and whether it is sure."""
    sales = [d.invoice for d in invoices if not d.invoice.is_credit_note]
    clients = {_fold(i.client.strip()) for i in sales}
    cheapest = min((_expected_ttc(i) for i in sales), default=0)
    explained = _explains_the_year(invoices, paid_by, year)
    # who works for companies has private clients too when the pile says so: a title, names of two words (« Ahmed Belkacem », and « Lundi Matin »), or many strangers who pay
    plain = [c for c in clients if len(c.split()) == 2 and not set(_words(c)) & COMPANY_WORDS]
    for_companies = explained and not (sells_goods or not _works_for_companies(activities, invoices) or 2 * len(plain) > len(clients) or any(_CIVIL.match(c) or _CROWD.match(c) for c in clients))
    strangers = len({frozenset(_words(l.text)) - _PERIOD for l in credits if _CIVIL.search(l.text)}) > 4
    known = {w for c in clients for w in _words(c) if len(w) > 3} - COMPANY_WORDS

    family = _last_names(me)
    billed = defaultdict(float)
    for d in bills:
        if who := frozenset(_words(d.issuer.name)) - COMPANY_WORDS - LEGAL_FORMS:
            billed[who] += _expected_ttc(d.invoice)
    received = [(set(_words(l.text)), l.amount) for l in credits] if billed else []
    suppliers = [n for n, owed in billed.items() if sum(a for words, a in received if n <= words) < owed + TOL]      # a platform bills its commission, and pays far more
    to_me = _receiver(me)

    # who pays a salary pays the bonus and the travel costs too. A wage is also a wage by its amounts: the whole year, nearly the same and never quite.
    # A delivery platform, a publisher or a clinic pays each month as well, and varies more.
    says_pay = _TRANSFER_WORDS | _PLAIN | _PAYSLIP | {"salaire", "salaires", "paie", "note", "cachet", "cachets"}
    slips = defaultdict(set)                     # « REMUNERATION » alone is a salary when it comes back
    for l, sure in paid:
        for t in filter(str.strip, _PAID.split(l.text)):
            slips[frozenset(_words(re.split(_THEN, t)[0])) - says_pay] |= {l.date[:7]} | ({"sure"} if sure else set())
    employers = {who for who, seen in slips.items() if who and ("sure" in seen or len(seen) > 2)}
    by_payer = defaultdict(list)
    for l in credits:
        by_payer[frozenset(_words(l.text)) - _TRANSFER_WORDS - _PERIOD].append(l)
    months = lambda ls: len({l.date[:7] for l in ls})
    wages = set()
    for who, ls in by_payer.items() if invoices else ():       # without an invoice, a client who pays the same each month looks like it
        usual = sorted(l.amount for l in ls)[len(ls) // 2]
        pay = [l for l in ls if abs(l.amount - usual) <= usual * WAGE_VARIES]
        if who and usual >= A_WAGE and months(pay) == len(pay) > 10 and 2 * len({l.amount for l in pay if l.amount % 1}) > len(pay):
            wages.add(who)
    # the same sum every month, which is not a price that the user bills, and what an invoice still open is worth, at once or in two or three transfers
    prices = {round(100 * _expected_ttc(i)) for i in sales}
    steady = {id(l): months(ls) for ls in by_payer.values() if len({l.amount for l in ls}) == 1 and _cents(ls[0]) not in prices for l in ls}
    due = [(_expected_ttc(i), _day(i.date)) for i in sales if id(i) not in paid_by]
    owed = {id(l) for ls in by_payer.values() if len(ls) < 4 for some in (ls, *([l] for l in ls)) if any(abs(sum(l.amount for l in some) - a) <= 1 and day <= some[0].day for a, day in due) for l in some}

    def reads(text: str, l: Movement) -> int:
        text = to_me.sub(" ", re.sub(r"\bchez ?:\W*\w+", " ", text))       # the bank of the payer
        words, (who, why, titled, business) = set(_words(text)), wording.payer(text)
        payer, reason = ([w for w in _words(part) if w not in _TRANSFER_WORDS] for part in (who, why))
        relative = _a_relative(who, titled, family) and not (in_pile(text) and not family & set(_whole_names(who)))          # « Maman Louve » is a client
        at_home = relative and not in_pile(text)                 # « M FERREIRA JOSE PART MENAGE » for Maria Ferreira, who cleans houses
        for_work = not at_home and ({_one(w) for w in words} & work or words & _ASKED_FOR)
        says, named = wording.says(text, l.amount), INVOICE_NAMED.search(text) and not _HOUSE_BILL.search(text)
        first = next((w for w in re.findall(r"[^\W\d_]+", who) if w in ("la", "le", "les", "l", "aux") or payer and w == payer[0]), "")
        again = steady.get(id(l), 0)
        a_name = titled or bool(payer) and first == payer[0] and not re.search(rf"\b{payer[0]} (?:du|des)\b", who)      # « La Cantine Bleue » and « Théâtre du Lavoir » are not a person
        if says in ("always", "doubt") and in_pile(who) and why not in _SURE:
            says = ""                            # « MAMAN LOUVE » is the name of a client
        if not named and (says in ("always", "doubt") or a_name and says == "private" and _RENT.search(why)):
            return int(says == "doubt")                             # a relative, or a tenant, may be a client of the pile as well
        if named or in_pile(" ".join(w for w in text.split() if not relative or re.search(r"\d", w))):
            return 4                             # and pays an invoice with its number, or its amount
        if any(e <= words and not words - e - says_pay for e in employers) and not {_one(w) for w in words - _PAYSLIP} & work:
            return 0
        if not for_work and any(e <= words and not words - e - says_pay for e in wages):
            return 1                             # unless it was declared (_declared_with)
        if any(n <= set(payer) and not set(_words(_BACK.sub(" ", who))) - n - _TRANSFER_WORDS - COMPANY_WORDS - LEGAL_FORMS - _PLAIN for n in suppliers) and not _PUBLIC.search(text) and (not for_work or _BACK.search(text)):
            return 0
        if business or not payer and says != "private" or id(l) in owed and (not relative or in_pile(text)):
            return 3
        if says == "private":
            return 0
        if _BY_HAND.search(text) and not (relative or titled) or for_work or says == "work" and not at_home:
            return 3
        if relative or a_name and family & set(reason):      # « EDITIONS DU PHARE EXEMPLAIRE » names the author it pays
            return 1
        if words & known:
            return 3
        if says == "asks" and len(sales) > 4 and (titled or a_name and (_BY_PHONE.search(text) or payer[0] in _FIRST_NAMES)):
            return 1
        if for_companies and a_name and again > 5:
            return 0
        return 1 if for_companies and not strangers and (titled or a_name and reason and l.amount < cheapest / 2) else 2
    said, by_name = {id(l): max(reads(t, l) for t in l.text.split(" | ")) for l in credits}, defaultdict(list)
    for l in credits if 0 in said.values() else ():
        by_name[frozenset(_whole_names(wording.payer(l.text)[0])[:2])].append(id(l))
    said.update(dict.fromkeys(_same_share([l for l in credits if said[id(l)] < 3], [l for l in credits if said[id(l)] == 0]), 0))
    for its in by_name.values():                 # a friend: every reason that this payer ever gave is private, and at least as many transfers say one as say nothing
        if {said[i] for i in its} == {0, 2} and 2 * sum(said[i] == 0 for i in its) >= len(its):
            said.update(dict.fromkeys(its, 0))
    return lambda l: said[id(l)]


_POTS = frozenset("lydia sumeria paypal paylib".split())
_POT_WORDS = _TRANSFER_WORDS | LEGAL_FORMS | _PLATFORM_NAMES | _POTS | frozenset("solutions cie sca depuis compte solde retrait".split())


def _own_pot(credits: list[Movement], invoices: int) -> set[int]:
    """By ids, the money that the user took out of their own Lydia or PayPal account: nobody is named and nothing is said. It may hold what clients paid: left out only next to five `invoices`
    when it comes once or twice, or next to « LYDIA PRO VERSEMENT », the account of the same name where the clients pay."""
    pots = defaultdict(list)
    for l in credits:
        if (words := set(_words(l.text))) & _POTS and words <= _POT_WORDS and not INVOICE_NAMED.search(l.text):
            pots[min(words & _POTS)].append(l)
    return {id(l) for pot, ls in pots.items() if invoices > 4 and len(ls) < 3 or any(re.search(rf"\b{pot} pro\b", l.text) for l in credits) for l in ls}


def _same_share(credits: list[Movement], private: list[Movement]) -> set[int]:
    """The credits that pay the same share of the same trip as one of the `private` ones, « LISBONNE » next to « AIRBNB LISBONNE »."""
    told = defaultdict(list)
    for l in private:
        told[l.amount].append((l, set(_words(l.text)) - _TRANSFER_WORDS))
    same = {id(l): [words for o, words in told[l.amount] if o is not l and abs(o.day - l.day) < 15] for l in credits if l.amount in told}
    return {id(l) for l in credits if same.get(id(l)) and (names := _whole_names(l.text)) and any(not words & set(names[:2]) and words & set(names[2:]) - _PERIOD for words in same[id(l)])}


def _in_french(text: str) -> str:
    """« VIR SEPA NOWAK PIOTR OD TATY »: the words of a family abroad as the other rules know them, after somebody's name (« M CADOU PIERRE » is called so)."""
    for words, french in _ABROAD:
        text = words.sub(lambda m: french if set(_words(text[:m.start()])) - _TRANSFER_WORDS else m.group(), text)
    return text


def _came_from(text: str, names: list[str]) -> str:
    """« DEPUIS M GARNIER PAUL VERS COMPTE COURANT »: somebody who pays, as the other banks write it, not a pocket called after a holiday nor another account of the user."""
    m = re.search(_POCKET, text)
    whence = (m and m["whence"]) or ""
    words = set(_words(whence))
    somebody = words & _NOT_MICRO or _CIVIL.search(whence) or len(words) > 1 and words & (COMPANY_WORDS - {"maison", "france"}) or len(words) == 2 and words & _FIRST_NAMES
    return text.replace(m.group(), whence) if somebody and not any(words & set(_words(n)) for n in names) else text


def _over_time(credits) -> bool:
    """Not the friends of a trip, who all pay the same in a few days."""
    days = [l.day for l in credits]
    return len({l.amount for l in credits}) > 1 or max(days) - min(days) > 30


def _said_by_clients(credits: list[Movement]) -> set[str]:
    """The words of the work when no paper names it: what three payers write or more. The words of the family are nobody's trade."""
    said = defaultdict(dict)
    for l in credits:
        name, *why = _whole_names(l.text.split(" | ")[0])[1:] or [""]
        for w in {w for w in why if len(w) > 3} - _PERIOD - _WHY - _ACCOUNT - _TRANSFER_WORDS - _PAYSLIP:
            if not (w in _NOBODYS_TRADE or _RENT.match(w) or MAYBE_TURNOVER.search(w) or NOT_TURNOVER.search(w)):
                said[_one(w)].setdefault(name, l)
    return {w for w, by in said.items() if len(by) > 2 and _over_time(by.values())}


_NOBODYS_TRADE = vocabulary.Words(*(words for k, pair in vocabulary.PRIVATE.items() if k not in ("house", "sold") for words in pair))
_PUBLIC_AID = re.compile(r"\b(?:region|departement|conseil (?:regional|departemental)|metropole)\b.{0,60}\b(?:aides?|subventions?)\b")      # some of them pay for a service: only when the declarations are reached without it


def _between_people(names: list[str], wording: _Wordings, sells_goods: bool, credits: list[Movement], clients: set[str]):
    """A test for the credits left out whose label is an answer, so that nothing is asked. Not the rent or the charges of a house, once, which may be those of a workshop, nor money given back, nor an old thing when the trade is unknown or `sells_goods`.
    Also the same share of the same trip, and whatever a relative says when the turnover `declared` is reached without them. `credits`: those left out."""
    family, often = _last_names(names), Counter()
    who = lambda l: (frozenset(_whole_names(wording.payer(l.text)[0])[:2]), _cents(l))
    often.update(map(who, credits))
    trip = _same_share(credits, [l for l in credits if wording.says(l.text, l.amount) in ("always", "private")])
    lent = vocabulary.private("owing", False)
    doubtful = [lent, *(vocabulary.private(k, False) for k in ("sold", "wishes") if not wording.known or k == "sold" and sells_goods)]

    def test(l: Movement, declared: bool = False) -> bool:
        says, (payer, reason, titled, business) = wording.says(l.text, l.amount), wording.payer(l.text)
        if INVOICE_NAMED.search(l.text) and not _HOUSE_BILL.search(l.text) or VOUCHERS.search(l.text) or says != "always" and reason in _A_BODY or not titled and (business or payer in _A_BODY):
            return bool(declared and _PUBLIC_AID.search(l.text))
        relative, words, said = _a_relative(payer, titled, family), set(_words(payer)), _MAYBE.found(reason)
        if declared and (relative or _PUBLIC_AID.search(l.text)) or relative and _SEASON.search(l.text):
            return True
        if wording.anybody and l.amount > A_MEAL and often[who(l)] < 3 and _some_work(wording.anybody.found(reason)):
            return False                         # « MOITIE ELECTRICITE », when nobody says that the user is no electrician
        if says == "always" or id(l) in trip:
            return not any(wording.sells(w) for w in _SURE.found(reason) if w not in _ABOUT_PEOPLE and not _OUR_SHARE.match(w) and "loyer" not in w)       # « PART LOCATION » for who lets a cottage
        if says != "private" or often[who(l)] > 2:
            return says == "private"
        if wording.sells(reason) or wording.anybody and any(w not in _OUTINGS for w in wording.anybody.found(reason)) or words & clients or l.amount > A_TRIP and len(said) == 1 or not titled and any(w in lent for w in said):
            return False
        return not all(_A_BILL.match(w) or any(w in kind for kind in doubtful) for w in said)
    return test


# « DL-2026-05 », « DL2026-05 », « TOIT-05 »: letters, perhaps a year, and a number.
_A_NUMBER = re.compile(rf"\b(?!(?:factures?|fact|fac|fa|f|invoice|inv|reference|ref|numero|num|no|n|{_MONTH})\b)([a-z]{{1,6}})(?:-?(?:20)?\d\d[-/]|-| 20\d\d-)\d{{1,4}}\b(?![-/]\d)")


def _declared_with(credits: list[Movement], left_out: list[Movement], reads: dict, receipts: list[Receipt], recap: UrssafRecap, printed: list[UrssafQuarter], own: str) -> dict:
    """{id(credit): it was declared} for the periods whose declaration tells which credits without an invoice are turnover: the receipts matched to
    invoices give the declared amount alone, or with some of the payers. A period at 0 € is declared like another once a later one is; the last ones may not be yet, and settle nothing.
    What is said of most lines of a series holds for the others, declared or not. What names a client or an invoice is never left out here: it may have been forgotten in the declaration as well. Private money never fills the gap. `left_out`: the credits that their label
    already keeps out, with a doubt that the same declaration settles, one way or the other: « SINISTRE » is a sale when the period is only reached with it. `printed`: the lines of the URSSAF documents. `own`: the numbers of the user's invoices; those of somebody else are one series too."""
    whole = any(q.quarter == "AN" for q in recap.quarters)
    held = {q.quarter for q in printed if q.amount}
    of = lambda p: "AN" if whole else f"T{(int(p[1:]) + 2) // 3}" if p[0] == "M" else p
    period = lambda day: "" if not is_iso_day(day) or _missing_period(day, held) else of(quarter(day))
    due, known, open_, doubts = defaultdict(float), defaultdict(float), defaultdict(list), defaultdict(list)
    for q in recap.quarters:
        due[q.quarter] += q.amount
    for r in receipts:
        known[period(r.date)] += r.amount_ht
    for ls, where in ((credits, open_), (left_out, doubts)):
        for l in ls:
            where[period(l.date)].append(l)
    rounded = Counter(of(p) for p, _ in {(q.quarter, q.category) for q in printed})      # turnover is declared to the euro, line by line
    told: dict = {}
    end = lambda p: int(p[1:]) * (3 if p[0] == "T" else 1)
    both = lambda day: {quarter(day), f"M{int(day[5:7])}"} if is_iso_day(day) else set()
    empty = {q.quarter for q in printed if "AN" not in held and end(q.quarter) < max(map(end, held), default=0)} - held
    empty -= {p for r in receipts for p in both(r.date)} if empty else set()          # an invoice was paid then: that 0 is wrong
    told.update({id(l): False for l in [*credits, *left_out] if empty & both(l.date) and reads.get(id(l)) != 4} if empty else {})
    for p in dict.fromkeys([*open_, *doubts]):
        if not p or due[p] < 1:
            continue
        payers = defaultdict(list)
        for l in open_[p]:
            payers[reads[id(l)] if reads[id(l)] in (0, 4) else frozenset(_words(l.label)) - _PERIOD].append(l)
        named, private, groups = payers.pop(4, []), payers.pop(0, []), list(payers.values())
        # what reads like turnover, then nothing, then everything; then some of the payers, when only one choice of them fits
        likely = [g for g in groups if max(reads[id(l)] for l in g) > 1]
        some = [c for n in range(1, len(groups)) for c in combinations(groups, n)] if len(groups) < 7 else []
        near = 0.5 + 0.5 * (max(4, rounded[p]) if whole else rounded[p])
        for base in dict.fromkeys((known[p] + sum(l.amount for l in named), known[p])):
            fits = [c for c in (likely, [], groups, *some) if abs(base + sum(l.amount for g in c for l in g) - due[p]) < near]
            if fits and (len(fits) == 1 or any(fits[0] is c for c in (likely, groups)) or not fits[0]):
                told.update({id(l): False for g in (private, *groups) for l in g} | {id(l): False for l in doubts[p]} | {id(l): True for g in fits[0] for l in g})
                if base != known[p]:
                    told.update({id(l): True for l in named})
                break
        else:
            gap = due[p] - known[p] - sum(l.amount for l in named) - sum(l.amount for g in likely for l in g)
            fits = [c for n in range(1, len(doubts[p]) + 1) for c in combinations(doubts[p], n) if abs(sum(l.amount for l in c) - gap) < near] if len(doubts[p]) < 7 else []
            told.update({id(l): True for l in fits[0]} if len(fits) == 1 else {})
    series = defaultdict(list)
    for l in credits:
        series[frozenset(_words(l.label)) - _PERIOD].append(l)
    for its in series.values():
        sure = [l for l in its if id(l) in told]
        if len(sure) > 2 and len({told[id(l)] for l in sure}) == 1:
            low, high = min(l.amount for l in sure), max(l.amount for l in sure)
            told.update({id(l): told[id(sure[0])] for l in its if 0.95 * low <= l.amount <= 1.05 * high})
    numbered = defaultdict(list)
    for l in credits:
        for letters in {m[1] for m in _A_NUMBER.finditer(l.text)} - {m[1] for m in _A_NUMBER.finditer(own)}:
            numbered[letters].append(l)
    for its in numbered.values():
        sure = [told[id(l)] for l in its if id(l) in told]
        if len(sure) > 2 and len(set(sure)) == 1:
            told.update({id(l): sure[0] for l in its if reads[id(l)] != 4})
    return told


def _months_without_movement(docs: list[Document], year: int) -> list[int]:
    """The months of the year outside the period of every statement: one is probably missing."""
    covered: set = set()
    for d in docs:
        days = [l.date[:7] for l in d.bank.lines if is_iso_day(l.date)] if d.bank and d.doc_type == "bank_statement" else []
        covered |= {m for m in range(1, 13) if days and min(days) <= f"{year}-{m:02d}" <= max(days)}
    return sorted(set(range(1, 13)) - covered)


def _read_until(files: list[list[Movement]], paying: set) -> str:
    """The day until which every account where clients pay is read: the last movement of the one that stops first. The files of one account follow each
    other and repeat the same labels, or hold the same movements. `paying`: the files that hold a payment; all of them when there is none."""
    accounts: list = []                          # [(the file that ends last, its labels, the files)]
    for f in sorted(files, key=lambda f: (f[0].day, f[-1].day)):
        said = {l.text for l in f}
        k = max((k for k, (last, *_) in enumerate(accounts) if last[-1].day < f[0].day or _accounts(last, f) == "one"), key=lambda k: (len(accounts[k][1] & said), accounts[k][0][-1].day), default=None)
        last, before, docs = accounts.pop(k) if k is not None else (f, said, set())
        accounts.append((f, said, docs | {f[0].doc}) if f[-1].day >= last[-1].day else (last, before, docs | {f[0].doc}))
    return min((last[-1].date for last, _, docs in accounts if docs & paying or not paying), default="")


def _paid_unread(unpaid: list[Invoice], missing: list[int], recap: UrssafRecap, printed: list[UrssafQuarter], receipts: list[Receipt], boxes_of) -> list[tuple[Invoice, str]]:
    """The invoices without a payment that a month without a statement explains, when the declaration of its period is reached to the euro with them: [(invoice, last day of
    that month)]. When two choices of them reach it, the first one, if the boxes are the same."""
    found, year = [], recap.year
    ends = {m: (date(year + m // 12, m % 12 + 1, 1) - timedelta(days=1)).isoformat() for m in missing}
    for p in dict.fromkeys(q.quarter for q in recap.quarters):
        its = lambda day: p == "AN" or quarter(day) == p
        gap = sum(q.amount for q in recap.quarters if q.quarter == p) - sum(r.amount_ht for r in receipts if its(r.date))
        open_ = [(i, end) for i in unpaid for end in [next((e for e in ends.values() if its(e) and i.date <= e and _day(e) - _day(i.date) <= 150), "")] if end and not any(i is o for o, _ in found)]
        rounded = len({(q.quarter, q.category) for q in printed if q.quarter == p or q.quarter[0] == "M" and f"T{(int(q.quarter[1:]) + 2) // 3}" == p})      # declared to the euro, line by line
        ways = _adding_up([(round(100 * i.total_ht), "") for i, _ in open_], round(100 * gap), slack=50 + 50 * rounded) if gap >= 1 else []
        if ways and (len(ways) < 2 or boxes_of([open_[k] for k in ways[0]]) == boxes_of([open_[k] for k in ways[1]])):
            found += [open_[k] for k in ways[0]]
    return found


def _months(months: list[int]) -> str:
    """[4, 6, 7] -> « en avril et de juin à juillet »."""
    runs: list = []
    for m in months:
        if runs and runs[-1][1] == m - 1:
            runs[-1][1] = m
        else:
            runs.append([m, m])
    since = lambda m: ("d'" if MONTHS[m - 1][0] in "ao" else "de ") + MONTHS[m - 1]
    said = [f"en {MONTHS[a - 1]}" if a == b else f"{since(a)} à {MONTHS[b - 1]}" for a, b in runs]
    return " et ".join([", ".join(said[:-1]), said[-1]] if len(said) > 1 else said)


def _listed(items: list[str], n: int = 5) -> str:
    """The first ones and how many more: a sentence names a few cases, not forty."""
    more = len(items) - n
    return ", ".join(items[:n]) + (f" et {more} autre{'s' if more > 1 else ''}" if more > 0 else "")


def _bank_day(l: BankLine) -> str:
    """The day that the statement prints, also for a cheque that counts another day (_handed_over)."""
    return date.fromordinal(l.day).isoformat() if getattr(l, "day", 0) else l.date


def _cite(l: BankLine) -> str:
    return f"« {l.label} » du {_fr_date(_bank_day(l))} ({_eur(l.amount)})"


def _percent(rate: float) -> str:
    return f"{rate:g} %".replace(".", ",")


def _file_name(d: Document) -> str:
    return (d.file or "").replace("\\", "/").rsplit("/", 1)[-1] or "document"


def _eur_net(x: float) -> str:
    """A sum that credit notes can take under zero: « 200,00 € encaissés » for 200 € paid back would be the contrary of what happened."""
    return ("-" if round(x, 2) < 0 else "") + _eur(x)


def _billed(inv: Invoice, foreign: bool = False) -> str:
    """The total of an invoice in the currency it prints: dollars are not shown as euros."""
    return (f"{_eur(inv.total_ht)[:-2]} {inv.currency}" if inv.currency != "EUR" else f"{_eur(inv.total_ht)[:-2]} en devise" if foreign else _eur(inv.total_ht)) + " HT"


def _billed_in_all(invoices: list[Invoice]) -> str:
    """One sum per currency, euros first: a sum of euros and dollars is an amount of nothing."""
    sums: dict = defaultdict(float)
    for i in invoices:
        sums[i.currency] += i.total_ht
    return " et ".join(_eur(sums[c]) if c == "EUR" else f"{_eur(sums[c])[:-2]} {c}" for c in sorted(sums, key=lambda c: (c != "EUR", c))) + " HT"


def _bank_proof(docs: list[Document], l: Movement) -> dict:
    return {"file": _file_name(docs[l.doc]), "text": f"{_fr_date(_bank_day(l))} · {l.label} · {_eur_net(l.amount + l.beside)}"}


OTHER_PAGE = "Autre document"       # read, and its note says why nothing in it counts


def _document_summary(d: Document) -> dict:
    """What the récapitulatif says about each file: read as what, did it count. The tester sheet needs this list."""
    name = _file_name(d)
    if d.doc_type in ("invoice", "credit_note") and d.invoice:
        inv = d.invoice
        kind = "Avoir" if (d.doc_type == "credit_note" or inv.is_credit_note) else "Facture"
        detail = f"n° {inv.number.strip() or '?'} · {inv.date or 'date ?'} · {_billed(inv)}"
        used = True
    elif d.doc_type in ("bank_statement", "receipts_ledger") and d.bank:
        n = len(d.bank.lines)
        kind, detail, used = ("Relevé bancaire", _plural(n, "mouvement"), n > 0) if d.doc_type == "bank_statement" else ("Livre des recettes", _plural(n, "ligne"), n > 0)
    elif d.urssaf:
        kind, detail, used = "Document URSSAF", f"{d.urssaf.year or 'année ?'} · {_plural(len(d.urssaf.quarters), 'période')}", True
    elif d.doc_type == "expense":
        kind, detail, used = "Achat ou dépense", "hors chiffre d'affaires", False
    elif d.doc_type == "unread":
        kind, detail, used = "Non lu", "ce fichier n'a pas pu être lu", False
    elif d.confidence == 1 and d.notes and not d.notes[0].startswith("Remarque"):      # one of our readers, not a remark of the model
        kind, detail, used = OTHER_PAGE, "rien à compter dans ce document", False
    else:
        kind, detail, used = "Non reconnu", "ni facture, ni relevé, ni document URSSAF", False
    return {"file": name, "kind": kind, "detail": detail, "used": used, "notes": list(d.notes), "verified": list(d.verified), "confidence": d.confidence}


MAX_DOUBTS = 5       # beyond that the récapitulatif sends to the list of files


def _is_a_purchase(d: Document, me: list[str], clients: dict, credits: list[Movement], billed: dict, bills_paid: set) -> bool:
    """A bill that somebody else issued, to the user or to nobody named, that no money received speaks for. An issuer who is also a client, or who has paid,
    may be a sale with the two names the wrong way round, or that the client wrote, less what they keep, unless it is in `bills_paid`: by the user, or kept back from
    a payment. `clients`: {name: its words}. `billed`: {issuer: the total of their bills}. The payouts of a platform are not the payment of its own bills."""
    issuer, client = d.issuer.name, d.invoice.client if d.invoice else ""
    mine, words, due = lambda name: any(_same_name(name, n) for n in me), set(_words(issuer)), _expected_ttc(d.invoice) if d.invoice else 0
    paid = lambda l: (abs(l.amount - due) < TOL or due / 2 <= l.amount < billed[issuer] + TOL and not _platform(issuer) and _client_in(issuer, l.text, whole=True)) if d.invoice else _client_in(issuer, l.text)
    return (d.doc_type in ("expense", "invoice", "credit_note") and d.confidence >= DOUBTFUL and bool(me and words) and not mine(issuer) and (not _words(client) or mine(client))
            and (id(d.invoice) in bills_paid or d.invoice and _service(issuer) and SERVICE_FEE.search(_fold(" ".join(l.label for l in d.invoice.lines))) or not any(w and (w <= words or words <= w) and (not _platform(issuer) or _is_the_platform(c)) for c, w in clients.items())              # « Passagers via Uber » are not Uber
                 and not any(map(paid, credits))))


def _doubt_flags(documents: list[dict]) -> list[str]:
    """One point to check per file whose reading could not be confirmed. A file left out already has its own flag."""
    doubtful = [s for s in documents if s["used"] and s["confidence"] < DOUBTFUL]
    flags = [" ".join([f"Lecture à vérifier : « {s['file']} ».", *s["notes"][:3]]) for s in doubtful[:MAX_DOUBTS]]
    more = len(doubtful) - MAX_DOUBTS
    if more > 0:
        flags.append(f"{more} autre{'s' if more > 1 else ''} document{'s' if more > 1 else ''} à vérifier : voir les remarques dans « Documents lus ».")
    return flags


# What follows the sale or the service it comes with: postage on an invoice is not a second activity. « Livraison et mise en place » is work.
ACCESSORY = re.compile(r"\s*(?:(?:(?P<post>(?:frais (?:de |d['’])?)?(?:port\b|livraison|expedition|envoi|emballage))|frais|transport|deplacement)"
                       r"(?!.*(?:\bet\b|[,+/&])\W*(?:(?:de|d|la|l)\b\W*)*(?:mise en (?:place|service|route)|poses?\b|install|montage|repar|depann|main.{0,3}(?:oe|œ)uvre))|consommables?\b|(?:petites? (?:fournitures?|quincaillerie)|petits? (?:materiels?|outillages?)|fournitures? diverses|visserie)\b(?! (?:de|du|des|d|pour)\b)|remise\b(?! en\b| a (?:neuf|niveau|jour|plat)\b)|rabais|acompte|arrondi)")
# The trades whose services are BIC, and those that are liberal or artistic, whatever the reader made of the lines. A trade of neither list is only asked about when its lines
# read as BIC services, because any service may be taken for that. A photographer or a secretary is in both: one or the other.
_CRAFTS = re.compile(r"\b(?:artisan(?!al)|nettoy|menage|repass|pressing|blanchiss|coiff|barb(?:ier|er)\b|esthet|beaute|manucur|ongl|toilett|canin|animaux|plomb|chauffag|electric|macon|carrel|couvreur|charpent|menuis|ebenist|serrur|vitrier|platr|"
                     r"renov|peint\w* (?:en )?(?:batiment|interieur|decorat)|jardin|paysag|elag|piscin|ramon|transport|convoy|vtc\b|taxi|chauffeur|coursier|livr(?:aison|eur)|demenag|coutur|retouch(?!\w* (?:photo|image))|cordonn|tapiss|mecani|garag|"
                     r"carross|lavage|repar|depann|traiteur|cuisin|restaurat|boulang|patiss|hotel|gites?\b|chambres? d|locati|conciergerie|installa|montage(?! (?:video|photo|son|audio))|services? a la personne|aide a domicile|imprim|brod|fleuris|photograph|secretar|administrat)")
_LIBERAL = re.compile(rf"\b(?:{_HEALTH.pattern}|sophrolog|naturopath|hypno|formation|format(?:eur|rice)|cours\b|enseign|prof(?:s|esseure?s?)?\b|coach|conseil|consult|artist|peintre(?! (?:en|decorat))|plastici|sculpt|illustrat|photograph|auteur|ecriv|redact|traduc|interpret|graphi|design|develop|web|inform|architect|"
                      r"dessin|journalis|ingenieur|communication|secretar|administrat)")
_SELLS_FOOD = re.compile(r"\b(?:boulang|patiss|cake|traiteur|restaurat|cuisin|fleuris)")          # crafts whose work is a thing that is sold
# Nobody hesitates about these ones: carrying people or parcels, moving and cleaning are BIC services, and sell nothing. A hairdresser sells products too, and is asked.
_ONLY_SERVES = re.compile(r"[\s'’-]*(?:(?:entreprise|activite|services?|prestations?|artisan|societe|travaux) (?:de |d['’])?)*(?:transports?\b|vtc\b|taxis?\b|chauffeur|conduct(?:eur|rice)s? (?:de )?(?:taxis?|vtc)\b|ambulanc|coursier|livreu|livraisons? (?:de |d['’])?(?:repas|colis|plis|courses)\b|demenage|menage|nettoy|(?:lavage|laveu[rs]e?s?) (?:de |des )?(?:vitres|carreaux)|repass|toilett|services? a la personne)")
# Words of an activity text (_activity_words) that contradict a declared category.
AGAINST = {"BIC_VENTES": {"BNC", "work"}, "BIC_SERVICES": {"BNC", "sale"}, "BNC": {"BIC", "sale"}}


# In the wording of a payment: what is done comes before the thing it is done on, « cours de poterie », « révision vélo ».
_IS_WORK = {_one(w) for w in _SOLD} - {"photo", "commande", "site"} | {_one(w) for w in """revision entretien pose montage formation maintenance renovation ravalement chantier travaux traitance main nettoyage menage repassage lavage demoussage
debroussaillage tonte taille elagage plantation debouchage ramonage detartrage fuite vidange equilibrage diagnostic reglage configuration creation changement remplacement intervention restauration relooking confection retouche ourlet gravure flocage broderie relecture correction
expertise audit conference initiation degustation visite garde toilettage dressage epilation maquillage soin accord cuisson decoration enlevement livraison demenagement convoyage recuperation contrat abonnement forfait loc interpretariat
atelier valoir""".split()}

_DONE_ON = set("reparation revision restauration retouche entretien nettoyage pose remplacement changement depannage installation location livraison decoration animation".split())
_EVENT = {"mariage", "bapteme", "naissance", "evjf"}          # what it is for: work, for who does some
_IS_A_SALE = {"achat", "commande"}            # not « VENTES JANVIER »: a site also calls so the files and the lessons that it sells for somebody
# When neither the header nor the invoices speak of it: the work, by a word made from a verb, else the thing that a trade of goods is paid for. Less what is sold and served alike, or
# is no thing: an occasion, a place, a meal, an animal, a site, a first name.
_SAYS_WORK = {_one(w) for w in """retouches ourlets atelier ateliers repassage menage nettoyage lavage toilettage tonte elagage debroussaillage soins coiffure brushing manucure epilation travaux chantier remplacement changement reglage
depose tournage emaillage initiation assistance accompagnement garde gardiennage diagnostic debarras demenagement vidange ramonage debouchage affutage restauration renovation couture captation intervention heures""".split()}
_NO_THING = {_one(w) for w in """anniversaire anniv mariage mariee bapteme communion fete kermesse naissance toussaint ceremonie obseques deuil enterrement evenement seminaire reveillon invitation marche foire stand brocante braderie festival
restaurant resto eglise emplacement boutique ferme cave expo demonstration demo degustation showroom campagne montagnarde repas gouter diner dejeuner dej brunch buffet cocktail traiteur menu convives personnes couverts midi formule addition conso
consommation dessert article lot produit colis livraison promo catalogue consigne privatisation annonce occasion hiver complet ancien ancienne vintage seance stage cuisson brassage gommage creation deco decoration maquillage composition cession
immat immatriculation chien chienne chat chatte chiot chaton lapin poule male femelle saillie jean polo limoges reine rouge blonde brune shopify etsy prestashop woocommerce wix instagram insta edenred sodexo swile bimpli pot puce""".split()}
_COUNTED = re.compile(r"(?<![\w/.,-])[1-9]\d?\W+(?:x\W+)?([a-z]{4,}[sx])\b(?!\W+(?:de |d\W)?(?:cours|seances?)\b)")
_NOT_COUNTED = {_one(w) for w in "jours semaines nuits enfants adultes eleves annees places pages mots pieces couches fois metres etages chambres vitres factures mensualites echeances trimestres versements photos".split()} | _PERIOD | _SAYS_WORK | _NO_THING


_GOODS = vocabulary.of_category("BIC_VENTES")


def _what_for(text: str) -> str:
    """The wording without who pays: « vir inst mme kone assetou 2 coussins wax » -> « 2 coussins wax »."""
    who, *why = re.split(_THEN, _PARTICLE.sub(r"\1", text))
    payer = [m for m in re.finditer(r"[^\W\d_]{2,}", who) if m.group() not in _TRANSFER_WORDS and m.group() not in BANK_WORDS]
    return " | ".join([who[payer[1].end():] if len(payer) > 1 else "", *why])


_HOLDS = {_one(w) for w in """vente ventes achat fourniture paire pot bocal lot colis carton caisse sachet sac panier plateau boite coffret bouquet assortiment piece pieces unite livraison commande petit petite grand grande mini
jeune vieux vieille nouveau nouvelle des les une pour par sur avec""".split()}


def _things(label: str) -> set[str]:
    """What a goods line sells: « Tapis de yoga » sells no yoga, « Méthode piano et partitions » no piano, « 12 pots de miel » sells honey."""
    found = set()
    for part in re.split(r"\b(?:et|ou|plus)\b|[,;+/&]", _fold(label)):
        for w in (_one(w) for w in _words(part) if len(w) > 2 and w not in _PERIOD | COMPANY_WORDS):
            found.add(w)
            if w not in _HOLDS:
                break
    return found


def _more_goods(lines) -> float:
    """€ of goods less € of work, on these lines of invoices."""
    return sum(l.amount_ht if l.category == "BIC_VENTES" else -l.amount_ht for l in lines if l.category in BOXES)


@dataclass
class _Placement:
    """The category each amount goes in. What had to be guessed on the way is said once, at the end (_placement_flags)."""
    one: str                # category of the whole turnover; "" when each line keeps its own nature
    mixed: bool             # there are sales and services, as opposed to a category that nothing settles
    services: str           # category of what reads as a service; "" when BIC and BNC are both declared
    fallback: str           # category of a line without one, and of a transfer without an invoice
    guessed: bool           # nothing says whether the services of a mixed activity are BIC or BNC
    settled: set            # periods declared with their categories: the lines of these days leave no doubt
    split: bool             # goods and work are apart outside the declared periods: `one` was declared and the lines read like it, or the lines show both
    told: set               # categories that contradict the user's answer, already said
    second: dict            # {id(document): category} of the invoices whose header names another activity than most
    holds: dict             # {id(document): {category: its largest line}}, discounts, postage and fees left out
    goods: bool             # some lines are goods
    read: set               # the categories of all the lines, when they answer for the activity: every line was read and no header says otherwise
    both_written: bool      # the header names a sale and another trade: nobody is asked why there are two boxes
    serves: bool            # the header names some work
    by_trade: bool          # some lines say nothing, or there are none, and the trade answers for them (_ONLY_SERVES)
    names: dict             # {word of the header or of a line: {True for goods, False for work}}
    buys: Counter           # {word of a client: € of goods less € of work}
    works_on: vocabulary.Words         # what the clients of their services write: « manteau » says nothing for somebody who alters clothes
    usual: str              # what weighs most in the declarations, else in the invoices: for a credit that says nothing
    unplaced: list = field(default_factory=list)    # (invoice number, None for a credit without an invoice, amount, day, where it was put)
    loose: list = field(default_factory=list)       # (invoice number, amount, day) for a discount or a fee without a category on an invoice with sales and services
    other: dict = field(default_factory=lambda: defaultdict(list))      # {category that is not `one`: [(invoice number, amount, day)]}
    unsaid: str = ""        # category of a real share of the lines (SECOND_ACTIVITY_FROM) that the declarations do not show: asked once (_unsaid_flag)
    follows: bool = False   # the boxes follow the lines, and not the declarations or the answer, which show one activity
    said: str = ""          # the category that was declared
    papers: str = ""        # « 8 000,00 € en prestations BIC »
    instead: str = ""       # what is said about the answer when none of these lines was cashed
    beside: list = field(default_factory=lambda: [0.0])     # [€ of these lines placed with the rest]

    def line(self, doc: Document, line, amount: float, day: str) -> str:
        number, category, nature = doc.invoice.number, line.category, self.second.get(id(doc))
        extra = ACCESSORY.match(_fold(line.label))
        if self.unsaid and not self.follows and category in BOXES and not extra and (category == "BIC_VENTES") == (self.unsaid == "BIC_VENTES"):
            self.beside[0] += amount
            return self.one
        if self.split or not self.one:
            holds = self.holds.get(id(doc))
            discount, both = amount < 0 and not doc.invoice.is_credit_note, len({c == "BIC_VENTES" for c in holds or ()}) > 1
            if holds and (extra and (extra["post"] or self.one and category not in holds) or discount and not both or category not in BOXES and (extra or discount)):
                if both and category not in BOXES and not self.one:
                    self.loose.append((number, abs(amount), day))
                category = max(holds, key=holds.get)
            elif extra and self.one and not holds:
                category = ""
            if not self.one:
                if category not in BOXES:
                    return self.unknown(number, amount, day)
                if category == "BIC_VENTES":
                    self.other[category].append((number, amount, day))
                return category if category == "BIC_VENTES" else self.services or category
        goods = category == "BIC_VENTES"
        if not nature or self.split and category in BOXES and goods != (nature == "BIC_VENTES"):           # a line says more than the header
            if category not in BOXES or goods == (self.one == "BIC_VENTES") or not self.split and (amount <= 0 or extra):
                return self.one
            nature = category if goods else self.services or category
        if nature in self.told or (self.settled and not _missing_period(day, self.settled)):
            return self.one
        self.other[nature].append((number, amount, day))
        return nature if self.moves(nature) else self.one

    def moves(self, nature: str) -> bool:
        """What does not read like `one` has its own box. Without a declaration, only goods beside work: services are BIC or BNC, whoever reads them."""
        return self.split and (bool(self.settled) or "BIC_VENTES" in (nature, self.one))

    def nature(self, d: Document, day: str = "") -> tuple[dict, bool]:
        """({category: amount}, was every category read?) for a payment of this day. On a copy of the lists: nothing is said twice."""
        mind, amounts = replace(self, unplaced=[], loose=[], other=defaultdict(list), beside=[0.0]), defaultdict(float)
        for l in d.invoice.lines:
            amount = -abs(l.amount_ht) if d.invoice.is_credit_note else l.amount_ht
            amounts[mind.line(d, l, amount, day or d.invoice.date)] += amount
        return amounts, not mind.unplaced

    def unknown(self, number: str | None, amount: float, day: str, guess: str = "") -> str:
        category = self.one or guess or self.fallback
        if not self.one:
            self.unplaced.append((number, amount, day, category))
        return category

    def says(self, text: str) -> bool | None:
        """True when the wording names goods, False for work, None when it says neither: « cours de poterie » is work, the words of the header and of the invoices come next, then those of any trade."""
        said = {_one(w) for w in _words(text)}
        kinds = {False} if any(self.names.get(w) != {True} for w in said & _IS_WORK) else {True} if said & _IS_A_SALE else {k for w in said & self.names.keys() if len(self.names[w]) == 1 for k in self.names[w]}
        if kinds:
            return kinds == {True} if len(kinds) == 1 else None
        why = _what_for(text)
        done, things = {_one(w) for w in _words(why)}, [t for t in _GOODS.found(why) if _one(t) not in _NO_THING] + [t for t in _COUNTED.findall(why) if _one(t) not in _NOT_COUNTED]
        return False if done & _SAYS_WORK else True if any(_one(t) not in self.buys and not self.works_on.found(t) for t in things) else None

    def weigh(self, credits: list[Movement]) -> None:
        """No invoice and no declaration: what weighs most is what the wordings say."""
        if self.mixed and not self.holds and not self.settled:
            self.usual = "BIC_VENTES" if sum(l.amount if says else -l.amount for l in credits for says in [self.says(l.text)] if says is not None) > 0 else self.usual

    def credit(self, text: str, amount: float, day: str, open_: list[Invoice]) -> str:
        """The category of a credit without an invoice, when the user sells and serves: what its wording names, a market place where only goods
        are sold, what this payer has bought, then the open invoices of this price, then what weighs most."""
        if not (self.mixed or self.goods) or self.one and not (self.split and _missing_period(day, self.settled)):
            return self.unknown(None, amount, day, self.usual)
        bought = sum(self.buys[w] for w in {_one(w) for w in _words(text)} if w in self.buys)
        goods = self.says(text)
        goods = goods if goods is not None else False if self.serves and {_one(w) for w in _words(text)} & _EVENT else True if _SELLS_GOODS.search(text) else bought > 0 if bought else None
        if goods is None:
            twins = _more_goods(l for i in open_ if not i.is_credit_note and abs(i.total_ht - amount) < 1 for l in i.lines)
            return self.unknown(None, amount, day, "BIC_VENTES" if twins > 0 else self.services or self.fallback if twins < 0 else self.usual)
        category = "BIC_VENTES" if goods else self.one if self.one not in ("", "BIC_VENTES") else self.services or self.fallback
        if category != self.one and (goods or self.one):
            self.other[category].append((None, amount, day))
        return category


def _choose_category(res: Result, docs: list[Document], invoices: list[Document], answer: str | None, code) -> _Placement:
    """The user's answer, then what was declared to the URSSAF this year, then the activity written on the documents.
    What contradicts the choice is a point to check. Two declared categories are a mixed activity."""
    text = _majority_activity(docs) or answer or ""
    said, text_cat, text_mixed = _activity_words(text), _activity_category(text), _activity_is_mixed(text)
    recap, sums = _merge_recaps(docs, res.year)[0], Counter()
    for q in recap.quarters if recap else []:
        if q.category in BOXES:
            sums[q.category] += q.amount
    declared = {c: a for c, a in sums.most_common() if a >= 1} or (dict(sums) if len(sums) == 1 and text_cat not in BOXES else {})       # the largest first; at 0 € when it is the only one printed and nothing else names one
    paper = lambda cats: f"déclaré à l'URSSAF en {res.year} : " + ", ".join(f"{_eur(declared[c])} en {CAT_LABEL[c]} ({code(c)})" for c in cats)
    read, holds = Counter(), defaultdict(dict)          # read: {category: € of the lines read as such}
    for d in invoices:
        for l in (l for l in d.invoice.lines if l.category in BOXES):
            read[l.category] += abs(l.amount_ht)
            if (l.amount_ht > 0 or d.invoice.is_credit_note) and not ACCESSORY.match(_fold(l.label)):
                holds[id(d)][l.category] = max(holds[id(d)].get(l.category, 0), abs(l.amount_ht))
    goods, work = read["BIC_VENTES"], read["BNC"] + read["BIC_SERVICES"]
    credits, sites = [(l, _platform(_fold(l.label))) for d in docs if d.bank for l in d.bank.lines if l.amount > 0], Counter()
    for l, site in credits:
        sites[site] += l.amount * (site != "")
    came = {round(l.amount) for l, _ in credits} | {round(a) for a in sites.values()}
    shown = lambda c, a: abs(sum(l.amount for l, _ in credits) - sum(declared.values())) < 1 or abs(a - (goods if c == "BIC_VENTES" else work)) < 1 or all(round(q.amount) in came for q in recap.quarters if q.category == c and q.amount >= 1)          # the bank for the whole year, the invoices, or the bank for each period
    main = [c for c, a in declared.items() if a >= SECOND_ACTIVITY_FROM * sum(declared.values()) or shown(c, a)]
    one, mixed, told = _activity_category(answer or ""), _activity_is_mixed(answer or ""), set()
    # A declaration that shows one activity does not undo the lines of another: « lorsque l'activité d'une entreprise se rattache à plusieurs catégories d'activités » (§ 70) « s'applique notamment aux
    # entrepreneurs du secteur du bâtiment qui fournissent non seulement la main-d'œuvre, mais aussi les matériaux ou matières premières entrant à titre principal dans l'ouvrage qu'ils réalisent » (§ 90),
    # and not to who « ne fournit que les produits accessoires ou ingrédients »: BOI-BIC-DECLA-10-10-20, 19/08/2026. Goods that only extend a liberal work stay with it: « une seule et même profession ou activité
    # dont l'objet non commercial est prédominant » (BOI-BNC-CHAMP-10-20, 06/07/2016). Asked in every case.
    periods, showed, by_answer = {q.quarter for q in _declared_periods(docs, res.year)}, Counter(), one in BOXES
    for d, l in ((d, l) for d in invoices for l in d.invoice.lines if l.category in BOXES and not ACCESSORY.match(_fold(l.label)) and not _missing_period(d.invoice.date, periods)):
        showed[l.category == "BIC_VENTES"] += -abs(l.amount_ht) if d.invoice.is_credit_note else l.amount_ht
    sides = {c == "BIC_VENTES" for c in (main if not (mixed or text_mixed) or one in BOXES else declared) if declared[c] >= 1} if all(q.category in BOXES or q.amount < 1 for q in (recap.quarters if recap else ())) else set()
    share = max(0.0, showed[True not in sides]) / showed.total() if len(sides) == 1 and showed.total() > 0 else 0.0
    if by_answer and share > 1 - SECOND_ACTIVITY_FROM and (one == "BIC_VENTES") == (True not in sides):
        share = 0.0                 # the answer and the lines agree, and what was declared is said below
    unsaid = "" if share < SECOND_ACTIVITY_FROM else "BIC_VENTES" if True not in sides else max(("BIC_SERVICES", "BNC"), key=lambda c: read[c])
    follows = bool(unsaid) and not by_answer and (mixed or text_mixed or len(main) > 1 or share <= 1 - SECOND_ACTIVITY_FROM and not (main[0] == "BNC" and share < 0.5))
    instead = ""
    craft, liberal = (bool(r.search(re.sub(r"\bartisan peintre", "artisan", _fold(text)))) for r in (_CRAFTS, _LIBERAL))

    def doubt(cat: str) -> str:
        """What the other documents say against a declared category. BNC is read where it is written, any service may be taken
        for BIC: lines that read as BNC say something, lines that read as BIC do not."""
        if (said & {"BIC", "BNC"} if mixed else said) & AGAINST[cat] or cat == "BNC" and craft and not liberal:
            return f"Vos documents mentionnent « {text} »"
        if cat == "BIC_SERVICES" and "BIC" not in said and read["BNC"] > read["BIC_SERVICES"]:
            return f"Vos factures se lisent comme du BNC ({code('BNC')})"
        return ""

    if one in BOXES or mixed:
        res.activity, res.activity_source = answer, "user"
        against, found = [c for c in declared if c != one], ""
        if against:
            found = paper(against)
        elif not declared and text_mixed:
            found = f"vos documents mentionnent « {text} » (ventes et prestations)"
        elif not declared and text_cat in BOXES and text_cat != one:
            found = f"vos documents mentionnent « {text} » ({CAT_LABEL[text_cat]}, {code(text_cat)})"
        elif not declared and text_cat != one and one == "BIC_SERVICES" and read["BNC"] > read["BIC_SERVICES"]:
            # « Prestations » is also what a liberal profession answers. The reverse says nothing: a reader takes any service for BIC.
            found = f"vos factures se lisent comme du BNC ({code('BNC')})"
        if found and not mixed:
            instead = f"Vous avez indiqué « {answer} » ; {found}. Les cases suivent votre réponse : vérifiez-la avant de déclarer."
            if not unsaid:
                res.flags.append(instead)
            told = set(against) or {text_cat}
    else:
        one, mixed = text_cat, text_mixed
        res.activity, res.activity_source = text or " et ".join(CAT_LABEL[c] for c in main), "documents"
        if len(main) > 1 and not mixed:
            mixed = True
            res.info.append(f"Deux catégories déclarées à l'URSSAF en {res.year} ({', '.join(CAT_LABEL[c] for c in main)}) : chaque ligne de facture est placée selon sa nature.")
        elif main and not mixed:
            one = main[0]
            if unsaid and share > 1 - SECOND_ACTIVITY_FROM and doubt(one):
                unsaid = ""         # the header contradicts the declaration as well: one question
            if unsaid and not (said & {"BIC", "BNC"} & AGAINST[one] or one == "BNC" and craft and not liberal):
                pass
            elif doubt(one):
                res.flags.append(f"{doubt(one)} ; {paper(main)}. Les cases suivent le document URSSAF : à vérifier avant de déclarer.")
            elif text_cat != one:
                res.info.append(f"Catégorie {CAT_LABEL[one]} ({code(one)}) : lue sur votre document URSSAF {res.year}.")
            if len(declared) > 1 and not unsaid:
                res.flags.append(f"Aussi {paper(list(declared)[1:])}. Tout est placé en {code(one)} : à vérifier avant de déclarer.")
        elif one not in BOXES and not mixed:
            res.activity_source = "unknown"
    headers = {id(d): _activity_category(d.issuer.activity or "") for d in invoices}
    second = {k: c for k, c in headers.items() if c in BOXES and c not in (one, text_cat)}
    # goods billed on their own lines beside the work are a second turnover (BOI-BIC-DECLA-10-10-20, § 70 and 90), whatever the header says; what the work uses up is not
    apart = Counter()
    for d, l in ((d, l) for d in invoices for l in d.invoice.lines if not ACCESSORY.match(_fold(l.label))):
        apart[(l.category if l.category in BOXES else second.get(id(d), one)) == "BIC_VENTES"] += abs(l.amount_ht)
    both = apart[one == "BIC_VENTES"] > 0 and apart[one != "BIC_VENTES"] >= max(0.01, SECOND_ACTIVITY_FROM * apart.total())
    kinds = [c for c in declared if c != "BIC_VENTES"]
    kept, dropped, files = _read_two_ways(docs, res.year)
    if dropped and (mixed or res.activity_source != "user"):
        res.flags.append(f"Vos documents URSSAF se lisent en {CAT_LABEL[kept]} ({', '.join(files[kept][:3])}) et en {CAT_LABEL[dropped]} ({', '.join(files[dropped][:3])}). "
                         f"{code(kept)} est retenu, sinon ce serait {code(dropped)} : à vérifier avant de déclarer.")
    elif mixed and len(kinds) == 1 and doubt(kinds[0]):
        res.flags.append(f"{doubt(kinds[0])} ; {paper(kinds)}. Les cases suivent le document URSSAF : à vérifier avant de déclarer.")
    # what a service is here: as declared, else as written, else as most lines read, else as the trade is
    said |= _activity_words(answer or "")
    written = kinds[0] if kinds else "BNC" if "BNC" in said else "BIC_SERVICES" if "BIC" in said else ""
    shop = "sale" in said and bool(re.search(r"\bprestations? de services?\b", _fold(text)))          # so the URSSAF calls the services of a shop
    service = written or ("BNC" if read["BNC"] > read["BIC_SERVICES"] or not work and liberal and not craft and not shop else "BIC_SERVICES")
    lines = {l.category if l.category in BOXES else "" for d in invoices for l in d.invoice.lines if abs(l.amount_ht) >= 0.005 and not ACCESSORY.match(_fold(l.label))}
    header = said.union(*(_activity_words(d.issuer.activity or "") for d in invoices))
    does = [p for p in _PARTS.split(_fold(text)) if set(_words(p)) - _SAYS_NO_TRADE]
    by_trade = bool(does) and all(_ONLY_SERVES.match(p) or k and re.match(r"\s*(?:de|des|du|d|canins?|felins?|chats?|chiens?)\b", p) for k, p in enumerate(does)) and lines != {"BIC_SERVICES"} and lines <= {"BIC_SERVICES", ""} and not header & {"BNC", "sale"}
    both_written = one == "BIC_VENTES" and any((_LIBERAL.search(p) or _CRAFTS.search(p)) and not _SALE.match(p) for p in does)
    if by_trade:
        lines, agreed = {"BIC_SERVICES"}, True
    elif "BIC_SERVICES" in lines:
        trade = craft and (not liberal or "BIC" in said) and not header & {"BNC", "sale"} and lines <= {"BIC_SERVICES", "BIC_VENTES"}
        agreed = trade and (len(lines) == 1 or min(goods, work) >= SECOND_ACTIVITY_FROM * (goods + work))
    else:
        agreed = len(lines) == 1 and "" not in lines and not header & AGAINST[max(lines)] and not (craft and not liberal if "BNC" in lines else liberal and "sale" not in header)
    names, buys = defaultdict(set), Counter()
    works = lambda p: not _SALE.match(p) and not _SELLS_FOOD.search(p) and (text_cat in ("BNC", "BIC_SERVICES") or _CRAFTS.search(p) or _LIBERAL.search(p)) or _WORK.match(p) or _CRAFT.match(p)
    for p in _PARTS.split(_fold(text)):
        header_words = {_one(w) for w in _words(p)} - _SAYS_NO_TRADE - COMPANY_WORDS if _SALE.match(p) or works(p) else set()
        for w in header_words if _SALE.match(p) else header_words | _what_is_done(header_words) | {w[:k] for w in header_words for k in range(5, len(w))}:
            names[w].add(bool(_SALE.match(p)))
    for d, l in ((d, l) for d in invoices for l in d.invoice.lines if l.category in BOXES and not ACCESSORY.match(_fold(l.label))):
        words = [_one(w) for w in _words(_A_NAME.sub(" ", l.label)) if w not in _PERIOD | COMPANY_WORDS and len(w) > 2]
        for w in _things(l.label) if l.category == "BIC_VENTES" else words[:1] if set(words[:1]) & _DONE_ON else words:          # « Révision vélo enfant » sells no work called « vélo », « Stage de modelage » does
            if w not in _EVENT:
                names[w].add(l.category == "BIC_VENTES")
        for w in {_one(w) for w in _words(d.invoice.client) if w not in COMPANY_WORDS}:
            buys[w] += _more_goods([l])
    trades = {_fold(t) for t in (text, answer or "", *(l.label for d in invoices for l in d.invoice.lines if l.category != "BIC_VENTES"))}
    serves = any(map(works, does)) or "work" in said
    heavier = 2 * declared.get("BIC_VENTES", 0) > sum(declared.values()) if declared else goods > work and ("sale" in said or not serves)          # an electrician who bills more materials than labour still lives from his work
    return _Placement(one="" if mixed or one not in BOXES else one, mixed=mixed, services="" if len(kinds) > 1 else service,
                      fallback="BIC_VENTES" if goods > work and not mixed else service, usual="BIC_VENTES" if heavier else service, names=names, buys=buys, guessed=mixed and not written,
                      works_on=vocabulary.of_trades(tuple(trades), services=True),
                      settled=set() if follows else {q.quarter for q in _declared_periods(docs, res.year) if q.category in BOXES},
                      split=follows or res.activity_source == "documents" and ((goods if one == "BIC_VENTES" else work) > 0 if main else both),
                      told=told, second=second, holds=holds, goods=goods > 0, read=lines if agreed else set(), both_written=both_written, serves=serves, by_trade=by_trade,
                      unsaid=unsaid, follows=follows, said=main[0] if unsaid else "", papers=" et ".join(f"{_eur(a)} en {CAT_LABEL[c]}" for c, a in declared.items()), instead=instead)


def _unsaid_flag(res: Result, place: _Placement, code) -> str:
    """The one question about an activity that the invoices show and the declarations do not: both amounts, both boxes, which ones were filled, and that the declaration may be wrong."""
    goods, whole = place.unsaid == "BIC_VENTES", sum(res.boxes.values())
    other = (res.boxes.get(code("BIC_VENTES"), 0.0) if goods else whole - res.boxes.get(code("BIC_VENTES"), 0.0)) if place.follows else place.beside[0]
    rest, mine = whole - other, lambda c: f"{'du' if c == 'BNC' else 'des'} {CAT_LABEL[c]}"
    new = place.unsaid if not place.follows or goods or not place.services else place.services
    if other < 1:
        return place.instead
    declared = f"vos déclarations URSSAF {res.year} ne montrent que {place.papers}"
    if rest < (1 if place.follows else max(1, SECOND_ACTIVITY_FROM * whole)):
        how = f"{code(new)}, comme dans vos factures" if place.follows else code(place.one) + (", d'après votre réponse" if res.activity_source == "user" else ", comme dans ces déclarations")
        return (f"Vos factures se lisent comme {mine(new)} ({_eur(other)}, {code(new)}), et {declared} ({code(place.said)}). Tout est placé en {how}. "
                f"Si vos factures ont raison, la case est {code(new)} et votre déclaration URSSAF est à corriger : à vérifier avant de déclarer.")
    amounts = [(c, res.boxes[code(c)]) for c in (place.said, *(c for c in BOXES if c not in (place.said, new)), new) if res.boxes.get(code(c), 0) >= 0.005] if place.follows else [(place.said, rest), (new, other)]
    *most, last = [f"{_eur(a)} en {CAT_LABEL[c]} ({code(c)})" for c, a in amounts]
    both = f"{', '.join(most)} et {last}"
    first = " : avec le versement libératoire, les cases reprennent ce qui est déclaré, donc c'est elle qui se corrige d'abord" if code(place.said).startswith("5T") else ""
    alone = "Si tout relève d'une seule activité, tout va" if len(amounts) < 3 else "Si ces ventes font partie de votre travail, elles vont" if goods else "Si ce travail fait partie de vos ventes, il va"
    if place.follows:
        return (f"D'après vos factures, {both}, mais {declared}. Les cases suivent vos factures : {'des matériaux ou des produits facturés à part sont des ventes' if goods else 'un travail facturé à part est une prestation'}. "
                f"Votre déclaration URSSAF est peut-être à corriger{first}. {alone} en {code(place.said)} : à vérifier avant de déclarer.")
    if res.activity_source == "user":
        return (f"Vous avez indiqué « {res.activity} ». D'après vos factures, {both}, mais {declared}. Tout est placé en {code(place.one)}, d'après votre réponse. "
                "Si les deux activités sont justes, choisissez « Mixte » en haut de la page ; votre déclaration URSSAF est peut-être à corriger : à vérifier avant de déclarer.")
    return (f"D'après vos factures, {both}, mais {declared}. Tout est placé en {code(place.one)} : des ventes qui prolongent un travail libéral en font partie. "
            f"Si elles sont une activité à part, les deux cases sont à remplir et votre déclaration URSSAF est peut-être à corriger : à vérifier avant de déclarer.")


def _placement_flags(res: Result, place: _Placement, code, split_told: bool) -> None:
    """What was guessed about the category: one sentence per subject, with the invoices, the amount and the other box."""
    def which(items: list, noun: str) -> str:
        """« 2 factures (F-1, F-2 ; 300,00 €) ». A transfer without an invoice has no number."""
        alone = [i for i in items if i[0] is None] if noun == "facture" else []
        items = [i for i in items if i not in alone]
        names = list(dict.fromkeys(n for n, *_ in items if n))
        count = len({n or i for i, (n, *_) in enumerate(items)})
        return " et ".join([f"{_plural(count, noun)} ({', '.join(names[:4])}{'…' if len(names) > 4 else ''}{' ; ' if names else ''}{_eur(sum(a for _, a, *_ in items))})"] * bool(items)
                           + [f"{_plural(len(alone), 'crédit')} sans facture ({_eur(sum(a for _, a, *_ in alone))})"] * bool(alone))

    several = lambda items: "s" if len({n or i for i, (n, *_) in enumerate(items)}) > 1 else ""
    asked = _unsaid_flag(res, place, code) if place.unsaid and res.boxes else ""
    if asked:
        res.flags.append(asked)
    for nature, items in place.other.items() if not (asked and place.follows) else ():
        s, rest = several(items), "le reste de vos factures" if any(n is None and c == nature for n, _, _, c in place.unplaced) else "le reste"
        reads = f"{which(items, 'facture')} se li{'sent' if s else 't'} comme {'du' if nature == 'BNC' else 'des'} {CAT_LABEL[nature]}, placé{'' if any(n is None for n, *_ in items) else 'e'}{s} en"
        if not place.settled and len(res.boxes) > 1 and (place.both_written and place.moves(nature) if place.one else place.mixed and place.services):
            res.info.append(f"{reads} {code(nature)}, et {rest} en {code(place.one or place.services)}.")
        elif place.one:
            res.flags.append((f"Vos déclarations URSSAF sont en {CAT_LABEL[place.one]}. Hors de ces périodes, {reads} {code(nature)}" if place.split and place.settled else
                              f"{reads} {code(nature)}, et non en {code(place.one)} avec le reste" if place.moves(nature) else
                              f"{reads} {code(place.one)} avec le reste. Pour une deuxième activité, ce serait {code(nature)}") + " : à vérifier avant de déclarer.")
    if place.one or not res.boxes:
        return
    if place.read and not place.mixed and (len(place.read) == 1 or not place.unplaced):
        res.activity_source = "documents" if res.activity else "unknown"
        res.info.append((f"Activité « {res.activity} » : prestations BIC, " if place.by_trade else (f"Activité « {res.activity} » : toutes" if res.activity else "Toutes")
                         + f" les lignes de vos factures se lisent en {' ou '.join(CAT_LABEL[c] for c in BOXES if c in place.read)}, ") + f"montants placés en {', '.join(sorted(res.boxes))}. Si votre espace Urssaf montre une autre activité, elle se choisit en haut de la page.")
        return
    if not place.mixed:
        how = "par défaut" if len(place.unplaced) == len(res.receipts) else "d'après le texte de vos factures"
        res.flags.insert(0, (f"Activité « {res.activity} » : vos documents ne tranchent pas entre ventes, prestations BIC et BNC. Montants"
                             if res.activity else "Activité non précisée et non lisible dans vos documents : montants")
                         + f" placés en {', '.join(sorted(res.boxes))} {how}. "
                           "Choisissez en haut de la page l'activité que montre votre espace Urssaf : à vérifier avant de déclarer.")
        return
    unplaced, loose = ([u for u in items if not split_told or _missing_period(u[2], place.settled)] for items in (place.unplaced, place.loose))
    unread = sum(a for _, a, _, c in unplaced if c != "BIC_VENTES")
    others = res.boxes.get(code(place.services or place.fallback), 0) - unread
    box, kind = (code("BIC_SERVICES"), "artisanales ou commerciales (BIC)") if place.services == "BNC" else (code("BNC"), "libérales (BNC)")
    doubts = []
    for cat in dict.fromkeys(c for *_, c in unplaced):
        some = [u for u in unplaced if u[3] == cat]
        doubts.append(f"{which(some, 'mouvement')} sans catégorie lisible, placé{several(some)} en {code(cat)} "
                      + (f"comme la plus grande part de votre activité, mais {code(place.services or place.fallback)} pour des prestations" if cat == "BIC_VENTES" else
                         f"par défaut, mais {code('BIC_VENTES')} pour des ventes" + (f", {box} pour des prestations {kind}" if place.guessed else "")))
    if place.guessed and others >= 1:
        doubts.append(f"{'autres ' if unplaced else ''}prestations ({_eur(others)}) placées en {code(place.services)}, mais {box} si elles sont {kind}")
    if loose:
        doubts.append(f"{which(loose, 'facture')} avec remise ou frais sans catégorie lisible, placés avec la plus grosse ligne "
                      f"({code('BIC_VENTES')} pour une vente, {code(place.services or place.fallback)} pour une prestation)")
    if doubts:
        res.flags.append(f"Activité mixte : {' ; '.join(doubts)} : à vérifier avant de déclarer.")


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


def _place_as_declared(res: Result, place: _Placement, recap: UrssafRecap, periods) -> None:
    """Mixed activity: the credits without a category go where they give the declared amounts, for each period cashed to the euro, then for the year. The boxes are then those
    of the declarations: nothing is asked about these credits. One payout of a card terminal may hold goods and work."""
    slack, wants, shares = 0.5 + 0.5 * max(1, len(periods)), defaultdict(Counter), defaultdict(Counter)       # shares: {id(receipt): {category: €}}
    receipts, _ = _comparable(res.receipts, recap, periods)
    for q in recap.quarters:
        wants[q.quarter][q.category] += q.amount
    for period, want in [*wants.items(), ("AN", sum(wants.values(), Counter()))]:
        among = [r for r in receipts if period in ("AN", quarter(r.date))]
        guessed = {(day, amount) for number, amount, day, _ in place.unplaced if number is None}
        free = [r for r in among if (r.date, r.amount_ht) in guessed and r.source.startswith("relevé")]
        left, rest = Counter(want), {id(r): r.amount_ht for r in free}
        for r in among:
            left[r.category] -= r.amount_ht if id(r) not in rest else 0
        if not free or not set(want) <= set(BOXES) or min(left.values()) <= -slack or abs(sum(left.values()) - sum(rest.values())) >= slack:
            continue
        *smaller, biggest = sorted(left, key=left.get)
        for c in smaller:
            some = _subset_with_sum([r for r in free if rest[id(r)] == r.amount_ht], left[c]) if left[c] >= slack else []
            for r in free if some is None else some:
                part = rest[id(r)] if some else min(rest[id(r)], left[c])
                shares[id(r)][c], rest[id(r)], left[c] = part, rest[id(r)] - part, left[c] - part
        for r in free:
            shares[id(r)][biggest] = rest[id(r)]
        place.unplaced = [u for u in place.unplaced if u[0] is not None or (u[2], u[1]) not in {(r.date, r.amount_ht) for r in free}]
    if shares:
        res.receipts = [x for r in res.receipts for x in ([replace(r, category=c, amount_ht=round(a, 2)) for c, a in shares[id(r)].items() if a >= 0.005] if id(r) in shares else [r])]
        s = "s" if len(shares) > 1 else ""
        res.info.append(f"{_plural(len(shares), 'crédit')} sans facture ({_eur(sum(sum(x.values()) for x in shares.values()))}) : placé{s} selon la répartition de vos déclarations URSSAF, retrouvée à l'euro.")


def _apply_urssaf_split(res: Result, recap: UrssafRecap, periods) -> bool:
    """Mixed activity only. The per-line categories are the extractor's guess; the quarterly URSSAF declarations
    are the user's own split of the same turnover. When the year's receipts add up to what was declared but the
    split between categories differs, receipts are re-labelled to the declared split if a consistent re-labelling
    exists (quarter by quarter, else for the year), and the flag says which ones moved. Otherwise the boxes are left alone
    and the user is told to check. Only the periods that were declared are compared. Returns True when the total is the one
    declared: about the split, everything is said then."""
    declared, cashed = defaultdict(float), defaultdict(float)
    for q in recap.quarters:
        declared[q.category] += q.amount
    receipts, _ = _comparable(res.receipts, recap, periods)
    for r in receipts:
        cashed[r.category] += r.amount_ht
    if all(abs(cashed[c] - declared[c]) < 0.5 + 0.5 * max(1, len(periods)) for c in set(cashed) | set(declared)):      # declared to the euro
        return True
    cats = sorted(c for c in declared if declared[c] >= 1)      # the documents print the other categories at 0 €
    if len(cats) < 2 or "UNKNOWN" in cats or abs(sum(cashed.values()) - sum(declared.values())) >= 1:
        return False
    split = lambda d: " / ".join(f"{_eur(d[c])} {CAT_LABEL[c]}" for c in cats)
    seen = f"Activité mixte : vos factures donnent {split(cashed)}, vos déclarations URSSAF {split(declared)} pour le même total"

    def fit(want: dict, among: list) -> dict | None:
        """{id(receipt): category} that gives each category its declared amount, None when no choice of receipts does."""
        if abs(sum(want.values()) - sum(r.amount_ht for r in among)) >= 1:
            return None
        *smaller, biggest = sorted(want, key=want.get)
        found: dict = {}
        for c in smaller:
            subset = _subset_with_sum([r for r in among if id(r) not in found], want[c]) if want[c] >= 1 else []
            if subset is None:
                return None
            found.update((id(r), c) for r in subset)
        return {id(r): found.get(id(r), biggest) for r in among}

    by_quarter: dict = defaultdict(dict)
    for q in recap.quarters:
        by_quarter[q.quarter][q.category] = q.amount
    assignment = None
    if all(r.amount_ht > 0 for r in receipts):
        parts = [fit(want, [r for r in receipts if quarter(r.date) == period]) for period, want in by_quarter.items()]
        assignment = fit(declared, receipts) if None in parts else {k: c for part in parts for k, c in part.items()}
    if assignment is None:          # credit notes in the mix, or no subset fits: nothing is guessed
        res.flags.append(seen + " : à vérifier avant de déclarer. Vérifiez la catégorie de chaque facture.")
        return True
    moved = []
    for r in receipts:
        new = assignment.get(id(r), r.category)
        if new != r.category:
            r.category = new
            moved.append(r.source.split(" · ")[0])
    res.flags.append(seen + f". Les cases suivent la répartition URSSAF ({', '.join(moved[:4])}{'…' if len(moved) > 4 else ''} "
                     f"reclassé{'s' if len(moved) > 1 else ''}) : nature de chaque facture à vérifier avant de déclarer.")
    return True


# Furnished lets have their own boxes (form 2042-C-PRO p. 5; the URSSAF notice puts a classified one in 5KP).
RENTAL = re.compile(_LEAD + r"(?:locations?\b(?! de meubles).{0,40}?\b(?:meublee?s?|saisonnieres?|vacances|gites?|touristiques?|courte duree|airbnb|abritel)\b|meubles? de tourisme|hebergements? (?:touristiques?|de tourisme)|chambres? d.?hotes?|gites?\b|loueu[rs]e?s? en meuble|lmnp\b|lmp\b)")
RENTAL_PAYOUT = re.compile(r"\b(?:airbnb|abritel|booking[. ]com)\b")
_LETS = re.compile(r"meubl|saisonn|\bgites?\b|chambres? d.?hote|hebergement|vacances|sejour|concierg|menage|nettoy|accueil|\bco.?hote|cohost|touris|guide|visite|marchandises")          # the trades that these platforms may pay, and the box of a bed and breakfast


def _cites(note: Invoice, invoices: list[Document], year: int) -> tuple[list[Invoice], bool]:
    """The invoices of the pile that the lines of a credit note name, and whether what it cancels was billed before the year."""
    said = Movement("", "", 0.0, text=" | ".join(_fold(l.label) for l in note.lines))
    names = [d.invoice for d in invoices if not d.invoice.is_credit_note and _number_in(d.invoice)(said)]
    years = [i.date[:4] for i in names] or re.findall(r"(?<!\d)20[12]\d", said.text)
    return names, bool(years) and max(years) < str(year)


def _case_flags(res: Result, text: str, invoices: list[Document], totals: dict, person: int, deducted: dict, let: str = "") -> list[str]:
    """Situations with rules of their own that this file does not apply: they are named, with what to check. `deducted`: {id(credit note): the
    invoice whose payment was short of it}. `let`: the sentence on what letting platforms paid to somebody whose trade is something else."""
    flags, boxes, year = [], BOXES_BY_PERSON[person], res.year
    if (any(RENTAL.match(part) for part in _PARTS.split(_fold(text))) or any(RENTAL.match(_fold(l.label)) for d in invoices for l in d.invoice.lines)
            or let or any(RENTAL_PAYOUT.search(_fold(r.source)) for r in res.receipts)):
        col = "NOP"[person - 1]
        flags.append("Location meublée repérée. " + let
                     + (f"Avec le versement libératoire, la notice Urssaf place les chambres d'hôtes en {boxes['BIC_VENTES'][1]}, les autres locations en {boxes['BIC_SERVICES'][1]}. " if res.versement_liberatoire and not let else
                        f"En location non professionnelle, la 2042-C-PRO a d'autres cases : 5{col}J (chambres d'hôtes, meublés de tourisme classés), 5{col}K (non classés), 5{col}L (autres). ")
                     + f"Impia ne fait pas ce tri : {'' if let else 'ne recopiez pas ces montants tels quels, '}à vérifier auprès de votre service des impôts avant de déclarer.")
    most, most_services = (203_100, 83_600) if year >= 2026 else (188_700, 77_700)        # brochure IR 2026 p. 168, service-public F32353
    if sum(totals.values()) > most or totals["BIC_SERVICES"] + totals["BNC"] > most_services:
        flags.append(f"Au-dessus du plafond micro ({_eur(most)} au total, dont {_eur(most_services)} en prestations et BNC). Une seule année au-dessus ne change pas vos cases ; "
                     f"si {year - 2} et {year - 1} dépassaient déjà le plafond, vous relevez d'un régime réel, pas de ces cases : à vérifier avant de déclarer.")
    # A refund of a sale cashed an earlier year: the URSSAF corrects the period of the sale (« Déterminer mon chiffre
    # d'affaires »). No income tax text settles it for the micro regime, so the amount stays and the user is told.
    # A numbering may start again every year: a document is its number and its date, as in its proof.
    cashed, offset = defaultdict(float), defaultdict(set)       # offset: {credit note deducted from another payment: its categories}
    parts = lambda text: tuple(text.split(" · ")[:3 if " n° ? · " in text else 2])         # two credit notes of one day without a number: their amounts tell them apart
    document = lambda i: parts(f"{'Avoir' if i.is_credit_note else 'Facture'} n° {i.number.strip() or '?'} · {_fr_date(i.date)} · {_billed(i)}")
    billed = lambda r: parts(r.proof[0]["text"]) if r.proof else ()
    again = Counter(d.invoice.number.strip() for d in invoices if d.invoice.is_credit_note)
    for r in res.receipts:
        cashed[billed(r)] += r.amount_ht
        if " · déduit du " in r.source:
            offset[billed(r)].add(r.category)
    client = lambda i: {t for t in re.findall(r"\w+", _fold(i.client)) if len(t) >= 4}
    for note in (d.invoice for d in invoices if d.invoice.is_credit_note):
        names, of_before = _cites(note, invoices, year)
        of_before = of_before and not (names and all(document(i) in cashed and cashed[document(i)] + note.total_ht > i.total_ht - 1 for i in names))      # billed in December, paid in January
        short = deducted.get(id(note))
        # deducted from the payment of an invoice of the same box: no receipt of its own
        refund = note.total_ht if short is not None and of_before and document(short) in cashed and document(note) not in cashed else -cashed.get(document(note), 0)
        if refund < 1:
            continue
        same = [i for i in (d.invoice for d in invoices) if not i.is_credit_note and (not client(note) or client(i) & client(note))]
        theirs = {document(i) for i in same}
        cats = offset.get(document(note))
        if cats and any(totals[c] < -0.005 for c in cats):         # said with the box that holds nothing
            continue
        this_year = sum(cashed.get(document(i), 0) for i in same) if not cats else sum(
            r.amount_ht for r in res.receipts if r.category in cats and billed(r) in theirs)
        earlier = bool(cats) and note.date[:4] < str(year) or any(document(i) not in cashed and i.date[:4] < str(year) and i.total_ht > refund - 1 for i in same)
        its_sale = any(abs(r.amount_ht - refund) < 1 and (not cats or r.category in cats) and billed(r) in theirs for r in res.receipts)
        if of_before or not names and (this_year < refund - 1 or earlier) and not its_sale or names and this_year < refund - 1:
            who = note.number.strip() or "Avoir sans numéro" + (f" de {note.client.strip()}" if note.client.strip() else "")
            flags.append(f"{who}{f' du {_fr_date(note.date)}' if again[note.number.strip()] > 1 or not note.number.strip() else ''} : {_eur(refund)} {'' if cats or short is not None else 'remboursés, '}déduits de {year}. Si la vente avait été encaissée avant {year}, l'Urssaf demande de rectifier la période de la vente, "
                         f"pas de la déduire de {year} ; la règle générale de l'impôt retient l'année où l'argent est rendu : à vérifier avant de déclarer.")
    return flags


def _nothing_compared(why: str) -> dict:
    return {"rows": [], "notes": [why]}


def _comparison(year: int, unit: str, figures: tuple, gaps: list, annual_ok: bool, by, compared: list, held: list, printed: list, at_zero: str, due: str, unsettled: dict) -> dict:
    """The figures of the check above, as rows: nothing is computed again here but the difference of two figures of the same row.
    `held`: receipts of a period whose declaration is not in the dossier. `printed`: the periods as the documents name them.
    `at_zero`: the last period of the year when it is printed at 0 € and still to be declared, else "". `unsettled`: the periods with two figures (_merge_recaps).
    A row without a "gap" was not compared; "partial": some of its months were not. "counted": its money is in the total of the year that was compared."""
    declared, cashed = figures
    notes: list = []
    doubt: dict = defaultdict(list)
    for (p, cat), text in sorted(unsettled.items(), key=lambda x: (int(x[0][0][1:]) if x[0][0] != "AN" else 0, x[0])):
        doubt[(f"Année {year}" if unit == "year" else f"T{(int(p[1:]) + 2) // 3}" if p[0] == "M" else p, by(cat))].append(text if unit != "year" or p[0] != "T" else f"{p} : {text[0].lower()}{text[1:]}")
    row = lambda period, cat, decl, cash, gap, flagged=False, note="", proof=(), partial=False, counted=False: {"partial": partial, "counted": counted or gap is not None, "period": period, "category": cat, "declared": None if decl is None else round(decl, 2),
        "cashed": round(cash, 2), "gap": None if gap is None else round(gap, 2), "flagged": flagged, "note": " ".join(filter(None, [note, *doubt[(period, cat)]])), "proof": list(proof)}
    proof = lambda rs: [r.proof for r in sorted(rs, key=lambda r: r.date) if r.proof]
    rows = []
    if unit == "year":
        for cat in sorted(set(cashed) | set(declared)):
            wrong = cat in gaps
            rows.append(row(f"Année {year}", cat, declared[cat], cashed[cat], cashed[cat] - declared[cat], wrong, "", proof(r for r in compared if by(r.category) == cat) if wrong else ()))
        notes.append("Votre document URSSAF donne un total annuel : la comparaison porte sur l'année, pas sur chaque trimestre." if "AN" in printed and not any(r.inferred_date for r in compared) else
                     "Sans relevé bancaire, la date d'encaissement est supposée : la comparaison porte sur l'année, pas sur chaque trimestre.")
        if abs(sum(r.amount_ht for r in held)) >= 1:
            notes.append(f"{_eur_net(sum(r.amount_ht for r in held))} encaissés sur des périodes absentes de vos documents URSSAF : non comparés.")
        return {"rows": rows, "notes": notes}
    covered = set(printed) | {f"T{(int(p[1:]) + 2) // 3}" for p in printed if p[0] == "M"}
    apart: dict = defaultdict(float)
    for r in held:
        apart[(quarter(r.date), by(r.category))] += r.amount_ht
    wrong = {g[:2] for g in gaps} if not annual_ok else set()
    counted = {(quarter(r.date), by(r.category)) for r in compared}
    for key in sorted(set(cashed) | set(declared) | set(apart)):
        period, cat = key
        nothing = key in apart and key not in counted and abs(declared.get(key, 0)) < 1      # no receipt and no amount to compare: that is not a gap of 0 €
        if nothing and (period not in covered or at_zero == period):
            rows.append(row(period, cat, declared.get(key, 0) if period in covered else None, apart[key], None, note=f"{due}." if period in covered else ""))
            continue
        if period not in covered and "AN" not in printed:            # the whole year adds up: declared somewhere, under another period
            rows.append(row(period, cat, None, cashed[key], None, counted=True))
            continue
        months: dict = defaultdict(float)
        for r in held:
            if (quarter(r.date), by(r.category)) == key:
                months[f"M{int(r.date[5:7])}"] += r.amount_ht
        note = " ".join(f"{_period_label(m)} : " + (f"0,00 € déclaré, {_eur_net(a)} encaissés non comparés. {due}." if m == at_zero else f"déclaration absente, {_eur_net(a)} encaissés non comparés.")
                        for m, a in sorted(months.items(), key=lambda x: int(x[0][1:])))
        if nothing:
            rows.append(row(period, cat, declared.get(key, 0), apart[key], None, note=note))
            continue
        if period not in covered:                  # a yearly total covers the year: what it leaves for this period is what the check compares
            note = "Aucun montant pour cette période, alors que vos documents donnent un total annuel : comparé à 0,00 €."
        rows.append(row(period, cat, declared[key], cashed[key], cashed[key] - declared[key], key in wrong, note,
                        proof(r for r in compared if (quarter(r.date), by(r.category)) == key) if key in wrong else (), partial=bool(months)))
    if any(p[0] == "M" and f"T{(int(p[1:]) + 2) // 3}" not in printed for p in printed):
        notes.append("Vos déclarations mensuelles sont additionnées par trimestre.")
    if annual_ok and gaps:
        notes.append("Le total de l'année correspond à vos encaissements, pas la répartition par trimestre : périodes illisibles ou déclarations décalées.")
    elif any(r["gap"] and not r["flagged"] for r in rows):
        notes.append("Le chiffre d'affaires se déclare à l'euro : un écart d'arrondi n'est pas signalé.")
    if not any(declared.values()):
        notes.append("Vos documents URSSAF indiquent 0,00 € sur toutes les périodes lues.")
    seen_in = {_missing_period(r.date, printed) for r in held + compared}
    absent = [p for p in dict.fromkeys(filter(None, (_missing_period(f"{year}-{m:02d}-01", printed) for m in range(1, 13)))) if p not in seen_in]
    if absent:
        notes.append(f"Absent de vos documents URSSAF, sans encaissement lu : {', '.join(_period_label(p) for p in absent)}.")
    undated = [r for r in compared if not quarter(r.date)]
    if undated:
        notes.append(f"{_plural(len(undated), 'encaissement')} à date illisible, {_eur(sum(r.amount_ht for r in undated))} : dans aucun trimestre.")
    return {"rows": rows, "notes": notes}


def _say_periods(res: Result, periods: list[_Sales]) -> None:
    """The sales written by period, one sentence for each platform or till: what the papers settle was done, the rest is asked."""
    groups = defaultdict(list)
    for s in periods:
        if any(l.date[:4] == str(res.year) for l in s.lines):
            groups[(s.who, s.sure)].append(s)
    across = [i.number or "sans numéro" for s in periods if s.sure and len({l.date[:4] for l in s.lines}) > 1 for i in s.invoices]
    if across:
        res.flags.append(f"Ventes payées sur deux années : {_listed(across)}. La part de {res.year} suit les versements reçus en {res.year} : à vérifier.")
    for (who, sure), some in groups.items():
        invoices, lines = [i for s in some for i in s.invoices], {id(l): l for s in some for l in s.lines}.values()
        sold, came, n = sum(map(_expected_ttc, invoices)), sum(l.amount for l in lines), len(invoices)
        kept = sum(min(s.part, 1) * _expected_ttc(i) for s in some for i in s.invoices) - came
        numbers, partly = _listed([i.number or "sans numéro" for i in invoices], 3), [s for s in some if s.part < 1]
        if who:
            what = f"Ventes par {who} ({numbers}) : {_plural(n, 'document')}, {_eur(sold)} avant commission, payé{'s' if n > 1 else ''} par {_plural(len(lines), 'versement')}, {_eur(came)}. "
            what += f"Le chiffre d'affaires se déclare avant commission : montant{'s' if n > 1 else ''} avant commission retenu{'s' if n > 1 else ''}"
            what += f", sauf {_listed([s.invoices[0].number or 'sans numéro' for s in partly])}, dont une partie n'est pas sur ces relevés" if partly else ""
            (res.info if sure else res.flags).append(what + ("." if sure else f". L'écart de {_eur(kept)} serait la commission : à confirmer."))
        elif sure:
            res.info.append(f"Ventes de caisse ({numbers}) : {_plural(n, 'document')}, {_eur(sold)}, comme les cartes, espèces et chèques de vos relevés. La case suit chaque ligne de ces documents.")
        else:
            gap = abs(sold - came)
            res.flags.append(f"Ventes de caisse ({numbers}) : {_eur(sold)} sur vos documents, {_eur(came)} de cartes, d'espèces et de chèques sur vos relevés. "
                             + (f"Le montant des relevés est retenu, soit {_eur(gap)} de plus" if came > sold else f"Le montant des relevés est retenu. Si les {_eur(gap)} d'écart sont des espèces non déposées, elles comptent aussi" if any(s.part != 1 for s in some) else
                                f"Les {_eur(gap)} d'écart sont comptés, comme des espèces non déposées") + " : à vérifier.")


def compute(docs: list[Document], year: int, activity: str | None = None, vl: bool | None = None, person: int = 1) -> Result:
    """`activity`, `vl` and `person` (1 = declarant 1, 2 = declarant 2, 3 = dependant) are what the user tells us. They win over
    what the documents suggest; when the user says nothing (None), the documents decide and the récapitulatif says so. A
    user answer that contradicts the documents is applied, and flagged."""
    me, purchases = _own_name_tokens(docs)
    in_order = lambda d: (d.invoice.date, d.invoice.number, d.file or "")      # the same sentences whatever the order of the files
    purchases.sort(key=in_order)
    left_out = purchases + [d for d in docs if d.invoice and re.search(r"\bpro ?-?forma\b", _fold(d.invoice.number)) and d not in purchases]
    received = defaultdict(list)
    for l in (l for d in docs if d.bank for l in d.bank.lines if l.amount > 0):
        received[_cents(l)].append(l)
    invoices, dup_invoices, done_invoices, copies = _dedupe_invoices([d for d in docs if d.doc_type in ("invoice", "credit_note") and d.invoice and not any(d is x for x in left_out)],
        received or None)
    invoices.sort(key=in_order)
    in_pile = _names_the_pile([d.invoice for d in invoices], me)
    numbered = [(_number_in(d.invoice), d.invoice) for d in invoices if d.invoice.number.strip() and not d.invoice.is_credit_note]
    a_number = re.compile("|".join(sorted({re.escape(_fold(i.number.strip())) for _, i in numbered})) or r"(?!)")

    @lru_cache(maxsize=None)
    def named(text: str) -> list[Invoice]:
        return [i for n, i in numbered if n(Movement("", text, 0.0, text=text))] if a_number.search(text) else []
    bank_lines, dup_bank, done_bank, undated_bank, once, per_file = _bank_lines(docs, me, in_pile, named=named)
    res = Result(year=year, versement_liberatoire=False)
    res.documents = [_document_summary(d) for d in docs]
    vl_source = "vos documents URSSAF" if vl is None else "votre réponse"
    vl, vl_doubt = _declared_option(docs, [s["file"] for s in res.documents], year, vl)
    res.versement_liberatoire = vl
    boxes = BOXES_BY_PERSON[person]
    code = lambda cat: boxes[cat][1 if vl else 0]
    own_docs = invoices + [d for d in docs if d.doc_type not in ("invoice", "credit_note")]          # not the bills the user received, and each invoice once
    place = _choose_category(res, own_docs, invoices, activity, code)
    two_ways = [(a, *(place.nature(d)[0] for d in (a, b))) for a, b in copies]
    two_ways = [f"{a.invoice.number} ({_eur(a.invoice.total_ht)} HT ; {' et '.join(sorted(code(c) for c in x))} retenu, {' et '.join(sorted(code(c) for c in y))} sur l'autre copie)" for a, x, y in two_ways if set(x) != set(y)]
    recap, recap_flags, unsettled = _merge_recaps(docs, year, place.one)
    periods: dict = defaultdict(float)            # what the URSSAF documents of the year cover: {"T1": 1500.0}
    for q in _declared_periods(docs, year):
        periods[q.quarter] += q.amount
    for s in res.documents:
        if s["kind"] == OTHER_PAGE:
            (res.info if recap else res.flags).append(f"{s['file']} : {s['notes'][0]}")
    unused, unused_at = [(d, s) for d, s in zip(docs, res.documents) if not s["used"] and s["kind"] != OTHER_PAGE], len(res.flags)      # said below, once the credits are known
    res.flags.extend(_doubt_flags(res.documents))
    res.flags.extend(recap_flags)
    res.flags.extend(dup_invoices)
    if two_ways:
        res.flags.append(f"Deux copies de la même facture se lisent dans deux cases : {_listed(two_ways)} : à vérifier.")
    if undated_bank:
        res.flags.append(f"{_plural(undated_bank, 'mouvement bancaire')} à date illisible : ignoré{'s' if undated_bank > 1 else ''}. "
                         "Vérifiez le relevé si un encaissement manque.")
    res.flags.extend(dup_bank)
    res.info.extend(done_invoices + done_bank)

    # Documents that are not the user's sales, and piles that mix two people.
    for d in left_out:
        res.documents[next(i for i, x in enumerate(docs) if x is d)].update(kind="Achat ou dépense" if d in purchases else "Facture pro forma", used=False)
        res.excluded.append(f"{d.invoice.number} ({_fr_date(d.invoice.date)}), {d.issuer.name or 'émetteur non lu'} : {'achat' if d in purchases else 'facture pro forma'}")
    cited = lambda ds: _listed(list(dict.fromkeys(f"{d.invoice.number or 'sans numéro'} ({d.issuer.name or 'émetteur non lu'}, {_eur(d.invoice.total_ht)})" for d in ds)))
    received_at = len(res.flags)
    if len(left_out) > len(purchases):
        res.flags.append(f"Facture pro forma non comptée : {cited(left_out[len(purchases):])}. Seule la facture définitive compte : à vérifier.")
    issuers = _issuers(invoices)
    if len(issuers) > 1:
        res.flags.append("Factures de plusieurs émetteurs, toutes comptées : " + _listed([f"{name} ({_plural(n, 'facture')}, {_eur(total)} HT)" for name, n, total in issuers])
                         + ". Si ce sont plusieurs personnes, faites une analyse par personne ; si l'un d'eux est un fournisseur, retirez ses factures : à vérifier.")

    ledger = _bank_lines(docs, me, in_pile, "receipts_ledger")[0]
    books = _listed([f"« {_file_name(d)} »" for d in docs if d.doc_type == "receipts_ledger" and d.bank])
    if ledger and not bank_lines:             # the register dates the receipts when there is no statement
        bank_lines, ledger = ledger, []
        res.flags.append(f"Aucun relevé bancaire : les encaissements viennent du livre des recettes {books}. Ajoutez vos relevés pour les confirmer : à vérifier.")
    missing = _months_without_movement(docs, year) if any(d.bank and d.doc_type == "bank_statement" and d.bank.lines for d in docs) else []
    have_bank = bool(bank_lines)
    from_client = _from_such_a_client([d.invoice for d in invoices])
    moved, ask, left, from_export = _own_transfers(bank_lines, me, docs, in_pile, from_client)
    for l in moved + [c for c, _ in left]:
        res.set_aside([l], f"Relevé du {_fr_date(l.date)} « {l.label} » {_eur(l.amount)} : virement entre vos comptes, déjà dans un autre relevé", "virement entre vos comptes, déjà dans un autre relevé")
    elsewhere = {id(l) for l in moved + [c for c, _ in left]}
    bank_lines = [l for l in bank_lines if id(l) not in elsewhere]
    does = list({_fold(a): a for a in (activity, *(d.issuer.activity for d in own_docs)) if a}.values())
    their_trade, told = _trade_of(does, invoices, [l for l in bank_lines if l.amount > 0])
    work = _work_words(does, invoices, their_trade)
    for l in bank_lines:
        if l.amount > 0:
            l.text = _came_from(l.text if in_pile(l.text) else _in_french(l.text), me)
    unnamed = not work
    if unnamed and not invoices:
        work = _said_by_clients([l for l in bank_lines if l.amount > 0])
    sells = place.goods or place.mixed or place.one == "BIC_VENTES"
    wording = _Wordings(me, does, invoices, work, their_trade, told, place.one, sells)
    shared = _beside(bank_lines, [d.invoice for d in invoices], work)
    aside = {id(l): _set_aside(l.text, me, in_pile) for l in bank_lines if l.amount > 0}
    in_doubt = [k for k, why in aside.items() if (why or "").startswith("label")]
    trade = _work_words(does, [], their_trade) or _ANY_WORK
    to_me, mine = _receiver(me), {w for n in me for w in _words(n)}
    family = _last_names(me)
    of_theirs = lambda text: _a_relative(text, bool(_CIVIL.search(text)), family) and not in_pile(text) and not INVOICE_NAMED.search(text)
    a_sale = {id(l) for l in bank_lines if aside.get(id(l)) == "label?" and not of_theirs(l.text) and _names_a_sale(l.text, work | _ANY_WORK if unnamed else work, trade, bool(mine & set(_words(to_me.sub(" ", l.text)))), " | ".join(map(_fold, does)), wording.of_a_person(l.text, l.amount))}
    trades = " | ".join(map(_fold, [a for a in does if set(_words(a)) - _ONLY_A_REGIME] or sorted({x.label for d in invoices for x in d.invoice.lines})))
    not_income = _not_income(trades, work, in_pile, sells)
    sent = _from_a_body([l for l in bank_lines if id(l) not in a_sale], aside, trades, their_trade, sells, in_pile, to_me, mine,
                        lambda l: any(abs(l.amount - _expected_ttc(d.invoice)) < 0.02 and l.day >= _day(d.invoice.date) and not d.invoice.is_credit_note and _client_in(d.invoice.client, l.text) for d in invoices), wording.somebody)
    let = [l for l in bank_lines if l.amount > 0 and l.date[:4] == str(year) and not aside[id(l)] and RENTAL_PAYOUT.search(l.text) and (trades or place.one == "BNC") and not _LETS.search(trades) and not in_pile(l.text)
           and not set(_words(l.text[:RENTAL_PAYOUT.search(l.text).start()])) - _TRANSFER_WORDS - _PLAIN and not {_one(w) for w in _words(l.text)} & work
           and not any(RENTAL_PAYOUT.search(_fold(d.issuer.name)) for d in docs if d.issuer)]          # nor who keeps the bills of the platform
    not_sales = {id(l): said for l in bank_lines if l.amount > 0 and aside[id(l)] != "label" and id(l) not in a_sale and sent.get(id(l), ("",))[0] != "sale" and (said := not_income(l.text))}
    not_sales = {k: what for k, (how, what) in sent.items() if how == "sure"} | not_sales
    liberal = bool(trades) and (place.one or place.fallback) == "BNC" and not place.mixed and not place.goods and place.read <= {"BNC"}
    of_theirs = {re.escape(w) + "s?" for a in does for w in _words(a) if len(w) > 3} - {f"{w}s?" for w in ("aide", "domicile", "soutien", "scolaire", "menagere")}
    to_a_trade, by_a_town = (re.compile(_AID_TO_A_TRADE.format("|".join(sorted(words)) or "(?!)")) for words in (of_theirs, ()))          # « MAIRIE AIDE JARDINAGE », « VILLE SOUTIEN INFORMATIQUE »: a town pays for help
    named_after = lambda t: (by_a_town if _A_TOWN.search(t) else to_a_trade).sub(" ", t)
    a_grant = lambda t: bool(_A_GRANT.search(t)) and not _FOR_A_HOUSEHOLD.search(t) or named_after(t) != t and not INVOICE_NAMED.search(t) and not _BUYS.search(t) and not _FOR_A_HOUSEHOLD.search(named_after(t))
    granted = {id(l) for l in bank_lines if l.amount > 0 and _GRANTED_BY.search(l.text) and a_grant(l.text) and not in_pile(l.text)}
    granted, apart = (granted, set()) if liberal else (set(), {k for k in granted if sent.get(k, ("sale",))[0] == "sale" and k not in not_sales and not aside[k]})
    not_sales = {k: what for k, what in not_sales.items() if k not in granted}
    asked_as = {k: what for k, (how, what) in sent.items() if how == "asked" and k not in granted} | dict.fromkeys(apart, _SENT["benefits"][0])
    aside.update({k: "" if how == "sale" else "label?" for k, (how, _) in sent.items() if how} | dict.fromkeys(not_sales, "label?") | {id(l): "label" for l in let} | dict.fromkeys(granted, "") | dict.fromkeys(apart, "label?"))
    sells_pay = lambda text: bool(_SELLS_PAY.search(_fold(text)))
    billed_for = [sells_pay(l.label) for d in invoices for l in d.invoice.lines]          # one « guide de la paie » among the invoices is not a trade
    aside.update(_every_month(bank_lines, aside, me, in_pile, sold=sells_pay(activity or "") or sells_pay(_majority_activity(own_docs)) or 2 * sum(billed_for) > len(billed_for)))
    header = " | ".join(map(_fold, does))
    lines_of = [] if set(_words(header)) - _ONLY_A_REGIME else [_fold(l.label) for d in invoices for l in d.invoice.lines]
    health, agreed = (bool(of.search(header)) or 2 * sum(bool(of.search(x)) for x in lines_of) > len(lines_of) for of in (_HEALTH, _AGREED))          # the lines speak when no header names a trade
    unsure = [l for l in bank_lines if aside.get(id(l)) == "label?"]
    # a taxi or an ambulance is paid for its patients as well, but a small sum may be for the driver's own care
    drives = bool(_HELPS[0][1].search(header)) and sum(l.amount for l in unsure if _INSURANCE.search(l.text) and not _TO_A_PERSON.search(l.text)) > CARE_PAID_BACK
    aside.update({id(l): "" for l in unsure if _of_this_trade(replace(l, text=to_me.sub(" ", l.text)), health or drives, agreed or drives, place.one == "BIC_VENTES", _last_names(me)) and wording.of_a_person(l.text, l.amount) != "always"})
    town_halls = [d.invoice for d in invoices if _PUBLIC.search(_fold(d.invoice.client))]
    since = min((_day(i.date) for i in town_halls), default=0)
    treasury = {id(l): aside[id(l)] for l in bank_lines if since and l.amount > 0 and l.day >= since and _TREASURY.search(l.text) and not _KEPT_BACK.search(l.text) and not _TO_A_PERSON.search(l.text) and aside[id(l)] in ("", "label?")}
    aside.update(dict.fromkeys(treasury, ""))
    aside.update(_called_so(bank_lines, aside, [d.invoice for d in invoices]))
    refused = _bounced(bank_lines, aside, year)
    for c, l in refused:
        res.set_aside([c], f"Relevé du {_fr_date(c.date)} « {c.label} » {_eur(c.amount)} : repris par la banque le {_fr_date(l.date)}, « {l.label} »", f"rejeté par la banque le {_fr_date(l.date)}")
    if refused:
        bank_lines = [l for l in bank_lines if not any(l is x for pair in refused for x in pair)]
    foreign = {id(d.invoice) for d in invoices if d.invoice.currency != "EUR" or any(n.startswith("Facture en ") for n in d.notes)}      # not in euros
    bills = purchases + [d for d in docs if d.doc_type == "expense" and not any(d is p for p in purchases)]
    paid_by, claims, deducted, periods_sold = _find_bank_lines([d.invoice for d in invoices], bank_lines, aside, foreign, me, [(d.issuer.name, d.invoice) for d in bills if d.invoice and is_iso_day(d.invoice.date)], [c for c, _ in refused])
    for its, l, day in _handed_over(paid_by, [d.invoice for d in invoices]):
        many = "s" if len(its) > 1 else ""
        res.info.append(f"{_listed([i.number or 'facture sans numéro' for i in its])} : payée{many} le {_fr_date(l.date)} d'après {'les factures' if many else 'la facture'}, « {l.label} » sur le compte le {_fr_date(day)}. "
                        f"Un chèque ou des espèces comptent le jour où vous les recevez : {'' if l.date[:4] == str(year) else 'non '}comptée{many} en {year}.")
    kept_back, bills_paid = defaultdict(list), _paid_by_debit([(d.issuer.name, d.invoice) for d in bills if d.invoice], bank_lines)
    for d in bills:
        if id(d.invoice) in deducted:
            kept_back[id(deducted[id(d.invoice)])].append(d)
            bills_paid.add(id(d.invoice))
    bounced = {id(c) for c, _ in refused}
    sold = {id(i): s for s in periods_sold for i in s.invoices}
    # what the State paid and no invoice explains counts as long as the town halls owe it: beyond, it is a pay or a refund
    on_invoices = {id(l) for lines, _ in paid_by.values() for l in lines}
    owed = sum(max(0.0, _expected_ttc(i) - sum(_share(l, i, claims).amount for l in paid_by.get(id(i), ([],))[0])) for i in town_halls)
    if sum(l.amount for l in bank_lines if id(l) in treasury and id(l) not in on_invoices) > owed + TOL:
        aside.update({k: why for k, why in treasury.items() if k not in on_invoices})
    aside.update(dict.fromkeys(a_sale - on_invoices, ""))              # an invoice that takes such a credit still asks about it
    of_this_trade = {k for k in in_doubt if aside[k] == ""}           # settled here, for the credits without an invoice as well (_who_pays)
    # A payout short of a credit note to the cent is short of that credit note; within 50 cents of it, it is more likely a commission, and both are asked.
    short_of = [(d.invoice, deducted[id(d.invoice)]) for d in invoices if d.invoice.is_credit_note and id(d.invoice) in deducted]
    by_fee = set()
    for n, i in short_of:
        lines, due = paid_by[id(i)][0], _expected_ttc(i)
        got = sum(l.amount for l in lines)
        if abs(got + sum(_expected_ttc(m) for m, o in short_of if o is i) - due) >= 0.01 and _is_commission(due, got) and all(_platform(l.text) and not _is_client(i.client, l.text) and l.date[:4] == str(year) for l in lines):
            by_fee.add(id(i))
    reduced = {id(i) for _, i in short_of} - by_fee
    apart, unclear = _notes_apart(invoices, paid_by, deducted, foreign | by_fee, place, year)
    named_code = lambda cats: " et ".join(sorted(code(c) for c in cats))
    offset, unsettled_notes = defaultdict(list), []       # offset: {category: [(credit note, its amount there, the invoice, its categories)]}
    matched_bank_ids = set()
    shared_told = set()
    waiting = [(_expected_ttc(d.invoice), _day(d.invoice.date)) for d in invoices if id(d.invoice) not in paid_by]
    unpaid, guessed, cheques, fees, in_parts, supposed, earlier, rates, odd, too_soon = [], [], [], [], [], [], [], set(), [], []      # told once each, below
    given_back_later, in_part, cash_named, commissions, offsets = [], False, False, [], []         # the last two: (invoice, bill that who pays kept back, payment)
    in_boxes: dict = {}                           # {id(invoice): ({category: what it counts for}, its proof)}
    advanced = {}                                 # {id(movement): the half that the URSSAF paid}
    short = []                                    # [(its sentence, an invoice paid in part, what it is worth, what came in)]
    cash = []                                     # (movement, its invoice or None): the money taken for turnover, in any year
    outlays, proved_outlays, asked_outlays = _outlays([d.invoice for d in invoices], bank_lines, bills, me), [], []

    # 1. invoices and credit notes -> receipts, dated by the bank movement
    for d in invoices:
        inv = d.invoice
        undated = False
        if have_bank:
            paid, how = paid_by.get(id(inv), ([], ""))
            if id(inv) in deducted and inv.is_credit_note:
                if id(deducted[id(inv)]) in by_fee:
                    unpaid.append(inv)
                elif id(inv) in unclear:
                    unsettled_notes.append((inv, deducted[id(inv)]))
                elif not any(n is d for n, *_ in apart.get(id(deducted[id(inv)]), ())):
                    res.info.append(f"Avoir {inv.number} ({_eur(inv.total_ht)} HT) déduit du paiement de {deducted[id(inv)].number} : déjà compté.")
                continue
            if not paid:
                res.excluded.append(f"{inv.number} ({_fr_date(inv.date)}) : aucun encaissement trouvé sur le relevé {year} -> non comptée en {year}")
                if (inv.date[:4] == str(year) or not is_iso_day(inv.date)) and abs(inv.total_ht) >= 1:
                    unpaid.append(inv)
                continue
            for pl in paid:
                if how != "period" or id(pl) not in matched_bank_ids | bounced and not inv.is_credit_note:
                    cash.append((pl, inv))
                matched_bank_ids.add(id(pl))
                others = claims.get(id(pl), [])
                if len(others) > 1 and how not in ("period", "advance") and id(pl) not in shared_told:
                    shared_told.add(id(pl))
                    exact, rests = abs(sum(_expected_ttc(i) for i in others) - abs(pl.amount)) < TOL, (id(pl), id(inv)) in claims
                    (res.info if rests or exact and how != "either" else res.flags).append(
                        f"{'Remise' if SEVERAL_CHEQUES.search(pl.text) or ONE_CHEQUE.search(pl.text) else 'Virement'} du {_fr_date(pl.date)} « {pl.label} » ({_eur(pl.amount)}) : règle {len(others)} factures ({', '.join(i.number for i in others)}), "
                        + ("réparti selon ce qui restait à payer sur chacune." if rests else "réparti par facture." if exact and how != "either" else "et d'autres factures en attente donnent le même total : à confirmer." if exact else "montant différent du total des factures, réparti au prorata. À confirmer."))
            if how == "guess" and (aside[id(paid[0])] or not _says_which(inv, paid[0])):
                # a cheque never names anybody: its amount is enough when no other invoice of this price waits for a payment
                l = paid[0]
                in_cash = "cash" in _paid_in(l.text) and _paid_in(_fold(" ".join(x.label for x in inv.lines))) == {"cash"}          # the invoice says so
                by_cheque = (in_cash or ONE_CHEQUE.search(l.text) or len(paid) > 1 and _paid_in(l.text) == {"cheque"}) and not aside[id(l)] and l.day - _day(inv.date) <= 120 and not any(abs(due - l.amount) < TOL and day <= l.day for due, day in waiting)
                in_part = in_part or not by_cheque and _client_in(inv.client, l.text)
                cash_named = cash_named or bool(by_cheque and in_cash)
                (cheques if by_cheque else guessed).append(f"{inv.number or 'facture sans numéro'} et {' + '.join(map(_cite, paid))}")
            if how == "rest":
                guessed.append(f"le reste de {inv.number or 'la facture sans numéro'} et « {paid[-1].label} » du {_fr_date(paid[-1].date)} ({_eur(paid[-1].amount)})")
            if how == "advance":
                advanced[id(paid[-1])] = paid[-1]
            whole = paid
            paid = [_share(pl, inv, claims) for pl in paid]
            on_statement = {id(part): _bank_proof(docs, pl) for part, pl in zip(paid, whole)}
            in_year = [part for part, pl in zip(paid, whole) if pl.date[:4] == str(year) and id(pl) not in bounced]
            if paid[0].date[:4] < str(year) == inv.date[:4] and _day(paid[0].date) < _day(inv.date) - 60:
                too_soon.append(f"{inv.number} (facture du {_fr_date(inv.date)}, payée le {_fr_date(paid[0].date)})")
            if not in_year:
                if inv.is_credit_note and paid[0].date[:4] > str(year):
                    given_back_later.append(f"{inv.number or 'sans numéro'} ({_eur(sum(_without_vat(inv, abs(pl.amount)) for pl in paid))} HT, rendu le {_fr_date(paid[0].date)})")
                res.set_aside([pl for pl in paid if pl.amount > 0], f"{inv.number} : encaissée le {_fr_date(paid[0].date)}, hors {year}",
                              f"facture {inv.number} payée en <year> : compte pour <year>")
                continue
            if len(paid) > 1 and how != "period":
                rest = sum(abs(pl.amount) for pl in paid if pl.date[:4] != str(year))
                in_parts.append(inv.number + (f" ({_eur(rest)} hors {year})" if rest else ""))
            # one synthetic movement = the sum received this year (instalments), dated at the last one
            worth = {id(pl): pl.amount for pl in in_year}          # what each payment settles: the money, and the credit note of another category
            for note, _, k in apart.get(id(inv), ()):
                worth[id(paid[k])] += _expected_ttc(note.invoice)
            for b in kept_back.get(id(inv), ()):
                worth[id(in_year[-1])] += _expected_ttc(b.invoice)
                (commissions if _platform(b.issuer.name) or not _same_name(inv.client, b.issuer.name) or SERVICE_FEE.search(_fold(" ".join(l.label for l in b.invoice.lines))) else offsets).append((inv, b, in_year[-1]))
            line = BankLine(max(pl.date for pl in in_year), " + ".join(pl.label for pl in in_year), sum(worth.values()))
            pay_date, inferred = line.date, False
        elif id(inv) in foreign:         # what counts is the euros received, and no statement gives them
            res.excluded.append(f"{inv.number} ({_fr_date(inv.date)}) : facture en devise, sans relevé -> non comptée")
            res.flags.append(f"{inv.number} : facture en {inv.currency if inv.currency != 'EUR' else 'devise'}, non comptée. Le montant à déclarer est celui reçu en euros : ajoutez le relevé où il arrive.")
            continue
        else:
            line = None
            pay_date, inferred = (_paid_on(inv), False) if _paid_on(inv) else (inv.date, True)
            if not is_iso_day(pay_date):     # no statement to date it, and the invoice date could not be read
                undated = True
                res.flags.append(f"{inv.number} : date « {pay_date or 'absente'} » non reconnue ; comptée en {year}, à confirmer.")
        if pay_date[:4] != str(year) and not undated:
            res.excluded.append(f"{inv.number} : {'facture du' if inferred else 'encaissée le'} {_fr_date(pay_date)}, hors {year}")
            if inferred and pay_date[:4] < str(year):
                earlier.append(inv.number)
            continue
        if not have_bank:
            supposed.append(d)
        sign = -1 if inv.is_credit_note else 1
        # A credit note's lines count negative whatever sign the reader gave them. An invoice's lines keep their
        # own sign, so a « Remise » or « Acompte déjà versé » line subtracts instead of adding.
        signed = (lambda a: -abs(a)) if sign < 0 else (lambda a: a)
        lines = list(inv.lines) or [type("L", (), {"label": "", "amount_ht": inv.total_ht, "category": "UNKNOWN"})()]
        # Cash basis: what counts is what the bank received. When the movement is matched by invoice
        # number, its amount (back to HT if VAT applies) is the truth; the invoice text is only a hint.
        # This also neutralises an amount misread by the extractor and handles partial payments.
        if have_bank and how == "period":           # the amounts printed, for the part of the payments that came in this year
            scale = sold[id(inv)].part * line.amount / sum(pl.amount for pl in paid)
            lines = [replace(l, amount_ht=l.amount_ht * scale) for l in lines] if inv.lines else [InvoiceLine("", inv.total_ht * scale)]
            due, payouts = scale * _expected_ttc(inv), sum(pl.amount for pl in in_year if _platform(pl.label))
            if payouts and 0 < line.amount - payouts < due and not inv.is_credit_note:          # the fee is on the payouts: cash and cheques count as they came
                worth = {id(pl): pl.amount * ((due - line.amount + payouts) / payouts if _platform(pl.label) else 1) for pl in in_year}
                line = replace(line, amount=due)
        elif have_bank and line is not None:
            cashed_ht = round(_without_vat(inv, abs(line.amount)), 2)
            invoiced_ht = round(abs(sum(signed(l.amount_ht) for l in lines)) or abs(inv.total_ht), 2)
            names = sorted({"" if _is_client(inv.client, l.text) else _platform(l.text) for l in whole if l.date[:4] == str(year)})
            gap = abs(cashed_ht - invoiced_ht) >= (0.005 if how == "rate" else 1)          # 0,79 € kept from 45,00 €: a commission too
            net = gap and sign > 0 and id(inv) not in foreign and all(names) and len(paid) == len(in_year) and id(inv) not in reduced and _is_commission(invoiced_ht, cashed_ht)
            if net:       # payout of a platform: the commission is a non-deductible expense, the invoice is the turnover
                fees.append((inv, line, round(_expected_ttc(inv) - abs(line.amount), 2), invoiced_ht, names, how))
            elif id(inv) in foreign:
                (res.flags if all(names) else res.info).append(f"{inv.number} : facture en devise, {_eur(line.amount)} reçus le {_fr_date(line.date)} retenus." + (
                    f" {' + '.join(names)} retient une commission : le chiffre d'affaires est le montant d'avant, en euros : à vérifier." if all(names) else ""))
            elif gap and sign < 0:
                res.flags.append(f"Avoir {inv.number} : {_eur(invoiced_ht)} HT, remboursé {_eur(cashed_ht)} HT le {_fr_date(line.date)}, « {line.label} ». Montant remboursé déduit. "
                                 + ("C'est plus que l'avoir : à vérifier." if cashed_ht > invoiced_ht else "Si le reste a été rendu ou déduit autrement, il se déduit aussi : à vérifier."))
            elif gap:
                off = [d.invoice for d in invoices if deducted.get(id(d.invoice)) is inv]
                deposits = [i for i in off if not i.is_credit_note]
                if deposits:
                    res.info.append(f"{inv.number} : acompte {_listed([f'{i.number} ({_eur(i.total_ht)})' for i in deposits])} facturé et payé à part, {_eur(cashed_ht)} encaissés pour le reste.")
                missed = _expected_ttc(inv) - sum(abs(pl.amount) for pl in paid) - sum(_expected_ttc(i) for i in off)
                before = [y for amount, y in _deposit_said(inv, year) if abs(amount - missed) < 1]
                if before:
                    res.info.append(f"{inv.number} : {_eur(missed)} d'acompte reçus en {before[0]} d'après la facture, {_eur(cashed_ht)} encaissés en {year} pour le reste.")
                elif abs(missed) >= 1:      # else the rest was paid in another year
                    why = ("C'est plus que la facture : à vérifier." if cashed_ht > invoiced_ht else
                           f"Si la différence est la commission de la plateforme ({' + '.join(names)}), et depuis octobre 2026 parfois des cotisations, le chiffre d'affaires est celui de la facture : à vérifier."
                           if all(names) else "Si le reste a été payé autrement (espèces, autre compte), il compte aussi" + (
                               f" ; si {inv.client} a gardé une commission, le chiffre d'affaires est celui de la facture" if _is_the_platform(inv.client) and _is_commission(invoiced_ht, cashed_ht) else "") + " : à vérifier.")
                    told = f"{inv.number} : facture {_eur(invoiced_ht)} HT, encaissé {_eur(cashed_ht)} HT le {_fr_date(line.date)}. Montant encaissé retenu. {why}"
                    if why.startswith("Si le reste"):
                        short.append((told, inv, invoiced_ht, cashed_ht))
                    else:
                        res.flags.append(told)
            if gap and not net:
                scale = cashed_ht / invoiced_ht if invoiced_ht else 0
                lines = [type("L", (), {"label": l.label, "amount_ht": (signed(l.amount_ht) * scale if invoiced_ht else cashed_ht * sign), "category": l.category})() for l in lines]
                signed = lambda a: a                 # already signed and scaled
        per_cat: dict = defaultdict(float)           # one receipt per category and invoice: discount lines net out
        left_out = {l.label for l in inv.lines if outlays.get(id(l))}
        for l in lines:
            if l.label not in left_out:
                per_cat[place.line(d, l, signed(l.amount_ht), pay_date)] += signed(l.amount_ht)
        billed = {"file": _file_name(d), "text": f"{'Avoir' if sign < 0 else 'Facture'} n° {inv.number.strip() or '?'} · {_fr_date(inv.date)} · {_billed(inv, id(inv) in foreign)}"}
        in_boxes[id(inv)] = per_cat, billed
        for cat, amt in per_cat.items():
            if abs(amt) < 0.005:
                continue
            for pl in in_year if have_bank else [BankLine(pay_date, "", 1.0)]:           # one receipt per payment: a deposit and a balance have their own quarter
                res.receipts.append(Receipt(pl.date, amt * (worth[id(pl)] / line.amount if have_bank else 1), cat,
                                            f"{'avoir' if sign < 0 else 'facture'} {inv.number} · {'date facture' if inferred else ('virement ' if have_bank else 'payée le ') + pl.date}",
                                            inferred, [billed] + ([on_statement[id(pl)]] if have_bank else [])))
        for note, amounts, k in apart.get(id(inv), ()) if have_bank else ():
            n, day = note.invoice, paid[k].date
            for cat, amt in amounts.items():
                res.receipts.append(Receipt(day, amt, cat, f"avoir {n.number} · déduit du virement {day}", False,
                                            [{"file": _file_name(note), "text": f"Avoir n° {n.number.strip() or '?'} · {_fr_date(n.date)} · {_billed(n)}"}, on_statement[id(paid[k])]]))
                offset[cat].append((n, -amt, inv, set(per_cat)))

        if inv.vat_rate:
            rates.add(inv.vat_rate)
        if not _adds_up(inv) and not any("ne correspondent pas" in n for n in d.notes):
            odd.append(f"{inv.number} ({_eur(inv.total_ht)} HT, {_percent(inv.vat_rate)}, {_eur(_expected_ttc(inv))} TTC, {_eur(abs(sum(per_cat.values())))} retenus)")
        for l in inv.lines:
            if id(l) in outlays:
                (proved_outlays if outlays[id(l)] else asked_outlays).append((inv.number or "sans numéro", l, outlays[id(l)]))
    if proved_outlays:
        res.info.append(f"Débours hors du chiffre d'affaires, avancé{'s' if len(proved_outlays) > 1 else ''} au nom et pour le compte du client : {_listed([f'{n}, {_eur(l.amount_ht)}, payé par {_cite(paid)}' for n, l, paid in proved_outlays])}.")
    if asked_outlays:
        res.flags.append((f"{asked_outlays[0][0]} : ligne « {asked_outlays[0][1].label} » ({_eur(asked_outlays[0][1].amount_ht)}) comptée" if len(asked_outlays) == 1 else
                          f"{len(asked_outlays)} lignes de débours comptées : {_listed([f'{n} ({_eur(l.amount_ht)})' for n, l, _ in asked_outlays])}") + ". Une somme avancée au nom et pour le compte du client n'est pas du chiffre d'affaires : à vérifier.")
    # the URSSAF pays for the families of a tutor, one half or all of it, and several of them at once: what it sent counts, up to what they still owe
    from_urssaf = [l for l in bank_lines if "urssaf" in l.text and l.amount > 0 and l.date[:4] == str(year)]
    advances = [l for l in from_urssaf if aside.get(id(l)) == "label?" and id(l) not in matched_bank_ids and not _TO_A_PERSON.search(l.text) and not _BACK.search(l.text)]
    pays = any(id(l) in matched_bank_ids or re.search(r"\b(?:sap|cesu|avance immediate)\b", l.text) for l in from_urssaf)
    families = {id(d.invoice): _day(d.invoice.date) for d in invoices if _CIVIL.match(_fold(d.invoice.client.strip()))}
    owed = sum(due - got for _, i, due, got in short if id(i) in families and abs(due - 2 * got) < 1) + sum(_expected_ttc(i) for i in unpaid if pays and id(i) in families and not i.is_credit_note)
    if advances and families and sum(l.amount for l in advances) < owed + 1 and min(families.values()) <= min(l.day for l in advances):
        aside.update({id(l): "" for l in advances})
        of_this_trade.update(id(l) for l in advances)
    short_at = len(res.flags)
    if unsettled_notes:
        what = [f"{n.number or 'sans numéro'} ({_eur(n.total_ht)} HT) sur {i.number or 'facture sans numéro'} payée le {_fr_date(paid_by[id(i)][0][-1].date)}, {unclear[id(n)]}" for n, i in unsettled_notes]
        more = "s" if len(what) > 1 else ""
        res.flags.append(f"Avoir{more} déduit{more} du paiement d'une autre facture : {_listed(what)}. Ici, c'est la case de la facture payée qui baisse. Si l'avoir annule une opération de l'autre case "
                         f"({code('BIC_VENTES')} ou {code(place.services or place.fallback)}), c'est elle qui baisse de ce montant, et la facture compte en entier : à vérifier.")
    if given_back_later:
        res.flags.append(f"Avoir remboursé après {year}, non déduit : {_listed(given_back_later)}. Si la vente a été encaissée en {year}, l'Urssaf demande de rectifier la période de la vente, donc {year} ; "
                         "la règle générale de l'impôt retient l'année où l'argent est rendu. Aucun texte ne le dit pour ces cases : à vérifier.")
    if earlier or any(r.inferred_date for r in res.receipts):
        res.flags.append("Aucun relevé bancaire : encaissement supposé à la date de facture. Une facture impayée, un devis ou une facture payée une autre année serait compté à tort"
                         + (f", et {_listed(earlier)} manque{'nt' if len(earlier) > 1 else ''} si le client l'a payée en {year}" if earlier else "") + " : ajoutez vos relevés, à vérifier.")
    res.flags.extend(_doubts_without_statement(supposed))
    if too_soon:
        res.flags.append(f"Paiement daté bien avant la facture : {_listed(too_soon)}. Une date a peut-être été mal lue, et c'est elle qui donne l'année : à vérifier.")
    charged = [d.invoice for d in invoices if d.invoice.vat_rate]
    bare = [d.invoice for d in invoices if charged and not d.invoice.vat_rate and d.invoice.date > min(i.date for i in charged)]
    if len(bare) < len(charged) and bare:
        res.flags.append(f"Facture{'s' if len(bare) > 1 else ''} sans TVA parmi celles qui en ont : {_listed([f'{i.number} ({_eur(i.total_ht)})' for i in bare])}. "
                         "Normal pour un client à l'étranger ; sinon un total TTC a été lu comme un HT et la case est trop haute : à vérifier.")
    if odd:
        res.flags.append(f"HT, TVA et TTC qui ne concordent pas : {_listed(odd)} : à vérifier.")
    if rates:
        res.info.append(f"TVA retirée ({', '.join(_percent(r) for r in sorted(rates))}) : les montants HT sont retenus.")
    if commissions:
        res.info.append(f"{_plural(len({id(i) for i, *_ in commissions}), 'facture')} payée{'s' if len({id(i) for i, *_ in commissions}) > 1 else ''} moins la commission de {_listed(list(dict.fromkeys(b.issuer.name for _, b, _ in commissions)))}, {_eur(sum(_expected_ttc(b.invoice) for _, b, _ in commissions))} "
                        f"d'après ses factures : {_listed(list(dict.fromkeys(i.number or 'sans numéro' for i, *_ in commissions)), 12)}. Le chiffre d'affaires se compte avant commission : montant entier retenu.")
    names = lambda inv, *texts: _number_in(inv)(Movement("", "", 0.0, text=" | ".join(map(_fold, texts))))          # the bill names the invoice, or the transfer the bill
    written = [(i, b.issuer.name, b.invoice) for i, b, l in offsets if names(i, *(x.label for x in b.invoice.lines)) or names(b.invoice, l.label)]
    for who in dict.fromkeys(name for _, name, _ in written):
        its = {id(i): i for i, name, _ in written if name == who}.values()
        theirs = [b for _, name, b in written if name == who]
        res.info.append(f"{who} a retiré de {'ses paiements' if len(its) > 1 else 'son paiement'} {_listed([b.number or 'une facture sans numéro' for b in theirs], 12)}, {_eur(sum(map(_expected_ttc, theirs)))}, comme l'écrivent les papiers. "
                        f"{'Comptées' if len(its) > 1 else 'Comptée'} en entier : {_listed([i.number or 'sans numéro' for i in its], 12)}.")
    offsets = [(i, b, l) for i, b, l in offsets if not any(b.invoice is x for *_, x in written)]
    for inv in list({id(i): i for i, *_ in offsets}.values()):
        its = [b for i, b, _ in offsets if i is inv]
        res.flags.append(f"{inv.number or 'Facture sans numéro'} : {its[0].issuer.name} a retiré de son paiement {'ses propres factures' if len(its) > 1 else 'sa propre facture'} {_listed([b.invoice.number or 'sans numéro' for b in its])} "
                         f"({_eur(sum(_expected_ttc(b.invoice) for b in its))}). {_eur(inv.total_ht)} HT comptés en entier : à vérifier.")
    if in_parts:
        res.info.append(f"{_plural(len(in_parts), 'facture')} payée{'s' if len(in_parts) > 1 else ''} en plusieurs fois : {_listed(in_parts)}. Seuls les montants reçus en {year} sont comptés.")
    if guessed:
        res.flags.append((f"{len(guessed)} factures rapprochées" if len(guessed) > 1 else "1 facture rapprochée") + f" d'un crédit du même montant, sans numéro ni nom {'complet ' if in_part else ''}du client dans le libellé : "
                         f"{_listed(guessed)} : à confirmer.")
    if advanced:
        res.flags.append(f"{_eur(sum(l.amount for l in advanced.values()))} versés par l'Urssaf, comptés comme la seconde moitié de vos factures : {_listed([_cite(l) for l in advanced.values()])}. "
                         "Si ce n'est pas l'avance immédiate de ces clients, ils ne comptent pas : à confirmer.")
    if cheques:
        res.info.append(f"{_plural(len(cheques), 'facture')} rapprochée{'s' if len(cheques) > 1 else ''} {"d'un ou plusieurs chèques" if any(' + « ' in c for c in cheques) else "d'un chèque"}{" ou d'un dépôt d'espèces" if cash_named else ''} de ce montant, sans autre facture de ce prix en attente : {_listed(cheques)}.")
    billed_fee = {id(f[0]): next((l.label for l in f[0].lines if SERVICE_FEE.search(_fold(l.label)) and (_platform(l.label) or "service" in _fold(l.label)) and abs(l.amount_ht - (f[3] - _without_vat(f[0], abs(f[1].amount)))) < 1), "") for f in fees}
    for inv, line, fee, *_ in [f for f in fees if billed_fee[id(f[0])]]:
        res.flags.append(f"{inv.number} : la ligne « {billed_fee[id(inv)]} » est égale aux {_eur(fee)} que garde la plateforme. Si elle facture elle-même ces frais au client, ils ne comptent pas : "
                         f"{_eur(_without_vat(inv, abs(line.amount)))} au lieu de {_eur(abs(inv.total_ht))} : à vérifier.")
    sure = [f for f in fees if f[5] in ("number", "rate") and id(f[0]) not in by_fee and not {_fold(n) for n in f[4]} & set(_words(f[0].client)) and _is_commission(f[3], f[3] - f[2], USUAL_FEE)]
    for told, some in ((res.info, sure), (res.flags, [f for f in fees if f not in sure])):
        loose = [f[0].number for f in some if f[5] == "platform"]
        what = [f"{inv.number} : versement {' + '.join(names)} de {_eur(line.amount)} le {_fr_date(line.date)}, {_eur(fee)} de commission" for inv, line, fee, _, names, _ in some]
        if some:
            told.append((what[0] if len(some) == 1 else f"{len(some)} factures payées par {', '.join(sorted({n for f in some for n in f[4]}))}, {_eur(sum(f[2] for f in some))} de commission au total")
                        + f". Le chiffre d'affaires se déclare avant commission : {'montant facturé retenu (' + _eur(some[0][3]) + ' HT)' if len(some) == 1 else 'montants facturés retenus'}"
                        + (f". Rapprochement fait sur le montant, sans numéro dans le libellé, pour {_listed(loose)} : à confirmer." if loose else "." if told is res.info else " : à vérifier."))
    _say_periods(res, periods_sold)
    noted = [i for i in _like_credit_notes([d.invoice for d in invoices if not d.invoice.is_credit_note]) if id(i) not in paid_by]
    if noted:
        res.flags.append(f"{_listed([f'{i.number} ({_eur(i.total_ht)} HT)' for i in noted])} : lu{'s' if len(noted) > 1 else ''} comme facture, mais le numéro ou le libellé est celui d'un avoir. "
                         "Un avoir se déduit du chiffre d'affaires : à vérifier.")
        unpaid = [i for i in unpaid if i not in noted]
    by_id, alike = {id(d.invoice): d for d in invoices}, _same_price([d.invoice for d in invoices])
    priced = lambda i: (round(_expected_ttc(i), 2), _who(i.client))
    ties = {priced(d.invoice): l for d in invoices for l in paid_by.get(id(d.invoice), ([], ""))[0] if l.only_tie and l.date[:4] == str(year)}
    swaps, swapped = [], set()                                    # [(the invoice paid, the other one, the payment, by how much the turnover changes)], told once
    last_year = [d.invoice for d in invoices if id(d.invoice) not in paid_by and not d.invoice.is_credit_note and d.invoice.date[:4] < str(year)] if have_bank else []
    this_year = {id(i) for i in unpaid}
    for i in unpaid[:] + last_year:               # one payment, and two invoices that it may settle, in two boxes or with two VAT rates; or that two files hold, and nothing else
        both = ties.pop(priced(i), None) if id(i) in this_year and not i.is_credit_note else None
        if both:
            unpaid.remove(i)
            res.flags.append(f"{_cite(both)} : dans deux relevés, compté une fois, et la facture {i.number or 'sans numéro'}, même client et même montant, reste sans encaissement. "
                             f"Si ce sont deux paiements sur deux comptes, il manque {_eur(i.total_ht)} : à vérifier.")
            continue
        put_in = lambda x, l: place.nature(by_id[id(x)], l.date)[0]
        same = [(o, paid_by[id(o)][0][0]) for o in alike.get(id(i), ()) if paid_by.get(id(o), ([], ""))[1] in ("amount", "rate", "platform", "guess")]
        same = [(o, l) for o, l in same if l.date[:4] == str(year) and (id(i) in this_year or l.day - _day(i.date) <= 120)]      # what was billed long before was paid last year
        o, l = max((x for x in same if abs(x[0].total_ht - i.total_ht) >= 1 and id(x[0]) not in swapped and _tells(*x) <= _tells(i, x[1])), key=lambda x: x[0].date, default=(None, None))
        in_time = o and zip(sorted(_day(x.date) for x in [i, *(x for x, _ in same if x is not o)]), sorted(p.day for _, p in same))      # each payment still comes after an invoice
        if o and all(billed <= paid_on for billed, paid_on in in_time) and set(put_in(o, l)) == set(put_in(i, l)):
            swaps.append((o, i, l, i.total_ht - o.total_ht))
            swapped.add(id(o))
            continue
        for o, l in same:
            here, there = put_in(o, l), put_in(i, l)
            if set(here) != set(there) and not _tells(o, l):
                res.flags.append(f"{o.number or 'sans numéro'} et {i.number or 'sans numéro'}, même client et même montant : un seul paiement trouvé, {_cite(l)}, compté pour {o.number or 'la première'} en {named_code(here)}. "
                                 f"S'il règle {i.number or 'la seconde'}, {_eur(sum(here.values()))} passent en {named_code(there)} : à vérifier.")
                break
    if swaps:
        name, by = lambda i: i.number or "sans numéro", [x[3] for x in swaps]
        how = "baisse" if max(by) < 0 else "monte" if min(by) > 0 else "change"
        res.flags.append(f"Même client et même montant TTC, mais pas le même HT, et un seul paiement trouvé : {_listed([f'{name(o)} et {name(i)}, {_cite(l)}, compté pour {name(o)}, {_eur(o.total_ht)} HT' for o, i, l, _ in swaps])}. "
                         f"S'il règle l'autre facture, le montant à déclarer {how} de {_eur(sum(map(abs, by)))}{' au plus' if len(by) > 1 else ''} : à vérifier.")
    by_price = lambda i: paid_by[id(i)][0][0] if paid_by.get(id(i), ([], ""))[1] in ("amount", "rate", "platform", "guess") else None
    for o, i in ((d.invoice, i) for d in invoices for i in alike.get(id(d.invoice), ())):      # one of the two was paid this year and the other in another year: which one?
        l, r = by_price(o), by_price(i)
        if l and r and l.date[:4] == str(year) != r.date[:4] and max(o.date, i.date) <= min(l.date, r.date) and not _tells(o, l) and not _tells(i, r):
            here, there = place.nature(by_id[id(o)], l.date)[0], place.nature(by_id[id(i)], l.date)[0]
            if set(here) != set(there):
                res.flags.append(f"{' et '.join(sorted((o.number or 'sans numéro', i.number or 'sans numéro')))}, même client et même montant, payées en {' et '.join(sorted((l.date[:4], r.date[:4])))} : {_cite(l)}, compté pour {o.number or 'la première'} en {named_code(here)}. "
                                 f"S'il règle {i.number or 'la seconde'}, {_eur(sum(here.values()))} passent en {named_code(there)} : à vérifier.")
                break

    # 1b. what the documents prove was given back this year
    lowered, twice_paid, falls, given_ht = [], [], defaultdict(float), defaultdict(float)
    for l, inv, again in _proved_refunds(bank_lines, [d.invoice for d in invoices], paid_by, claims, aside, matched_bank_ids, me, year):
        if again:
            twice_paid.append(f"{inv.number}, {_cite(again)}, rendu : {_cite(l)}")
            res.set_aside([again], f"{inv.number} : second paiement du {_fr_date(again.date)} « {again.label} » {_eur(again.amount)}, rendu le {_fr_date(l.date)}", f"facture {inv.number} payée deux fois, rendu le {_fr_date(l.date)}")
            continue
        worth, counted_for, bill = _without_vat(inv, -l.amount), *in_boxes[id(inv)]
        its = next(({c: a} for c, a in counted_for.items() if abs(a - worth) < 1), counted_for)            # the goods were sent back, not the labour
        given_ht[id(inv)] += worth
        lowered.append(f"{_cite(l)[:-1]}, facture {inv.number})")
        for c, a in its.items():
            falls[c] += worth * a / sum(its.values())
            res.receipts.append(Receipt(l.date, -worth * a / sum(its.values()), c, f"remboursement {inv.number} · virement {l.date}", False, [bill, _bank_proof(docs, l)]))
    if twice_paid:
        res.flags.append(f"Facture payée deux fois, un seul paiement compté : {_listed(twice_paid)} : à vérifier.")

    returned = [(c, l) for c, l in _given_back(bank_lines, [d.invoice for d in invoices], aside, matched_bank_ids, me, bills) if c.date[:4] == str(year)]
    for c, l in returned:
        matched_bank_ids |= {id(c), id(l)}
        res.set_aside([c], f"Relevé du {_fr_date(c.date)} « {c.label} » {_eur(c.amount)} : sans facture, rendu le {_fr_date(l.date)}, « {l.label} »", f"sans facture, rendu le {_fr_date(l.date)} : à vérifier")
    if returned:
        res.flags.append(f"Reçu sans facture, puis rendu à la même personne, non compté : {_listed([f'{_cite(c)}, rendu : {_cite(l)}' for c, l in returned])}. "
                         f"Si {'le second mouvement est un achat, le premier compte' if len(returned) == 1 else 'les seconds mouvements sont des achats, les premiers comptent'} : à vérifier.")

    for c, p in _wages_in_advance([l for l in bank_lines if l.amount > 0 and id(l) not in matched_bank_ids and not aside[id(l)] and l.date[:4] == str(year)], bank_lines, me):
        matched_bank_ids.add(id(c))
        why = f"avance sur salaire : la paie du {_fr_date(p.date)} est plus basse de ce montant"
        res.set_aside([c], f"Relevé du {_fr_date(c.date)} « {c.label} » {_eur(c.amount)} : {why}", why)
        res.info.append(f"{_cite(c)}, sans facture, non compté : la paie du {_fr_date(p.date)}, du même payeur, est plus basse que les autres d'exactement ce montant. C'est une avance sur salaire.")

    # 2. bank credits not explained by an invoice
    vat = {d.invoice.vat_rate for d in invoices}
    one_rate = vat.pop() if len(vat) == 1 and all(_adds_up(d.invoice) for d in invoices) else 0.0      # so has a payment whose invoice is not in the pile
    net_payouts, loose, relatives, oneself, doubtful, allowances, hired, other_years, uninvoiced = [], [], [], [], [], [], [], defaultdict(list), []
    pays_a_person = _pays_a_person(invoices, _majority_activity(own_docs) or activity or "",
                                   [l for l in bank_lines if aside.get(id(l)) == "label?" and l.date[:4] == str(year) and id(l) not in matched_bank_ids])
    kept, fee_bills = _fees_billed([l for l in bank_lines if l.amount > 0 and id(l) not in matched_bank_ids and not aside[id(l)] and l.date[:4] == str(year)],
                                   [d for d in bills if d.invoice and id(d.invoice) not in bills_paid and is_iso_day(d.invoice.date) and d.invoice.total_ht > 0 and not d.invoice.is_credit_note],
                                   [(l, fee / len(its)) for inv, _, fee, *_ in fees for its in [[l for l in paid_by[id(inv)][0] if l.date[:4] == str(year)]] for l in its] + [(l, None) for p in periods_sold for l in p.lines], [l for l in bank_lines if l.amount < 0])
    of_this_trade |= set(kept) | granted
    given_back = {id(l): p for l, p in _purchases_given_back(bank_lines, in_pile) if id(l) not in matched_bank_ids and l.date[:4] == str(year)}
    if given_back:
        its = [l for l in bank_lines if id(l) in given_back]
        res.info.append(f"{_plural(len(its), 'remboursement')} d'achats, non compté{'s' if len(its) > 1 else ''} : {_listed([f'{_cite(l)}, après « {given_back[id(l)].label} »' for l in its])}.")
    bills_paid |= {id(d.invoice) for d, _ in fee_bills}
    for l in bank_lines:
        if id(l) in matched_bank_ids or l.amount <= 0:
            continue
        why = aside[id(l)]
        if l.date[:4] != str(year):
            if not why:
                other_years[l.date[:4]].append(l)
                cash.append((l, None))
            continue
        if id(l) in given_back:
            res.set_aside([l], f"Relevé du {_fr_date(l.date)} « {l.label} » {_eur(l.amount)} : remboursement d'un achat, payé le {_fr_date(given_back[id(l)].date)}", "remboursement d'un achat")
            continue
        if why.startswith("label") or not why and _CARE.search(l.text) and pays_a_person(l.text):
            sure = why == "label" or pays_a_person(l.text)
            res.set_aside([l], f"Relevé du {_fr_date(l.date)} « {l.label} » {_eur(l.amount)} : hors chiffre d'affaires (personnel, remboursement, épargne ou organisme)",
                          "location sur une plateforme, d'après le libellé" if l in let else _label_says(l.text, sure))
            if why != "label":
                (allowances if sure and id(l) not in not_sales else doubtful).append(l)
            elif _PAID.search(l.text) and in_pile(l.text):
                hired.append(l)
            continue
        paid_ttc, l = l, replace(l, amount=round((l.amount + kept.get(id(l), 0)) / (1 + one_rate / 100), 2))
        if why:
            (oneself if why == "own" else relatives).append(paid_ttc)
            what, to_do = ("virement à votre propre nom, considéré comme personnel", "confirmer") if why == "own" else ("virement qui porte votre nom, non compté", "vérifier")
            res.set_aside([paid_ttc], f"Relevé du {_fr_date(l.date)} « {l.label} » {_eur(paid_ttc.amount)} : {what}. À {to_do}.", f"{what} : à {to_do}")
            continue
        by = _platform(paid_ttc.text)
        uninvoiced.append((paid_ttc, l, by if by and not from_client(paid_ttc) and (_platform(wording.payer(l.text)[0]) or wording.says(l.text, l.amount) not in ("always", "private")) else ""))
    lines = [l.category for d in invoices for l in d.invoice.lines]
    goods = place.mixed or place.one == "BIC_VENTES" or "BIC_VENTES" in lines or not {"BNC", "BIC_SERVICES"} & set(lines)
    who_pays = _who_pays(me, invoices, paid_by, [d for d in bills if d.invoice], does, work, wording, goods, year, in_pile,
                         [l for l, *_ in uninvoiced], [(l, aside[id(l)] == "label") for l in bank_lines if (aside.get(id(l)) or "").startswith("label") and _PAID.search(l.text)]) if uninvoiced else None
    second_hand = not invoices and all(_SECOND_HAND.match(by) for _, _, by in uninvoiced) or goods and vocabulary.sold_second_hand((*map(_fold, does), *map(_fold, {x.label for d in invoices for x in d.invoice.lines})), work, sells or "BIC_VENTES" in lines)
    pots = _own_pot([l for l, *_ in uninvoiced], len(invoices))
    uninvoiced = [(l, ht, "" if id(l) in pots else by) for l, ht, by in uninvoiced]
    # clothes sold by somebody who sells no goods, unless the label names their work; who makes or repairs things is asked
    makes = re.search(_MAKERS, trades)
    says_work = lambda l: (wording.says(l.text, l.amount) == "work" or INVOICE_NAMED.search(l.text) or in_pile(l.text) or re.search(rf"\b(?:{_PAYS_FOR_WORK})\b", l.text) or {_one(w) for w in _words(l.text)} & (work | _ANY_WORK) or wording.trade.found(l.text) or _AN_ORDER.search(l.text) or place.one == "BIC_VENTES" and re.search(r"\bachats?\b", l.text) or _CRAFTS.search(trades) and _ON_A_SITE.search(l.text)
        or not trades and any(not _OF_A_DEED.search(w) for w in their_trade.found(wording.payer(l.text)[1] or l.text) + vocabulary.of_category("").found(wording.payer(l.text)[1] or l.text)))
    old_things = lambda l: 3 if {_one(w) for w in _words(l.text)} & _work_on_things(trades, work | ({_one(w) for w in wording.trade.found(l.text)} if makes else set())) else 1 if makes else 0
    reads = {id(ht): 3 if id(l) in of_this_trade else 1 if id(l) in pots else who_pays(l) if not by else old_things(l) if _SECOND_HAND.match(by) and not second_hand else 3 for l, ht, by in uninvoiced}
    # A month that nobody downloaded, and a declaration that is reached with the invoices left open: they were paid that month. First without any credit that has no invoice.
    unread = []

    def paid_unread(platforms: list) -> None:
        def in_boxes_of(some: list) -> dict:
            sums = Counter()
            for i, day in some:
                sums.update(place.nature(by_id[id(i)], day)[0])
            return {c: round(a) for c, a in sums.items()}
        still = [i for i in unpaid + last_year if not i.is_credit_note and id(i) not in foreign and not any(i is u for u, _ in unread)]
        for i, day in _paid_unread(still, missing, recap, _declared_periods(docs, year), res.receipts + platforms, in_boxes_of) if missing and recap else ():
            d, per_cat = by_id[id(i)], defaultdict(float)
            for l in i.lines or [InvoiceLine("", i.total_ht)]:
                per_cat[place.line(d, l, l.amount_ht, day)] += l.amount_ht
            res.receipts.extend(Receipt(day, a, c, f"facture {i.number} · relevé absent", proof=[{"file": _file_name(d), "text": f"Facture n° {i.number.strip() or '?'} · {_fr_date(i.date)} · {_billed(i)}"}]) for c, a in per_cat.items() if abs(a) >= 0.005)
            unread.append((i, day))

    platforms = [Receipt(ht.date, ht.amount, "", "") for _, ht, by in uninvoiced if by and reads[id(ht)]]
    paid_unread(platforms)
    declared = _declared_with([ht for _, ht, by in uninvoiced if not by or not reads[id(ht)]], doubtful + relatives, reads, res.receipts + platforms, recap, _declared_periods(docs, year), _fold(" ".join(d.invoice.number for d in invoices))) if recap else {}
    if proved := [l for l in doubtful + relatives if declared.get(id(l))]:
        for l in proved:
            res.take_back(l)
            uninvoiced.append((l, replace(l), ""))
            reads[id(uninvoiced[-1][1])] = 3
        doubtful, relatives = ([l for l in ls if not declared.get(id(l))] for ls in (doubtful, relatives))
    declared = declared if invoices else {}
    # the text counts a grant whether the user declared it or not
    not_declared = {id(ht) for l, ht, _ in uninvoiced if id(l) in granted and declared.get(id(ht)) is False}
    declared = {k: v for k, v in declared.items() if k not in not_declared}
    private, undeclared, unlikely, settled, placed = [], [], [], set(), {}
    still_due = {round(100 * _expected_ttc(i)) for i in unpaid}
    personal = {id(l) for l in doubtful if not_sales.get(id(l), _A_VEHICLE) != _A_VEHICLE and _cents(l) not in still_due}
    declared = {k: v for k, v in declared.items() if k not in personal}          # their labels say what they are, better than a declaration
    for l in doubtful + relatives:               # what may pay for work is still asked about
        if id(l) in declared:
            (undeclared if id(l) in not_sales else unlikely if in_pile(l.text) or VOUCHERS.search(l.text) or re.search(rf"\b(?:{_PAYS_FOR_WORK})\b", l.text) else undeclared).append(l)
    doubtful, relatives = ([l for l in ls if id(l) not in declared] for ls in (doubtful, relatives))
    sure = {(l.date, l.label) for l in undeclared}
    for a in res.aside:                          # nothing is left to check about them
        if (a["date"], a["label"]) in sure:
            a["why"] = a["why"].removesuffix(" : à vérifier")
    # « VIR SARL MORVAN RACHAT PARTS » 68 000 €, in a year of 9 000: one credit worth more than everything else is asked, unless its wording says what was done for it
    rest = sum(r.amount_ht for r in res.receipts) + sum(ht.amount for _, ht, _ in uninvoiced if reads[id(ht)] > 1)
    others = len(res.receipts) + sum(reads[id(ht)] > 1 for _, ht, _ in uninvoiced) - 1
    for l, ht, by in uninvoiced:
        if reads[id(ht)] > 1 and not by and id(l) not in granted and others > 2 and ht.amount >= A_FORTUNE and ht.amount >= rest - ht.amount and not says_work(l):
            reads[id(ht)] = 1
    place.weigh([ht for _, ht, _ in uninvoiced if declared.get(id(ht), reads[id(ht)] > 1)])
    for l, ht, by in uninvoiced:
        if declared.get(id(ht), reads[id(ht)] > 1):
            res.receipts.append(Receipt(l.date, ht.amount, place.credit(l.text, ht.amount, l.date, unpaid), f"relevé {l.date} « {l.label} »" + (f" · TVA {_percent(one_rate)} retirée" if one_rate else ""), proof=[_bank_proof(docs, l)]))
            (net_payouts if by and (by != "Vinted" or id(l) in from_export) else loose).append(l)          # Vinted is paid by the buyer: nothing is missing
            cash.append((l, None))
            placed[id(l)] = res.receipts[-1].category
            settled |= {id(l)} if id(ht) in declared or id(l) in granted else set()
            continue
        proved = id(ht) in declared
        why = "sans facture, vos déclarations Urssaf sont atteintes sans lui" if proved else "sans facture, rien n'y montre une vente ou une prestation : à vérifier"
        res.set_aside([l], f"Relevé du {_fr_date(l.date)} « {l.label} » {_eur(l.amount)} : {why}", why)
        (private if not proved else undeclared if reads[id(ht)] < 2 else unlikely).append(l)
        aside[id(l)] = "private"

    deposits = {id(l) for l in bank_lines if l.amount < 0 and _LEFT.search(l.text)} if not any(_LEFT.search(l.text) for l, _ in cash) else set()      # none was counted: none is taken off a sale
    counted_ids = {id(c) for c, _ in cash}
    in_goods = {"BIC_VENTES"} if "BIC_VENTES" in placed.values() or not vocabulary.makes_goods(tuple(map(_fold, does))) else {"BIC_SERVICES"}      # a maker whose sales were placed among the work of a craft
    for l, paid, inv in _refunds_of_sales([l for l in bank_lines if l.amount < 0 and l.date[:4] == str(year) and id(l) not in matched_bank_ids | deposits], [(c, i) for c, i in cash if c.amount > 0 and c.date[:4] == str(year)], work, me, place.works_on,
                                          lambda t: [w for w in (their_trade or (vocabulary.of_category("BIC_VENTES") if _A_SALE_UNDONE.search(t) else their_trade)).found(t) if w not in _ACCOUNT] + [w for w in _words(t) if place.names.get(_one(w)) == {True}],
                                          [l.text for l in bank_lines if (id(l) not in counted_ids if l.amount > 0 else not REFUND.search(l.text) and not _COMES_BACK.search(l.text))] + [d.issuer.name for d in bills], lambda c: placed.get(id(c)) in in_goods):
        matched_bank_ids.add(id(l))
        worth, its = (_without_vat(inv, -l.amount), in_boxes[id(inv)][0]) if inv else (round(-l.amount / (1 + one_rate / 100), 2), {placed[id(paid)]: 1})
        for c, a in its.items():
            res.receipts.append(Receipt(l.date, -worth * a / sum(its.values()), c, f"remboursement · virement {l.date}", False, [_bank_proof(docs, l)]))
        if _NOT_DUE.search(l.text):
            res.info.append(f"{_cite(l)} : repris par un organisme qui vous paie, déduit des recettes.")
            continue
        lowered.append(_cite(l))
        for c, a in its.items():
            falls[c] += worth * a / sum(its.values())
    if lowered:
        res.flags.append(f"Rendu à un client, déduit : {_listed(lowered)}. Le montant à déclarer baisse de {_eur(sum(falls.values()))}{' en ' + named_code(falls) if len({r.category for r in res.receipts}) > 1 else ''}. "
                         "Si ce n'est pas un remboursement, il ne baisse pas : à vérifier.")
    between_people = _between_people(me, wording, goods, private, {w for d in invoices for w in _words(d.invoice.client) if len(w) > 3} - COMPANY_WORDS)
    vinted = {id(l) for l, ht, by in uninvoiced if by and not reads[id(ht)]}
    undeclared += [l for l in unlikely if between_people(l, declared=True)]
    household = [l for l in private + doubtful + relatives if id(l) in vinted | personal or between_people(l)]
    if not wording.known and not invoices and not loose + net_payouts:            # nobody says what the user does, and nothing but a rent comes in: it may be their living
        household = [l for l in household if not _RENT.search(l.text)]
    told, sure = {id(l) for l in undeclared + household}, {(l.date, l.label) for l in household}
    private, doubtful, unlikely, relatives = ([l for l in ls if id(l) not in told] for ls in (private, doubtful, unlikely, relatives))
    for a in res.aside:
        if (a["date"], a["label"]) in sure:
            a["why"] = "argent personnel, d'après le libellé"
    clients = {c: set(_words(c)) for c in {d.invoice.client for d in invoices}} if unused or purchases else {}
    billed, ours = Counter(), {re.sub(r"\d+", "0", _fold(d.invoice.number)) for d in invoices}
    for d in bills:
        billed[d.issuer.name] += _expected_ttc(d.invoice) if d.invoice else 0
    buyers = {frozenset(_words(d.invoice.client)): d.invoice.client for d in bills if d.invoice and _words(d.invoice.client)}      # no invoice, no name on the statements: the bills are all made out to one person
    is_bought = lambda d: _is_a_purchase(d, me or list(buyers.values()) * (len(buyers) == 1), clients, loose + private + unlikely, billed, bills_paid)
    received = [d for d in purchases if re.sub(r"\d+", "0", _fold(d.invoice.number)) in ours or not is_bought(d)]      # numbered like the user's own: the names may be the wrong way round
    if received:
        res.flags.insert(received_at, f"{_plural(len(received), 'facture')} à votre nom, reçue{'s' if len(received) > 1 else ''} d'un autre émetteur, donc {'des achats' if len(received) > 1 else 'un achat'} : {cited(received)}, "
                         f"non comptée{'s' if len(received) > 1 else ''}. Si c'est une de vos ventes, elle manque : à vérifier.")
    sorted_out = [(is_bought(d), s) for d, s in unused]
    bought = [s["file"] for purchase, s in sorted_out if purchase] + [_file_name(d) for d in purchases if not any(d is r for r in received)]
    unused = [s for purchase, s in sorted_out if not purchase]
    if bought:
        res.info.append(f"{_plural(len(bought), 'achat')} hors du chiffre d'affaires, émis par quelqu'un d'autre que vous : {_listed(sorted(bought), 6)}.")
    if unused:
        res.flags.insert(unused_at, f"{_plural(len(unused), 'document')} non pris en compte : "
                         + ", ".join(f"{s['file']} ({s['kind'].lower()})" for s in unused[:6]) + ("…" if len(unused) > 6 else "")
                         + ". Si c'est une facture, un relevé ou un document URSSAF, le fichier n'a pas été lu correctement : à vérifier.")

    # 2b. what the documents leave open, one sentence per subject
    total = lambda ls: sum(l.amount for l in ls)
    s = lambda ls: "s" if len(ls) > 1 else ""

    def labels(ls, months=True) -> str:
        """Each label once, and with `months`, « PAIE MARS » and « PAIE AVRIL » together: its date and amount, or how many times it came back."""
        same, many = defaultdict(list), len({l.label for l in ls}) > 5              # six labels of one payer would hide the next one
        payer = lambda l: frozenset(_words(l.label)) - _PERIOD - _SOLD
        for l in sorted(ls, key=lambda l: (-l.amount, l.date)):
            same[re.sub(rf"\b{_MONTH}|\d+", "#", _fold(l.label)) if months else many and payer(l) or l.label].append(l)
        said = []
        for some in same.values():
            more = " et semblables" if len({l.label for l in some}) > 1 else ""
            said.append(_cite(some[0]) if len(some) == 1 else f"« {min(some, key=lambda l: l.date).label if more else some[0].label} »{more} ({len(some)} fois, {_eur(total(some))})")
        return _listed(said)

    def vat_in(ls) -> str:
        """A payment holds the VAT: taken out when every invoice has the same rate, a question when they differ."""
        if one_rate:
            return f" TVA à {_percent(one_rate)} retirée, comme sur vos factures : {_eur(total(ls) / (1 + one_rate / 100))} retenus (un client facturé sans TVA compte en entier)."
        return f" Avec la TVA à {_percent(max(vat))}, cela ferait {_eur(total(ls) / (1 + max(vat) / 100))} HT : à vérifier." if max(vat, default=0) else ""

    # the same credit on two accounts: two invoices or two numbers explain the two payments, or one sentence says what it changes if it is one
    counted_ids = {id(l) for l, _ in cash if l.date[:4] == str(year)}
    twice = [l for l in bank_lines if l.other and {id(l), id(l.other)} <= counted_ids and not {id(l), id(l.other)} <= matched_bank_ids | settled and _alike(l, l.other)[1] >= 0]
    if twice:
        files = _listed([f"« {n} »" for n in sorted({_file_name(docs[x.doc]) for l in twice for x in (l, l.other)})])
        res.flags.append(f"{_plural(len(twice), 'crédit')} présent{s(twice)} dans des relevés qui semblent venir de comptes différents ({files}), compté{s(twice)} dans chacun : "
                         f"{_listed([' et '.join(dict.fromkeys((_cite(l.other), _cite(l)))) for l in twice])}. Si c'est le même argent, il y a {_eur(total(twice) / (1 + one_rate / 100))} de trop : à vérifier.")
    told_twice = {id(x) for l in twice for x in (l, l.other)}
    ask = [l for l in ask if id(l) not in matched_bank_ids and l.date[:4] == str(year) and not aside[id(l)] and id(l) not in told_twice | settled]
    if ask:
        res.flags.append(f"{_listed([_cite(l) for l in ask])} : compté{s(ask)}, mais la même somme est sortie d'un autre relevé. Si c'est un virement entre vos comptes, il ne compte pas : à vérifier.")
    # « VIR VERS LIVRET A », and the same amount on another account within two days: savings, unless an invoice has this amount
    everyday = {f[0].doc for f in per_file if any(l.amount < 0 and MONEY_OUT.search(l.text) for l in f)}          # an account with a card or direct debits is no « livret »
    saved = lambda c, l: (0 <= c.day - l.day <= 2 and (OWN_MONEY.search(l.text) or _from_oneself(l.text, me) == "own") and not any(abs(_expected_ttc(d.invoice) - c.amount) < TOL for d in invoices)
                          and not (c.doc in everyday and re.search(r"\b(?:livret|ldds?|pel|cel|lep|epargne)\b", l.text)))
    moved += [c for c, l in left if saved(c, l)]
    left = [(c, l) for c, l in left if c.date[:4] == str(year) and not saved(c, l)]
    if left:
        out = [c for c, _ in left]
        who_paid = "les a payés" if len(out) > 1 else "l'a payé"
        res.flags.append(f"{_plural(len(out), 'crédit')} sans nom non compté{s(out)}, car la même somme est sortie d'un autre relevé : {_listed([f'{_cite(c)} après « {l.label} »' for c, l in left])}. "
                         f"Si un client {who_paid}, {_eur(total(out) / (1 + one_rate / 100))} manquent : à vérifier.")
    if once:
        out = [l for l, _ in once if l.date[:4] == str(year)] or [l for l, _ in once]
        names = _listed([f"« {n} »" for n in sorted({_file_name(docs[x.doc]) for x in (y for pair in once for y in pair)})])
        res.flags.append(f"{_plural(len(out), 'crédit')} présent{s(out)} dans deux relevés dont les autres mouvements diffèrent ({names}), compté{s(out)} une fois : "
                         f"{_listed([_cite(l) for l in out])}. Si ces relevés viennent de deux comptes, il manque {_eur(total(out) / (1 + one_rate / 100))} : à vérifier.")
    res.flags.extend(_same_money(docs, per_file, cash))
    without = [l for l in loose if id(l) not in told_twice | settled | set(kept) and not any(l is a for a in ask)]
    care = [l for l in without if invoices and health and (_FOR_A_PATIENT.search(l.text) or agreed and (_INSURANCE.search(l.text) or re.search(r"\b(?:mutuelle|mgen|viamedis|almerys|patients?)\b", l.text)))]
    if care:
        without = [l for l in without if not any(l is c for c in care)]
        res.info.append(f"{_plural(len(care), 'versement')} de l'assurance maladie, d'une mutuelle ou de patients, sans facture, {_eur(total(care))}, compté{s(care)} : {labels(care)}. {'Ils paient' if len(care) > 1 else 'Il paie'} vos actes.")
    if without and invoices:
        res.flags.append((f"Virement du {_fr_date(without[0].date)} « {without[0].label} » ({_eur(without[0].amount)}) sans facture correspondante : compté, à confirmer." if len(without) == 1 else
                          f"{len(without)} crédits sans facture correspondante, {_eur(total(without))} au total, comptés, à confirmer : "
                          f"{labels(without, months=False)}.") + vat_in(without))
    if kept:
        paid_out = [l for l in loose + net_payouts if id(l) in kept]
        res.info.append(f"{_plural(len(paid_out), 'versement')} sans facture de vente, {_eur(total(paid_out))} reçus, et {_eur(sum(kept.values()))} gardés par {_listed(list(dict.fromkeys(d.issuer.name for d, _ in fee_bills)))} d'après {_plural(len(fee_bills), 'facture')} de frais, comparée{s(fee_bills)} {_listed(list(dict.fromkeys(how for _, how in fee_bills)))}. "
                        f"Le chiffre d'affaires se compte avant commission : {_eur(total(paid_out) + sum(kept.values()))} retenus.")
    all_payouts, net_payouts = net_payouts, [l for l in net_payouts if id(l) not in kept]
    if net_payouts:
        names = sorted({_platform(l.text) for l in net_payouts})
        # a file where money only comes in may be the platform's own list of sales, next to the statement that shows its payouts
        exports = [f"« {_file_name(docs[i])} »" for i in sorted({l.doc for l in bank_lines}) if i in {from_export.get(id(l)) for l in net_payouts} or all(l.amount > 0 and l.seen == 1 and not _platform(l.label) for l in bank_lines if l.doc == i)]
        res.flags.append(f"{_plural(len(net_payouts), 'versement')} de plateforme ({', '.join(names)}) sans facture correspondante, {_eur(total(net_payouts))} au total : "
                         + (f"si {_listed(exports)} est l'export de vos ventes sur cette plateforme, ces montants sont comptés deux fois ; sinon ils sont nets de commission et la case est trop basse : à vérifier." if exports else
                            "le chiffre d'affaires se déclare avant commission. Une plateforme verse souvent un montant net de commission, et parfois de cotisations depuis octobre 2026 : si c'est le cas, la case est trop basse. "
                            "Le bon total est celui de vos factures, ou des ventes affichées sur le site de la plateforme : à vérifier.") + vat_in(net_payouts))
    if not invoices and have_bank:
        counted = loose + all_payouts
        old = {id(l): l.amount for l in loose if _SECOND_HAND.match(_platform(l.text))}
        beside = not wording.known and 2 * sum(old.values()) < total(counted)          # the clothes of a hairdresser, not those of who lives from them
        odd = [l for l in loose if (beside if id(l) in old else wording.first(l.text, l.amount))]
        before = f", et d'abord {labels(odd)}" if odd else ""
        res.flags.append(f"Pas de factures : chiffre d'affaires reconstitué depuis le relevé, {_plural(len(counted), 'crédit')} compté{s(counted)}, {_eur(total(counted))}{f' et {_eur(sum(kept.values()))} de frais gardés avant versement' if kept else ''}. "
                         f"Vérifiez chaque ligne retenue{before} : ce qui ne vient pas d'un client ne compte pas, ni la TVA si vous en facturez : à vérifier.")
    if doubtful:
        res.flags.append(f"{_plural(len(doubtful), 'crédit')} non compté{s(doubtful)} d'après le libellé, {_eur(total(doubtful))} : {labels(doubtful)}. "
                         + _does_not_count([l.text for l in doubtful if id(l) not in asked_as], [asked_as[id(l)] for l in doubtful if id(l) in asked_as]))
    if allowances:
        res.info.append(f"{_plural(len(allowances), 'crédit')} non compté{s(allowances)}, {_eur(total(allowances))} : {labels(allowances)}. Un organisme à qui vous ne facturez rien verse une allocation ou un remboursement personnel.")
    if hired:
        res.info.append(f"{_plural(len(hired), 'crédit')} non compté{s(hired)}, {_eur(total(hired))} : {labels(hired)}. Ce client vous verse aussi un salaire, d'après le libellé de chaque mois.")
    if private:
        res.flags.append(f"{_plural(len(private), 'crédit')} sans facture non compté{s(private)}, {_eur(total(private))} : {labels(private)}. Rien n'y montre une vente ou une prestation. "
                         f"Si {"l'un d'eux" if len(private) > 1 else 'ce crédit'} en paie une, il compte : à vérifier.")
    if unlikely:
        res.flags.append(f"{_plural(len(unlikely), 'crédit')} sans facture non compté{s(unlikely)}, {_eur(total(unlikely))} : {labels(unlikely)}. Vos déclarations Urssaf sont atteintes sans {'eux' if len(unlikely) > 1 else 'lui'}. "
                         "Une vente ou une prestation oubliée compte, et se déclare aussi à l'Urssaf : à vérifier.")
    if household:
        said = list(dict.fromkeys(re.sub(r"(?<!')\b(?:une?|des|la|le) ", "", not_sales.get(id(l), "")) for l in household))
        res.info.append(f"{_plural(len(household), 'crédit')} non compté{s(household)}, {_eur(total(household))} : {labels(household)}. Le libellé montre de l'argent personnel : {', '.join(w or "part d'une dépense, cadeau, aide d'un proche ou vente d'occasion" for w in sorted(said, reverse=True))}.")
    if shared:
        res.info.append(f"{_plural(len(shared), 'crédit')} compté{s(shared)} en partie : {_listed([f'« {l.label} » du {_fr_date(l.date)}, {_eur(l.amount)} sur {_eur(l.amount + l.beside)}, sans {_eur(l.beside)} de {what}' for l, what in shared])}. Une caution à rendre ou un loyer n'est pas une recette de votre activité.")
    if undeclared:
        res.info.append(f"{_plural(len(undeclared), 'crédit')} sans facture, {_eur(total(undeclared))}, non compté{s(undeclared)} : {labels(undeclared)}. Vos déclarations Urssaf sont atteintes sans {'eux' if len(undeclared) > 1 else 'lui'}.")
    if relatives:
        res.flags.append(f"{_plural(len(relatives), 'virement')} qui porte{'nt' if len(relatives) > 1 else ''} votre nom, {_eur(total(relatives))}, non compté{s(relatives)} : {labels(relatives)}. "
                         "Un client du même nom compte : à vérifier.")
    if oneself:
        res.info.append(f"{_plural(len(oneself), 'virement')} à votre nom, {_eur(total(oneself))} : personnel{s(oneself)}, non compté{s(oneself)}.")
    if moved:
        res.info.append(f"{_plural(len(moved), 'virement')} entre vos comptes, {_eur(total(moved))} : déjà dans un autre relevé, non compté{s(moved)} une seconde fois.")
    if other_years:
        res.info.append(f"Hors {year}, non compté : " + ", ".join(f"{_plural(len(ls), 'crédit')} de {y} ({_eur(total(ls))})" for y, ls in sorted(other_years.items())) + ".")

    paid_unread([])
    if unread:
        unpaid = [i for i in unpaid if not any(i is u for u, _ in unread)]
        res.flags.append(f"{_plural(len(unread), 'facture')} sans encaissement trouvé, {_billed_in_all([i for i, _ in unread])}, comptée{s(unread)} : {_listed([i.number or 'sans numéro' for i, _ in unread])}. "
                         f"Aucun mouvement lu {_months(missing)}, et votre déclaration Urssaf de cette période est atteinte à l'euro avec {'elles' if len(unread) > 1 else 'elle'}. Le relevé qui manque le confirmerait : à vérifier.")

    # An unpaid invoice stays out, but never silently: a statement may be missing, or the client paid in cash.
    refunds = [i for i in unpaid if i.is_credit_note]
    unpaid = [i for i in unpaid if not i.is_credit_note]
    settles = []
    for note in list(refunds):                    # a credit note that cancels an unpaid invoice: nothing was paid, nothing was given back
        cancelled = [i for i in unpaid if _same_name(i.client, note.client) and abs(i.total_ht - note.total_ht) < 1]
        if cancelled:
            names, of_before = _cites(note, invoices, year)
            i = next((i for i in cancelled if any(i is n for n in names)), cancelled[0])
            unpaid = [u for u in unpaid if u is not i]
            refunds = [r for r in refunds if r is not note]
            here, there = (set(place.nature(by_id[id(x)])[0]) for x in (note, i))
            if of_before or not any(i is n for n in names) and here != there:      # it cancels something else, and may have paid this invoice
                settles.append(f"{note.number or 'sans numéro'} ({_eur(note.total_ht)} HT), du même montant que {i.number or 'sans numéro'}, sans encaissement" + (
                    f" : il cite une vente d'avant {year}, dont l'Urssaf demande de rectifier la période. S'il a réglé {i.number or 'cette facture'}, il manque {_eur(i.total_ht)} en {named_code(there)}" if of_before else
                    f". S'il l'a réglée au lieu d'être remboursé, {named_code(here)} baisse de {_eur(note.total_ht)}, et elle compte en {named_code(there)}"))
    if settles:
        res.flags.append(f"Avoir ni remboursé ni déduit : {_listed(settles)} : à vérifier.")
    if refused:                                   # and the invoice of that amount, still owed: one sentence for both
        still = [i for i in unpaid if any(abs(_expected_ttc(i) - c.amount) < TOL for c, _ in refused)][:len(refused)]
        unpaid = [i for i in unpaid if not any(i is o for o in still)]
        res.flags.append(f"Chèque ou prélèvement rejeté, non compté : {_listed([f'{_cite(c)}, repris le {_fr_date(l.date)} « {l.label} »' for c, l in refused])}. "
                         + (f"{_listed([i.number or 'sans numéro' for i in still])} : sans autre encaissement trouvé ; si le client a payé autrement (espèces, autre compte), ce paiement compte. " if still else "")
                         + "Si le rejet ne concerne pas ce dépôt, le dépôt compte : à vérifier.")
    declared_in_all, stops = sum(q.amount for q in recap.quarters) if recap else 0, _read_until(per_file, {l.doc for l, _ in cash})
    # the declarations of the whole year give what came in, to the euro on each line: nothing else was paid
    reached = bool(recap and recap.year == year and {q.quarter for q in recap.quarters} & {"T4", "M12", "AN"} and abs(declared_in_all - sum(r.amount_ht for r in res.receipts)) < 0.5 + 0.5 * len(recap.quarters))
    says = lambda i, words: any(re.search(rf"\b(?:{words})", l.text) for l in paid_by[id(i)][0])
    # the rest is paid after the year, « ACOMPTE 30 PCT », or was before, « SOLDE », unless the invoice says something else about it
    elsewhere = lambda i: (i.date >= f"{year}-11" and not (stops and stops < f"{year}-12-20") and says(i, r"acompte|arrhes|versement|echeance") or i.date[:4] < str(year) and says(i, r"solde\b|reste\b")
                           and not re.search(r"\b(?:acompte|arrhes|garantie|deja (?:regle|paye|verse))", _fold(" ".join(l.label for l in i.lines))))
    its = lambda some: _listed([f"{i.number or 'sans numéro'} ({_eur(got)} sur {_eur(due)} HT)" for _, i, due, got in some])
    waits = [x for x in short if reached or elsewhere(x[1])]
    short = [x for x in short if not any(x is w for w in waits)]
    if waits:
        res.info.append(f"{_plural(len(waits), 'facture')} encaissée{s(waits)} en partie, montant encaissé retenu : {its(waits)}. Le reste compte l'année où le client le paie.")
    if len(short) == 1:
        res.flags.insert(short_at, short[0][0])
    if len(short) > 1:                           # several invoices paid in part: one sentence
        res.flags.insert(short_at, f"{len(short)} factures encaissées en partie, montant encaissé retenu : {its(short)}. Si le reste ({_eur(sum(due - got for _, _, due, got in short))} HT) a été payé autrement (espèces, autre compte), il compte aussi"
                         + (", sauf ce qui figure déjà parmi les crédits comptés sans facture" if any(aside.get(id(l)) == "" and id(l) not in matched_bank_ids for l in from_urssaf) else "") + " : à vérifier.")
    replaced = [(i, o) for i in unpaid for o in [_replaced_by(i, [d.invoice for d in invoices if id(d.invoice) in paid_by and d.issuer.name == by_id[id(i)].issuer.name])] if o]
    if replaced:
        unpaid = [i for i in unpaid if not any(i is r for r, _ in replaced)]
        res.info.append(f"{_plural(len(replaced), 'facture')} remplacée{s(replaced)} par une autre, qui est payée, non comptée{s(replaced)} : "
                        + _listed([f"{i.number or 'sans numéro'} du {_fr_date(i.date)} ({_billed(i)}) par {o.number or 'sans numéro'} du {_fr_date(o.date)}" for i, o in replaced]) + ".")
    # billed in November or December and not paid yet is how a year ends, unless something says that this client pays elsewhere or otherwise,
    # or a credit without an invoice has its amount
    late = {_who(i.client) for i in unpaid if i.date[5:7] < "11" or not is_iso_day(i.date)} | {frozenset()}
    paid_something = lambda i: any(abs(l.amount - _expected_ttc(i)) < TOL or l.day >= _day(i.date) and (_client_in(i.client, l.text) or _platform(l.text) and _platform(l.text) == _platform(i.client)) for l in [*loose, *net_payouts, *doubtful, *relatives, *private, *unlikely, *undeclared, *allowances, *household, *ledger])
    more_declared = declared_in_all - sum(r.amount_ht for r in res.receipts) if recap else 0
    says_paid = lambda i: _paid_on(i)[:4] == str(year) or more_declared >= 1 and abs(more_declared - i.total_ht) < 1
    recent = [i for i in unpaid if _who(i.client) not in late and not any(m >= int(i.date[5:7]) for m in missing) and not paid_something(i) and not says_paid(i)]
    if stops and stops < f"{year}-12-20" and not reached:        # the client may have paid after
        recent = []
    if recent:
        res.info.append(f"{_plural(len(recent), 'facture')} de fin {year} encore sans encaissement, {_billed_in_all(recent)}, non comptée{s(recent)} : {_listed([f'{i.number or 'sans numéro'} du {_fr_date(i.date)}' for i in recent])}. "
                        f"{'Chacune' if len(recent) > 1 else 'Elle'} compte l'année où le client la paie ; déjà payée en {year} en espèces ou sur un autre compte, elle compte en {year}.")
        unpaid = [i for i in unpaid if not any(i is r for r in recent)]
    never = [i for i in unpaid if reached and not says_paid(i)]
    if never:
        one = len(never) < 2
        res.info.append(f"{_plural(len(never), 'facture')} de {year} sans encaissement trouvé, {_billed_in_all(never)}, non comptée{s(never)} : {_listed([i.number or 'sans numéro' for i in never])}. Vos déclarations Urssaf de {year} sont atteintes sans {'elle' if one else 'elles'}. "
                        f"{'Payée en espèces ou sur un autre compte, elle compte, et se déclare' if one else 'Payées en espèces ou sur un autre compte, elles comptent, et se déclarent'} aussi à l'Urssaf.")
        unpaid = [i for i in unpaid if not any(i is n for n in never)]
    if unpaid:
        res.flags.append(f"{_plural(len(unpaid), 'facture')} de {year} sans encaissement trouvé, {_billed_in_all(unpaid)}, non comptée{s(unpaid)} : "
                         f"{_listed([(i.number or 'sans numéro') + (f' (payée le {_fr_date(_paid_on(i))} selon la facture)' if _paid_on(i)[:4] == str(year) else '') for i in unpaid])}."
                         + (f" Aucun mouvement lu {_months(missing)} : il manque peut-être un relevé." if missing else f" Un compte n'est lu que jusqu'au {_fr_date(stops)}." if stops and stops < f"{year}-12-20" else "")
                         + " Une facture compte l'année où le client la paie, quel que soit le moyen (espèces, chèque, autre compte)"
                         + (", sauf si elle figure déjà parmi les crédits comptés sans facture" if loose or all_payouts else "") + " : à vérifier.")
    elif missing and not unread:
        late_start = missing == list(range(1, len(missing) + 1)) and not any(is_iso_day(d.invoice.date) and d.invoice.date[:7] <= f"{year}-{missing[-1]:02d}" for d in invoices)
        if reached or recap and recap.year == year and abs(more_declared) < 1:
            res.info.append(f"Aucun mouvement lu {_months(missing)} ; le total encaissé est bien celui de vos déclarations URSSAF.")
        else:
            res.flags.append(f"Aucun mouvement lu {_months(missing)} : " + ("normal si votre activité a commencé après, sinon il manque un relevé, à vérifier." if late_start else
                             "vérifiez que vos relevés couvrent toute l'année, sinon des encaissements manquent."))
    several = len({r.category for r in res.receipts}) > 1
    back = _money_back([l for l in bank_lines if l.amount < 0 and l.date[:4] in (str(year), str(year + 1)) and id(l) not in matched_bank_ids | deposits], [(l, inv) for l, inv in cash if l.amount > 0],
                       [d.invoice for d in invoices], me, bills, one_rate, year,
                       lambda i: [code(c) for c in (place.nature(by_id[id(i)])[0] if i else dict.fromkeys(placed.values()) or [place.one or place.fallback])] if several else ())
    in_bnc = any(r.category == "BNC" for r in res.receipts)
    for note in refunds[:]:                       # given back in several times, or less a fee: deducted above
        i = next((i for i in _cites(note, invoices, year)[0] if _same_name(i.client, note.client) and abs(given_ht[id(i)] - note.total_ht) <= max(1, note.total_ht * NEARLY)), None)
        if i:
            refunds = [r for r in refunds if r is not note]
            res.info.append(f"Avoir {note.number or 'sans numéro'} ({_eur(note.total_ht)} HT) : {_eur(given_ht.pop(id(i)))} rendus, déjà déduits de la facture {i.number}.")
    if refunds:
        whose = {d.invoice.number for n in refunds for d in invoices if _same_name(d.invoice.client, n.client)}
        maybe_same = any(_client_in(n.client, _fold(text)) for n in refunds for text in back) or any(f"facture {number})" in text for number in whose for text in [*back, *res.flags])
        said = ["Rendu en espèces, par chèque ou depuis un autre compte, il réduit le chiffre d'affaires"]
        if not any(i.client == n.client for x in periods_sold for i in x.invoices for n in refunds):          # a period counts for what was sold
            said.append("Déduit d'un paiement, c'est déjà fait")
        if maybe_same:
            said.append("Si c'est l'argent rendu ou envoyé que cite un autre point, il n'y a qu'une seule baisse")
        if in_bnc and any(A_DISCOUNT.search(_fold(l.label)) for i in refunds for l in i.lines):
            said.append(NO_DISCOUNT_IN_BNC)
        res.flags.append(f"{_plural(len(refunds), 'avoir')} sans remboursement trouvé, non déduit{s(refunds)} : {_listed([f"{i.number.strip() or 'sans numéro'} ({_billed(i)})" for i in refunds])}. {'. '.join(said)} : à vérifier.")
    res.flags.extend(f"{text.removesuffix(' : à vérifier.')}. {NO_DISCOUNT_IN_BNC} : à vérifier." if in_bnc and A_DISCOUNT.search(_fold(text)) else text for text in back)
    given = {r.source.split(" · ")[0] for r in res.receipts if r.category == "BNC" and " · déduit du " not in r.source}
    discounts = [(d.invoice, l.label) for d in invoices if d.invoice.is_credit_note and f"avoir {d.invoice.number}" in given for l in d.invoice.lines if A_DISCOUNT.search(_fold(l.label))]
    if discounts:
        res.flags.append(f"Avoir déduit : {_listed([f'{i.number} « {label} » ({_eur(abs(i.total_ht))} HT)' for i, label in discounts])}. {NO_DISCOUNT_IN_BNC} ; une vente annulée ou révisée se déduit : à vérifier.")
    # A cheque counts the day it is received (BOI-BNC-BASE-20-10-10 § 20). For a platform, the URSSAF takes the month of the payout (fiche
    # plateformes n° 03) and the tax rule of a BNC the day the platform is paid (same BOI, § 80). Only the days around New Year change the box.
    for y in (year, year + 1):
        bnc = lambda inv: any(c not in ("BIC_VENTES", "BIC_SERVICES") for c in (place.nature(by_id[id(inv)])[0] if inv else [place.one or "BNC"]))      # that rule of the platforms is written for the BNC only
        late = [l for l, inv in cash if l.amount > 0 and f"{y}-01-01" <= l.date <= f"{y}-01-{31 if inv and inv.date[:4] < str(y) and _platform(l.text) else 15}" and (_platform(l.text) and bnc(inv) and not from_client(l) and not (inv and _is_client(inv.client, l.label)) or re.search(r"\b(?:cheques?|chq)\b", l.text))
                and not (inv and inv.date[:4] == str(y))]
        # the paper of January gives the payouts of the month to the cent: these clients paid in January
        january = [(d.issuer.name, d.invoice) for d in bills if d.invoice and d.invoice.date[:7] == f"{y}-01" and {*_months_said(_fold(" ".join(x.label for x in d.invoice.lines)))} == {1}] if any(_platform(l.text) for l in late) else []
        by_card = {id(l) for _, run, _ in _on_paper(january, bank_lines) for l in run}
        late = [l for l in late if id(l) not in by_card]
        if late:
            res.flags.append(f"{_listed([_cite(l) for l in late])} : {'' if y == year else 'non '}compté{s(late)} en {year}. Un chèque compte le jour où vous le recevez. Pour une plateforme, l'Urssaf retient le versement sur votre compte, "
                             f"et les impôts, en BNC, le jour où elle encaisse le client. Au plus tard le 31/12/{y - 1}, c'est {y - 1} : à vérifier.")
    if ledger:
        booked, counted_ht = total(l for l in ledger if l.date[:4] == str(year)), sum(r.amount_ht for r in res.receipts)
        received = sum(l.amount for l, _ in cash if l.date[:4] == str(year))
        before_refunds = sum(r.amount_ht for r in res.receipts if r.amount_ht > 0)
        if min(abs(booked - x) for x in (counted_ht, received, before_refunds)) < 1:
            res.info.append(f"Livre des recettes {books} : {_eur(booked)} en {year}, comme vos autres documents. Comparé, pas ajouté.")
        else:
            res.flags.append(f"Livre des recettes {books} : {_eur(booked)} en {year}, vos autres documents donnent {_eur(counted_ht)}. Il n'est pas ajouté. "
                             + ("S'il contient des espèces, ou si c'est le relevé d'un autre compte, ces montants manquent : à vérifier." if booked > counted_ht else
                                "Une recette manque dans le livre, ou un crédit compté n'en est pas une : à vérifier."))

    # URSSAF documents alone: the amounts of the attestation are the ones to report (URSSAF notice NAT/6870), nothing confirms them
    alone = bool(recap and recap.quarters) and not invoices and not have_bank
    if alone:
        ends = {"T1": "03-31", "T2": "06-30", "T3": "09-30"}
        for q in recap.quarters:
            cat = q.category if q.category in BOXES else place.unknown("", q.amount, "")
            res.receipts.append(Receipt(f"{year}-{ends.get(q.quarter, '12-31')}", q.amount, cat, f"URSSAF, {_period_label(q.quarter)} {year} · montant déclaré"))
        absent = dict.fromkeys(filter(None, (_missing_period(f"{year}-{m:02d}-01", periods) for m in range(1, 13))))
        res.flags.append("Montants repris de vos documents URSSAF, sans relevé ni facture pour les recouper : à vérifier avant de déclarer."
                         + (f" Non comptés, car absents : {', '.join(_period_label(p) for p in absent)}." if absent else ""))

    # 3. totals -> boxes. Mixed activity: the URSSAF split is the user's own; it can re-label the receipts first.
    if place.mixed and recap and not place.unsaid:
        _place_as_declared(res, place, recap, periods)
    split_told = bool(place.mixed and recap and not place.unsaid) and _apply_urssaf_split(res, recap, periods)
    totals = defaultdict(float)
    for r in res.receipts:
        totals[r.category] += r.amount_ht
    for cat, amt in totals.items():
        if amt < -0.005 and offset[cat]:
            what = [f"{n.number or 'sans numéro'} ({_eur(a)} HT, déduit du paiement de {i.number or 'facture sans numéro'}, qui compte en entier en {named_code(cats)})" for n, a, i, cats in offset[cat]]
            res.flags.append(f"Avoirs supérieurs de {_eur(-amt)} aux encaissements de {year} en {code(cat)} : {_listed(what)}. Aucun montant à déclarer dans cette case, et le total des cases dépasse de {_eur(-amt)} l'argent reçu. "
                             f"Si l'opération annulée a été encaissée avant {year}, l'Urssaf demande de rectifier sa période : à vérifier.")
        elif amt < -0.005:
            # The boxes take "chiffre d'affaires brut" / "recettes brutes" (form 2042-C-PRO n°11222*28, revenus 2025,
            # rubriques 5KO/5KP/5HQ and 5TA/5TB/5TE): gross receipts, by nature >= 0. Refunds in excess of the year's
            # receipts are not a negative receipt; nothing goes in the box and the avoirs stay as proof
            # (URSSAF, "Déterminer mon chiffre d'affaires": CA encaissé; a refund after a declaration is corrected
            # by a déclaration rectificative, not by a negative amount). Re-check with the 2027 form.
            res.flags.append(f"Avoirs remboursés supérieurs aux encaissements ({_eur(amt)}) en {code(cat)} : aucun montant à déclarer dans cette case ; conservez les avoirs.")
        elif abs(amt) >= 0.005:
            res.boxes[code(cat)] = round(amt, 2)
    _placement_flags(res, place, code, split_told)
    if res.boxes:
        used = [cat for cat in boxes if code(cat) in res.boxes]
        if vl_doubt:
            res.flags.append(f"{vl_doubt}, ce serait {', '.join(f'{boxes[cat][0 if vl else 1]} au lieu de {code(cat)}' for cat in used)} : à vérifier avant de déclarer.")
        else:                                # one word on one document changes every box: a misreading must be visible
            res.info.append(f"Versement libératoire « {'oui' if vl else 'non'} » d'après {vl_source} : montants placés en {', '.join(code(cat) for cat in used)}, "
                            f"pas en {', '.join(boxes[cat][0 if vl else 1] for cat in used)}.")
        if vl:
            res.info.append("Versement libératoire : l'acompte de prélèvement à la source sur ces revenus n'est pas supprimé automatiquement. "
                            "À vérifier dans « Gérer mon prélèvement à la source » sur impots.gouv.fr (source : service-public F23267).")
    if grants := [l for l in loose if id(l) in granted]:
        res.flags.append(f"{_plural(len(grants), 'subvention')} {'comptées' if len(grants) > 1 else 'comptée'} en {code('BNC')}, {_eur(total(grants))} : {labels(grants)}. Reçue par une activité libérale, une subvention est une recette de l'année où elle arrive (BOFiP, BOI-BNC-BASE-20-20, § 110). "
                         "Elle ne compte pas si elle remplace un revenu, vous aide à titre personnel ou doit être rendue"
                         + (" ; sinon, vos déclarations Urssaf, atteintes sans elle, sont à corriger" if not_declared else "") + " : à vérifier.")
    res.flags.extend(_case_flags(res, " | ".join([activity or "", _majority_activity(own_docs)]), invoices, totals, person, deducted,
                                 f"{_plural(len(let), 'versement')} de plateforme, {_eur(total(let))}, non compté{s(let)} : {labels(let)}. " if let else ""))
    told_notes = " ".join(res.flags)
    apart_notes = [f"{n.number or 'sans numéro'} ({_eur(a)} HT) sur {i.number or 'facture sans numéro'} : {code(cat)} baisse de {_eur(a)}, et {i.number or 'la facture'} compte en entier en {named_code(cats)}"
                   for cat, notes in offset.items() for n, a, i, cats in notes if not n.number.strip() or n.number not in told_notes]
    if apart_notes:
        res.flags.append(f"Avoir déduit du paiement d'une facture d'une autre case : {_listed(apart_notes)}. C'est une déduction, aucun texte ne le dit : à vérifier.")

    # 4. compare with URSSAF. Each branch also says what the table of the récapitulatif can show (res.comparison).
    other_years = sorted({str(d.urssaf.year) for d in docs if d.urssaf and d.urssaf.year and d.urssaf.year != year})
    if recap and not recap.quarters:
        res.flags.append(f"Votre document URSSAF {year} ne donne aucun montant lisible : encaissements non comparés, à vérifier avant de déclarer.")
        res.comparison = _nothing_compared(f"Votre document URSSAF {year} ne donne aucun montant lisible : rien à comparer.")
    elif not recap and other_years:
        res.flags.append(f"Votre document URSSAF porte sur {', '.join(other_years)}, pas sur {year} : encaissements non comparés. Ajoutez vos déclarations {year} : à vérifier avant de déclarer.")
        res.comparison = _nothing_compared(f"Aucun document URSSAF de {year} : rien à comparer.")
    elif not recap:
        res.comparison = _nothing_compared(f"Aucun document URSSAF de {year} : rien à comparer.")
        if not any(s["kind"] == OTHER_PAGE for s in res.documents):           # the note of such a page says what to add
            res.flags.append("Aucun document URSSAF : impossible de vérifier la cohérence avec vos déclarations trimestrielles.")
    elif alone:
        res.comparison = _nothing_compared("Aucun relevé ni facture : vos encaissements ne sont pas connus, rien à comparer.")
    else:
        # T4 and December are declared until 31 January (autoentrepreneur.urssaf.fr, « Déclarer et payer mes cotisations »):
        # not there yet, or printed at 0 €, is a date to remember. Any other period that is not in the dossier is asked for.
        last = "M12" if any(p[0] == "M" for p in periods) else "T4"
        due = f"Cette période se déclare jusqu'au 31 janvier {year + 1}, reporté au jour ouvré suivant"
        at_zero = periods.get(last) == 0
        if at_zero:
            del periods[last]
        compared, missing = _comparable(res.receipts, recap, periods)
        late = missing.pop(last, 0.0) if at_zero or set(missing) == {last} else 0.0
        if abs(late) >= 1 and at_zero:
            res.flags.append(f"URSSAF {_period_label(last)} : 0,00 € déclarés vs {_eur_net(late)} encaissés. {due} : à vérifier si elle est déjà déclarée.")
        elif abs(late) >= 1:
            res.info.append(f"URSSAF {_period_label(last)} : absent de vos documents, {_eur_net(late)} encaissés, non comparés. {due}.")
        if abs(sum(missing.values())) >= 1:
            res.flags.append(f"URSSAF {', '.join(_period_label(p) for p in sorted(missing, key=lambda p: int(p[1:])))} : absent{'s' if len(missing) > 1 else ''} de vos documents, "
                             f"{_eur_net(sum(missing.values()))} encaissés, non comparés. Ajoutez la déclaration de chaque période : à vérifier avant de déclarer.")
        # the second activity is in the total declared, or it was never declared: then the gap is its own
        never = place.follows and abs(sum(r.amount_ht for r in compared if r.category == place.said) - sum(q.amount for q in recap.quarters if q.category == place.said)) < 1
        whole = split_told or place.follows and not never or any(q.category not in BOXES for q in recap.quarters)      # some documents print no category
        by = lambda cat: "UNKNOWN" if whole else cat if never else place.one or cat
        inferred = any(r.inferred_date for r in compared) or any(q.quarter == "AN" for q in recap.quarters)     # only the year can be compared
        decl_q, decl_tot, cash_tot = defaultdict(float), defaultdict(float), defaultdict(float)
        for q in recap.quarters:
            decl_q[(q.quarter, by(q.category))] += q.amount
            decl_tot[by(q.category)] += q.amount
        for r in compared:
            cash_tot[by(r.category)] += r.amount_ht
        # turnover is declared to the euro, so each amount may hide 50 cents, and a quarter is up to three months of two categories
        printed = Counter((f"T{(int(p[1:]) + 2) // 3}" if p[0] == "M" else p, by(cat)) for p, cat in {(q.quarter, q.category) for q in _declared_periods(docs, year)})
        slack = lambda *keys: 0.5 + 0.5 * max(1, sum(printed[k] for k in keys))

        def year_slack(cat: str) -> float:
            """A yearly total adds up four or twelve declarations: the cents of each quarter, or of each month, are not a gap."""
            cents = [0.0]
            for period in (quarter, lambda day: day[:7]) if ("AN", cat) in printed else ():
                sums = defaultdict(float)
                for r in compared:
                    if by(r.category) == cat:
                        sums[period(r.date)] += r.amount_ht
                cents.append(sum(abs(s - round(s)) for s in sums.values()))
            return slack(*[k for k in printed if k[1] == cat]) + max(cents)
        annual_ok = all(abs(cash_tot[c] - decl_tot[c]) < year_slack(c) for c in set(cash_tot) | set(decl_tot))
        gaps = []   # (quarter, category, declared, cashed, diff), quarters in order
        cash_q = defaultdict(float)
        if inferred:
            for cat in sorted(set(cash_tot) | set(decl_tot)):
                if abs(cash_tot[cat] - decl_tot[cat]) >= year_slack(cat):
                    gaps.append(cat)
                    res.flags.append(f"URSSAF : {_eur(decl_tot[cat])} déclarés{'' if cat == 'UNKNOWN' else ' en ' + CAT_LABEL[cat]} vs {_eur_net(cash_tot[cat])} encaissés. Écart {_eur_signed(cash_tot[cat] - decl_tot[cat])}.")
        else:
            for r in compared:
                if quarter(r.date):
                    cash_q[(quarter(r.date), by(r.category))] += r.amount_ht
            for key in sorted(set(list(cash_q) + list(decl_q))):
                diff = cash_q[key] - decl_q[key]
                if abs(diff) >= slack(key):
                    gaps.append((key[0], key[1], decl_q[key], cash_q[key], diff))
            if gaps and annual_ok:
                # the year adds up but the quarters don't: usually a period misread (monthly history, late
                # declaration). Not an alarm, one line to say the split wasn't checked.
                res.info.append("URSSAF : total annuel déclaré cohérent avec vos encaissements ; la répartition par trimestre n'a pas pu être vérifiée (périodes illisibles ou déclarations décalées).")
            else:
                # grouped per category: from GROUP_QUARTER_GAPS_FROM gaps, one line instead of a wall of amber
                for cat in sorted({g[1] for g in gaps}):
                    cat_gaps = [g for g in gaps if g[1] == cat]
                    if len(cat_gaps) >= GROUP_QUARTER_GAPS_FROM:
                        total_gap = sum(g[4] for g in cat_gaps)
                        res.flags.append(f"URSSAF : écart sur {len(cat_gaps)} trimestres ({', '.join(g[0] for g in cat_gaps)}) en {CAT_LABEL[cat]}, total {_eur_signed(total_gap)}. "
                                         f"Détail : {' · '.join(f'{g[0]} {_eur_signed(g[4])}' for g in cat_gaps)}. À vérifier avant de déclarer.")
                    else:
                        for q, _, decl, cash, diff in cat_gaps:
                            res.flags.append(f"URSSAF {q} : {_eur(decl)} déclarés vs {_eur_net(cash)} encaissés ({CAT_LABEL[cat]}). Écart {_eur_signed(diff)}, à vérifier avant de déclarer.")
        if gaps and not annual_ok:
            res.flags.append(("Avec le versement libératoire, la case reprend le chiffre d'affaires déclaré à l'Urssaf. " if vl else "")
                             + "En cas d'écart confirmé, la période se rectifie d'abord auprès de l'Urssaf (messagerie de votre compte), puis le même total se reporte aux impôts : à vérifier avant de déclarer.")
        kept = {id(r) for r in compared}
        res.comparison = _comparison(year, "year" if inferred else "quarter", (decl_tot, cash_tot) if inferred else (decl_q, cash_q), gaps, annual_ok, by, compared,
                                     [r for r in res.receipts if id(r) not in kept], [q.quarter for q in _declared_periods(docs, year)], last if at_zero else "", due, unsettled)
        if whole and place.mixed:
            res.comparison["notes"].append("Plusieurs activités : elles sont comparées toutes ensemble, " + ("la répartition entre elles vient de vos déclarations." if split_told else "vos documents URSSAF n'en montrent qu'une." if place.unsaid else "vos documents URSSAF n'indiquent pas la catégorie de chaque montant."))
    res.info.append("Case 5HY : ne rien y inscrire (réservée aux revenus non soumis aux cotisations).")
    return res
