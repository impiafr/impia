"""Synthetic cases 21-22: the paper-style PDF statement of a traditional French bank, the layout testers without
a CSV export will bring. Unsigned amounts whose direction is only given by the column (Débit or Crédit), dates
printed « 06.01 » without a year under a period header, labels continued on a second line, outgoing transfers
that read « VIR SEPA <name> » exactly like incoming ones, totals and balances in the same columns.
The layout is generic (no bank's name, logo or wording is copied); all names, numbers and identifiers are fictional.

Run: python testset/generate_v5.py -> cases_v5/, expected_v5.csv/.md
Test: python -m pipeline.run --extractor mistral --cases testset/cases_v5 --expected testset/expected_v5.csv
"""
import csv, sys
from pathlib import Path
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).parent))
from generate_v3 import invoicing_tool_invoice, stamp, urssaf_attestation, YEAR  # noqa: E402

OUT = Path(__file__).parent / "cases_v5"
SIRET = "000 000 000 00000"
ROWS_PER_PAGE = 12


def plain(x):
    """1 200,00: a statement column has no currency sign."""
    return f"{x:,.2f}".replace(",", " ").replace(".", ",")


def paper_statement(path, holder, start, end, opening, rows, credit_first=False, sep="."):
    """rows = [(iso date, [label lines], signed amount)]. Dates are printed DD.MM; the year is only in the header.
    The table header is repeated on every page, as banks do."""
    c = canvas.Canvas(str(path), pagesize=A4)
    fr_day = lambda iso, year=True: sep.join([iso[8:10], iso[5:7]] + ([iso[:4]] if year else []))
    first, second = ("Crédit", "Débit") if credit_first else ("Débit", "Crédit")
    right = {first: 470, second: 550}
    balance, debits, credits, y = opening, 0.0, 0.0, 0

    def head():
        stamp(c)
        c.setFont("Helvetica-Bold", 13); c.drawString(40, 792, "RELEVÉ DE COMPTE PROFESSIONNEL")
        c.setFont("Helvetica", 9); c.drawString(40, 776, f"BANQUE FICTIVE DE TEST · Titulaire : {holder}")
        c.drawString(40, 764, f"Période du {fr_day(start)} au {fr_day(end)} · Compte n° 00000 00000 00000000000 00")
        c.setFont("Helvetica-Bold", 8.5)
        for x, h in ((40, "Date"), (85, "Valeur"), (130, "Nature des opérations")):
            c.drawString(x, 735, h)
        for h, x in right.items():
            c.drawRightString(x, 735, h)
        c.line(40, 731, 555, 731); c.setFont("Helvetica", 8.5)
        return 716

    y = head()
    c.drawString(130, y, f"SOLDE CREDITEUR AU {fr_day(start)}"); c.drawRightString(right["Crédit"], y, plain(balance)); y -= 16
    for i, (d, label, amount) in enumerate(sorted(rows)):
        if i and i % ROWS_PER_PAGE == 0:
            c.showPage(); y = head()
        c.drawString(40, y, fr_day(d, False)); c.drawString(85, y, fr_day(d, False)); c.drawString(130, y, label[0])
        c.drawRightString(right["Crédit" if amount > 0 else "Débit"], y, plain(abs(amount))); y -= 11
        for more in label[1:]:
            c.drawString(138, y, more); y -= 11
        y -= 5; balance += amount
        debits, credits = debits - min(amount, 0), credits + max(amount, 0)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(130, y, "TOTAL DES OPERATIONS"); c.drawRightString(right["Débit"], y, plain(debits)); c.drawRightString(right["Crédit"], y, plain(credits)); y -= 16
    c.drawString(130, y, f"SOLDE CREDITEUR AU {fr_day(end)}"); c.drawRightString(right["Crédit"], y, plain(balance))
    c.save()


def case21(d):
    """BNC. The first statement straddles New Year: 1 100 € cashed on 18.12 belongs to 2025, 900 € cashed on 06.01 to 2026."""
    who = "Ines FICTIVE - Consultante qualité (BNC)"
    inv = [("2025-031", "2025-11-20", "2025-12-20", "Atelier Nord", 1100.0), ("2025-034", "2025-12-08", "2026-01-07", "Coop Sud", 900.0),
           ("2026-002", "2026-01-26", "2026-02-25", "Atelier Nord", 1640.0), ("2026-003", "2026-02-09", "2026-03-11", "Coop Sud", 2250.0)]
    for num, date, due, client, amt in inv:
        invoicing_tool_invoice(d / f"facture_{num}.pdf", who, f"SIRET {SIRET} · 35000 Rennes", num, date, due, client, "Adresse fictive", [("Mission audit qualité", 1, amt)], 0)
    paper_statement(d / "releve_2026-01.pdf", "Ines FICTIVE", "2025-12-12", "2026-01-12", 1830.42, [
        ("2025-12-18", ["VIR SEPA ATELIER NORD", "FACT 2025-031"], 1100.0), ("2025-12-22", ["CB LIBRAIRIE FICTIVE 20/12"], -42.9),
        ("2026-01-05", ["VIR SEPA PAUL EXEMPLE", "LOYER BUREAU JANVIER"], -350.0), ("2026-01-06", ["VIR SEPA COOP SUD", "FACT 2025-034"], 900.0)])
    paper_statement(d / "releve_2026-03.pdf", "Ines FICTIVE", "2026-02-12", "2026-03-12", 2612.3, [
        ("2026-02-20", ["VIR SEPA ATELIER NORD", "FACT 2026-002"], 1640.0), ("2026-02-27", ["PRLV SEPA URSSAF", "ECHEANCE 02 2026"], -418.0),
        ("2026-03-04", ["VIR SEPA PAUL EXEMPLE", "LOYER BUREAU MARS"], -1350.0), ("2026-03-10", ["VIR SEPA COOP SUD", "FACT 2026-003"], 2250.0)])
    urssaf_attestation(d / "attestation_fiscale_2026.pdf", "Ines FICTIVE", SIRET, YEAR, False, [("Activités libérales (BNC)", 4790.0)])
    return {"5HQ": 4790.0}, "", "Paper-style bank PDF: Débit/Crédit columns without signs, « 06.01 » dates under a period that straddles New Year, two-line labels.", "2025-031 cashed 18/12/2025; two outgoing « VIR SEPA PAUL EXEMPLE » are not receipts"


def case22(d):
    """BIC services, statement only (no invoice): every credit counts, so a direction read wrongly shows in the box. Crédit column first, two pages."""
    rows = [("2026-04-02", ["VIR SEPA MME BERNARD-FICTIVE", "TAILLE HAIE"], 180.0), ("2026-04-03", ["VIR SEPA GARAGE EXEMPLE", "REPARATION CAMION"], -640.0),
            ("2026-04-07", ["VIR SEPA SCI LES ORMES", "ENTRETIEN T1"], 1200.0), ("2026-04-09", ["CB JARDINERIE FICTIVE 08/04"], -75.3),
            ("2026-04-13", ["VIR SEPA M LEROY-FICTIF", "TONTE AVRIL"], 95.0), ("2026-04-15", ["PRLV SEPA ASSURANCE TEST"], -58.2),
            ("2026-04-20", ["VIR SEPA LUC EXEMPLE", "AIDE CHANTIER"], -300.0), ("2026-04-22", ["REMISE CHEQUE 0000012"], 450.0),
            ("2026-04-27", ["VIR SEPA SYNDIC FICTIF", "ESPACES VERTS"], 2310.0), ("2026-05-04", ["CB STATION TEST 02/05"], -61.0),
            ("2026-05-06", ["VIR SEPA MME BERNARD-FICTIVE", "PLANTATION"], 220.0), ("2026-05-11", ["VIR SEPA PEPINIERE EXEMPLE", "PLANTS"], -1180.0),
            ("2026-05-18", ["VIR SEPA SCI LES ORMES", "ENTRETIEN MAI"], 400.0), ("2026-05-20", ["VIR SEPA LUC EXEMPLE", "AIDE CHANTIER"], -300.0),
            ("2026-05-26", ["VIR SEPA M LEROY-FICTIF", "TONTE MAI"], 95.0)]
    paper_statement(d / "releve_2026-05.pdf", "Hugo TESTEUR", "2026-04-01", "2026-05-31", 905.1, rows, credit_first=True, sep="/")
    total = sum(a for _, _, a in rows if a > 0)
    urssaf_attestation(d / "attestation_fiscale_2026.pdf", "Hugo TESTEUR", SIRET, YEAR, False, [("Prestations de services commerciales ou artisanales (BIC)", total)])
    return {"5KP": total}, "", "Paper-style bank PDF alone, Crédit column before Débit, two pages, outgoing and incoming transfers with the same wording.", ""


def main():
    rows = []
    for name, fn in (("21_releve_papier_annee", case21), ("22_releve_papier_seul", case22)):
        d = OUT / name; d.mkdir(parents=True, exist_ok=True)
        for f in d.glob("*.pdf"):
            f.unlink()
        boxes, flag, goal, notes = fn(d)
        rows.append(dict(case=name, boxes="; ".join(f"{k}={v:.2f}" for k, v in boxes.items()), flag=flag, goal=goal, notes=notes))
    with open(OUT.parent / "expected_v5.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["case", "boxes", "flag", "goal", "notes"]); w.writeheader(); w.writerows(rows)
    with open(OUT.parent / "expected_v5.md", "w", encoding="utf-8") as f:
        f.write("# Expected values, paper-style bank PDF (cases_v5, synthetic, 2026 income)\n\n| Case | Expected boxes | Must flag | What it tests | Exclusions |\n|---|---|---|---|---|\n")
        for r in rows:
            f.write(f"| {r['case']} | {r['boxes']} | {r['flag']} | {r['goal']} | {r['notes']} |\n")
    for r in rows:
        print(r["case"], r["boxes"])


if __name__ == "__main__":
    main()
