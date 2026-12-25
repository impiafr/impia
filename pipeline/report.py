"""Render the user-facing récapitulatif (HTML) from a rules.Result.

  python -m pipeline.report testset/predictions_baseline.json 08_urssaf_ecart out.html

Design follows the site (light, Fraunces + Figtree, one violet). Self-contained: fonts come from
the system fallback if the web fonts aren't available, nothing is fetched. No tax advice wording:
the page shows amounts, sources and points to check; the user declares.
"""
from __future__ import annotations
import json, re, sys, html
from datetime import date
from pathlib import Path
from .rules import BOXES
from .schema import DOUBTFUL

BOX_LABELS = {
    "5KO": "Ventes de marchandises (micro-BIC)", "5KP": "Prestations de services (micro-BIC)", "5HQ": "Recettes (micro-BNC)",
    "5TA": "Ventes, versement libératoire", "5TB": "Prestations BIC, versement libératoire", "5TE": "Recettes BNC, versement libératoire",
}
BOX_CAT = {code: cat for cat, codes in BOXES.items() for code in codes}   # "5KO" -> "BIC_VENTES", "5TE" -> "BNC"
CAT_FR = {"BIC_VENTES": "ventes", "BIC_SERVICES": "prestations BIC", "BNC": "BNC", "UNKNOWN": "à classer"}
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")

CSS = """
:root{--bg:#F7F6F9;--paper:#fff;--ink:#141320;--ink-2:#5A5870;--muted:#6A687E;--line:rgba(20,19,32,.08);--line-2:rgba(20,19,32,.14);
--violet:#6B4EFF;--violet-ink:#5238E0;--violet-soft:#EEEAFF;--amber:#955806;--amber-soft:#FFF2DC;--green:#14754A;--green-soft:#E3F6EC;
--display:'Fraunces',Georgia,serif;--body:'Figtree',-apple-system,'Segoe UI',sans-serif;--mono:'Geist Mono','SF Mono',Consolas,monospace}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--ink);font-family:var(--body);font-size:16px;line-height:1.55;padding:32px 20px}
.wrap{max-width:860px;margin-inline:auto}
header{display:flex;justify-content:space-between;align-items:baseline;gap:16px;flex-wrap:wrap;margin-bottom:24px}
.brand{font-family:var(--display);font-size:26px;letter-spacing:-.02em}.brand i{font-style:normal;color:var(--violet)}
.meta{font-size:13px;color:var(--muted);font-family:var(--mono)}
h1{font-family:var(--display);font-weight:400;font-size:38px;line-height:1.05;letter-spacing:-.015em;margin:8px 0 6px}
.nb{white-space:nowrap}
.sub{color:var(--ink-2);margin-bottom:28px}
h2{font-family:var(--body);font-weight:500;font-size:13px;letter-spacing:.1em;text-transform:uppercase;color:var(--muted);margin:32px 0 12px}
.box{display:grid;grid-template-columns:80px 1fr auto;gap:16px;align-items:center;padding:18px 20px;border:1px solid var(--line-2);border-radius:14px;background:var(--paper);margin-bottom:10px}
.code{font-family:var(--mono);font-weight:500;font-size:14px;color:var(--violet-ink);background:var(--violet-soft);border-radius:8px;text-align:center;padding:7px 0}
.box .lbl{font-weight:500}.box .lbl small{display:block;font-weight:400;color:var(--muted);font-size:13px}
.amt{font-family:var(--mono);font-size:22px;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.empty{color:var(--muted);font-size:14px;padding:12px 20px;border:1px dashed var(--line-2);border-radius:14px}
.flag{display:grid;grid-template-columns:auto 1fr;gap:12px;padding:14px 16px;border-radius:12px;font-size:14.5px;margin-bottom:8px}
.flag.warn{background:var(--amber-soft);border:1px solid rgba(201,121,10,.25);color:#5A3A08}.flag.warn i{background:var(--amber)}
.flag.info{background:var(--paper);border:1px solid var(--line-2);color:var(--ink-2)}.flag.info i{background:var(--muted)}
.flag i{width:9px;height:9px;border-radius:50%;margin-top:8px}
.tbl{overflow-x:auto;border:1px solid var(--line-2);border-radius:14px;background:var(--paper)}
table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:14px}
.c-date{width:96px}.c-cat{width:118px}.c-amt{width:136px}
th,td{text-align:left;padding:10px 14px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:500;background:#FBFAFD}
td.src{overflow-wrap:anywhere}
th.n{text-align:right}
td.n{font-family:var(--mono);text-align:right;white-space:nowrap}
td.empty-row{color:var(--muted);text-align:center;padding:18px}
tr:last-child td{border-bottom:0}
.neg{color:var(--amber)}
.c-kind{width:230px}.docs td small{display:block;color:var(--muted);font-size:12.5px;margin-top:2px}
.docs td small.ok{color:var(--green)}
tr.unused td{color:var(--amber)}.docs td.rem{font-size:13px;color:var(--ink-2)}
ul.excl{list-style:none;display:grid;gap:6px;font-size:13.5px;color:var(--muted)}
ul.excl li{padding:8px 12px;border:1px dashed var(--line-2);border-radius:10px;overflow-wrap:anywhere}
.excl-more{margin-top:8px}.excl-more summary{cursor:pointer;font-size:13.5px;color:var(--violet-ink);margin-bottom:8px}
footer{margin-top:40px;padding-top:16px;border-top:1px solid var(--line-2);font-size:12.5px;color:var(--muted);line-height:1.6}
@media (max-width:480px){.box{grid-template-columns:80px 1fr}.amt{grid-column:1/-1;font-size:20px}.c-date{width:78px}.c-cat{width:88px}.c-amt{width:104px}th,td{padding:8px 8px;font-size:13px}}
@media print{body{padding:0}.box,tr{break-inside:avoid}.tbl{overflow:visible}}
"""


def fr_amount(x: float) -> str:
    s = f"{abs(x):,.2f}".replace(",", " ").replace(".", ",")
    return ("−" if x < 0 else "") + s + " €"


def fr_date(d: str) -> str:
    """ISO 'YYYY-MM-DD…' -> 'DD/MM/YYYY'. Anything else is returned untouched (the caller marks it)."""
    return f"{d[8:10]}/{d[5:7]}/{d[0:4]}" if ISO_DATE.match(d or "") else (d or "")


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n > 1 else ''}"


EXCLUDED_PREVIEW = 5   # excluded movements shown before the "voir les N autres" fold


def box_block(code: str, value: float, receipts: list[dict]) -> str:
    e = html.escape
    n = len([r for r in receipts if r.get("category") == BOX_CAT.get(code)])
    label = BOX_LABELS.get(code)
    note = "" if label else " · à vérifier"
    if value < 0:   # rules.py never emits this; if it ever does, the user must not type a negative
        note += " · avoirs supérieurs aux encaissements"
        value = 0.0
    return (f'<div class="box"><span class="code">{e(code)}</span><div class="lbl">{e(label or "Case non reconnue")}<small>'
            f'{plural(n, "mouvement")} · hors TVA · avant abattement{note}</small></div>'
            f'<span class="amt">{fr_amount(value)}</span></div>')


def is_warning(flag: str) -> bool:
    """Amber (something to check) vs grey (information). Flags are the French sentences rules.py writes."""
    f = flag.lower()
    return (("urssaf" in f and "écart" in f) or "à confirmer" in f or "classée" in f or "avoirs" in f or "à vérifier" in f
            or f.startswith("activité non précisée") or f.startswith("vous avez indiqué"))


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


def receipt_sort_key(r: dict):
    d = r.get("date") or ""
    return (not ISO_DATE.match(d), d)   # unreadable dates last


def receipt_row(r: dict) -> str:
    e = html.escape
    d = r.get("date") or ""
    marks = (" <em>(date non reconnue)</em>" if not ISO_DATE.match(d) else "") +             (" <em>(date de facture, relevé absent)</em>" if r.get("inferred_date") else "")
    return (f'<tr><td>{e(fr_date(d))}</td><td class="src">{e(r["source"])}{marks}</td>'
            f'<td>{e(CAT_FR.get(r["category"], "à classer"))}</td><td class="n{" neg" if r["amount_ht"] < 0 else ""}">{fr_amount(r["amount_ht"])}</td></tr>')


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
        remark = " · ".join(marks) + (" — " if marks and notes else "") + notes
        verified = " ".join(s.get("verified") or [])
        rows.append(f'<tr{"" if s.get("used") else " class=\"unused\""}><td class="src">{e(s.get("file") or "document")}</td>'
                    f'<td>{e(s.get("kind") or "")}<small>{e(s.get("detail") or "")}</small></td><td class="rem src">{e(remark)}{f'<small class="ok">{e(verified)}</small>' if verified else ""}</td></tr>')
    return (f'<h2>Documents lus ({len(documents)})</h2><div class="tbl"><table class="docs"><colgroup><col><col class="c-kind"><col></colgroup>'
            f'<thead><tr><th>Fichier</th><th>Lu comme</th><th>Remarques</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def excluded_section(excluded: list[str]) -> str:
    if not excluded:
        return ""
    e = html.escape
    items = lambda xs: "".join(f"<li>{e(x)}</li>" for x in xs)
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
    generated = generated or date.today().strftime("%d/%m/%Y")
    e = html.escape
    activity, src = result.get("activity") or "", result.get("activity_source") or ""
    if src == "user" and activity:
        activity_txt = f" Activité : <strong>{e(activity)}</strong> (votre réponse)."
    elif src == "documents" and activity:
        activity_txt = f" Activité : <strong>{e(activity)}</strong> (lue dans vos documents)."
    elif src == "unknown":
        activity_txt = " Activité : <strong>non précisée</strong> (ni indiquée, ni lisible dans vos documents)."
    else:
        activity_txt = ""
    if not year:
        flags.append("Année des revenus non déterminée : vérifiez que les documents concernent bien la même année.")

    box_html = "".join(box_block(c, v, receipts) for c, v in sorted(boxes.items())) or '<div class="empty">Aucun montant à déclarer pour l\'année.</div>'

    warn = [f for f in flags if is_warning(f)]
    warn.sort(key=biggest_amount, reverse=True)      # the biggest écart first, stable otherwise
    info = [f for f in flags if f not in warn] + list(result.get("info", []))
    flags_html = "".join(f'<div class="flag warn"><i></i><div>{e(f)}</div></div>' for f in warn) + \
                 "".join(f'<div class="flag info"><i></i><div>{e(f)}</div></div>' for f in info)

    rows = "".join(receipt_row(r) for r in sorted(receipts, key=receipt_sort_key))
    total = sum(r["amount_ht"] for r in receipts)
    if receipts:
        rows += f'<tr><td></td><td><strong>Total encaissé {year_txt}</strong></td><td></td><td class="n"><strong>{fr_amount(total)}</strong></td></tr>'
    else:
        rows = f'<tr><td colspan="4" class="empty-row">Aucun encaissement retenu en {year_txt}.</td></tr>'

    # excluded movements: their own section, never mixed with the receipts
    excl_html = excluded_section(excluded)

    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)} · {year_txt}</title><style>{CSS}</style></head><body><div class="wrap">
<header><span class="brand">imp<i>i</i>a</span><span class="meta">Revenus {year_txt} · déclaration {year + 1 if year else "—"} · généré le {e(generated)}</span></header>
<h1>Votre <span class="nb">2042-C-PRO</span>, case par case.</h1>
<p class="sub">Montants calculés à partir de vos documents : chiffre d'affaires <strong>encaissé</strong> entre le 1er janvier et le 31 décembre {year_txt}, hors TVA, avant abattement.{activity_txt} Versement libératoire : <strong>{"oui" if vl else ("non" if vl is False else "non renseigné")}</strong>. Vous vérifiez, puis vous reportez vous-même ces montants sur impots.gouv.fr.</p>
<h2>Cases à remplir</h2>{box_html}
<h2>Points à vérifier avant de déclarer</h2>{flags_html or '<div class="empty">Rien à signaler.</div>'}
<h2>D'où viennent les montants</h2>
<div class="tbl"><table><colgroup><col class="c-date"><col><col class="c-cat"><col class="c-amt"></colgroup><thead><tr><th>Encaissé le</th><th>Source</th><th>Catégorie</th><th class="n">Montant HT</th></tr></thead><tbody>{rows}</tbody></table></div>
{documents_section(result.get("documents") or [])}
{excl_html}
<footer>IMPIA ne constitue pas un conseil fiscal. Ce récapitulatif est une aide à la vérification : vous restez responsable de votre déclaration. En cas de doute sur votre situation, adressez-vous à votre service des impôts ou à un expert-comptable. Documents analysés puis supprimés ; aucune donnée n'est revendue.</footer>
</div></body></html>"""


def main():
    preds, case, out = sys.argv[1], sys.argv[2], sys.argv[3]
    data = json.loads(Path(preds).read_text(encoding="utf-8"))[case]
    Path(out).write_text(render(data, generated=date.today().strftime("%d/%m/%Y")), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
