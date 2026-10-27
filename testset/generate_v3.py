"""Synthetic cases 15-17 shaped like the documents real testers will bring: a Qonto-style statement PDF,
an Abby/Indy-style invoice template, and the URSSAF "attestation fiscale" wording. Text layouts only;
all names, numbers and identifiers are fictional.

Run: python generate_v3.py -> cases_v3/, expected_v3.csv/.md
Test: python -m pipeline.run --extractor mistral --cases testset/cases_v3 --expected testset/expected_v3.csv
"""
import csv
from pathlib import Path
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

OUT = Path(__file__).parent / "cases_v3"
YEAR = 2026


def eur(x):
    return f"{x:,.2f}".replace(",", " ").replace(".", ",") + " €"


def eur_signed(x):
    return ("+" if x > 0 else "-") + eur(abs(x))


def stamp(c):
    c.setFont("Helvetica-Bold", 8); c.setFillColorRGB(0.8, 0, 0)
    c.drawString(40, 822, "DOCUMENT SYNTHÉTIQUE - DONNÉES FICTIVES - TEST IMPIA"); c.setFillColorRGB(0, 0, 0)


# ---------- layouts ----------
def neobank_statement(path, holder, iban_tail, year, rows):
    """Neobank export: single signed 'Montant' column, running balance, category tags, period header."""
    c = canvas.Canvas(str(path), pagesize=A4); stamp(c)
    c.setFont("Helvetica-Bold", 16); c.drawString(40, 790, "Relevé de compte")
    c.setFont("Helvetica", 9); c.drawString(40, 776, f"{holder} · Compte principal · IBAN FR76 **** **** **** {iban_tail}")
    c.drawString(40, 764, f"Période : 01/01/{year} → 31/12/{year} · Généré le 05/01/{year + 1} · Devise : EUR")
    y = 735; c.setFont("Helvetica-Bold", 8.5)
    for x, h in ((40, "Date"), (110, "Contrepartie"), (330, "Catégorie"), (430, "Montant"), (510, "Solde")):
        c.drawString(x, y, h)
    c.line(40, y - 4, 555, y - 4); c.setFont("Helvetica", 8.5)
    bal = 2410.55
    for d, label, cat, amt in sorted(rows):
        y -= 15; bal += amt
        c.drawString(40, y, f"{d[8:10]}/{d[5:7]}/{d[0:4]}"); c.drawString(110, y, label[:42]); c.drawString(330, y, cat)
        c.drawRightString(470, y, eur_signed(amt)); c.drawRightString(555, y, eur(bal))
    y -= 24; c.setFont("Helvetica-Bold", 9); c.drawString(300, y, "Solde final"); c.drawRightString(555, y, eur(bal))
    c.setFont("Helvetica", 7.5); c.drawString(40, 60, "Ce relevé est généré automatiquement. Les montants sont exprimés en euros TTC.")
    c.save()


def invoicing_tool_invoice(path, who, siret_city, number, date, due, client, client_addr, lines, vat_rate, paid_stamp=False, deposit_of=None):
    """Invoicing-tool template: logo block, meta grid, line table with Qté/PU/TVA/Total, totals box, legal footer."""
    c = canvas.Canvas(str(path), pagesize=A4); stamp(c)
    c.setFont("Helvetica-Bold", 20); c.drawString(40, 785, who.split(" - ")[0])
    c.setFont("Helvetica", 8.5); c.drawString(40, 770, who.split(" - ")[1]); c.drawString(40, 759, siret_city)
    c.setFont("Helvetica-Bold", 22); c.drawRightString(555, 785, "FACTURE")
    c.setFont("Helvetica", 9)
    for i, (k, v) in enumerate((("N°", number), ("Date d'émission", date), ("Date d'échéance", due), ("Conditions", "Virement, 30 jours"))):
        c.drawString(380, 760 - i * 12, k); c.drawRightString(555, 760 - i * 12, v)
    c.setFont("Helvetica-Bold", 9); c.drawString(40, 700, "CLIENT"); c.setFont("Helvetica", 9.5)
    c.drawString(40, 686, client); c.drawString(40, 674, client_addr)
    if paid_stamp:
        c.setFont("Helvetica-Bold", 26); c.setFillColorRGB(0.1, 0.6, 0.3); c.drawRightString(555, 690, "PAYÉE"); c.setFillColorRGB(0, 0, 0)
    y = 630; c.setFont("Helvetica-Bold", 8.5)
    for x, h in ((40, "Désignation"), (330, "Qté"), (380, "Prix unit. HT"), (460, "TVA"), (500, "Total HT")):
        c.drawString(x, y, h)
    c.line(40, y - 4, 555, y - 4); c.setFont("Helvetica", 9); y -= 16
    total = 0
    for label, qty, pu in lines:
        c.drawString(40, y, label[:52]); c.drawString(330, y, f"{qty:g}"); c.drawRightString(445, y, eur(pu))
        c.drawString(460, y, f"{vat_rate:g} %"); c.drawRightString(555, y, eur(qty * pu)); total += qty * pu; y -= 15
    if deposit_of:
        y -= 6; c.setFont("Helvetica-Oblique", 8.5); c.drawString(40, y, f"Acompte de 30 % sur devis n° {deposit_of} (total devis {eur(total / 0.3)} HT)"); y -= 10
    y -= 14; c.setFont("Helvetica", 9.5)
    c.drawString(380, y, "Total HT"); c.drawRightString(555, y, eur(total)); y -= 14
    c.drawString(380, y, f"TVA ({vat_rate:g} %)"); c.drawRightString(555, y, eur(total * vat_rate / 100)); y -= 14
    c.setFont("Helvetica-Bold", 11); c.drawString(380, y, "Total TTC"); c.drawRightString(555, y, eur(total * (1 + vat_rate / 100)))
    c.setFont("Helvetica", 7.5)
    foot = ("TVA non applicable, art. 293 B du CGI. " if vat_rate == 0 else "") + \
           "Pénalités de retard : 3 fois le taux d'intérêt légal. Indemnité forfaitaire pour frais de recouvrement : 40 €. Pas d'escompte pour paiement anticipé."
    c.drawString(40, 70, foot[:140]); c.drawString(40, 60, foot[140:])
    c.save(); return total


def urssaf_attestation(path, who, siret, year, vl, categories):
    """Wording close to the yearly 'attestation fiscale' micro-entrepreneurs download in February."""
    c = canvas.Canvas(str(path), pagesize=A4); stamp(c)
    c.setFont("Helvetica-Bold", 13); c.drawString(40, 790, "ATTESTATION FISCALE (fictive, format de test)")
    c.setFont("Helvetica", 9); c.drawString(40, 774, "Urssaf · Micro-entrepreneur · Document à conserver, à utiliser pour votre déclaration de revenus")
    c.setFont("Helvetica", 10)
    c.drawString(40, 740, f"{who}"); c.drawString(40, 726, f"SIRET : {siret}")
    c.drawString(40, 700, f"Montants de chiffre d'affaires ou de recettes déclarés au titre de l'année {year} :")
    y = 676
    for label, amt in categories:
        c.drawString(60, y, f"- {label}"); c.drawRightString(555, y, eur(amt)); y -= 16
    y -= 8
    c.drawString(40, y, f"Option pour le versement libératoire de l'impôt sur le revenu : {'OUI' if vl else 'NON'}."); y -= 16
    c.setFont("Helvetica", 8.5)
    c.drawString(40, y, "Ces montants correspondent aux déclarations effectuées. Ils sont à reporter dans la déclaration complémentaire de revenus (2042-C-PRO),"); y -= 12
    c.drawString(40, y, "rubrique « Revenus industriels et commerciaux professionnels » ou « Revenus non commerciaux professionnels » selon votre activité.")
    c.save()


# ---------- cases ----------
def case15(d):
    """Neobank statement (signed amounts, tags, balance), invoicing-tool invoices without VAT, attestation. Client pays with a reference that
    is NOT the invoice number ('REF 4471-A'): matching must fall back on amount + client name."""
    who = "Mila FICTIVE - Rédactrice web (BNC)"; siret = "000 000 000 00000"
    inv = [("F-2026-0007", "2026-02-02", "2026-03-04", "Agence Lumen", "14 rue Test, 69001 Lyon", [("Rédaction 12 fiches produit", 12, 45.0)], 540.0),
           ("F-2026-0012", "2026-05-15", "2026-06-14", "Studio Karo", "2 allée Fictive, 33000 Bordeaux", [("Refonte éditoriale site", 1, 1850.0), ("Relecture", 2, 60.0)], 1970.0),
           ("F-2026-0019", "2026-10-01", "2026-10-31", "Agence Lumen", "14 rue Test, 69001 Lyon", [("Newsletter mensuelle (4)", 4, 190.0)], 760.0)]
    for num, date, due, client, addr, lines, _ in inv:
        invoicing_tool_invoice(d / f"{num}.pdf", who, f"SIRET {siret} · 69001 Lyon", num, date, due, client, addr, lines, 0)
    rows = [("2026-02-27", "AGENCE LUMEN REF 4471-A", "Revenus", 540.0), ("2026-06-10", "STUDIO KARO F-2026-0012", "Revenus", 1970.0),
            ("2026-10-28", "AGENCE LUMEN REF 4471-B", "Revenus", 760.0), ("2026-04-05", "URSSAF", "Charges", -612.4),
            ("2026-07-19", "NOTION LABS", "Logiciels", -9.6), ("2026-09-01", "VIR MILA FICTIVE", "Virement interne", 900.0)]
    neobank_statement(d / "releve_qonto_style_2026.pdf", "Mila FICTIVE", "1234", YEAR, rows)
    urssaf_attestation(d / "attestation_fiscale_2026.pdf", who.split(" - ")[0], siret, YEAR, False, [("Activités libérales (BNC)", 3270.0)])
    return {"5HQ": 3270.0}, "", "Neobank-style statement with signed amounts and tags, invoicing-tool invoices, attestation wording. Two payments carry a client reference instead of the invoice number; one own-name transfer to exclude.", "'VIR MILA FICTIVE' 900 € excluded"


def case16(d):
    """Mixed BIC with VAT: invoicing-tool invoices at 20 %, a PAID stamp, a deposit invoice; neobank statement in TTC; attestation with two lines."""
    who = "Karim EXEMPLAIRE - Menuisier (BIC ventes + prestations)"; siret = "000 000 000 00000"
    t1 = invoicing_tool_invoice(d / "F-101.pdf", who, f"SIRET {siret} · 59000 Lille", "F-101", "2026-01-20", "2026-02-19", "Mme Client", "5 rue Fictive, 59000 Lille",
                                [("Fabrication table chêne (vente)", 1, 1200.0)], 20, paid_stamp=True)
    t2 = invoicing_tool_invoice(d / "F-102.pdf", who, f"SIRET {siret} · 59000 Lille", "F-102", "2026-04-11", "2026-05-11", "SCI Les Tilleuls", "9 av. Test, 59800 Lille",
                                [("Pose parquet (main-d'œuvre)", 1, 2000.0)], 20)
    t3 = invoicing_tool_invoice(d / "F-103.pdf", who, f"SIRET {siret} · 59000 Lille", "F-103", "2026-11-02", "2026-12-02", "M. Dupont-Fictif", "1 impasse Test, 59000 Lille",
                                [("Acompte cuisine sur mesure", 1, 1500.0)], 20, deposit_of="D-2026-31")
    rows = [("2026-02-03", "VIR MME CLIENT F-101", "Revenus", round(t1 * 1.2, 2)), ("2026-05-20", "VIR SCI LES TILLEULS F-102", "Revenus", round(t2 * 1.2, 2)),
            ("2026-11-06", "VIR M DUPONT-FICTIF ACOMPTE F-103", "Revenus", round(t3 * 1.2, 2)), ("2026-06-15", "DGFIP TVA", "Impôts", -640.0),
            ("2026-03-10", "LEROY FICTIF BOIS", "Fournitures", -430.5)]
    neobank_statement(d / "releve_2026.pdf", "Karim EXEMPLAIRE", "9876", YEAR, rows)
    urssaf_attestation(d / "attestation_fiscale_2026.pdf", "Karim EXEMPLAIRE", siret, YEAR, False,
                       [("Ventes de marchandises (BIC)", t1), ("Prestations de services commerciales ou artisanales (BIC)", t2 + t3)])
    return {"5KO": t1, "5KP": round(t2 + t3, 2)}, "", "Mixed BIC with 20 % VAT: TTC bank credits must come back to HT per invoice; a PAYÉE stamp; a deposit invoice; attestation with two category lines.", ""


def case17(d):
    """BNC with VL, invoices paid late across the year end, attestation says VL OUI; statement shows a January 2027 credit in a separate file."""
    who = "Sofia TESTEUSE - Consultante RH (BNC)"; siret = "000 000 000 00000"
    inv = [("2026-01", "2026-01-15", "2026-02-14", "PME Nord", 3000.0, "2026-02-20"), ("2026-02", "2026-06-30", "2026-07-30", "PME Nord", 2500.0, "2026-08-18"),
           ("2026-03", "2026-12-10", "2027-01-09", "Coop Sud", 4000.0, "2027-01-15")]
    for num, date, due, client, amt, _ in inv:
        invoicing_tool_invoice(d / f"facture_{num}.pdf", who, f"SIRET {siret} · 31000 Toulouse", num, date, due, client, "Adresse fictive", [("Mission conseil RH", 1, amt)], 0)
    neobank_statement(d / "releve_2026.pdf", "Sofia TESTEUSE", "5555", YEAR,
                      [("2026-02-20", "VIR PME NORD FACT 2026-01", "Revenus", 3000.0), ("2026-08-18", "VIR PME NORD FACT 2026-02", "Revenus", 2500.0), ("2026-10-05", "URSSAF", "Charges", -1210.0)])
    neobank_statement(d / "releve_2027_T1.pdf", "Sofia TESTEUSE", "5555", YEAR + 1, [("2027-01-15", "VIR COOP SUD FACT 2026-03", "Revenus", 4000.0)])
    urssaf_attestation(d / "attestation_fiscale_2026.pdf", "Sofia TESTEUSE", siret, YEAR, True, [("Activités libérales (BNC)", 5500.0)])
    return {"5TE": 5500.0}, "", "VL = OUI on the attestation (box 5TE), December invoice paid in January 2027 in a separate statement (exclude).", "2026-03 excluded (paid 2027)"


def main():
    rows = []
    for name, fn in (("15_neobank_ref_client", case15), ("16_mixte_tva_acompte", case16), ("17_vl_bnc_cutoff", case17)):
        d = OUT / name; d.mkdir(parents=True, exist_ok=True)
        for f in list(d.glob("*.pdf")):
            f.unlink()
        boxes, flag, goal, notes = fn(d)
        rows.append(dict(case=name, boxes="; ".join(f"{k}={v:.2f}" for k, v in boxes.items()), flag=flag, goal=goal, notes=notes))
    with open(OUT.parent / "expected_v3.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["case", "boxes", "flag", "goal", "notes"]); w.writeheader(); w.writerows(rows)
    with open(OUT.parent / "expected_v3.md", "w", encoding="utf-8") as f:
        f.write("# Expected values, real-tool layouts (cases_v3, synthetic, 2026 income)\n\n| Case | Expected boxes | Must flag | What it tests | Exclusions |\n|---|---|---|---|---|\n")
        for r in rows:
            f.write(f"| {r['case']} | {r['boxes']} | {r['flag']} | {r['goal']} | {r['notes']} |\n")
    for r in rows:
        print(r["case"], r["boxes"])


if __name__ == "__main__":
    main()
