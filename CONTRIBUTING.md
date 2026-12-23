# Contribuer à Impia

Merci. Trois règles avant tout :

1. **Aucune donnée réelle.** Ni facture, ni relevé, ni nom, ni SIRET réels, même « anonymisés ». Pour reproduire un cas, ajoutez un cas synthétique dans un générateur de `testset/` (`generate_v2.py` factures et relevés, `generate_v3.py` mises en page d'outils réels, `generate_v4.py` exports CSV de banque, `generate_v5.py` relevés PDF à colonnes Débit / Crédit) avec des valeurs attendues.
2. **Pas de conseil fiscal.** Le code calcule et signale. Une règle qui dit « vous devriez opter pour… » ne sera pas acceptée.
3. **Chaque règle cite sa source** (lien impots.gouv.fr, BOFiP ou URSSAF, et la campagne concernée) dans un commentaire ou dans `pipeline/README.md`.

## Ce qui aide le plus

- **Des formats réels, reconstitués en synthétique** : un export CSV d'une banque que `extract_csv.py` ne lit pas (donnez les en-têtes de colonnes et une ligne fictive), une mise en page de facture qui fait échouer l'extraction (reproduite avec des données fictives).
- **Des cas limites** avec la règle et la source : activité mixte, régime réel, déclarant 2, conjoint collaborateur, plateformes qui prélèvent les cotisations à la source…
- Des relectures de `rules.py` par des gens qui connaissent le régime micro.

## Lancer les tests

```bash
pip install -r pipeline/requirements.txt
python -m unittest discover -s pipeline -t .             # tests unitaires (règles, lecteurs CSV/Excel, récapitulatif)
python -m unittest app.test_api                          # tests de l'API (extracteur de test, aucun modèle)
python -m pipeline.run --strict                          # doit afficher Score: 10/10 (le CI lance ces trois commandes)
python -m pipeline.run --extractor mistral --cases testset/cases_v2 --expected testset/expected_v2.csv
```

Toute modification de `rules.py` doit garder 10/10 sur le jeu v1 avec l'extracteur de test. Si vous ajoutez un cas, ajoutez ses valeurs attendues et dites quelle erreur il piège.

## Style

Python 3.11+, pas de dépendance au-delà de `pypdf` et `openpyxl` pour le moteur. Fonctions courtes, noms en anglais, messages destinés à l'utilisateur en français. Pas de modèle de langage dans `rules.py`.
