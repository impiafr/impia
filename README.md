# Impia

[![tests](https://github.com/impiafr/impia/actions/workflows/tests.yml/badge.svg)](https://github.com/impiafr/impia/actions/workflows/tests.yml)

**Vérifiez votre déclaration de micro-entrepreneur (2042-C-PRO) à partir de vos vrais documents, sur votre propre machine.**

Impia lit vos factures, avoirs, relevés bancaires et récapitulatifs URSSAF, calcule le chiffre d'affaires **encaissé** de l'année (hors TVA, avant abattement), indique la case du formulaire 2042-C-PRO qui correspond à votre situation, et signale ce qui ne colle pas : versement libératoire dans la mauvaise case, montant TTC au lieu de HT, facture de décembre payée en janvier, avoir non déduit, écart avec vos déclarations URSSAF.

Chaque euro du résultat renvoie à un document et à une date. Impia ne déclare rien à votre place et **ne constitue pas un conseil fiscal** : vous vérifiez, puis vous déclarez vous-même sur impots.gouv.fr.

État : **en développement**, bêta privée début 2027. Site : [impia.fr](https://impia.fr).

---

*English summary: Impia checks a French micro-entrepreneur's income-tax declaration (form 2042-C-PRO) from their invoices, bank statements and URSSAF documents. Cash basis, VAT excluded, category → box mapping, versement libératoire handling, URSSAF reconciliation, with a full audit trail. Runs locally (Ollama) or with Mistral's API. In development; private beta early 2027. Not tax advice.*

## Pourquoi c'est open source

Vos documents fiscaux ne devraient pas avoir à quitter votre ordinateur pour être vérifiés, et les règles qui calculent votre impôt devraient pouvoir être lues par n'importe qui. Le moteur de règles ([`pipeline/rules.py`](pipeline/rules.py)) est du Python sans modèle de langage : chaque règle cite sa source. Le modèle ne sert qu'à lire les documents, et vous pouvez le faire tourner chez vous.

Licence : [AGPL-3.0](LICENSE). Vous pouvez l'utiliser, le modifier et le redistribuer ; si vous le proposez comme service, vos modifications doivent rester ouvertes.

## Comment ça marche

```
documents (PDF, CSV, Excel)  →  extraction (Mistral, local ou API)  →  règles (Python)  →  récapitulatif (HTML)
```

1. **Extraction** ([`pipeline/extract_mistral.py`](pipeline/extract_mistral.py), [`extract_csv.py`](pipeline/extract_csv.py), [`extract_xlsx.py`](pipeline/extract_xlsx.py)) : un document → un objet typé ([`schema.py`](pipeline/schema.py)) : facture, avoir, relevé, récapitulatif URSSAF, achat.
2. **Règles** ([`pipeline/rules.py`](pipeline/rules.py)) : encaissé, pas facturé ; HT ; avoirs remboursés déduits ; acomptes et paiements en plusieurs fois ; catégorie → case (5KO / 5KP / 5HQ, ou 5TA / 5TB / 5TE avec versement libératoire) ; comparaison trimestre par trimestre avec l'URSSAF ; 5HY jamais.
3. **Récapitulatif** ([`pipeline/report.py`](pipeline/report.py)) : les cases, les points à vérifier, et la provenance de chaque montant.

## Essayer (sur des documents fictifs)

```bash
pip install -r pipeline/requirements.txt
python -m pipeline.run                      # extracteur déterministe de test → 10/10 sur le jeu synthétique
```

Avec un modèle local, sans clé ni compte (Ollama, ~4,4 Go) :

```bash
ollama pull mistral
set IMPIA_LLM_URL=http://localhost:11434/v1/chat/completions
set IMPIA_MISTRAL_MODEL=mistral
python -m pipeline.run --extractor mistral --verbose
```

Avec l'API Mistral : `set MISTRAL_API_KEY=...` puis `python -m pipeline.run --extractor mistral`.

Le jeu de test ([`testset/`](testset/)) est entièrement synthétique (noms, SIRET, IBAN fictifs) : 10 cas qui piègent chacun une erreur classique, plus 4 cas aux mises en page plus réalistes (`cases_v2`). Les valeurs attendues sont dans `expected.md`. Détails et options : [`pipeline/README.md`](pipeline/README.md).

## Règles du dépôt

- **Aucune donnée réelle, jamais.** Pas de vraie facture, pas de vrai relevé, pas de vrai nom, même anonymisé. Les contributions avec des données réelles sont refusées.
- **Pas de conseil fiscal dans le code ni dans les textes.** Impia calcule et signale ; il ne recommande pas un régime ou une option.
- Chaque règle fiscale cite sa source officielle (impots.gouv.fr, BOFiP, URSSAF) et l'année de campagne concernée. Les numéros de cases viennent du formulaire 2026 (revenus 2025) et sont à revérifier à chaque campagne.

Voir [CONTRIBUTING.md](CONTRIBUTING.md).

## Avertissement

Impia est un outil d'aide à la vérification fourni « en l'état », sans garantie (voir la licence). Il peut se tromper, en particulier à la lecture des documents. Vous restez seul responsable de votre déclaration. En cas de doute, adressez-vous à votre service des impôts ou à un expert-comptable.

© 2026 Ammar Ouhmoudou. « Impia » et le logo sont des marques du projet et ne sont pas couverts par la licence du code.
