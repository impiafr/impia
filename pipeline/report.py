"""Render the user-facing récapitulatif (HTML) from a rules.Result.

  python -m pipeline.report testset/predictions_baseline.json 08_urssaf_ecart out.html

Design follows the site (light, Fraunces + Figtree, one violet). Self-contained: fonts come from
the system fallback if the web fonts aren't available, nothing is fetched. No tax advice wording:
the page shows amounts, sources and points to check; the user declares.
"""
from __future__ import annotations
import json, sys, html
from pathlib import Path

BOX_LABELS = {
    "5KO": "Ventes de marchandises (micro-BIC)", "5KP": "Prestations de services (micro-BIC)", "5HQ": "Recettes (micro-BNC)",
    "5TA": "Ventes, versement libératoire", "5TB": "Prestations BIC, versement libératoire", "5TE": "Recettes BNC, versement libératoire",
}
CAT_FR = {"BIC_VENTES": "ventes", "BIC_SERVICES": "prestations BIC", "BNC": "BNC"}

CSS = """
:root{--bg:#F7F6F9;--paper:#fff;--ink:#141320;--ink-2:#5A5870;--muted:#8C8A9E;--line:rgba(20,19,32,.08);--line-2:rgba(20,19,32,.14);
--violet:#6B4EFF;--violet-ink:#5238E0;--violet-soft:#EEEAFF;--amber:#C9790A;--amber-soft:#FFF2DC;--green:#1E9D63;--green-soft:#E3F6EC;
--display:'Fraunces',Georgia,serif;--body:'Figtree',-apple-system,'Segoe UI',sans-serif;--mono:'Geist Mono','SF Mono',Consolas,monospace}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--ink);font-family:var(--body);font-size:16px;line-height:1.55;padding:32px 20px}
.wrap{max-width:860px;margin-inline:auto}
header{display:flex;justify-content:space-between;align-items:baseline;gap:16px;flex-wrap:wrap;margin-bottom:24px}
.brand{font-family:var(--display);font-size:26px;letter-spacing:-.02em}.brand i{font-style:normal;color:var(--violet)}
.meta{font-size:13px;color:var(--muted);font-family:var(--mono)}
h1{font-family:var(--display);font-weight:400;font-size:38px;line-height:1.05;letter-spacing:-.015em;margin:8px 0 6px}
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
table{width:100%;border-collapse:collapse;background:var(--paper);border:1px solid var(--line-2);border-radius:14px;overflow:hidden;font-size:14px}
th,td{text-align:left;padding:10px 14px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:500;background:#FBFAFD}
td.n{font-family:var(--mono);text-align:right;white-space:nowrap}
tr:last-child td{border-bottom:0}
.neg{color:var(--amber)}
.excl td{color:var(--muted)}
footer{margin-top:40px;padding-top:16px;border-top:1px solid var(--line-2);font-size:12.5px;color:var(--muted);line-height:1.6}
@media print{body{padding:0}.box,table{break-inside:avoid}}
"""


def fr_amount(x: float) -> str:
    s = f"{abs(x):,.2f}".replace(",", " ").replace(".", ",")
    return ("−" if x < 0 else "") + s + " €"


def fr_date(d: str) -> str:
    return f"{d[8:10]}/{d[5:7]}/{d[0:4]}" if len(d) >= 10 else d


def render(result: dict, title: str = "Récapitulatif 2042-C-PRO") -> str:
    year = result["year"]
    boxes = result.get("boxes", {})
    receipts = result.get("receipts", [])
    flags = result.get("flags", [])
    excluded = result.get("excluded", [])
    vl = result.get("versement_liberatoire")
    e = html.escape

    box_html = "".join(
        f'<div class="box"><span class="code">{e(c)}</span><div class="lbl">{e(BOX_LABELS.get(c, c))}<small>'
        f'{len([r for r in receipts if r["category"] and BOX_LABELS.get(c, "").lower()])} mouvements · hors TVA · avant abattement</small></div>'
        f'<span class="amt">{fr_amount(v)}</span></div>'
        for c, v in sorted(boxes.items())) or '<div class="empty">Aucun montant à déclarer pour l\'année.</div>'

    warn = [f for f in flags if "URSSAF" in f and "Écart" in f or "à confirmer" in f or "classée" in f]
    info = [f for f in flags if f not in warn]
    flags_html = "".join(f'<div class="flag warn"><i></i><div>{e(f)}</div></div>' for f in warn) + \
                 "".join(f'<div class="flag info"><i></i><div>{e(f)}</div></div>' for f in info)

    rows = "".join(
        f'<tr><td>{fr_date(r["date"])}</td><td>{e(r["source"])}{" <em>(date de facture, relevé absent)</em>" if r.get("inferred_date") else ""}</td>'
        f'<td>{e(CAT_FR.get(r["category"], r["category"]))}</td><td class="n{" neg" if r["amount_ht"] < 0 else ""}">{fr_amount(r["amount_ht"])}</td></tr>'
        for r in sorted(receipts, key=lambda r: r["date"]))
    excl_rows = "".join(f'<tr class="excl"><td colspan="4">{e(x)}</td></tr>' for x in excluded)
    total = sum(r["amount_ht"] for r in receipts)

    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)} · {year}</title><style>{CSS}</style></head><body><div class="wrap">
<header><span class="brand">imp<i>i</i>a</span><span class="meta">Revenus {year} · déclaration {year + 1} · généré le {{date}}</span></header>
<h1>Votre 2042-C-PRO, case par case.</h1>
<p class="sub">Montants calculés à partir de vos documents : chiffre d'affaires <strong>encaissé</strong> entre le 1er janvier et le 31 décembre {year}, hors TVA, avant abattement. Versement libératoire : <strong>{"oui" if vl else "non"}</strong>. Vous vérifiez, puis vous reportez vous-même ces montants sur impots.gouv.fr.</p>
<h2>Cases à remplir</h2>{box_html}
<h2>Points à vérifier avant de déclarer</h2>{flags_html or '<div class="empty">Rien à signaler.</div>'}
<h2>D'où viennent les montants</h2>
<table><thead><tr><th>Encaissé le</th><th>Source</th><th>Catégorie</th><th style="text-align:right">Montant HT</th></tr></thead><tbody>{rows}
<tr><td></td><td><strong>Total encaissé {year}</strong></td><td></td><td class="n"><strong>{fr_amount(total)}</strong></td></tr>{excl_rows}</tbody></table>
<footer>IMPIA ne constitue pas un conseil fiscal. Ce récapitulatif est une aide à la vérification : vous restez responsable de votre déclaration. En cas de doute sur votre situation, adressez-vous à votre service des impôts ou à un expert-comptable. Documents analysés puis supprimés ; aucune donnée n'est revendue.</footer>
</div></body></html>"""


def main():
    preds, case, out = sys.argv[1], sys.argv[2], sys.argv[3]
    data = json.loads(Path(preds).read_text(encoding="utf-8"))[case]
    from datetime import date
    page = render(data).replace("{date}", date.today().strftime("%d/%m/%Y"))
    Path(out).write_text(page, encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
