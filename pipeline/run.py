"""Run the pipeline on every case folder and score it.

  python -m pipeline.run                       # baseline extractor (no LLM), 2026, testset/cases
  python -m pipeline.run --extractor mistral    # needs MISTRAL_API_KEY
  python -m pipeline.run --case 08_urssaf_ecart --verbose

Run from the impia/ folder (the one containing pipeline/ and testset/).
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from pipeline import rules  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--extractor", choices=["baseline", "mistral"], default="baseline")
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--cases", default=str(ROOT / "testset" / "cases"))
    ap.add_argument("--case", help="only this case folder")
    ap.add_argument("--out", default=str(ROOT / "testset" / "predictions.json"))
    ap.add_argument("--expected", default=str(ROOT / "testset" / "expected.csv"))
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--strict", action="store_true", help="exit 1 unless every case passes (CI)")
    ap.add_argument("--activity", help="what the user declared, e.g. 'prestations (BIC)', 'BNC', 'ventes + prestations'")
    ap.add_argument("--vl", choices=["oui", "non"], help="versement libératoire, as told by the user")
    a = ap.parse_args()
    vl = None if a.vl is None else a.vl == "oui"

    if a.extractor == "mistral":
        from pipeline.extract_mistral import extract
    else:
        from pipeline.extract_baseline import extract

    preds = {}
    for case_dir in sorted(Path(a.cases).iterdir()):
        if not case_dir.is_dir() or (a.case and case_dir.name != a.case):
            continue
        docs = [extract(str(p)) for p in sorted(case_dir.glob("*.pdf"))]
        if any(case_dir.glob("*.csv")):
            from pipeline.extract_csv import extract as extract_csv
            docs += [extract_csv(str(p)) for p in sorted(case_dir.glob("*.csv"))]
        if any(case_dir.glob("*.xlsx")):
            from pipeline.extract_xlsx import extract as extract_xlsx
            docs += [extract_xlsx(str(p)) for p in sorted(case_dir.glob("*.xlsx"))]
        res = rules.compute(docs, a.year, activity=a.activity, vl=vl)
        preds[case_dir.name] = res.to_dict()
        if a.verbose:
            print(f"\n== {case_dir.name} ==")
            for d in docs:
                print(f"  {Path(d.file).name}: {d.doc_type}" + (f" {d.invoice.number} {d.invoice.date} HT {d.invoice.total_ht} {d.invoice.lines[0].category}" if d.invoice else ""))
            print("  boxes:", res.boxes)
            for r in res.receipts:
                print(f"    + {r.amount_ht:9.2f} {r.category:13} {r.date}  {r.source}")
            for e in res.excluded:
                print("    - " + e)
            for f in res.flags:
                print("    ! " + f)
    Path(a.out).write_text(json.dumps(preds, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nwrote {a.out} ({len(preds)} cases)")

    sys.argv = ["score.py", a.out]
    sys.path.insert(0, str(ROOT / "testset"))
    import score  # noqa: E402
    passed, total = score.main(a.out, a.expected)
    if a.strict and passed < total:
        sys.exit(1)


if __name__ == "__main__":
    main()
