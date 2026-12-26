"""Is a running Impia app all right, local or deployed? One line per check, exit code 1 when one fails.

  python -m app.smoke http://localhost:8765
  python -m app.smoke https://app.impia.fr --pause 2 --invite <code>          # stay under the 30 requests a minute of the firewall
  python -m app.smoke https://app.impia.fr --cases 01_services_simple 08_urssaf_ecart

First what no unit test can see: the configuration, the headers, what must not be served. No document leaves for a site whose model is not
Mistral's European endpoint. Then the example, a scanned page, and the synthetic dossiers: every file must be read, and the boxes be the
expected ones with the answers a tester would click and with the page left as it opens.
Only synthetic documents are sent, and the header X-Impia-Test keeps the run out of the usage counters. A 429 is waited out.
"""
from __future__ import annotations
import argparse, csv, functools, io, json, re, sys, time, urllib.error, urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit

print = functools.partial(print, flush=True)                 # a redirected log can be followed during the run
ROOT = Path(__file__).resolve().parents[1]
EUROPE = "api.eu.mistral.ai"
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


class Site:
    def __init__(self, base: str, invite: str = "", pause: float = 0.0):
        self.base, self.pause, self.failed = base.rstrip("/"), pause, 0
        self.headers = {"X-Impia-Test": "1", **({"X-Impia-Invite": invite} if invite else {})}
        self.local = urlsplit(self.base).hostname in ("localhost", "127.0.0.1")

    def ask(self, path: str, data: bytes | None = None, **headers):
        """(status, headers, body). Nothing raises: a site that does not answer is a status 0."""
        time.sleep(self.pause)
        for attempt in range(3):
            try:
                req = urllib.request.Request(self.base + path, data=data, headers={**self.headers, **headers})
                with urllib.request.urlopen(req, timeout=180) as r:
                    return r.status, r.headers, r.read()
            except urllib.error.HTTPError as e:
                if e.code != 429 or attempt == 2:
                    return e.code, e.headers, e.read()
                print("    429, one minute of patience"); time.sleep(61)
            except OSError as e:
                return 0, {}, str(e).encode()

    def json(self, path: str, data=None, **headers) -> dict:
        try:
            return json.loads(self.ask(path, data, **headers)[2])
        except ValueError:
            return {}

    def check(self, ok, what: str, seen="") -> bool:
        self.failed += not ok
        print(f"{'PASS' if ok else 'FAIL'} {what}" + ("" if ok else f": {str(seen)[:300]}"))
        return bool(ok)

    def read(self, name: str, data: bytes) -> dict | None:
        """Exactly what the page sends: the raw file as the body, its name percent-encoded in a header."""
        ctype = {".csv": "text/csv", ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}.get(Path(name).suffix.lower(), "application/pdf")
        status, _, said = self.ask("/api/extract", data, **{"Content-Type": ctype, "X-Impia-Filename": quote(name)})
        if status != 200:
            print(f"    {name}: HTTP {status} {said[:160].decode('utf-8', 'replace')}")
        return json.loads(said)["document"] if status == 200 else None

    def compute(self, documents: list, activity, vl) -> dict:
        got = self.json("/api/compute", json.dumps({"documents": documents, "activity": activity, "vl": vl, "year": 2026}).encode(), **{"Content-Type": "application/json"})
        return got.get("result") or {"boxes": {}, "flags": [str(got)]}


def configuration(site: Site) -> bool:
    """What a deployment can get wrong. False: nothing must be sent there."""
    h = site.json("/api/health")
    print("health:", h)
    safe = site.check(h.get("status") == "ok" and h.get("stores_documents") is False, "the site answers and stores nothing", h)
    if not site.local:
        safe &= site.check(h.get("model_host") == h.get("ocr_host") == EUROPE, f"documents go to {EUROPE}", (h.get("model_host"), h.get("ocr_host")))
        site.check(h.get("extractor") == "mistral" and h.get("model_ready"), "the reader model is configured", (h.get("extractor"), h.get("model_ready")))
        site.check(h.get("version") != "local", "the system variables of Vercel reach the function (request budget, address of the visitor)", h.get("version"))
        site.check(h.get("counters"), "the usage counters are connected", h.get("counters"))
    safe &= site.check(not h.get("invite_only"), "the reader is open", "by invitation: --invite <code>, or a code it does not know")
    rules = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))["headers"]
    font = next((ROOT / "public" / "fonts").glob("*.woff2")).name
    for path in ("/", "/app.js", "/app.css", f"/fonts/{font}", "/demo/dossier.json", "/api/health"):
        status, got, _ = site.ask(path)
        wrong = [k["key"] for r in rules if re.fullmatch(r["source"], path) for k in r["headers"] if got.get(k["key"]) != k["value"]]
        site.check(status == 200 and not wrong, f"{path} is served with its headers", f"HTTP {status}, wrong or missing: {wrong}")
    served = [p for p in ("/docs", "/openapi.json", "/vercel.json", "/requirements.txt", "/app/api/index.py", "/pipeline/rules.py") if site.ask(p)[0] != 404]
    site.check(not served, "no source and no schema is served", served)
    return safe


SCANNED = ("DOCUMENT SYNTHÉTIQUE - DONNÉES FICTIVES\n\nFACTURE n° S-2026-7\nDate : 03/03/2026\nLéa EXEMPLE - Consultante (BNC)\nClient : Atelier Fictif\n\n"
           "Conseil en organisation     1 640,00 €\n\nTotal HT     1 640,00 €\nTVA non applicable, art. 293 B du CGI")


def scanned_invoice() -> bytes:
    """A picture of this invoice in a PDF, without a word of text: only an OCR can read it."""
    from PIL import Image, ImageDraw, ImageFont
    page = Image.new("L", (1240, 1754), 255)
    ImageDraw.Draw(page).multiline_text((120, 150), SCANNED, fill=0, font=ImageFont.load_default(34), spacing=24)
    out = io.BytesIO(); page.save(out, "PDF", resolution=150)
    return out.getvalue()


def expected() -> dict[str, tuple[Path, dict, bool]]:
    """Of each synthetic dossier: its folder, its boxes, and whether its turnover differs from the one declared to the URSSAF."""
    out = {}
    for cases, table in SETS:
        with open(table, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                boxes = dict(p.split("=") for p in row["boxes"].split("; ") if p)
                out[row["case"]] = (cases / row["case"], {k: float(v) for k, v in boxes.items()}, "gap" in row["flag"].lower())
    return out


def files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.suffix in (".pdf", ".csv", ".xlsx"))


def dossier(site: Site, name: str, folder: Path, boxes: dict, gap: bool) -> None:
    t0, paths = time.time(), files(folder)
    docs = [d for p in paths if (d := site.read(p.name, p.read_bytes()))]
    wrong = [f"{len(paths) - len(docs)} files not read"] if len(docs) < len(paths) else []
    for said, (activity, vl) in (("with the answers", ANSWERS[name]), ("with the page as it opens", (None, None))):
        res = site.compute(docs, activity, vl)
        got = {k: v for k, v in res["boxes"].items() if v}
        if got.keys() != boxes.keys() or any(abs(got[k] - v) >= 1 for k, v in boxes.items()):
            wrong.append(f"{said}, expected {boxes}, got {got} {res['flags'][:2]}")
        if gap != any(f.startswith("URSSAF T") for f in res["flags"]):
            wrong.append(f"{said}, gap with the URSSAF {'not seen' if gap else 'seen where there is none'}")
    site.check(not wrong, f"{name} ({len(paths)} files, {time.time() - t0:.0f} s)", " ; ".join(wrong))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--cases", nargs="*", help="case folder names; default: all 22")
    ap.add_argument("--pause", type=float, default=0.0, help="seconds to wait before each request")
    ap.add_argument("--invite", default="", help="an invitation code, when the reader asks for one")
    a = ap.parse_args(argv)
    site, known = Site(a.base, a.invite, a.pause), expected()
    if not configuration(site):
        print("\nNothing was sent."); return 1
    demo = site.json("/demo/dossier.json")
    res = site.compute(demo.get("documents", []), demo.get("activity"), demo.get("vl"))
    site.check(res["boxes"] == {"5HQ": 7500.0} and any(f.startswith("URSSAF T3") for f in res["flags"]), "the example gives its box and its gap", res)
    if not site.local:
        doc = site.read("scan.pdf", scanned_invoice()) or {}
        site.check((doc.get("invoice") or {}).get("total_ht") == 1640 and "OCR" in " ".join(doc["notes"]), "a scanned page is read, and says so", doc)
    for name in a.cases or known:
        dossier(site, name, *known[name])
    print(f"\n{f'{site.failed} FAILED' if site.failed else 'All good'}")
    return 1 if site.failed else 0


if __name__ == "__main__":
    sys.exit(main())
