# Repères pour agents IA

Ce guide est un index de navigation. Les contrats détaillés restent dans les sources canoniques
du dépôt ; ce document ne les remplace pas.

## Sources à lire selon la mission

- [`AGENTS.md`](../AGENTS.md) définit les règles d'exécution locale, de sécurité, de Git et de
  validation.
- [`CHATGPT.md`](../CHATGPT.md) définit le rôle de pilotage, d'audit et de décision.
- [`architecture.md`](architecture.md) décrit les responsabilités des modules et le sens des
  dépendances.
- [`operations.md`](operations.md) décrit les commandes, les workflows et les fichiers d'état.
- [`quality.md`](quality.md) décrit la chaîne de validation et la portée des preuves.

## Où chercher le comportement

| Sujet | Propriétaire principal | Contrats et preuves locales |
| --- | --- | --- |
| File hebdomadaire, backfill et recovery | `domain/sync.py`, assemblage dans `cli/main.py` | `tests/cli/`, `tests/domain/` |
| Parsing et dégradation de Genius | `sources/genius.py` | `tests/sources/` |
| Recherche d'album et première piste Spotify | `services/spotify/catalog.py` | `tests/services/test_spotify_catalog.py` |
| Appels, quotas et redaction Spotify | `services/spotify/client.py` | `tests/services/test_spotify_client_security.py`, `tests/cli/test_preflight_quota.py` |
| Mutation et remplacement dans la playlist | `services/spotify/playlist.py`, `cli/candidate_addition.py` | `tests/cli/test_candidate_addition.py`, `tests/workflows/` |
| Historique cumulatif et reprise | `services/spotify/history.py`, `domain/listening_history.py`, `infrastructure/listening_history.py` | `tests/infrastructure/`, `tests/cli/test_history_catchup.py` |
| État du run et rapports | `infrastructure/run_state.py`, `infrastructure/run_lifecycle.py`, `infrastructure/run_reporting.py` | `tests/infrastructure/` |
| Exécution GitHub Actions | `.github/workflows/` | `tests/workflows/` |

Les imports de `cli/main.py` qui ne sont pas utilisés dans la boucle principale peuvent être des
exports de compatibilité. Vérifier leurs consommateurs et les tests de compatibilité avant de les
retirer. La source `sources/spotify.py` est secondaire et inactive dans le run principal ; cette
absence d'appel est documentée et ne suffit pas à en faire du code mort.

## Lire les preuves de run

- `reports/run_report.txt` et `reports/run_summary.json` sont des sorties d'exécution, pas des
  sources de vérité sur l'architecture. Comparer les timestamps au `git status` et à la version
  distante avant d'en faire le dernier état publié.
- `mode=LIVE` avec `counts.ajoutes` indique les ajouts rapportés par un run réel. `mode=DRY_RUN`
  avec `counts.would_add` décrit des candidats simulés et ne prouve aucune mutation Spotify.
- Contrôler que `reports/not_found_retries.json` contient exactement les clés `not_found` de
  `state/processed_albums.json` avant de publier ces deux artefacts ensemble.
- Un succès de test offline ne prouve pas l'authentification, les quotas ou le résultat d'une
  mutation Spotify live.
- Le dernier périmètre LIVE observé est consigné dans [`operations.md`](operations.md). Les runs
  d'historique quotidiens n'ajoutent pas de titres à la playlist cible.

## Garde-fous pratiques

- Préserver les changements déjà présents dans le worktree et relire le diff attribué avant de
  stage ou de publier.
- Ne pas lancer d'appel réel vers Spotify ou Genius sans autorisation explicite de la mission.
- Ne jamais afficher ni recopier les secrets de `.env`, `PRIVATE.txt`, les tokens ou les données
  de session.
- Ne pas présenter un rapport, une baseline ou une sortie d'outil comme une preuve plus forte que
  le code, la configuration, le test ou le run qu'il décrit.
