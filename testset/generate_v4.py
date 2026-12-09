"""Synthetic cases 18-20: real bank CSV export layouts next to invoicing-tool invoices and the attestation wording.
The CSV shapes follow public help pages and open-source importers (2026-12-09): Qonto's French full export,
a Crédit-Agricole-style Windows-1252 file with preamble lines, a Revolut-Business-style file with a State
column. All names, numbers and identifiers are fictional. Invoices are PDFs (read by the model); the CSV is
read without any model, so these cases test the reader inside the whole pipeline: invoice-number matching
through a reference column, rejected or reverted rows, own-name transfers, encoding.

Run: python testset/generate_v4.py -> cases_v4/, expected_v4.csv/.md
Test: python -m pipeline.run --extractor mistral --cases testset/cases_v4 --expected testset/expected_v4.csv
"""
import csv, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from generate_v3 import invoicing_tool_invoice, urssaf_attestation, YEAR  # noqa: E402

OUT = Path(__file__).parent / "cases_v4"
SIRET = "000 000 000 00000"


def fr(x):
    """1 200,00 (French export style, no currency sign)."""
    return f"{x:,.2f}".replace(",", " ").replace(".", ",")


def case18(d):
    """Qonto-style French full export: positive amounts + 'Sens', a 'Statut' column with one rejected payment, the invoice number in 'Référence'."""
    who = "Nadia FICTIVE - Consultante data (BNC)"
    inv = [("F-2026-07", "2026-03-01", "2026-03-31", "ACME Conseil", 1200.0), ("F-2026-08", "2026-05-02", "2026-06-01", "Client X", 500.0),
           ("F-2026-11", "2026-09-10", "2026-10-10", "Coop Ouest", 2300.0)]
    for num, date, due, client, amt in inv:
        invoicing_tool_invoice(d / f"{num}.pdf", who, f"SIRET {SIRET} · 44000 Nantes", num, date, due, client, "Adresse fictive", [("Mission data", 1, amt)], 0)
    header = ["Statut", "Date de règlement (UTC)", "Date d'émission (UTC)", "Nom de la contrepartie", "Type d'opération", "Sens",
              "Montant total (TTC)", "Devise", "Montant TVA", "Référence"]
    rows = [["Réglé", "04-03-2026 10:22:11", "03-03-2026 18:00:00", "ACME CONSEIL", "Virement", "Crédit", fr(1200), "EUR", fr(0), "Facture F-2026-07"],
            ["Rejeté", "05-06-2026 10:00:00", "05-06-2026 09:00:00", "CLIENT X", "Virement", "Crédit", fr(500), "EUR", fr(0), "F-2026-08"],
            ["Réglé", "10-04-2026 09:00:00", "10-04-2026 09:00:00", "URSSAF", "Prélèvement", "Débit", fr(310.5), "EUR", fr(0), ""],
            ["Réglé", "02-10-2026 15:40:00", "02-10-2026 15:40:00", "COOP OUEST", "Virement", "Crédit", fr(2300), "EUR", fr(0), "F-2026-11 mission data"],
            ["Réglé", "15-07-2026 08:00:00", "15-07-2026 08:00:00", "NADIA FICTIVE", "Virement", "Crédit", fr(700), "EUR", fr(0), "Apport perso"]]
    with open(d / "export_qonto_2026.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";"); w.writerow(header); w.writerows(rows)
    urssaf_attestation(d / "attestation_fiscale_2026.pdf", "Nadia FICTIVE", SIRET, YEAR, False, [("Activités libérales (BNC)", 3500.0)])
    return {"5HQ": 3500.0}, "", "Qonto-style French CSV: 'Sens' column, one 'Rejeté' payment that must not count, invoice numbers in 'Référence', own-name transfer.", "F-2026-08 unpaid (rejected transfer), 'NADIA FICTIVE' 700 € excluded"


def case19(d):
    """Crédit-Agricole-style export: Windows-1252, three preamble lines, Débit euros / Crédit euros, quoted '1 640,00'."""
    who = "Paul TESTEUR - Plombier (BIC prestations)"
    inv = [("2026-004", "2026-02-10", "2026-03-12", "Mme Martin-Fictive", 850.0), ("2026-009", "2026-06-22", "2026-07-22", "Copropriété Les Lilas", 1640.0)]
    for num, date, due, client, amt in inv:
        invoicing_tool_invoice(d / f"facture_{num}.pdf", who, f"SIRET {SIRET} · 37000 Tours", num, date, due, client, "Adresse fictive", [("Intervention plomberie", 1, amt)], 0)
    text = ("Téléchargement du 09/12/2026;;;\nCompte Courant Professionnel n° 12345678901;;;\nSolde au 09/12/2026 : 3 210,40 €;;;\n;;;\n"
            "Date;Libellé;Débit euros;Crédit euros\n"
            '12/02/2026;VIR SEPA MME MARTIN-FICTIVE FACT 2026-004;;"850,00"\n'
            '05/05/2026;PRLV SEPA URSSAF;"412,00";\n'
            '03/07/2026;VIR SEPA COPRO LES LILAS 2026-009;;"1 640,00"\n'
            '20/08/2026;CB BRICO FICTIF;"89,90";\n')
    (d / "operations_2026.csv").write_bytes(text.encode("cp1252"))
    urssaf_attestation(d / "attestation_fiscale_2026.pdf", "Paul TESTEUR", SIRET, YEAR, False, [("Prestations de services commerciales ou artisanales (BIC)", 2490.0)])
    return {"5KP": 2490.0}, "", "Crédit-Agricole-style CSV: Windows-1252, preamble lines before the header, Débit/Crédit columns, quoted amounts with a thousands space.", ""


def case20(d):
    """Revolut-Business-style export: comma separated, 'State' with a REVERTED row, 'Orig amount' before 'Amount', invoice number in 'Reference'."""
    who = "Lea EXEMPLE - Graphiste (BIC prestations)"
    inv = [("INV-2026-01", "2026-01-12", "2026-02-11", "Studio Bleu", 900.0), ("INV-2026-02", "2026-04-03", "2026-05-03", "Maison Verte", 1500.0)]
    for num, date, due, client, amt in inv:
        invoicing_tool_invoice(d / f"{num}.pdf", who, f"SIRET {SIRET} · 13001 Marseille", num, date, due, client, "Adresse fictive", [("Identité visuelle", 1, amt)], 0)
    header = ["Date started (UTC)", "Date completed (UTC)", "ID", "Type", "State", "Description", "Reference", "Payer", "Orig currency", "Orig amount",
              "Payment currency", "Amount", "Total amount", "Fee", "Balance"]
    rows = [["2026-02-01 08:00:00", "2026-02-02 09:00:00", "a1", "TRANSFER", "COMPLETED", "Payment from STUDIO BLEU", "INV-2026-01", "STUDIO BLEU", "EUR", "900.00", "EUR", "900.00", "900.00", "0.00", "2900.00"],
            ["2026-02-03 08:00:00", "2026-02-03 09:00:00", "a2", "CARD_PAYMENT", "REVERTED", "Adobe", "", "", "EUR", "-120.00", "EUR", "-120.00", "-120.00", "0.00", "2900.00"],
            ["2026-03-15 08:00:00", "2026-03-15 08:00:00", "a3", "CARD_PAYMENT", "COMPLETED", "Adobe", "", "", "USD", "-26.00", "EUR", "-24.19", "-24.19", "0.00", "2875.81"],
            ["2026-05-06 08:00:00", "2026-05-07 09:00:00", "a4", "TRANSFER", "COMPLETED", "Payment from MAISON VERTE", "INV-2026-02", "MAISON VERTE", "EUR", "1500.00", "EUR", "1500.00", "1500.00", "0.00", "4375.81"],
            ["2026-07-05 08:00:00", "2026-07-05 08:00:00", "a5", "TRANSFER", "COMPLETED", "To URSSAF", "", "", "EUR", "-530.00", "EUR", "-530.00", "-530.00", "0.00", "3845.81"]]
    with open(d / "revolut_statement_2026.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(rows)
    urssaf_attestation(d / "attestation_fiscale_2026.pdf", "Lea EXEMPLE", SIRET, YEAR, False, [("Prestations de services commerciales ou artisanales (BIC)", 2400.0)])
    return {"5KP": 2400.0}, "", "Revolut-Business-style CSV: 'State' column with a REVERTED row to drop, 'Orig amount' column that must not be taken for the amount, invoice numbers in 'Reference'.", ""


def main():
    rows = []
    for name, fn in (("18_qonto_csv_reference", case18), ("19_banque_cp1252_preamble", case19), ("20_revolut_state_reference", case20)):
        d = OUT / name; d.mkdir(parents=True, exist_ok=True)
        for f in list(d.glob("*.pdf")) + list(d.glob("*.csv")):
            f.unlink()
        boxes, flag, goal, notes = fn(d)
        rows.append(dict(case=name, boxes="; ".join(f"{k}={v:.2f}" for k, v in boxes.items()), flag=flag, goal=goal, notes=notes))
    with open(OUT.parent / "expected_v4.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["case", "boxes", "flag", "goal", "notes"]); w.writeheader(); w.writerows(rows)
    with open(OUT.parent / "expected_v4.md", "w", encoding="utf-8") as f:
        f.write("# Expected values, bank CSV layouts (cases_v4, synthetic, 2026 income)\n\n| Case | Expected boxes | Must flag | What it tests | Exclusions |\n|---|---|---|---|---|\n")
        for r in rows:
            f.write(f"| {r['case']} | {r['boxes']} | {r['flag']} | {r['goal']} | {r['notes']} |\n")
    for r in rows:
        print(r["case"], r["boxes"])


if __name__ == "__main__":
    main()
