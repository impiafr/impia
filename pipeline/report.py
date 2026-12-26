"""Render the user-facing récapitulatif (HTML) from a rules.Result.

  python -m pipeline.report testset/predictions_baseline.json 08_urssaf_ecart out.html

It answers, in this order: what to type and where in the online return, what to check before, where each amount comes from.
Design follows the site (black, white and neutral greys, Figtree, one axis; dark on a dark screen, always light on paper).
Self-contained: the fonts are those of the app page, the system's when the file is opened on its own. No tax advice wording:
the page shows amounts, sources and points to check; the user declares.
"""
from __future__ import annotations
import json, re, sys, html
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import NamedTuple
from .schema import DOUBTFUL

# Form 2042-C-PRO n° 11222*28 (revenus 2025), pages 1, 3 and 6: https://www.impots.gouv.fr/sites/default/files/formulaires/2042/2026/2042_5474.pdf
# The parts have the names the online return gives them at step 3: https://www.impots.gouv.fr/particulier/questions/comment-declarer-les-revenus-provenant-de-mon-activite-dauto-entrepreneur
# To read again on each year's form.
FORM_YEAR = 2026
PERSONS = ("déclarant 1", "déclarant 2", "personne à charge")


class Line(NamedTuple):
    boxes: tuple          # one per person, in the order of PERSONS, like the two last fields
    category: str
    label: str
    part: str
    name: str
    months: tuple = ()    # months of activity when under 12 (the versement libératoire part does not ask)
    end: tuple = ()       # end of activity


BIC, BNC, VL = "Revenus industriels et commerciaux professionnels", "Revenus non commerciaux professionnels", "Micro-entrepreneur ayant opté pour le versement libératoire"
GOODS, SERVICES = "ventes de marchandises et assimilées", "prestations de services et locations meublées"
BIC_MONTHS_END = ("5DB", "5EB", "5FB"), ("5BF", "5BI", "5BH")
FORM = (
    Line(("5KO", "5LO", "5MO"), "BIC_VENTES", "Ventes de marchandises (micro-BIC)", BIC, GOODS, *BIC_MONTHS_END),
    Line(("5KP", "5LP", "5MP"), "BIC_SERVICES", "Prestations de services (micro-BIC)", BIC, SERVICES, *BIC_MONTHS_END),
    Line(("5HQ", "5IQ", "5JQ"), "BNC", "Recettes (micro-BNC)", BNC, "revenus imposables", ("5XI", "5YI", "5ZI"), ("5AO", "5BO", "5CQ")),
    Line(("5TA", "5UA", "5VA"), "BIC_VENTES", "Ventes, versement libératoire", VL, GOODS),
    Line(("5TB", "5UB", "5VB"), "BIC_SERVICES", "Prestations BIC, versement libératoire", VL, SERVICES),
    Line(("5TE", "5UE", "5VE"), "BNC", "Recettes BNC, versement libératoire", VL, "revenus non commerciaux, recettes brutes"),
)
BOX = {code: (line, person) for line in FORM for person, code in enumerate(line.boxes)}
BOX_LABELS = {code: line.label for code, (line, _) in BOX.items()}
BOX_CAT = {code: line.category for code, (line, _) in BOX.items()}   # "5KO" -> "BIC_VENTES", "5TE" -> "BNC"
# Last day of the online correction of a return, by year of income: impots.gouv.fr announces it each summer.
CORRECTION_CLOSED = {2025: date(2026, 11, 30)}
CAT_FR = {"BIC_VENTES": "ventes", "BIC_SERVICES": "prestations BIC", "BNC": "BNC", "UNKNOWN": "à classer"}
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")

CSS = """
@font-face{font-family:'Figtree';src:url('/fonts/Figtree-normal.woff2') format('woff2');font-weight:300 900;font-display:swap}
@font-face{font-family:'Fraunces';src:url('/fonts/Fraunces-normal.woff2') format('woff2');font-weight:300 600;font-display:swap}
:root{color-scheme:light;--bg:#fff;--ink:#000;--ink-2:#5c5c5c;--line:#cfcfcf;--grey:#ececec;--accent:var(--ink);
--marge:clamp(1rem,2.8vw,2.5rem);--c:calc((100vw - 2*var(--marge))/2.66);--corps:calc(var(--c)*.37);--l:min(var(--c)*.26,3.5rem);--t:1.5rem;
--m:1rem;--s:.875rem;--g:1rem;--vide:3.5rem;--filet:3px;--d:11rem;--sans:'Figtree',-apple-system,'Segoe UI',Helvetica,Arial,sans-serif}
@media screen and (min-width:56.25em){:root{--c:clamp(12rem,20vw,22rem);--corps:calc(var(--c)*.375);--l:calc(var(--c)*.185);--t:clamp(1.5rem,var(--c)*.105,2.25rem);--g:calc(var(--c)*.1);--vide:4.5rem;--filet:4px}}
@media screen and (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#000;--ink:#fff;--ink-2:#a3a3a3;--line:#303030;--grey:#262626}}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--ink);font:400 var(--m)/1.45 var(--sans);font-synthesis:none;-webkit-font-smoothing:antialiased;overflow-wrap:break-word;padding:2rem var(--marge) 3rem}
h1,h2{font-weight:600;line-height:1.08;letter-spacing:-.035em;text-wrap:balance}
h1{font-size:var(--l);margin:2rem 0 1.25rem}
h2{font-size:var(--t);letter-spacing:-.025em;margin:var(--vide) 0 1.25rem}
p{text-wrap:pretty}
strong,b{font-weight:700}
.nb{white-space:nowrap}
.brand{display:block;font:550 2rem/1 'Fraunces',Georgia,serif;font-variation-settings:'opsz' 144}
.meta{display:block;margin-top:.5rem;font-size:var(--s);color:var(--ink-2);text-wrap:balance}
.sub+.note{margin-top:1rem}
h2+.note{margin:-.5rem 0 1.25rem}

/* What is typed in the return: the box as it is on the form, at the size of a poster. Everything else is quiet. */
.box{--code:calc(var(--corps)*2.38 + 2*var(--filet));display:grid;grid-template-columns:var(--code) minmax(0,1fr);break-inside:avoid}
.box~.box{margin-top:1.75rem}
.code,.amt{padding:calc(var(--corps)*.2) calc(var(--corps)*.15);border:var(--filet) solid var(--ink)}
.code{background:var(--ink);color:var(--bg);-webkit-print-color-adjust:exact;print-color-adjust:exact}
.code,.type{font-size:var(--corps);font-weight:700;line-height:.7;letter-spacing:-.04em}
.amt{font-size:var(--l);font-weight:600;line-height:.7}
.type{user-select:all;-webkit-user-select:all}.type span+span{margin-left:.15em}
.amt small{display:block;font-size:var(--s);font-weight:400;line-height:1.4}
.amt small:first-of-type{margin-top:1em;font-weight:700}
.amt small+small{color:var(--ink-2)}
.lbl{grid-area:2/1/3/-1;margin-top:.75rem;font-weight:700}
.lbl small{display:block;font-size:var(--s);font-weight:400;color:var(--ink-2)}
.lbl small:nth-of-type(2){margin:.5rem 0;font-size:inherit;color:inherit}
.box+.note{margin-top:1.75rem}
.empty{padding-top:.9rem;border-top:1px solid var(--line)}

/* To check: a thick rule and a bold word. Information: a hairline and grey. */
.flag{display:grid;padding:.9rem 0 1.1rem;border-top:1px solid var(--line);overflow-wrap:anywhere;break-inside:avoid}
.flag.warn{border-top:var(--filet) solid var(--accent)}
.flag.info{color:var(--ink-2)}.flag.info b{font-weight:400}
.flag div{max-width:46rem}
body>.flag{margin:-2rem calc(var(--marge)*-1) 2rem;padding:1rem var(--marge);border:0;background:var(--ink);color:var(--bg);-webkit-print-color-adjust:exact;print-color-adjust:exact}

table{width:100%;border-collapse:collapse;table-layout:fixed;font-variant-numeric:tabular-nums}
th,td{padding:.6rem 1.25rem .6rem 0;text-align:left;vertical-align:baseline;border-bottom:1px solid var(--line)}
th{font-weight:400;font-size:var(--s);color:var(--ink-2)}
td.src{overflow-wrap:anywhere}
.n{padding-right:0;text-align:right;white-space:nowrap}
tr.grp th{padding-top:1.5rem;font-size:inherit;font-weight:700;color:var(--ink)}
tr.sum td{font-weight:700;border-bottom-color:var(--ink)}
em{font-style:normal;color:var(--ink-2)}
td.empty-row{color:var(--ink-2)}
.docs td{font-size:var(--s)}.docs td:first-child{font-weight:600}
.docs small{display:block;font-size:inherit;color:var(--ink-2)}
.docs .unused td:first-child{font-weight:400;text-decoration:line-through 1px}.docs .unused .rem{font-weight:700}
.quiet{color:var(--ink-2)}p.quiet{margin-top:.75rem;font-size:var(--s);max-width:46rem}h2+p.quiet{margin-top:0;font-size:inherit}
/* Declared, cashed, gap: two columns of the same width, so that the bars share one scale. The row that matters is on grey, in bold. */
.comp th:first-child{width:16%}.comp thead .n{width:21%}
.comp tbody th[scope=row]{font-size:inherit;font-weight:600;color:var(--ink)}
.comp b{display:block;font-weight:inherit;white-space:nowrap}
.bar{display:block;width:100%;height:6px;margin-top:.45rem}.bar rect{fill:var(--ink)}.bar .bg{fill:var(--line)}.decl .bar rect:not(.bg){fill:var(--ink-2)}
.comp .gap>*{border-bottom-color:transparent;font-weight:600}
.comp .proof td{padding:0 0 1rem}.proof div{padding:1rem 1.125rem;background:var(--grey);-webkit-print-color-adjust:exact;print-color-adjust:exact}
.proof dl{display:grid;gap:.15rem 1.25rem;margin-top:.75rem;font-size:var(--s)}.proof dt{color:var(--ink-2)}.proof .more{margin-top:.5rem;font-size:var(--s)}
.aside small{display:block;font-size:var(--s);color:var(--ink-2)}h2+p.quiet+.tbl{margin-top:1rem}
.comp .say td{padding-top:0;font-size:var(--s);color:var(--ink-2)}
.comp .sum>*{font-weight:700;border-bottom-color:var(--ink);white-space:nowrap}
ul.excl{list-style:none;font-size:var(--s);color:var(--ink-2)}
ul.excl li{padding:.6rem 0;border-top:1px solid var(--line);overflow-wrap:anywhere}
.excl-more summary{padding:.6rem 0;border-top:1px solid var(--line);font-size:var(--s);text-decoration:underline 1px;text-underline-offset:.22em;list-style:none;cursor:pointer}
.excl-more summary::-webkit-details-marker{display:none}
summary:focus-visible{outline:3px solid var(--ink);outline-offset:4px}
footer{margin-top:var(--vide);padding-top:1rem;border-top:1px solid var(--ink);font-size:var(--s);color:var(--ink-2)}

/* One axis, the same as the page around it: figures and titles on its left, what is read on its right */
@media screen and (min-width:56.25em){
.wrap{display:grid;grid-template-columns:7fr 5fr;column-gap:var(--g);align-items:start}
.wrap>*{grid-column:1/-1;min-width:0}
.wrap>h1{grid-area:2/1/4/2}.wrap>h2:has(+.note){grid-column:1}.wrap>:is(.sub,.note){grid-column:2}
}
@media print,(min-width:56.25em){
header{display:grid;grid-template-columns:7fr 5fr;column-gap:var(--g);align-items:end}.brand{font-size:2.4rem}.meta{margin:0 0 .15rem}
.wrap>h1,.sub{margin-top:2.5rem}
.wrap>h2+.note{margin-top:calc(var(--vide) + .1rem);margin-bottom:2.25rem}
.box{grid-template:auto 1fr/var(--code) minmax(0,1fr) calc((100% - var(--g))*5/12 + var(--g))}
.lbl{grid-area:1/3/3/4;margin:-.3em 0 0;padding-left:var(--g)}
.flag{grid-template-columns:var(--d) minmax(0,1fr)}
.c-date{width:var(--d)}.c-amt{width:12rem}.c-kind{width:30%}.docs col:last-child{width:41.6667%}
}
@media print,(min-width:44em){.proof dl{grid-template-columns:auto 1fr}}
@media screen and (max-width:56.24em){
.comp{font-size:var(--s)}.comp :is(th,td){padding-right:.6rem}.comp .n{padding-right:0}.comp th:first-child{width:14%}.comp thead .n{width:29%}.comp .long{display:none}
table:not(.comp),table:not(.comp) tbody{display:block}table:not(.comp) :is(colgroup,thead){display:none}
table:not(.comp) tr{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:.1rem 1rem;padding:.7rem 0;border-bottom:1px solid var(--line)}
table:not(.comp) :is(th,td,tr.grp th){padding:0;border:0}td:empty{display:none}
table:not(.comp) tr.grp{padding-top:1.5rem}tr.sum{border-bottom-color:var(--ink)}
table:not(.comp) td.n{order:1;font-weight:600}td.src,td.empty-row,.docs td,tr.grp th{grid-column:1/-1;order:2}tr.sum td.src{grid-column:1;order:0}
}
@page{size:A4;margin:14mm 12mm 16mm;@bottom-left{content:"Impia, outil en développement · pas un conseil fiscal";font:9px 'Figtree',sans-serif;color:#5c5c5c}
@bottom-right{content:"Récapitulatif 2042-C-PRO · page " counter(page) " / " counter(pages);font:9px 'Figtree',sans-serif;color:#5c5c5c}}
/* On paper the two columns are floats and a title keeps room under it for its first lines: in a grid, or before a table,
   browsers leave a title alone at the foot of a page. */
@media print{
:root{--marge:0px;--corps:56px;--l:30px;--t:19px;--m:13.5px;--s:12px;--g:18px;--vide:30px;--d:96px}
body{padding:0}h1{margin-bottom:0}.wrap>h1,.sub{margin-top:20px}.brand{font-size:28px}.meta{font-size:11px}
h2{margin-bottom:-110px;padding-bottom:120px;break-inside:avoid}
.wrap>h1,.wrap>h2:has(+.note){float:left;clear:both;width:calc((100% - var(--g))*7/12)}.wrap>:is(.sub,.note){margin-left:calc((100% - var(--g))*7/12 + var(--g))}
.box,.flag,.empty,.tbl{clear:both}
.box~.box,.box+.note{margin-top:14px}.sub+.note{margin-top:8px}.wrap>h2+.note{margin-bottom:14px}
.flag{padding:6px 0 8px}.flag div{max-width:none}
th,td{padding:5px 14px 5px 0}tr.grp th{padding-top:12px}.c-amt{width:110px}.c-kind{width:34%}.docs col:last-child{width:38%}ul.excl li{padding:5px 0}
tr,li,footer,.note{break-inside:avoid}
body>.flag{margin:0 0 20px;padding:8px 12px}
.excl-more summary{display:none}.excl-more::details-content{display:block;content-visibility:visible;height:auto}}
"""


def fr_amount(x: float) -> str:
    s = f"{abs(x):,.2f}".replace(",", " ").replace(".", ",")
    return ("−" if x < 0 else "") + s + " €"


def whole_euros(x: float) -> int:
    """The online return takes no cents. Not round(): Python makes 640.5 640, and 0,50 counts for 1 (CGI art. 193 and 1657, BOI-IR-LIQ-20-20-40 § 50)."""
    return int(Decimal(str(round(x, 2))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def nb(sentence: str) -> str:
    """No line break inside an amount: « +1 » / « 000,00 € » on two lines reads as one euro."""
    return re.sub(r"(?<=\d) (?=\d{3}(?!\d)|€)", "\u00a0", sentence)


def fr_text(sentence: str) -> str:
    """Escaped, with every space French typography keeps on the line: in an amount, inside « », before a colon."""
    return html.escape(re.sub(r"(?<=«) | (?=[»:;?!])", "\u00a0", nb(sentence)))


def fr_dates(source: str) -> str:
    """rules.py writes some dates as it stores them. Only where a date is known to stand: an invoice may be numbered 2026-01-12."""
    return re.sub(r"\b(virement|relevé|payée le|n° .*? ·) (\d{4})-(\d\d)-(\d\d)\b", r"\1 \4/\3/\2", source)


def fr_date(d: str) -> str:
    """ISO 'YYYY-MM-DD…' -> 'DD/MM/YYYY'. Anything else is returned untouched (the caller marks it)."""
    return f"{d[8:10]}/{d[5:7]}/{d[0:4]}" if ISO_DATE.match(d or "") else (d or "")


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n > 1 else ''}"


EXCLUDED_PREVIEW = 5   # excluded movements shown before the "voir les N autres" fold


def box_block(code: str, value: float, receipts: list[dict], filed: bool = False) -> str:
    e = html.escape
    own = [r for r in receipts if r.get("category") == BOX_CAT.get(code)]
    n, billed, bare = len(own), sum(r["source"].startswith(("facture", "avoir", "remboursement")) for r in own), sum(r["source"].startswith("relevé") for r in own)
    # an invoice says what is VAT, a line of a statement does not, and other sources say nothing of it
    vat = "hors TVA · " if billed == n else "hors TVA pour les lignes avec facture · " if billed else "TVA comprise si vous la facturez · " if bare else ""
    label = BOX_LABELS.get(code)
    note = "" if label else " · à vérifier"
    if value < 0:   # rules.py never emits this; if it ever does, the user must not type a negative
        note += " · avoirs supérieurs aux encaissements"
        value = 0.0
    where = ""
    if label:
        line, person = BOX[code]
        others = " · ".join(f"{PERSONS[i]} : {c}" for i, c in enumerate(line.boxes) if i != person)
        where = (f'<small>{fr_text(f"En ligne, étape 3 : « {line.part} », ligne « {line.name} ».")}</small>'
                 f'<small>{fr_text(f"Case {'de la' if person == 2 else 'du'} {PERSONS[person]}. {others[0].upper()}{others[1:]}.")}</small>')
    figure = "".join(f"<span>{g}</span>" for g in f"{whole_euros(value):,}".split(","))      # the gap is a margin: a click copies 7500, not « 7 500 »
    return (f'<div class="box"><span class="code">{e(code)}</span><div class="lbl">{e(label or "Case non reconnue")}<small>'
            f'{plural(n, "mouvement")} · {vat}avant abattement{note}</small>{where}</div>'
            f'<div class="amt"><span class="type">{figure}</span> €<small>{"" if filed else "à saisir, "}sans centimes</small><small>montant exact : {fr_amount(value)}</small></div></div>')


def other_fields(boxes: dict, year_txt: str) -> str:
    """What the form asks for next to the amounts, for the persons and the parts these boxes belong to."""
    asking = [BOX[code] for code in sorted(boxes) if code in BOX and BOX[code][0].months]
    months, end = dict.fromkeys(line.months[i] for line, i in asking), dict.fromkeys(line.end[i] for line, i in asking)
    text = "À remplir aussi : le cadre « Identification » (nom, prénom, adresse d'exploitation, SIRET, nature des revenus)."
    if months:
        text += f" Activité commencée ou arrêtée en {year_txt} : nombre de mois en {' et '.join(months)} ; si elle est arrêtée, cochez {' et '.join(end)}."
    return text


def what_to_do(year: int, today: date) -> str:
    """The return is filed in the spring after the year: the same amounts are then to keep, to type, or to compare."""
    if is_filed(year, today):
        text = f"Ces revenus devaient être déclarés au printemps {year + 1} : comparez avec votre déclaration. "
        if today <= CORRECTION_CLOSED.get(year, today):
            return text + "Une erreur se corrige depuis votre espace sur impots.gouv.fr."
        return text + (f"La correction en ligne est fermée depuis le {CORRECTION_CLOSED[year]:%d/%m/%Y} ; une erreur se signale par la messagerie de votre espace "
                       f"sur impots.gouv.fr (« Réclamation »), au plus tard le 31/12/{year + 3}.")
    text = "Vous vérifiez, puis vous reportez vous-même ces montants sur impots.gouv.fr."
    if today < date(year + 1, 4, 1):
        text = f"La déclaration en ligne des revenus {year} ouvre au printemps {year + 1} : gardez ce récapitulatif. " + text
    if year + 1 != FORM_YEAR:
        text += f" Les numéros de cases sont ceux du formulaire {FORM_YEAR}, à revérifier sur celui de {year + 1}."
    return text


def is_filed(year: int | None, today: date) -> bool:
    return bool(year) and today >= date(year + 1, 7, 1)      # the last departments file in early June


NUM = r"(?:[+-]?\d{1,3}(?:[ \u202f\u00a0]\d{3})*,\d{2}|[+-]?\d+\.\d{2})"   # « 3 000,00 » (rules.py) or 3000.00 (older sentences)


def _to_float(txt: str) -> float:
    return float(re.sub(r"[ \u202f\u00a0]", "", txt).replace(",", "."))


def biggest_amount(flag: str) -> float:
    """The écart named in the sentence; failing that, the largest amount it mentions."""
    m = re.search(r"[ÉéE]cart[^+\-\d]{0,40}(" + NUM + ")", flag) or re.search(r"total (" + NUM + ")", flag)
    if m:
        return abs(_to_float(m.group(1)))
    nums = [abs(_to_float(x)) for x in re.findall(NUM, flag)]
    return max(nums) if nums else 0.0


ANOTHER_BOX = re.compile(r"^(?:Option versement|Versement libératoire|Vous avez indiqué|Activité)")
THE_GAP = re.compile(r"^URSSAF .*[Éé]cart\b")
CORRECT_THE_GAP = re.compile(r"En cas d'écart confirmé")


def flag_sort_key(flag: str):
    """What may put the amount in another box, then the gap with the URSSAF and how it is corrected, then the other sentences without an
    amount (a reading, the whole dossier) in the order of the rules. Then the biggest amount."""
    amount = biggest_amount(flag)
    rank = 1 if THE_GAP.search(flag) else 2 if CORRECT_THE_GAP.search(flag) else 4 if amount else 0 if ANOTHER_BOX.search(flag) else 3
    return (rank, -amount)


def receipt_sort_key(r: dict):
    d = r.get("date") or ""
    return (not ISO_DATE.match(d), d)   # unreadable dates last


def receipt_row(r: dict) -> str:
    e = html.escape
    d = r.get("date") or ""
    marks = (" <em>(date non reconnue)</em>" if not ISO_DATE.match(d) else "") +             (" <em>(date de facture, relevé absent)</em>" if r.get("inferred_date") else "")
    return (f'<tr><td>{e(fr_date(d))}</td><td class="src">{fr_text(fr_dates(r["source"]))}{marks}</td>'
            f'<td class="n{" neg" if r["amount_ht"] < 0 else ""}">{fr_amount(r["amount_ht"])}</td></tr>')


def receipts_rows(receipts: list[dict], boxes: dict, year_txt: str) -> str:
    """One group of lines per box, with its total: each figure above can be added up by hand."""
    if not receipts:
        return f'<tbody><tr><td colspan="3" class="empty-row">Aucun encaissement retenu en {year_txt}.</td></tr></tbody>'
    e = html.escape
    total = lambda name, rs: f'<tr class="sum"><td></td><td class="src">{e(name)}</td><td class="n">{fr_amount(sum(r["amount_ht"] for r in rs))}</td></tr>'
    code_of = {BOX_CAT[c]: c for c in boxes if c in BOX_CAT}
    groups: dict = {}
    for r in sorted(receipts, key=receipt_sort_key):
        groups.setdefault(r["category"], []).append(r)
    out = []
    for cat in sorted(groups, key=lambda c: code_of.get(c, "~")):      # same order as the boxes, what has no box last
        code, kind = code_of.get(cat), CAT_FR.get(cat, "à classer")
        name, short = (f"Case {code} · {BOX_LABELS[code]}", f"case {code}") if code else (f"Sans case : {kind}", kind)
        out.append(f'<tbody><tr class="grp"><th colspan="3" scope="rowgroup">{e(name)}</th></tr>{"".join(receipt_row(r) for r in groups[cat])}{total(f"Total {short}", groups[cat])}</tbody>')
    if len(groups) > 1:
        out.append(f'<tbody>{total(f"Total encaissé {year_txt}", receipts)}</tbody>')
    return "".join(out)


PROOF_PREVIEW = 8      # payments listed under a row with a gap; the others are in the full list below


def bar(value: float | None, top: float) -> str:
    """An attribute of the drawing, not a style: the policy of the page blocks inline styles, and printers skip backgrounds."""
    width = min(100, max(0, 100 * value / top)) if value and top > 0 else 0
    return f'<svg class="bar" aria-hidden="true" focusable="false"><rect class="bg" width="100%" height="6" rx="3"/>{f"<rect width=\"{width:.2f}%\" height=\"6\" rx=\"3\"/>" if width else ""}</svg>'


def fr_gap(x: float) -> str:
    return ("+" if round(x, 2) > 0 else "") + fr_amount(round(x, 2) + 0.0)


def proof_block(row: dict) -> str:
    """What was received over the period, by name and date. The engine compares two totals: which payment explains the gap, it does not know."""
    e = html.escape
    payments = row.get("proof") or []
    shown = payments[:PROOF_PREVIEW]
    lines = dict.fromkeys((p["file"], p["text"]) for payment in shown for p in payment)
    listed = "".join(f"<dt>{e(f)}</dt><dd>{fr_text(t)}</dd>" for f, t in lines)
    more = len(payments) - len(shown)
    rest = f'<p class="more">{fr_text(f"et {plural(more, 'autre')} encaissement{'s' if more > 1 else ''}, dans « D\'où viennent les montants ».")}</p>' if more > 0 else ""
    return (f'<tr class="proof"><td colspan="4"><div><p>{fr_text("Encaissements retenus sur cette période. Impia ne sait pas d\'où vient l\'écart : à vérifier avant de déclarer.")}</p>'
            f'{f"<dl>{listed}</dl>" if listed else ""}{rest}</div></td></tr>')


def comparison_section(comparison: dict) -> str:
    """Declared to the URSSAF, cashed, gap: the rows are those rules.py compared, nothing is computed here but their total."""
    if not comparison:
        return ""
    e = html.escape
    rows, notes = comparison.get("rows") or [], comparison.get("notes") or []
    note = f'<p class="quiet">{fr_text(" ".join(notes))}</p>' if notes else ""
    title = "<h2>Déclaré à l'URSSAF et encaissé</h2>"
    if not rows:
        return title + note
    top = max([r["cashed"] for r in rows] + [r["declared"] or 0 for r in rows])
    cats = list(dict.fromkeys(r["category"] for r in rows))
    body = []
    for cat in cats:
        mine = [r for r in rows if r["category"] == cat]
        out = f'<tr class="grp"><th colspan="4" scope="rowgroup">{e({"BIC_VENTES": "Ventes", "BIC_SERVICES": "Prestations BIC", "BNC": "BNC"}.get(cat, "Toutes activités"))}</th></tr>' if len(cats) > 1 else ""
        for r in mine:
            declared = "absent" if r["declared"] is None else fr_amount(r["declared"])
            gap = '<span class="quiet">non comparé</span>' if r["gap"] is None else fr_gap(r["gap"])
            out += (f'<tr{" class=\"gap\"" if r["flagged"] else ""}><th scope="row">{e(r["period"])}</th><td class="decl"><b>{declared}</b>{bar(r["declared"], top)}</td>'
                    f'<td><b>{fr_amount(r["cashed"])}</b>{bar(r["cashed"], top)}</td><td class="n">{gap}</td></tr>')
            if r.get("note"):
                out += f'<tr class="say"><td colspan="4">{fr_text(r["note"])}</td></tr>'
            if r["flagged"]:
                out += proof_block(r)
        known = [r for r in mine if r["gap"] is not None]
        if len(mine) > 1 and known:
            declared, cashed = sum(r["declared"] for r in known), sum(r["cashed"] for r in known)
            out += (f'<tr class="sum"><th scope="row">Total{"" if len(known) == len(mine) else " comparé"}</th><td>{fr_amount(declared)}</td><td>{fr_amount(cashed)}</td>'
                    f'<td class="n">{fr_gap(cashed - declared)}</td></tr>')
        body.append(f"<tbody>{out}</tbody>")
    unit = "Trimestre" if rows[0]["period"][0] == "T" else "Période"
    return (f'{title}<div class="tbl"><table class="comp"><thead><tr><th scope="col"><span class="long">{unit}</span></th><th scope="col">Déclaré<span class="long"> à l\'URSSAF</span></th>'
            f'<th scope="col">Encaissé</th><th scope="col" class="n">Écart</th></tr></thead>{"".join(body)}</table></div>{note}')


def documents_section(documents: list[dict]) -> str:
    """One row per file given: read as what, did it count, what the reader noted (OCR, pages skipped, doubts)."""
    if not documents:
        return ""
    e = html.escape
    rows = []
    for s in documents:
        doubtful = s.get("confidence") is not None and s["confidence"] < DOUBTFUL
        marks = ["non pris en compte"] if not s.get("used") else ["lecture incertaine"] if doubtful else []
        notes = " ".join(n for n in (s.get("notes") or []) if n)
        remark = nb(" · ".join(marks) + (" — " if marks and notes else "") + notes)
        verified = " ".join(s.get("verified") or [])
        rows.append(f'<tr{"" if s.get("used") else " class=\"unused\""}><td class="src">{e(s.get("file") or "document")}</td>'
                    f'<td>{e(s.get("kind") or "")}<small>{fr_text(fr_dates(s.get("detail") or ""))}</small></td><td class="rem src">{e(remark)}{f'<small class="ok">{e(verified)}</small>' if verified else ""}</td></tr>')
    unread = sum(s.get("kind") == "Non lu" for s in documents)
    count = f"{len(documents) - unread} sur {len(documents)}" if unread else len(documents)
    return (f'<h2>Documents lus ({count})</h2><div class="tbl"><table class="docs"><colgroup><col><col class="c-kind"><col></colgroup>'
            f'<thead><tr><th>Fichier</th><th>Lu comme</th><th>Remarques</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


ASIDE_PREVIEW = 8


def aside_section(aside: list[dict]) -> str:
    """The credits the rules did not count, with the reason they had."""
    if not aside:
        return ""
    e = html.escape
    items = sorted(aside, key=receipt_sort_key)
    table = lambda xs: ('<table><colgroup><col class="c-date"><col><col class="c-amt"></colgroup><thead><tr><th scope="col">Reçu le</th><th scope="col">Mouvement et raison</th><th scope="col" class="n">Montant</th></tr></thead><tbody>'
        + "".join(f'<tr><td>{e(fr_date(a["date"]))}</td><td class="src">{fr_text(a["label"])}<small>{fr_text(a["why"])}</small></td><td class="n">{fr_amount(a["amount"])}</td></tr>' for a in xs) + "</tbody></table>")
    out = f'<h2>Mis de côté ({len(items)})</h2><p class="quiet">Reçu sur vos comptes, mais non compté dans la case.</p><div class="tbl aside">{table(items[:ASIDE_PREVIEW])}</div>'
    if len(items) > ASIDE_PREVIEW:
        out += f'<details class="excl-more"><summary>Voir les {len(items) - ASIDE_PREVIEW} autres</summary><div class="tbl aside">{table(items[ASIDE_PREVIEW:])}</div></details>'
    return out


def excluded_section(excluded: list[str]) -> str:
    if not excluded:
        return ""
    items = lambda xs: "".join(f"<li>{fr_text(x)}</li>" for x in xs)
    out = f'<h2>Non retenus ({len(excluded)})</h2><ul class="excl">{items(excluded[:EXCLUDED_PREVIEW])}</ul>'
    if len(excluded) > EXCLUDED_PREVIEW:
        out += (f'<details class="excl-more"><summary>Voir les {len(excluded) - EXCLUDED_PREVIEW} autres</summary>'
                f'<ul class="excl">{items(excluded[EXCLUDED_PREVIEW:])}</ul></details>')
    return out


def render(result: dict, title: str = "Récapitulatif 2042-C-PRO", generated: str | None = None) -> str:
    year = result.get("year")
    year_txt = str(year) if year else "année inconnue"
    boxes = result.get("boxes", {})
    receipts = result.get("receipts", [])
    flags = list(result.get("flags", []))
    excluded = result.get("excluded", [])
    vl = result.get("versement_liberatoire")
    today = datetime.strptime(generated, "%d/%m/%Y").date() if generated else date.today()
    filed = is_filed(year, today)
    e = html.escape
    activity, src = result.get("activity") or "", result.get("activity_source") or ""
    if src == "user" and activity:
        activity_txt = f" Activité : <strong>{e(activity)}</strong> (votre réponse)."
    elif src == "documents" and activity:
        activity_txt = f" Activité : <strong>{e(activity)}</strong> (lue dans vos documents)."
    elif src == "unknown" and activity:
        activity_txt = f" Activité : <strong>{e(activity)}</strong> (lue dans vos documents, sans mention BIC ni BNC : case à vérifier)."
    elif src == "unknown":
        activity_txt = " Activité : <strong>non précisée</strong> (ni indiquée, ni lisible dans vos documents)."
    else:
        activity_txt = ""
    if not year:
        flags.append("Année des revenus non déterminée : vérifiez que les documents concernent bien la même année.")

    box_html = "".join(box_block(c, v, receipts, filed) for c, v in sorted(boxes.items())) or (
        "<div class=\"empty\">Aucun montant calculé à partir de ces documents. Cela ne veut pas dire que vous n'avez rien à déclarer : voyez les points à vérifier et les mouvements "
        f"non retenus. Même sans aucun encaissement en {year_txt}, la déclaration de revenus reste obligatoire (service-public.fr, fiche F23267).</div>")
    if boxes and not filed:
        box_html += f'<p class="note">{fr_text(other_fields(boxes, year_txt))}</p>'

    flags_html = "".join(f'<div class="flag warn"><b>À vérifier</b><div>{fr_text(f)}</div></div>' for f in sorted(flags, key=flag_sort_key)) + \
                 "".join(f'<div class="flag info"><b>Information</b><div>{fr_text(f)}</div></div>' for f in result.get("info") or [])

    # excluded movements: their own section, never mixed with the receipts
    aside = result.get("aside") or []
    told = {a.get("said") for a in aside}
    excl_html = aside_section(aside) + excluded_section([x for i, x in enumerate(excluded) if i not in told])

    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)} · {year_txt}</title><style>{CSS}</style></head><body><div class="wrap">
<header><span class="brand">impia</span><span class="meta">Revenus {year_txt} · déclaration {year + 1 if year else "—"} · généré le {today:%d/%m/%Y}</span></header>
<h1>Votre <span class="nb">2042-C-PRO</span>, case par case.</h1>
<p class="sub">Montants calculés à partir de vos documents : chiffre d'affaires <strong>encaissé</strong> entre le 1er janvier et le 31 décembre {year_txt}, avant abattement.{activity_txt} Versement libératoire : <strong>{"oui" if vl else ("non" if vl is False else "non renseigné")}</strong>.</p>
<p class="note"><strong>Impia est en développement et peut se tromper. Ce récapitulatif n'est pas un conseil fiscal : contrôlez chaque montant avec vos documents.</strong></p>
<h2>{"Cases à comparer avec votre déclaration" if filed else "Cases à remplir"}</h2>{f'<p class="note">{fr_text(what_to_do(year, today))}</p>' if year else ""}{box_html}
<h2>Points à vérifier{"" if filed else " avant de déclarer"}</h2>{flags_html or '<div class="empty">Rien à signaler.</div>'}
{comparison_section(result.get("comparison") or {})}
<h2>D'où viennent les montants</h2>
<div class="tbl"><table><colgroup><col class="c-date"><col><col class="c-amt"></colgroup><thead><tr><th>Encaissé le</th><th>Source</th><th class="n">Montant retenu</th></tr></thead>{receipts_rows(receipts, boxes, year_txt)}</table></div>
{excl_html}
{documents_section(result.get("documents") or [])}
<footer>Impia ne constitue pas un conseil fiscal. Ce récapitulatif est une aide à la vérification : vous restez responsable de votre déclaration. En cas de doute sur votre situation, adressez-vous à votre service des impôts ou à un expert-comptable. Impia ne conserve ni vos documents ni ce récapitulatif.</footer>
</div></body></html>"""


def main():
    preds, case, out = sys.argv[1], sys.argv[2], sys.argv[3]
    data = json.loads(Path(preds).read_text(encoding="utf-8"))[case]
    Path(out).write_text(render(data, generated=date.today().strftime("%d/%m/%Y")), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
