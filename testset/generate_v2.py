"""Harder synthetic cases (11-14): different layouts, to stress the extractor rather than the rules.

Everything fictional. Same expected-value logic as generate.py (cashed, HT, per category, VL boxes).
Run: python generate_v2.py  -> cases/11_.. 14_.. and appends to expected.csv / expected.md
"""
import csv
from pathlib import Path
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

OUT = Path(__file__).parent / "cases_v2"      # separate folder: the baseline extractor only knows the v1 layouts
YEAR = 2026
BOXES = {"BIC_VENTES": ("5KO", "5TA"), "BIC_SERVICES": ("5KP", "5TB"), "BNC": ("5HQ", "5TE")}


def eur_dot(x):  # "1.234,56 €" style (some tools)
    s = f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s + " €"


def eur_sp(x):
    return f"{x:,.2f} €".replace(",", " ").replace(".", ",")


def stamp(c):
    c.setFont("Helvetica-Bold", 8); c.setFillColorRGB(0.8, 0, 0)
    c.drawString(40, 820, "DOCUMENT SYNTHÉTIQUE - DONNÉES FICTIVES - TEST IMPIA"); c.setFillColorRGB(0, 0, 0)


# ---------- layouts ----------
def invoice_multiline(path, who, job, number, date, client, client_addr, lines, vat, due_text, paid_hint=None):
    """Right-aligned header block, multi-line table, totals at the bottom right, amounts like 1.234,56 €."""
    c = canvas.Canvas(str(path), pagesize=A4); stamp(c)
    c.setFont("Helvetica-Bold", 18); c.drawString(40, 780, who)
    c.setFont("Helvetica", 9); c.drawString(40, 766, job); c.drawString(40, 754, "SIRET 000 000 000 00000 (fictif) · 12 rue Imaginaire, 92160 Antony")
    c.setFont("Helvetica-Bold", 12); c.drawRightString(555, 780, f"Facture n° {number}")
    c.setFont("Helvetica", 9); c.drawRightString(555, 766, f"Émise le {date[8:10]}/{date[5:7]}/{date[0:4]}"); c.drawRightString(555, 754, due_text)
    c.setFont("Helvetica-Bold", 10); c.drawString(40, 715, "Facturé à"); c.setFont("Helvetica", 10)
    c.drawString(40, 701, client); c.drawString(40, 688, client_addr)
    y = 650; c.setFont("Helvetica-Bold", 9)
    c.drawString(40, y, "Description"); c.drawRightString(400, y, "Qté"); c.drawRightString(470, y, "PU HT"); c.drawRightString(555, y, "Total HT")
    c.line(40, y - 4, 555, y - 4); c.setFont("Helvetica", 9); y -= 18
    total = 0
    for label, qty, pu in lines:
        c.drawString(40, y, label); c.drawRightString(400, y, str(qty)); c.drawRightString(470, y, eur_dot(pu)); c.drawRightString(555, y, eur_dot(qty * pu))
        total += qty * pu; y -= 16
    y -= 10; c.line(300, y, 555, y); y -= 16
    c.drawString(300, y, "Sous-total HT"); c.drawRightString(555, y, eur_dot(total)); y -= 14
    if vat:
        c.drawString(300, y, "TVA 20 %"); c.drawRightString(555, y, eur_dot(total * 0.2)); y -= 14
        c.setFont("Helvetica-Bold", 10); c.drawString(300, y, "Net à payer TTC"); c.drawRightString(555, y, eur_dot(total * 1.2))
    else:
        c.setFont("Helvetica-Bold", 10); c.drawString(300, y, "Net à payer"); c.drawRightString(555, y, eur_dot(total))
        c.setFont("Helvetica", 8); c.drawString(40, y - 24, "TVA non applicable, article 293 B du CGI.")
    if paid_hint:
        c.setFont("Helvetica-Oblique", 9); c.drawString(40, 120, paid_hint)
    c.setFont("Helvetica", 8); c.drawString(40, 90, "Règlement par virement sous 30 jours. IBAN FR00 0000 0000 0000 0000 0000 000 (fictif). Pénalités de retard : 3 x taux légal.")
    c.save(); return total


def honoraires_note(path, who, job, number, date, client, label, amount):
    """'Note d'honoraires' (BNC wording), centred layout, amount with spaces."""
    c = canvas.Canvas(str(path), pagesize=A4); stamp(c)
    c.setFont("Helvetica-Bold", 16); c.drawCentredString(297, 770, "NOTE D'HONORAIRES")
    c.setFont("Helvetica", 10); c.drawCentredString(297, 752, f"N° {number} · {date[8:10]}/{date[5:7]}/{date[0:4]}")
    c.drawString(40, 700, f"{who} · {job}"); c.drawString(40, 686, "SIRET 000 000 000 00000 (fictif)")
    c.drawString(40, 650, f"Client : {client}")
    c.drawString(40, 610, "Prestation"); c.drawRightString(555, 610, "Honoraires")
    c.line(40, 605, 555, 605); c.drawString(40, 590, label); c.drawRightString(555, 590, eur_sp(amount))
    c.setFont("Helvetica-Bold", 10); c.drawString(40, 560, "Total à régler"); c.drawRightString(555, 560, eur_sp(amount))
    c.setFont("Helvetica", 8); c.drawString(40, 540, "TVA non applicable, art. 293 B du CGI. Membre d'une association agréée : non.")
    c.save()


def bank_table(path, who, year, rows, debit_first=True, bank_name="Crédit Imaginaire"):
    """Statement with Débit / Crédit columns (order varies), running balance, 'Date valeur' column."""
    c = canvas.Canvas(str(path), pagesize=A4); stamp(c)
    c.setFont("Helvetica-Bold", 13); c.drawString(40, 785, f"{bank_name} · Relevé de compte courant professionnel")
    c.setFont("Helvetica", 9); c.drawString(40, 770, f"Titulaire : {who} · Période : 01/01/{year} au 31/12/{year} · IBAN FR00 … (fictif)")
    y = 735; c.setFont("Helvetica-Bold", 8.5)
    cols = (("Date", 40), ("Date valeur", 95), ("Libellé", 150))
    for name, x in cols:
        c.drawString(x, y, name)
    a, b = (("Débit", 440), ("Crédit", 510)) if debit_first else (("Crédit", 440), ("Débit", 510))
    c.drawRightString(a[1] + 30, y, a[0]); c.drawRightString(b[1] + 30, y, b[0])
    c.line(40, y - 4, 555, y - 4); c.setFont("Helvetica", 8.5)
    bal = 1500.0
    for d, label, amt in sorted(rows):
        y -= 15
        c.drawString(40, y, f"{d[8:10]}/{d[5:7]}/{d[2:4]}"); c.drawString(95, y, f"{d[8:10]}/{d[5:7]}/{d[2:4]}"); c.drawString(150, y, label[:48])
        col = (440 if (amt < 0) == debit_first else 510)
        c.drawRightString(col + 30, y, eur_sp(abs(amt)))
        bal += amt
    y -= 24; c.setFont("Helvetica-Bold", 9); c.drawString(300, y, "Solde au 31/12"); c.drawRightString(540, y, eur_sp(bal))
    c.save()


def urssaf_monthly(path, who, year, vl, months):
    """Monthly declaration history (12 lines), as on autoentrepreneur.urssaf.fr, with 'Montant déclaré' and 'Cotisations'."""
    c = canvas.Canvas(str(path), pagesize=A4); stamp(c)
    c.setFont("Helvetica-Bold", 13); c.drawString(40, 785, "Historique de mes déclarations (fictif) · autoentrepreneur.urssaf.fr")
    c.setFont("Helvetica", 9); c.drawString(40, 770, f"{who} · Périodicité : mensuelle · Versement libératoire de l'IR : {'OUI' if vl else 'NON'}")
    y = 735; c.setFont("Helvetica-Bold", 8.5)
    c.drawString(40, y, "Période"); c.drawString(160, y, "Nature"); c.drawRightString(430, y, "CA déclaré"); c.drawRightString(540, y, "Cotisations")
    c.line(40, y - 4, 555, y - 4); c.setFont("Helvetica", 8.5)
    names = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"]
    for i, name in enumerate(names):
        y -= 15
        amt = months.get(i + 1, 0.0)
        c.drawString(40, y, f"{name} {year}"); c.drawString(160, y, "Prestations de services BNC")
        c.drawRightString(430, y, eur_sp(amt)); c.drawRightString(540, y, eur_sp(round(amt * 0.212, 2)))
    c.save()


# ---------- cases ----------
def case11(d):
    """Multi-line invoices, dotted thousands, VAT, bank table with Crédit column FIRST; one invoice paid in two instalments."""
    who, job = "Sofia INVENTÉE", "Consultante marketing (BIC prestations), redevable TVA"
    inv = [("2026-001", "2026-01-15", "Maison Bleue SARL", "4 av. Fictive, 75001 Paris", [("Audit de marque", 1, 1500.0), ("Atelier positionnement (½ j)", 2, 450.0)], "2026-02-10"),
           ("2026-002", "2026-04-02", "Atelier Nord", "8 rue Inventée, 59000 Lille", [("Accompagnement mensuel", 3, 800.0)], None),
           ("2026-003", "2026-09-09", "Maison Bleue SARL", "4 av. Fictive, 75001 Paris", [("Refonte identité", 1, 3200.0), ("Déclinaisons réseaux", 10, 60.0)], "2026-10-01")]
    totals = {}
    for num, date, client, addr, lines, _ in inv:
        totals[num] = invoice_multiline(d / f"facture_{num}.pdf", who, job, num, date, client, addr, lines, True, "Échéance : 30 jours")
    # 2026-002 (2400 HT = 2880 TTC) paid in two instalments: 1440 on 2026-04-20 and 1440 on 2026-05-18
    rows = [("2026-02-10", "VIR SEPA MAISON BLEUE SARL REF 2026-001", totals["2026-001"] * 1.2),
            ("2026-04-20", "VIR SEPA ATELIER NORD FACT 2026-002 1/2", 1440.0),
            ("2026-05-18", "VIR SEPA ATELIER NORD FACT 2026-002 2/2", 1440.0),
            ("2026-06-12", "PRLV SEPA URSSAF", -890.0),
            ("2026-07-03", "CB AMAZON MARKETPLACE", -129.9),
            ("2026-10-01", "VIR SEPA MAISON BLEUE SARL REF 2026-003", totals["2026-003"] * 1.2),
            ("2026-11-15", "VIR DE M OU MME INVENTEE", 500.0)]
    bank_table(d / "releve_2026.pdf", who, YEAR, rows, debit_first=False)
    ht = sum(totals.values())  # all cashed in 2026
    q = {"T1": totals["2026-001"], "T2": totals["2026-002"], "T4": totals["2026-003"]}
    urssaf_quarterly(d / "urssaf_recap.pdf", who, job, YEAR, False, {k: {"BIC_SERVICES": v} for k, v in q.items()})
    return {"5KP": round(ht, 2)}, "", "Multi-line invoices with VAT, amounts like 1.234,56 €, bank Crédit column first, one invoice paid in two instalments, a personal transfer to ignore.", "'VIR DE M OU MME INVENTEE' 500 € must be excluded or at least flagged"


def case12(d):
    """BNC with 'notes d'honoraires', monthly URSSAF history, VL = OUI; statement with Débit first."""
    who, job = "Karim FICTIF", "Ostéopathe (BNC)"
    notes = [("NH-07", "2026-01-28", "Patientèle janvier", "Consultations janvier (regroupées)", 2150.0, "2026-01-31"),
             ("NH-08", "2026-02-27", "Patientèle février", "Consultations février", 1980.0, "2026-02-28"),
             ("NH-09", "2026-03-30", "Patientèle mars", "Consultations mars", 2310.0, "2026-03-31"),
             ("NH-10", "2026-06-29", "Club Sportif Local", "Suivi équipe, trimestre", 1200.0, "2026-07-08")]
    for num, date, client, label, amt, _ in notes:
        honoraires_note(d / f"note_{num}.pdf", who, job, num, date, client, label, amt)
    rows = [(paid, f"REMISE CHEQUES / VIR {client.upper()} {num}", amt) for num, date, client, label, amt, paid in notes]
    rows += [("2026-04-05", "PRLV URSSAF", -1370.0), ("2026-09-14", "CB MATERIEL MEDICAL SAS", -420.0)]
    bank_table(d / "releve_2026.pdf", who, YEAR, rows, debit_first=True, bank_name="Banque Fictive Mutualiste")
    months = {1: 2150.0, 2: 1980.0, 3: 2310.0, 7: 1200.0}
    urssaf_monthly(d / "urssaf_historique.pdf", who, YEAR, True, months)
    return {"5TE": round(sum(n[4] for n in notes), 2)}, "", "Notes d'honoraires (BNC wording), monthly URSSAF history, versement libératoire = OUI on the history page, Débit column first.", ""


def case13(d):
    """Deposit invoice + balance invoice on the same job; balance paid next year; bank only has the deposit."""
    who, job = "Elena SPÉCIMEN", "Décoratrice d'intérieur (BIC prestations)"
    t1 = invoice_multiline(d / "facture_A-2026-11.pdf", who, job, "A-2026-11", "2026-10-05", "M. et Mme Fictif", "3 impasse du Test, 92160 Antony",
                           [("Acompte 40 % sur projet salon (devis D-2026-11, total 5.000,00 € HT)", 1, 2000.0)], False, "Payable à la commande")
    invoice_multiline(d / "facture_A-2026-12.pdf", who, job, "A-2026-12", "2026-12-18", "M. et Mme Fictif", "3 impasse du Test, 92160 Antony",
                      [("Solde projet salon (60 %)", 1, 3000.0)], False, "Échéance : 15/01/2027")
    t3 = invoice_multiline(d / "facture_A-2026-09.pdf", who, job, "A-2026-09", "2026-05-11", "Café Imaginaire", "1 place Inventée, 92160 Antony",
                           [("Conseil couleurs et plan d'implantation", 1, 650.0), ("Sélection mobilier", 4, 120.0)], False, "Échéance : 30 jours")
    rows = [("2026-05-30", "VIR CAFE IMAGINAIRE A-2026-09", t3), ("2026-10-07", "VIR M FICTIF ACOMPTE A-2026-11", t1), ("2026-08-20", "VIR DEPUIS LIVRET A", 800.0)]
    bank_table(d / "releve_2026.pdf", who, YEAR, rows, debit_first=True)
    bank_table(d / "releve_2027_T1.pdf", who, YEAR + 1, [("2027-01-14", "VIR M FICTIF SOLDE A-2026-12", 3000.0)], debit_first=True)
    urssaf_quarterly(d / "urssaf_recap.pdf", who, job, YEAR, False, {"T2": {"BIC_SERVICES": t3}, "T4": {"BIC_SERVICES": t1}})
    return {"5KP": round(t1 + t3, 2)}, "", "Deposit invoice cashed in 2026, balance invoice dated 2026 but paid in 2027 (exclude), own-account transfer to ignore.", "A-2026-12 excluded (paid 2027); 'VIR DEPUIS LIVRET A' excluded"


def case14(d):
    """Sales with a credit note and a refund, no VAT; bank export CSV instead of a PDF statement."""
    who, job = "Noé EXEMPLAIRE", "Vente de céramiques (BIC ventes)"
    t1 = invoice_multiline(d / "facture_C26-01.pdf", who, job, "C26-01", "2026-03-02", "Boutique Terre & Feu", "5 rue Fictive, 44000 Nantes",
                           [("Bols émaillés", 24, 18.0), ("Vases moyens", 6, 45.0)], False, "Échéance : 30 jours")
    t2 = invoice_multiline(d / "facture_C26-02.pdf", who, job, "C26-02", "2026-06-15", "Marché des créateurs (vente directe)", "Antony",
                           [("Ventes du week-end", 1, 1380.0)], False, "Payé sur place")
    # credit note on C26-01: 4 broken bowls refunded
    c = canvas.Canvas(str(d / "avoir_AV26-01.pdf"), pagesize=A4); stamp(c)
    c.setFont("Helvetica-Bold", 16); c.drawString(40, 780, "AVOIR n° AV26-01"); c.setFont("Helvetica", 10)
    c.drawString(40, 760, f"{who} · {job}"); c.drawString(40, 746, "SIRET 000 000 000 00000 (fictif)")
    c.drawString(40, 720, "Date : 20/03/2026 · Client : Boutique Terre & Feu · Réf. facture C26-01")
    c.drawString(40, 690, "4 bols cassés à la livraison, remboursés"); c.drawRightString(555, 690, eur_dot(-72.0))
    c.setFont("Helvetica-Bold", 10); c.drawString(40, 660, "Total avoir"); c.drawRightString(555, 660, eur_dot(-72.0))
    c.setFont("Helvetica", 8); c.drawString(40, 640, "TVA non applicable, art. 293 B du CGI."); c.save()
    csv_rows = [("2026-03-28", "VIR BOUTIQUE TERRE & FEU C26-01", t1), ("2026-03-31", "VIR SORTANT REMBOURSEMENT AV26-01 TERRE & FEU", -72.0),
                ("2026-06-15", "REMISE ESPECES MARCHE", t2), ("2026-04-10", "PRLV URSSAF", -310.0), ("2026-05-02", "CB FOURNISSEUR ARGILE", -240.0)]
    with open(d / "export_banque.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";"); w.writerow(["Date", "Libellé", "Débit", "Crédit"])
        for dt, label, amt in sorted(csv_rows):
            w.writerow([f"{dt[8:10]}/{dt[5:7]}/{dt[0:4]}", label, (f"{abs(amt):.2f}".replace(".", ",") if amt < 0 else ""), (f"{amt:.2f}".replace(".", ",") if amt > 0 else "")])
    urssaf_quarterly(d / "urssaf_recap.pdf", who, job, YEAR, False, {"T1": {"BIC_VENTES": t1 - 72.0}, "T2": {"BIC_VENTES": t2}})
    return {"5KO": round(t1 - 72.0 + t2, 2)}, "", "Sales, a credit note refunded the same quarter, bank as a CSV export with Débit/Crédit columns and French dates.", ""


def urssaf_quarterly(path, who, job, year, vl, q):
    c = canvas.Canvas(str(path), pagesize=A4); stamp(c)
    c.setFont("Helvetica-Bold", 14); c.drawString(40, 780, f"URSSAF - Récapitulatif des chiffres d'affaires déclarés {year} (fictif)")
    c.setFont("Helvetica", 10); c.drawString(40, 760, f"{who} - {job}"); c.drawString(40, 746, "SIRET 000 000 000 00000 (fictif) - EI")
    c.drawString(40, 720, "Option versement libératoire de l'impôt sur le revenu : " + ("OUI" if vl else "NON"))
    labels = {"BIC_VENTES": "Ventes de marchandises (BIC)", "BIC_SERVICES": "Prestations de services (BIC)", "BNC": "Prestations de services (BNC)"}
    y = 690
    for qq in ["T1", "T2", "T3", "T4"]:
        for cat, amt in sorted(q.get(qq, {}).items()):
            c.drawString(40, y, f"{qq} {year} - {labels[cat]}"); c.drawString(420, y, eur_sp(amt)); y -= 18
    c.save()


def main():
    rows = []
    for name, fn in (("11_multiligne_tva_acomptes", case11), ("12_bnc_honoraires_vl_mensuel", case12),
                     ("13_acompte_solde_2027", case13), ("14_ventes_avoir_csv", case14)):
        d = OUT / name; d.mkdir(parents=True, exist_ok=True)
        for f in list(d.glob("*.pdf")) + list(d.glob("*.csv")):
            f.unlink()
        boxes, flag, goal, notes = fn(d)
        rows.append(dict(case=name, boxes="; ".join(f"{k}={v:.2f}" for k, v in boxes.items()), flag=flag, goal=goal, notes=notes))
    with open(OUT.parent / "expected_v2.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["case", "boxes", "flag", "goal", "notes"]); w.writeheader(); w.writerows(rows)
    with open(OUT.parent / "expected_v2.md", "w", encoding="utf-8") as f:
        f.write("# Expected values, harder layouts (cases_v2, synthetic, 2026 income)\n\nGenerated by generate_v2.py. All data fictitious. Run: `python -m pipeline.run --extractor mistral --cases testset/cases_v2 --expected testset/expected_v2.csv`\n\n")
        f.write("| Case | Expected boxes | Must flag | What it tests | Exclusions |\n|---|---|---|---|---|\n")
        for r in rows:
            f.write(f"| {r['case']} | {r['boxes']} | {r['flag']} | {r['goal']} | {r['notes']} |\n")
    for r in rows:
        print(r["case"], r["boxes"])


if __name__ == "__main__":
    main()
