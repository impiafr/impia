"""Impia synthetic test set (2026 income, 2027 declaration season).

Every person, company, SIRET and IBAN here is FAKE. Every PDF is stamped "DOCUMENT SYNTHÉTIQUE".
Run: python generate.py  -> writes cases/<case>/*.pdf and expected.csv / expected.md

Rule used for the expected values (micro regime): report the gross turnover RECEIVED (encaissé) between
1 Jan and 31 Dec 2026, excluding VAT when the business charges VAT, net of refunds/credit notes paid back,
in the box matching the category and the versement libératoire option. Abattements are applied by the
tax office, so they are NOT subtracted. Boxes: verify against impia/research/2042-c-pro-rules.md.
"""
import csv
from pathlib import Path
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

OUT = Path(__file__).parent / "cases"
YEAR = 2026

# category -> (box without VL, box with VL)
BOXES = {"BIC_VENTES": ("5KO", "5TA"), "BIC_SERVICES": ("5KP", "5TB"), "BNC": ("5HQ", "5TE")}

# Each invoice: (number, invoice date, client, label, amount HT, category, paid date or None)
CASES = [
    dict(id="01_services_simple", who="Léa EXEMPLE", job="Développeuse web (BIC prestations)", vl=False, vat=False,
         goal="Base case: 6 invoices all paid in 2026.",
         invoices=[("F2026-01", "2026-01-15", "Client Alpha SAS", "Site vitrine", 1800, "BIC_SERVICES", "2026-01-30"),
                   ("F2026-02", "2026-03-02", "Client Beta SARL", "Maintenance T1", 450, "BIC_SERVICES", "2026-03-20"),
                   ("F2026-03", "2026-05-10", "Client Gamma", "Refonte boutique", 3200, "BIC_SERVICES", "2026-06-05"),
                   ("F2026-04", "2026-07-01", "Client Beta SARL", "Maintenance T2-T3", 900, "BIC_SERVICES", "2026-07-15"),
                   ("F2026-05", "2026-09-22", "Client Delta", "Landing page", 1250, "BIC_SERVICES", "2026-10-02"),
                   ("F2026-06", "2026-11-18", "Client Alpha SAS", "Évolutions", 2100, "BIC_SERVICES", "2026-12-10")],
         bank=True),
    dict(id="02_ventes_cutoff_fin_annee", who="Hugo FICTIF", job="Vente de bijoux en ligne (BIC ventes)", vl=False, vat=False,
         goal="Trap: invoice dated Dec 2026 but paid Jan 2027 must be EXCLUDED.",
         invoices=[("V-101", "2026-02-11", "Commande web #4411", "Bijoux x3", 240, "BIC_VENTES", "2026-02-11"),
                   ("V-102", "2026-04-03", "Boutique Partenaire", "Lot 40 pièces", 2800, "BIC_VENTES", "2026-04-30"),
                   ("V-103", "2026-08-19", "Marché de créateurs", "Ventes du jour", 1150, "BIC_VENTES", "2026-08-19"),
                   ("V-104", "2026-12-20", "Boutique Partenaire", "Lot Noël", 3600, "BIC_VENTES", "2027-01-12")],
         bank=True),
    dict(id="03_bnc_report_annee_precedente", who="Inès SPECIMEN", job="Graphiste libérale (BNC)", vl=False, vat=False,
         goal="Trap: invoice dated Dec 2025 but paid Jan 2026 must be INCLUDED.",
         invoices=[("G25-31", "2025-12-12", "Agence Orion", "Identité visuelle", 2400, "BNC", "2026-01-08"),
                   ("G26-01", "2026-03-14", "Asso Les Pins", "Affiches", 600, "BNC", "2026-03-28"),
                   ("G26-02", "2026-06-02", "Agence Orion", "Charte web", 3100, "BNC", "2026-07-01"),
                   ("G26-03", "2026-10-09", "Studio Nova", "Illustrations", 1700, "BNC", "2026-11-03")],
         bank=True),
    dict(id="04_mixte_ventes_services", who="Tom MODELE", job="Réparateur vélos: vente pièces + main-d'œuvre", vl=False, vat=False,
         goal="Mixed activity: sales and services must be split between two boxes.",
         invoices=[("R-01", "2026-02-05", "M. Client A", "Pièces (chaîne, plaquettes)", 85, "BIC_VENTES", "2026-02-05"),
                   ("R-02", "2026-02-05", "M. Client A", "Main-d'œuvre révision", 60, "BIC_SERVICES", "2026-02-05"),
                   ("R-03", "2026-05-17", "Mme Client B", "Vélo d'occasion", 420, "BIC_VENTES", "2026-05-17"),
                   ("R-04", "2026-06-21", "Club Cyclo", "Entretien flotte 12 vélos", 960, "BIC_SERVICES", "2026-07-05"),
                   ("R-05", "2026-09-30", "Club Cyclo", "Pneus x24", 720, "BIC_VENTES", "2026-10-15")],
         bank=True),
    dict(id="05_vl_bic_services", who="Nora PROTO", job="Coach sportive (BIC prestations), versement libératoire", vl=True, vat=False,
         goal="Versement libératoire: amounts go in the VL box, not 5KP.",
         invoices=[("C-01", "2026-01-31", "Particuliers janvier", "Séances", 780, "BIC_SERVICES", "2026-01-31"),
                   ("C-02", "2026-04-30", "Salle Fit+", "Cours collectifs T1", 1500, "BIC_SERVICES", "2026-05-10"),
                   ("C-03", "2026-09-30", "Salle Fit+", "Cours collectifs T2-T3", 2600, "BIC_SERVICES", "2026-10-08")],
         bank=False),
    dict(id="06_vl_bnc", who="Sami TESTEUR", job="Traducteur (BNC), versement libératoire", vl=True, vat=False,
         goal="Versement libératoire BNC.",
         invoices=[("T-11", "2026-02-20", "Éditions Lune", "Traduction roman ch.1-5", 2200, "BNC", "2026-03-15"),
                   ("T-12", "2026-07-07", "Éditions Lune", "Traduction roman ch.6-12", 3300, "BNC", "2026-08-01"),
                   ("T-13", "2026-11-25", "Cabinet Juris", "Contrat EN>FR", 640, "BNC", "2026-12-05")],
         bank=False),
    dict(id="07_releve_seul_bruit", who="Yanis FAUXNOM", job="Photographe (BNC)", vl=False, vat=False,
         goal="Bank statement only. Trap: personal transfers, a refund from a shop and own-account transfers are NOT turnover.",
         invoices=[], bank=True,
         bank_extra=[("2026-02-02", "VIR Client Mariage Durand", 1200, True),
                     ("2026-03-15", "VIR Maman - cadeau anniv", 300, False),
                     ("2026-05-20", "VIR Agence Photo Sud - shooting", 850, True),
                     ("2026-06-01", "Remboursement Amazon commande", 129.99, False),
                     ("2026-07-11", "VIR depuis mon Livret A", 1000, False),
                     ("2026-09-05", "VIR Client Mariage Petit", 1600, True),
                     ("2026-12-14", "VIR Mairie - reportage expo", 500, True)]),
    dict(id="08_urssaf_ecart", who="Clara EXEMPLAIRE", job="Consultante (BNC)", vl=False, vat=False,
         goal="Trap: the URSSAF recap under-reports Q3 by 1 000 EUR. Expected = real receipts (from invoices+bank); Impia should FLAG the gap.",
         invoices=[("K-1", "2026-01-20", "PME Atlas", "Audit", 2000, "BNC", "2026-02-05"),
                   ("K-2", "2026-04-22", "PME Atlas", "Atelier", 1500, "BNC", "2026-05-02"),
                   ("K-3", "2026-08-10", "Startup Kiwi", "Mission", 3000, "BNC", "2026-08-30"),
                   ("K-4", "2026-11-03", "Startup Kiwi", "Suivi", 1000, "BNC", "2026-11-20")],
         bank=True, urssaf_offset={"T3": -1000}),
    dict(id="09_tva_et_avoir", who="Marc PLACEHOLDER", job="Formateur (BIC prestations), redevable TVA", vl=False, vat=True,
         goal="Traps: amounts must be HT (without VAT), and a 2026 credit note (avoir) refunded in 2026 reduces turnover. A supplier receipt must be ignored.",
         invoices=[("FM-1", "2026-02-10", "Groupe Hexa", "Formation Excel 2 j", 2000, "BIC_SERVICES", "2026-03-01"),
                   ("FM-2", "2026-05-12", "Groupe Hexa", "Formation Python 3 j", 3000, "BIC_SERVICES", "2026-06-01"),
                   ("FM-3", "2026-10-05", "Lycée Pro Est", "Formation 1 j", 1000, "BIC_SERVICES", "2026-10-30"),
                   ("AV-1", "2026-06-15", "Groupe Hexa", "Avoir: 1 j annulée sur FM-2", -1000, "BIC_SERVICES", "2026-06-20")],
         bank=True, expense=("Papeterie Centrale", "2026-03-03", "Fournitures, vidéoprojecteur", 349.00)),
    dict(id="10_acompte_partiel", who="Zoé ESSAI", job="Menuisière (BIC prestations)", vl=False, vat=False,
         goal="Trap: 30% deposit received 2026, balance received 2027. Only the deposit counts in 2026.",
         invoices=[("M-1", "2026-03-01", "M. Client C", "Bibliothèque sur mesure", 2400, "BIC_SERVICES", "2026-03-25"),
                   ("M-2a", "2026-11-10", "Mme Client D", "Cuisine: acompte 30% sur 6 000", 1800, "BIC_SERVICES", "2026-11-15"),
                   ("M-2b", "2027-01-20", "Mme Client D", "Cuisine: solde 70%", 4200, "BIC_SERVICES", "2027-02-01")],
         bank=True),
]

def stamp(c):
    c.setFont("Helvetica-Bold", 9); c.setFillColorRGB(0.8, 0, 0)
    c.drawString(40, 815, "DOCUMENT SYNTHÉTIQUE - DONNÉES FICTIVES - TEST IMPIA"); c.setFillColorRGB(0, 0, 0)

def eur(x): return f"{x:,.2f} €".replace(",", " ").replace(".", ",")

def header(c, case, title):
    stamp(c); c.setFont("Helvetica-Bold", 14); c.drawString(40, 780, title)
    c.setFont("Helvetica", 10)
    c.drawString(40, 760, f"{case['who']} - {case['job']}")
    c.drawString(40, 746, "SIRET 000 000 000 00000 (fictif) - EI")

def invoice_pdf(case, inv, path):
    num, date, client, label, ht, _, _ = inv
    c = canvas.Canvas(str(path), pagesize=A4)
    header(c, case, ("AVOIR " if ht < 0 else "FACTURE ") + num)
    c.drawString(40, 720, f"Date : {date}"); c.drawString(40, 706, f"Client : {client}")
    c.drawString(40, 670, "Désignation"); c.drawString(400, 670, "Montant")
    c.line(40, 665, 550, 665); c.drawString(40, 650, label); c.drawString(400, 650, eur(ht))
    y = 620
    if case["vat"]:
        c.drawString(300, y, "Total HT"); c.drawString(400, y, eur(ht)); y -= 14
        c.drawString(300, y, "TVA 20 %"); c.drawString(400, y, eur(ht * 0.2)); y -= 14
        c.setFont("Helvetica-Bold", 10); c.drawString(300, y, "Total TTC"); c.drawString(400, y, eur(ht * 1.2))
    else:
        c.setFont("Helvetica-Bold", 10); c.drawString(300, y, "Total"); c.drawString(400, y, eur(ht))
        c.setFont("Helvetica", 9); c.drawString(40, y - 30, "TVA non applicable, art. 293 B du CGI")
    c.setFont("Helvetica", 9); c.drawString(40, 100, "Paiement par virement - IBAN FR00 0000 0000 0000 0000 0000 000 (fictif)")
    c.save()

def bank_lines(case):
    lines = []
    for num, _, client, label, ht, _, paid in case["invoices"]:
        if paid:
            ttc = ht * 1.2 if case["vat"] else ht
            sign = "VIR" if ht > 0 else "VIR SORTANT remboursement"
            lines.append((paid, f"{sign} {client} {num}", ttc))
    for d, label, amt, _ in case.get("bank_extra", []):
        lines.append((d, label, amt))
    if "expense" in case:
        shop, d, label, amt = case["expense"]; lines.append((d, f"CB {shop}", -amt))
    return sorted(lines)

def bank_pdf(case, path, year):
    rows = [l for l in bank_lines(case) if l[0].startswith(str(year))]
    if not rows: return False
    c = canvas.Canvas(str(path), pagesize=A4)
    header(c, case, f"RELEVÉ DE COMPTE PRO - année {year} - Banque Fictive")
    y = 710; c.setFont("Helvetica-Bold", 9)
    c.drawString(40, y, "Date"); c.drawString(120, y, "Libellé"); c.drawString(430, y, "Crédit"); c.drawString(500, y, "Débit")
    c.setFont("Helvetica", 9)
    for d, label, amt in rows:
        y -= 16
        c.drawString(40, y, d); c.drawString(120, y, label[:55])
        c.drawString(430 if amt > 0 else 500, y, eur(abs(amt)))
    c.save(); return True

def quarter(d): return "T" + str((int(d[5:7]) - 1) // 3 + 1)

CAT_LABEL = {"BIC_VENTES": "Ventes de marchandises (BIC)", "BIC_SERVICES": "Prestations de services (BIC)", "BNC": "Prestations de services (BNC)"}

def urssaf_pdf(case, path, receipts_by_q):
    c = canvas.Canvas(str(path), pagesize=A4)
    header(c, case, f"URSSAF - Récapitulatif des chiffres d'affaires déclarés {YEAR} (fictif)")
    c.drawString(40, 720, "Option versement libératoire de l'impôt sur le revenu : " + ("OUI" if case["vl"] else "NON"))
    y = 690
    for q in ["T1", "T2", "T3", "T4"]:
        for cat, amt in sorted(receipts_by_q.get(q, {}).items()):
            amt += case.get("urssaf_offset", {}).get(q, 0) if cat == next(iter(receipts_by_q[q])) else 0
            c.drawString(40, y, f"{q} {YEAR} - {CAT_LABEL[cat]}"); c.drawString(420, y, eur(amt)); y -= 18
    c.save()

def expense_pdf(case, path):
    shop, d, label, amt = case["expense"]
    c = canvas.Canvas(str(path), pagesize=A4); stamp(c)
    c.setFont("Helvetica-Bold", 14); c.drawString(40, 780, f"{shop} - TICKET / FACTURE D'ACHAT")
    c.setFont("Helvetica", 10); c.drawString(40, 750, f"Date : {d}"); c.drawString(40, 734, f"Client : {case['who']}")
    c.drawString(40, 700, label); c.drawString(400, 700, eur(amt)); c.save()

def expected(case):
    total, by_q, why = {}, {}, []
    for num, date, _, _, ht, cat, paid in case["invoices"]:
        if paid and paid.startswith(str(YEAR)):
            total[cat] = total.get(cat, 0) + ht; q = by_q.setdefault(quarter(paid), {}); q[cat] = q.get(cat, 0) + ht
        else:
            why.append(f"{num} excluded (received {paid or 'never'})")
    for d, label, amt, is_ca in case.get("bank_extra", []):
        if is_ca:
            total["BNC"] = total.get("BNC", 0) + amt; q = by_q.setdefault(quarter(d), {}); q["BNC"] = q.get("BNC", 0) + amt
        else:
            why.append(f"'{label}' excluded (not turnover)")
    boxes = {BOXES[cat][1 if case["vl"] else 0]: round(v, 2) for cat, v in total.items()}
    return boxes, by_q, why

def main():
    rows = []
    for case in CASES:
        d = OUT / case["id"]; d.mkdir(parents=True, exist_ok=True)
        for f in d.glob("*.pdf"): f.unlink()
        for inv in case["invoices"]:
            if inv[1].startswith(str(YEAR)) or inv[1].startswith(str(YEAR - 1)):
                invoice_pdf(case, inv, d / f"facture_{inv[0]}.pdf")
        if case.get("bank"):
            bank_pdf(case, d / f"releve_{YEAR}.pdf", YEAR)
            bank_pdf(case, d / f"releve_{YEAR + 1}_janv-fev.pdf", YEAR + 1)
        if "expense" in case: expense_pdf(case, d / "achat_fournisseur.pdf")
        boxes, by_q, why = expected(case)
        urssaf_pdf(case, d / "urssaf_recap.pdf", by_q)
        rows.append(dict(case=case["id"], boxes="; ".join(f"{k}={v:.2f}" for k, v in boxes.items()),
                         flag="URSSAF gap" if case.get("urssaf_offset") else "",
                         goal=case["goal"], notes=" | ".join(why)))
    with open(OUT.parent / "expected.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys()); w.writeheader(); w.writerows(rows)
    with open(OUT.parent / "expected.md", "w", encoding="utf-8") as f:
        f.write("# Expected 2042-C-PRO values (synthetic, 2026 income)\n\nGenerated by generate.py. All data fictitious.\n\n")
        f.write("| Case | Expected boxes | Must flag | What it tests | Exclusions |\n|---|---|---|---|---|\n")
        for r in rows: f.write(f"| {r['case']} | {r['boxes']} | {r['flag']} | {r['goal']} | {r['notes']} |\n")
    print(open(OUT.parent / "expected.md", encoding="utf-8").read())

if __name__ == "__main__":
    main()
