"""Smoke test against a running Impia app (local or deployed): pushes synthetic cases through the real API
and compares the boxes with the expected values.

  python -m app.smoke http://localhost:8765
  python -m app.smoke https://app.impia.fr --cases 01_services_simple 08_urssaf_ecart 14_ventes_avoir_csv

Only synthetic documents are ever sent. Exit code 1 when a case fails.
"""
from __future__ import annotations
import argparse, csv, json, sys, time, uuid, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETS = [(ROOT / "testset" / "cases", ROOT / "testset" / "expected.csv"),
        (ROOT / "testset" / "cases_v2", ROOT / "testset" / "expected_v2.csv")]
ANSWERS = {   # what a tester would click for each synthetic case: (activity, vl)
    "01_services_simple": ("prestations", False), "02_ventes_cutoff_fin_annee": ("ventes", False),
    "03_bnc_report_annee_precedente": ("bnc", False), "04_mixte_ventes_services": ("mixte", False),
    "05_vl_bic_services": ("prestations", True), "06_vl_bnc": ("bnc", True), "07_releve_seul_bruit": ("bnc", False),
    "08_urssaf_ecart": ("bnc", False), "09_tva_et_avoir": ("prestations", False), "10_acompte_partiel": ("prestations", False),
    "11_multiligne_tva_acomptes": ("prestations", False), "12_bnc_honoraires_vl_mensuel": ("bnc", True),
    "13_acompte_solde_2027": ("prestations", False), "14_ventes_avoir_csv": ("ventes", False),
}


def post_file(base: str, path: Path) -> dict | None:
    boundary = uuid.uuid4().hex
    ctype = "text/csv" if path.suffix.lower() == ".csv" else "application/pdf"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{path.name}\"\r\n"
            f"Content-Type: {ctype}\r\n\r\n").encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(base + "/api/extract", data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.load(r)["document"]
    except urllib.error.HTTPError as e:
        print(f"    {path.name}: HTTP {e.code} {e.read()[:120]!r}")
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--cases", nargs="*", help="case folder names; default: all 14")
    a = ap.parse_args()
    base = a.base.rstrip("/")
    with urllib.request.urlopen(base + "/api/health", timeout=30) as r:
        print("health:", json.load(r))
    expected = {}
    for cases_dir, exp in SETS:
        for row in csv.DictReader(open(exp, encoding="utf-8")):
            expected[row["case"]] = (cases_dir / row["case"], {k: float(v) for k, v in (p.split("=") for p in row["boxes"].split("; ") if p)}, bool(row["flag"]))
    wanted = a.cases or list(expected)
    passed = 0
    for name in wanted:
        folder, boxes, must_flag = expected[name]
        act, vl = ANSWERS.get(name, (None, None))
        t0 = time.time()
        docs = [d for p in sorted(list(folder.glob("*.pdf")) + list(folder.glob("*.csv"))) if (d := post_file(base, p))]
        req = urllib.request.Request(base + "/api/compute", data=json.dumps({"documents": docs, "activity": act, "vl": vl, "year": 2026}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            res = json.load(r)["result"]
        got = {k: v for k, v in res["boxes"].items() if v}
        ok = all(abs(got.get(k, -1e9) - v) < 1 for k, v in boxes.items()) and not (set(got) - set(boxes))
        if must_flag:
            ok = ok and any("urssaf" in f.lower() for f in res["flags"])
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'} {name}: expected {boxes} got {got} ({time.time() - t0:.0f}s, {len(docs)} docs)")
    print(f"\n{passed}/{len(wanted)}")
    sys.exit(0 if passed == len(wanted) else 1)


if __name__ == "__main__":
    main()
