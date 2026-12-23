"""Smoke test against a running Impia app (local or deployed): pushes synthetic cases through the real API
and compares the boxes with the expected values.

  python -m app.smoke http://localhost:8765
  python -m app.smoke https://app.impia.fr --cases 01_services_simple 08_urssaf_ecart 14_ventes_avoir_csv
  python -m app.smoke https://app.impia.fr --pause 1      # stay well under the 60 requests/minute limit

Only synthetic documents are ever sent. Exit code 1 when a case fails. Output is flushed line by line so a
redirected log can be followed while the run is in progress.
"""
from __future__ import annotations
import argparse, csv, functools, json, sys, time, urllib.error, urllib.request
from pathlib import Path
from urllib.parse import quote

print = functools.partial(print, flush=True)
ROOT = Path(__file__).resolve().parents[1]
SETS = [(ROOT / "testset" / "cases", ROOT / "testset" / "expected.csv"),
        (ROOT / "testset" / "cases_v2", ROOT / "testset" / "expected_v2.csv"),
        (ROOT / "testset" / "cases_v3", ROOT / "testset" / "expected_v3.csv"),
        (ROOT / "testset" / "cases_v4", ROOT / "testset" / "expected_v4.csv"),
        (ROOT / "testset" / "cases_v5", ROOT / "testset" / "expected_v5.csv")]
ANSWERS = {   # what a tester would click for each synthetic case: (activity, vl)
    "01_services_simple": ("prestations", False), "02_ventes_cutoff_fin_annee": ("ventes", False),
    "03_bnc_report_annee_precedente": ("bnc", False), "04_mixte_ventes_services": ("mixte", False),
    "05_vl_bic_services": ("prestations", True), "06_vl_bnc": ("bnc", True), "07_releve_seul_bruit": ("bnc", False),
    "08_urssaf_ecart": ("bnc", False), "09_tva_et_avoir": ("prestations", False), "10_acompte_partiel": ("prestations", False),
    "11_multiligne_tva_acomptes": ("prestations", False), "12_bnc_honoraires_vl_mensuel": ("bnc", True),
    "13_acompte_solde_2027": ("prestations", False), "14_ventes_avoir_csv": ("ventes", False),
    "15_neobank_ref_client": ("bnc", False), "16_mixte_tva_acompte": ("mixte", False), "17_vl_bnc_cutoff": ("bnc", True),
    "18_qonto_csv_reference": ("bnc", False), "19_banque_cp1252_preamble": ("prestations", False), "20_revolut_state_reference": ("prestations", False),
    "21_releve_papier_annee": ("bnc", False), "22_releve_papier_seul": ("prestations", False),
}


def post_file(base: str, path: Path, pause: float) -> dict | None:
    """Exactly what the page sends: the raw file as the body, its name percent-encoded in a header."""
    ctype = {".csv": "text/csv", ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}.get(path.suffix.lower(), "application/pdf")
    req = urllib.request.Request(base + "/api/extract", data=path.read_bytes(),
                                 headers={"Content-Type": ctype, "X-Impia-Filename": quote(path.name)})
    time.sleep(pause)
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.load(r)["document"]
    except urllib.error.HTTPError as e:
        print(f"    {path.name}: HTTP {e.code} {e.read()[:120]!r}")
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--cases", nargs="*", help="case folder names; default: all 22")
    ap.add_argument("--pause", type=float, default=0.0, help="seconds to wait before each request")
    a = ap.parse_args()
    base = a.base.rstrip("/")
    with urllib.request.urlopen(base + "/api/health", timeout=30) as r:
        print("health:", json.load(r))
    expected = {}
    for cases_dir, exp in SETS:
        if not exp.exists():
            continue
        with open(exp, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                boxes = {k: float(v) for k, v in (p.split("=") for p in row["boxes"].split("; ") if p)}
                must_flag = row["flag"].strip().lower() not in ("", "0", "false", "non", "no")
                expected[row["case"]] = (cases_dir / row["case"], boxes, must_flag)
    wanted = a.cases or list(expected)
    passed = 0
    for name in wanted:
        folder, boxes, must_flag = expected[name]
        act, vl = ANSWERS.get(name, (None, None))
        t0 = time.time()
        docs = [d for p in sorted(list(folder.glob("*.pdf")) + list(folder.glob("*.csv")) + list(folder.glob("*.xlsx"))) if (d := post_file(base, p, a.pause))]
        req = urllib.request.Request(base + "/api/compute", data=json.dumps({"documents": docs, "activity": act, "vl": vl, "year": 2026}).encode(),
                                     headers={"Content-Type": "application/json"})
        time.sleep(a.pause)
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
