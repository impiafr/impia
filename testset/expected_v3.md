# Expected values, real-tool layouts (cases_v3, synthetic, 2026 income)

| Case | Expected boxes | Must flag | What it tests | Exclusions |
|---|---|---|---|---|
| 15_neobank_ref_client | 5HQ=3270.00 |  | Neobank-style statement with signed amounts and tags, invoicing-tool invoices, attestation wording. Two payments carry a client reference instead of the invoice number; one own-name transfer to exclude. | 'VIR MILA FICTIVE' 900 € excluded |
| 16_mixte_tva_acompte | 5KO=1200.00; 5KP=3500.00 |  | Mixed BIC with 20 % VAT: TTC bank credits must come back to HT per invoice; a PAYÉE stamp; a deposit invoice; attestation with two category lines. |  |
| 17_vl_bnc_cutoff | 5TE=5500.00 |  | VL = OUI on the attestation (box 5TE), December invoice paid in January 2027 in a separate statement (exclude). | 2026-03 excluded (paid 2027) |
