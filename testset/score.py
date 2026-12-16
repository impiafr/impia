"""Score a pipeline run against expected.csv.

Usage: python score.py predictions.json
predictions.json = {"01_services_simple": {"boxes": {"5KP": 9700}, "flags": []}, ...}
A case passes only if every expected box matches to the euro, no extra box is filled,
and the URSSAF gap is flagged when expected (any flag containing "urssaf").
"""
import csv, json, sys
from pathlib import Path

HERE = Path(__file__).parent

def parse_boxes(s):
    return {k: float(v) for k, v in (p.split("=") for p in s.split("; ") if p)}

def main(pred_path, expected_path=None):
    preds = json.loads(Path(pred_path).read_text(encoding="utf-8"))
    passed, rows = 0, list(csv.DictReader(open(expected_path or HERE / "expected.csv", encoding="utf-8")))
    for r in rows:
        exp, p = parse_boxes(r["boxes"]), preds.get(r["case"])
        if p is None:
            print(f"MISS {r['case']}: no prediction"); continue
        got = {k: float(v) for k, v in p.get("boxes", {}).items() if float(v) != 0}
        problems = [f"{k}: expected {v:.2f}, got {got.get(k, 'nothing')}" for k, v in exp.items() if abs(got.get(k, -1e9) - v) >= 1]
        problems += [f"{k}: filled with {v:.2f} but should be empty" for k, v in got.items() if k not in exp]
        if r["flag"] and not any("urssaf" in f.lower() for f in p.get("flags", [])):
            problems.append("URSSAF gap not flagged")
        if problems:
            print(f"FAIL {r['case']}: " + " | ".join(problems))
        else:
            passed += 1; print(f"PASS {r['case']}")
    print(f"\nScore: {passed}/{len(rows)}")
    return passed, len(rows)

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else HERE / "predictions.json", sys.argv[2] if len(sys.argv) > 2 else None)
