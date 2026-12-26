<p align="center">
  <a href="https://impia.fr"><picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/readme/wordmark-white.svg">
    <img src=".github/readme/wordmark.svg" width="200" alt="impia">
  </picture></a>
</p>

<h3 align="center">Vérifiez votre déclaration de micro-entrepreneur (2042-C-PRO)<br>à partir de vos vrais documents, sur votre propre machine.</h3>

<p align="center">
  <a href="https://github.com/impiafr/impia/actions/workflows/tests.yml"><img src="https://github.com/impiafr/impia/actions/workflows/tests.yml/badge.svg" alt="tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-AGPL--3.0-000000?labelColor=595959" alt="licence AGPL-3.0"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-000000?labelColor=595959" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/statut-en%20d%C3%A9veloppement-000000?labelColor=595959" alt="statut : en développement">
  <a href="https://impia.fr"><img src="https://img.shields.io/badge/site-impia.fr-000000?labelColor=595959" alt="impia.fr"></a>
</p>

<p align="center">
  <img src=".github/readme/recapitulatif.png" width="820" alt="Le récapitulatif produit par Impia sur le dossier d'exemple : la case 5HQ et son montant, un écart URSSAF à vérifier, et la provenance de chaque montant encaissé.">
</p>
<p align="center"><sub>Le récapitulatif sur le dossier d'exemple (entièrement fictif) : la case à remplir, les points à vérifier, et d'où vient chaque euro.</sub></p>

## Ce que fait Impia

- **Lit** vos factures, avoirs, relevés et exports bancaires (PDF, CSV, Excel) et vos récapitulatifs URSSAF.
- **Calcule** le chiffre d'affaires **encaissé** de l'année, hors TVA, avant abattement, et indique la case qui correspond à votre situation : 5KO / 5KP / 5HQ, ou 5TA / 5TB / 5TE avec versement libératoire.
- **Signale** ce qui ne colle pas : versement libératoire dans la mauvaise case, montant TTC au lieu de HT, facture de décembre payée en janvier, avoir non déduit, écart avec vos déclarations URSSAF.
- **Peut laisser de côté un crédit sans facture** quand rien n'y montre une vente (virement d'un proche, dépense partagée, salaire) : la somme est alors citée, le plus souvent avec une question, jamais effacée. C'est une lecture automatique, à vérifier.
- **Montre ses sources** : chaque euro du résultat renvoie à un document et à une date.

Impia ne déclare rien à votre place et **ne constitue pas un conseil fiscal** : vous vérifiez, puis vous déclarez vous-même sur impots.gouv.fr. État : **en développement**, pas encore ouvert au public.

## Comment ça marche

```mermaid
flowchart LR
    A["Documents<br/>PDF · CSV · Excel"] --> B["Extraction<br/>Mistral, local ou API"]
    B --> C["Règles<br/>Python, sans modèle"]
    C --> D["Récapitulatif<br/>HTML, chaque euro sourcé"]
```

1. **Extraction** ([`pipeline/extract_mistral.py`](pipeline/extract_mistral.py), [`extract_csv.py`](pipeline/extract_csv.py), [`extract_xlsx.py`](pipeline/extract_xlsx.py)) : un document devient un objet typé ([`schema.py`](pipeline/schema.py)) : facture, avoir, relevé, récapitulatif URSSAF, achat. Les exports bancaires sont lus sans modèle, par le nom de leurs colonnes.
2. **Règles** ([`pipeline/rules.py`](pipeline/rules.py)) : encaissé, pas facturé ; HT ; avoirs remboursés déduits ; acomptes et paiements en plusieurs fois ; catégorie → case ; comparaison trimestre par trimestre avec l'URSSAF ; 5HY jamais. Du Python lisible, chaque règle cite sa source.
3. **Récapitulatif** ([`pipeline/report.py`](pipeline/report.py)) : les cases, les points à vérifier, et la provenance de chaque montant.

| Document | Format | Lecture |
|---|---|---|
| Factures, avoirs, récapitulatifs URSSAF | PDF avec texte | couche texte, puis le modèle |
| Scans et photos | PDF sans texte | OCR Mistral (20 pages au plus), avec une clé API |
| Relevés et exports bancaires | CSV, Excel (`.xlsx`) | sans modèle : colonnes reconnues par leur nom, encodages et formats de date des banques françaises |

## Essayer, sur des documents fictifs

```bash
pip install -r pipeline/requirements.txt
python -m pipeline.run            # extracteur déterministe de test → Score: 10/10 sur le jeu synthétique
```

Avec un modèle local, sans clé ni compte (Ollama, ~4,4 Go) :

```bash
ollama pull mistral
export IMPIA_LLM_URL=http://localhost:11434/v1/chat/completions   # Windows : set IMPIA_LLM_URL=...
export IMPIA_MISTRAL_MODEL=mistral
python -m pipeline.run --extractor mistral --verbose
```

Avec l'API Mistral : `export MISTRAL_API_KEY=...` puis `python -m pipeline.run --extractor mistral`.

Le jeu de test ([`testset/`](testset/)) est entièrement synthétique (noms, SIRET, IBAN inventés) : 10 cas qui piègent chacun une erreur classique, puis des dossiers aux mises en page plus réalistes (`cases_v2` à `cases_v5`, dont des formats d'export bancaire reconstitués et un relevé PDF papier à colonnes Débit / Crédit). Les valeurs attendues sont dans `expected*.md`. Options et détails : [`pipeline/README.md`](pipeline/README.md). L'application web (une page, deux endpoints, rien de stocké) est décrite dans [`app/README.md`](app/README.md).

## Pourquoi c'est open source

Vos documents fiscaux ne devraient pas avoir à quitter votre ordinateur pour être vérifiés, et les règles qui calculent votre impôt devraient pouvoir être lues par n'importe qui. Le moteur de règles ([`pipeline/rules.py`](pipeline/rules.py)) est du Python sans modèle de langage : chaque règle cite sa source. Le modèle ne sert qu'à lire les documents, et vous pouvez le faire tourner chez vous.

Licence : [AGPL-3.0](LICENSE). Vous pouvez l'utiliser, le modifier et le redistribuer ; si vous le proposez comme service, vos modifications doivent rester ouvertes.

## Règles du dépôt

- **Aucune donnée réelle, jamais.** Pas de vraie facture, pas de vrai relevé, pas de vrai nom, même anonymisé. Les contributions avec des données réelles sont refusées.
- **Pas de conseil fiscal dans le code ni dans les textes.** Impia calcule et signale ; il ne recommande pas un régime ou une option.
- Chaque règle fiscale cite sa source officielle (impots.gouv.fr, BOFiP, URSSAF) et l'année de campagne concernée. Les numéros de cases viennent du formulaire 2026 (revenus 2025) et sont à revérifier à chaque campagne.

Voir [CONTRIBUTING.md](CONTRIBUTING.md).

## Avertissement

Impia est un outil d'aide à la vérification fourni « en l'état », sans garantie (voir la licence). Il peut se tromper, en particulier à la lecture des documents. Vous restez seul responsable de votre déclaration. En cas de doute, adressez-vous à votre service des impôts ou à un expert-comptable.

<details>
<summary><b>English summary</b></summary>
<br>
Impia checks a French micro-entrepreneur's income-tax return (form 2042-C-PRO) from their own invoices, credit notes, bank statements or exports (PDF, CSV, Excel) and URSSAF documents. Cash basis, VAT excluded, category → box mapping, versement libératoire handling, quarter-by-quarter URSSAF reconciliation, and a full audit trail: every euro points back to a document and a date. The rules engine is plain Python with no language model; the model only reads documents, locally through Ollama or through Mistral's API. In development, not yet open to the public. Not tax advice. AGPL-3.0.
</details>

---

<p align="center"><sub>© 2026 Ammar Ouhmoudou. « Impia » et le logo sont des marques du projet et ne sont pas couverts par la licence du code.</sub></p>
