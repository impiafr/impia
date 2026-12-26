# Sécurité

Impia lit les documents d'une micro-entreprise et indique quels montants vont dans quelles cases de la 2042-C-PRO.
L'outil est en développement. Ce fichier décrit le code de ce dépôt : chaque promesse renvoie à un test que vous pouvez lancer.

## Signaler une faille

Écrivez à **contact@impia.fr**.

- Dites comment reproduire le problème, ce qu'il permet, et la version (affichée sur la page, ou `version` dans `/api/health`).
- N'envoyez aucun vrai document : un fichier fictif suffit.
- N'ouvrez pas d'issue publique avant la correction.
- Il n'y a pas de programme de récompense. Seule la dernière version de la branche `main` est corrigée.

## Périmètre

- Concernés : le code de ce dépôt (`pipeline/`, `app/`, `public/`), app.impia.fr dès sa mise en ligne, le site impia.fr.
- Non concernés : les services de Mistral AI, de Vercel, d'Upstash et de GitHub. Écrivez-leur directement.
- Testez sur votre propre copie (voir `app/README.md`). Sur le site en ligne : pas de test de charge, pas de document d'une autre personne.

## Ce qui est promis, et le test qui le prouve

Sans autre indication, le test est dans `app/test_security.py`.

| Promesse | Test qui la prouve |
|---|---|
| Le code du serveur n'écrit aucun document sur un disque | `test_no_document_is_ever_written_to_disk` ; `test_uploads_stay_in_memory_even_above_one_megabyte` (`app/test_api.py`) |
| Le code n'écrit rien d'un document dans les journaux | `test_nothing_of_a_document_reaches_the_logs` |
| Un message d'erreur ne cite pas le document | `test_an_error_message_never_quotes_the_document` |
| Le serveur ne contacte que Mistral AI et, s'ils sont activés, les compteurs | `test_the_only_servers_contacted_are_the_model_and_the_counters` ; `test_nothing_is_sent_without_the_env_vars` (`app/test_api.py`) |
| Les compteurs ne portent aucun contenu | `test_counters_never_carry_content` |
| Un relevé dont les colonnes et le solde se vérifient n'est pas envoyé au modèle | `test_a_statement_that_proves_itself_is_not_sent_to_the_model` |
| Un export CSV ou Excel est lu sans modèle | `test_csv_bank_export_is_read_without_a_model` ; `test_xlsx_bank_export_is_read_without_a_model` (`app/test_api.py`) |
| IBAN, numéros de carte, de téléphone et adresses e-mail reconnus sont masqués avant le modèle | `test_account_card_phone_and_email_are_masked_before_the_model` |
| Un numéro de sécurité sociale reconnu est masqué | `test_social_security_number` (`pipeline/test_redact.py`) |
| Le nom du fichier n'est pas envoyé au modèle | `test_the_file_name_stays_here` (`pipeline/test_reader_limits.py`) |
| D'un PDF en partie scanné, seules les pages scannées partent à la lecture optique | `test_only_they_are_sent_to_the_ocr` (`app/test_api.py`) |
| Un montant inventé par le modèle est signalé « à vérifier » | `test_an_amount_the_model_invents_is_flagged` |
| Un fichier qui n'a pas pu être lu est nommé dans le récapitulatif | `test_files_that_could_not_be_read_are_named_in_the_recap` (`app/test_api.py`) |
| Du code glissé dans un document s'affiche comme du texte, dans un cadre sans script | `test_markup_in_a_document_is_text_in_the_recap` ; `test_the_recap_frame_is_sandboxed_and_the_page_cannot_be_framed` (`app/test_api.py`) |
| La page n'exécute que ses propres fichiers et ne charge rien d'un autre site | `test_the_policy_allows_no_inline_code_and_no_other_site` ; `test_the_page_loads_nothing_from_another_site` |
| La page, l'API et les fichiers statiques portent les mêmes en-têtes de sécurité | `test_the_cdn_sends_the_same_headers_as_the_api` |
| Une demande que le navigateur annonce comme venant d'un autre site est refusée | `test_another_site_cannot_use_a_visitor_to_call_the_api` |
| Quand le serveur demande une invitation, un dépôt sans code valable est refusé | `test_by_invitation_when_the_server_asks_for_one` |
| Un serveur en ligne sur lequel rien n'a été réglé ne lit aucun document | `test_a_server_that_is_not_recognised_reads_nobody` |
| Un fichier de plus de 4 Mo ou de plus de 100 pages est refusé | `test_too_big_is_refused_before_processing` ; `test_pdf_above_the_page_cap_is_refused_before_any_reading` (`app/test_api.py`) |

Pour les lancer :

    pip install -r requirements-dev.txt
    python -m unittest app.test_security app.test_api pipeline.test_redact pipeline.test_reader_limits

Les documents des tests sont fictifs. Mistral AI y est remplacé par une réponse écrite à l'avance : les tests montrent ce qu'Impia envoie, pas ce que Mistral AI en fait.

## Ce qui n'est pas garanti

- Impia n'a été audité par aucun tiers indépendant et n'a aucune certification.
- Le masquage reconnaît des formats. Les noms, adresses, libellés et montants partent au modèle. Un numéro écrit sous une forme que le code ne reconnaît pas part aussi.
- Un scan part à Mistral AI tel quel, sans masquage.
- Mistral AI peut garder ce qu'il reçoit jusqu'à 30 jours, pour détecter les abus ([sa politique](https://legal.mistral.ai/terms/privacy-policy)). Impia ne peut pas l'effacer avant.
- L'entraînement des modèles sur ces données se désactive dans le compte Mistral AI de celui qui héberge l'outil ([réglage](https://help.mistral.ai/en/articles/455207-can-i-opt-out-of-my-input-or-output-data-being-used-for-training)). Le code ne peut pas le vérifier.
- La lecture peut se tromper. Chaque montant est à vérifier avant de déclarer.
- La disponibilité. Un fichier fabriqué pour cela, ou beaucoup d'appels à la fois, peuvent occuper le serveur. Les plafonds de taille, de pages, de durée et d'appels limitent cet effet sans le supprimer.
- Impia ne protège pas d'un ordinateur, d'un navigateur ou d'une extension malveillants.

## Ce qui sort du serveur, et vers qui

| Destinataire | Ce qu'il reçoit | Quand |
|---|---|---|
| Mistral AI (France), par défaut à l'adresse européenne `api.eu.mistral.ai` | Le texte du PDF, après masquage | Quand le code ne peut pas vérifier seul ce qu'il a lu |
| Mistral AI, lecture optique, même adresse | Les pages scannées, ou le fichier entier si toutes le sont, sans masquage ; 20 pages au plus | Pour un scan |
| Upstash (États-Unis), si les compteurs sont activés | Des noms de compteurs et des nombres par mois : ni contenu, ni adresse IP, ni identifiant | À chaque dépôt et à chaque calcul |

`vercel.json` prévoit un hébergement chez Vercel (États-Unis), avec exécution à Francfort. Toutes les demandes passent alors par lui, adresse IP comprise.
L'adresse européenne de Mistral AI couvre l'Union européenne et l'AELE ([documentation](https://docs.mistral.ai/inference/regional-inference)) ; des transferts limités à ses sous-traitants peuvent en sortir ([annonce](https://mistral.ai/news/regional-inference-open-models-new-compute/)).
