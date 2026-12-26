"""Build public/demo/dossier.json: the example dossier the page offers to visitors who have no documents at hand.

  python -m app.demo          # from impia/ ; needs reportlab (requirements-dev.txt)

Source: synthetic case 08 (testset/generate.py) and three things a real year holds: a transfer from her savings account, a refund,
an invoice of December paid in January. The PDF are drawn by the generator of the test set and read by the readers of the app that
use no model, so the file contains only invented names and amounts, and nothing in it is typed by hand. The page posts it to
/api/compute as it would post real extractions; no model call is involved, which also makes it the first thing to try after a deployment.
"""
from __future__ import annotations
import json, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pypdf import PdfReader  # noqa: E402
from pipeline import invoice_reader, statement_reader, urssaf_reader  # noqa: E402
from pipeline.checks import check  # noqa: E402
from pipeline.extract_mistral import join_pages, normalise_amounts  # noqa: E402
from pipeline.statement_columns import StatementReader  # noqa: E402

OUT = ROOT / "public" / "demo" / "dossier.json"
EXTRA_INVOICES = [("K-5", "2026-12-20", "PME Atlas", "Conseil", 1200, "BNC", "2027-01-12")]
EXTRA_MOVEMENTS = [("2026-06-15", "VIR DEPUIS MON LIVRET A", 500, False), ("2026-09-18", "REMBOURSEMENT CB BOUTIQUE EN LIGNE", 49, False)]


def draw(folder: Path) -> None:
    """The PDF of the example, by the generator of the test set."""
    from testset import generate as g
    base = next(c for c in g.CASES if c["id"] == "08_urssaf_ecart")
    case = {**base, "invoices": base["invoices"] + EXTRA_INVOICES, "bank_extra": EXTRA_MOVEMENTS}
    for invoice in case["invoices"]:
        g.invoice_pdf(case, invoice, folder / f"facture_{invoice[0]}.pdf")
    for year, name in ((g.YEAR, f"releve_{g.YEAR}.pdf"), (g.YEAR + 1, f"releve_{g.YEAR + 1}_janv-fev.pdf")):
        g.bank_pdf(case, folder / name, year)
    g.urssaf_pdf(case, folder / "urssaf_recap.pdf", g.expected(case)[1])


def read(path: Path) -> dict:
    page_text = StatementReader().page_text
    text = normalise_amounts(join_pages([page_text(p) for p in PdfReader(path).pages]))
    doc = next(filter(None, (reader.read(text, path.name) for reader in (statement_reader, invoice_reader, urssaf_reader))), None)
    if doc is None:
        raise SystemExit(f"{path.name}: no reader without a model reads it")
    check(doc, text)
    return doc.to_dict()


def build() -> dict:
    with tempfile.TemporaryDirectory() as folder:
        draw(Path(folder))
        docs = [read(p) for p in sorted(Path(folder).glob("*.pdf"))]
    return {"title": "Exemple : consultante en activité libérale (micro-BNC), revenus 2026",
            "note": "Dossier fictif généré pour la démonstration. Les factures, les relevés et le récapitulatif URSSAF sont inventés ; l'écart URSSAF du 3e trimestre est volontaire. "
                    "Activité et versement libératoire non indiqués : le moteur les lit sur les documents.",
            "activity": None, "vl": None, "year": 2026, "documents": docs}


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    data = build()
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {OUT} ({len(data['documents'])} documents, {OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
