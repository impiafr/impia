# Expected values, bank CSV layouts (cases_v4, synthetic, 2026 income)

| Case | Expected boxes | Must flag | What it tests | Exclusions |
|---|---|---|---|---|
| 18_qonto_csv_reference | 5HQ=3500.00 |  | Qonto-style French CSV: 'Sens' column, one 'Rejeté' payment that must not count, invoice numbers in 'Référence', own-name transfer. | F-2026-08 unpaid (rejected transfer), 'NADIA FICTIVE' 700 € excluded |
| 19_banque_cp1252_preamble | 5KP=2490.00 |  | Crédit-Agricole-style CSV: Windows-1252, preamble lines before the header, Débit/Crédit columns, quoted amounts with a thousands space. |  |
| 20_revolut_state_reference | 5KP=2400.00 |  | Revolut-Business-style CSV: 'State' column with a REVERTED row to drop, 'Orig amount' column that must not be taken for the amount, invoice numbers in 'Reference'. |  |
