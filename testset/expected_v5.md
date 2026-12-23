# Expected values, paper-style bank PDF (cases_v5, synthetic, 2026 income)

| Case | Expected boxes | Must flag | What it tests | Exclusions |
|---|---|---|---|---|
| 21_releve_papier_annee | 5HQ=4790.00 |  | Paper-style bank PDF: Débit/Crédit columns without signs, « 06.01 » dates under a period that straddles New Year, two-line labels. | 2025-031 cashed 18/12/2025; two outgoing « VIR SEPA PAUL EXEMPLE » are not receipts |
| 22_releve_papier_seul | 5KP=4950.00 |  | Paper-style bank PDF alone, Crédit column before Débit, two pages, outgoing and incoming transfers with the same wording. |  |
