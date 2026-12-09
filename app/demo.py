"""Build public/demo/dossier.json: the example dossier the page offers to visitors who have no documents at hand.

  python -m app.demo          # from impia/

Source: synthetic case 08 (testset/cases/08_urssaf_ecart) read by the deterministic baseline extractor, so the
file contains only invented names and amounts. The page posts it to /api/compute as it would post real
extractions; no model call is involved, which also makes it the first thing to try after a deployment.
"""
from __future__ import annotations
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pipeline.extract_baseline import extract  # noqa: E402

CASE = ROOT / "testset" / "cases" / "08_urssaf_ecart"
OUT = ROOT / "public" / "demo" / "dossier.json"


def build() -> dict:
    docs = []
    for p in sorted(CASE.glob("*.pdf")):
        d = extract(str(p)).to_dict()
        d["file"] = p.name                      # never a local path
        docs.append(d)
    return {"title": "Exemple : consultante en activité libérale (micro-BNC), revenus 2026",
            "note": "Dossier fictif généré pour la démonstration. Les factures, le relevé et le récapitulatif URSSAF sont inventés ; l'écart URSSAF du 3e trimestre est volontaire.",
            "activity": "bnc", "vl": False, "year": 2026, "documents": docs}


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    data = build()
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {OUT} ({len(data['documents'])} documents, {OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
