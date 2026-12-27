# Référence d'exploitation

Ce document résume les opérations réellement disponibles. L'architecture détaillée est dans
[`architecture.md`](architecture.md) et la validation dans [`quality.md`](quality.md).

## Points d'entrée

- `main.py` : run principal add-only de la playlist Spotify cible.
- `get_refresh_token.py` : génération interactive du refresh token.
- `history_liked_songs.py` : historique des titres likés.
- `history_playlist_snapshot.py` : snapshot d'une playlist.
- `history_catchup.py` : rattrapage cumulatif automatique de l'historique courant.
- `history_scheduler.py` : compatibilité manuelle avec l'ancien scheduler, non utilisée par le run courant.

Les fichiers racine sont des wrappers de compatibilité ; l'implémentation vit sous
`src/spotify_automation/`.

## Run principal et sources

- Genius est la seule source active du run principal.
- `sources/spotify.py` contient une discovery Spotify secondaire, mais elle reste inactive et ne
  peut pas être utilisée comme fallback implicite.
- Le premier track sélectionné est strictement `items[0]`. Une piste suivante n'est jamais
  essayée pour augmenter la couverture.
- Un premier track `unplayable` est considéré comme déjà acquis et écouté (masqué) : il n'est pas
  ajouté, son ID est mémorisé durablement et aucun track suivant n'est essayé.
- Le matching catalogue utilise ses requêtes de fallback et son scoring existants.
- La déduplication globale couvre les titres likés, la playlist cible et les autres playlists
  possédées par l'utilisateur courant. Les playlists tierces ou sans `owner.id` non ambigu sont
  ignorées avant toute lecture d'items. Les décisions distinguent `already_in_playlist`, `unplayable` et les rejets
  utilisateur explicites de `state/rejected_tracks.json`.
- La règle one-song-per-artist/collaboration conserve le track le plus récent selon l'index.
- Le workflow planifié passe `SPOTIFY_SKIP_CLEANUP=1` pour conserver le comportement add-only.

Avant l'ajout d'un candidat inconnu localement, le contrôle frais des likes appelle la méthode
Spotipy `current_user_saved_items`, compatible avec `spotipy>=2.26.0`, vers
`GET /me/library/contains`. Les IDs sont convertis en URI `spotify:track:<track_id>` et envoyés
par batches de 40 maximum. Une réponse invalide ou une erreur ambiguë produit
`library_check_failed` et aucun ajout ; un `429` `PRIMARY` est propagé et arrête le run avant le
catch-up historique.

## DRY_RUN strict

Avec `DRY_RUN=1`, les lectures, le scan et les rapports sont autorisés, mais aucune mutation
durable n'est effectuée : pas d'ajout, de suppression, d'auto-création de playlist ou de sonde
d'écriture. L'état, la progression, `processed_tracks`, les rejets et le search cache ne sont pas
persistés et le cutoff hebdomadaire n'avance pas. Un ID de playlist existant doit être fourni si
la lecture de la cible est nécessaire.

## Quota et cutoff

Les appels Spotify passent par le rate limiting et les retries bornés de `services/spotify/client.py`.
Pour un `429` ordinaire, `Retry-After` est respecté ; en son absence, le fallback est de
`31` secondes, dans les plafonds et le budget configurés. En `PRIMARY`, le retry reste borné.
En `HISTORY_BACKGROUND`, le même `429` attend puis reprend ; un `reason=QUOTA_EXCEEDED` produit
au contraire un yield immédiat sans retry. En `PRIMARY`, `QUOTA_EXCEEDED` arrête explicitement
le run sans boucle de retry inutile. Chaque décision journalise uniquement `reason`, la phase
et l'endpoint logique. Le pacing background est de `2` secondes par défaut et ne ralentit pas
`PRIMARY`.
Ce statut ne met pas à jour `last_completed_run_at`. Seul un run réellement `completed` avance
ce cutoff ; `failed` et `quota_reached` le laissent inchangé. Les appels de sélection et d'ajout
restent en phase `PRIMARY`. Le catch-up est lancé après les écritures principales en phase
`HISTORY_BACKGROUND`.

## Suivi des runs

Les runs `LIVE`, `DRY_RUN` et `quota_reached` sont consultables dans GitHub Actions. Seul un run `LIVE` terminé avec succès confirme les ajouts à la playlist.

## Historique et backfill

- `BACKFILL_MODE=1` rejoue une fenêtre définie par `BACKFILL_START_DATE` et
  `BACKFILL_END_DATE`, sans appliquer l'historique local habituel.
- En mode hebdomadaire, les releases déjà finalisées sont ignorées ; les entrées
  `not_found` sont retentées selon `SPOTIFY_NOT_FOUND_COOLDOWN_DAYS`.
- La recovery des releases démarre à la date de sortie inclusive du track ajouté le plus
  récemment dans la playlist cible, lue via son album Spotify avec `release_date_precision=day`.
  Si la tête de playlist est un bloc contigu de tombstones Spotify non locaux, l'ancre est le
  premier track identifiable qui le précède et le début est le plus ancien entre sa date de
  sortie et le dernier cutoff complété. L'identité de la tête est persistée dans la signature
  de recovery ; `_meta.release_recovery` n'est marqué `completed` que pour cette même signature.
  Elle ignore le cutoff hebdomadaire uniquement dans cette fenêtre et classe
  les releases antérieures au cutoff technique sans état en `late_source_entry`. Une release
  finalisée dans la fenêtre n'est pas retraitée. La recovery force une lecture Genius fraîche
  et ne devient terminée qu'après un run réellement `completed`; un échec ou un quota conserve
  la reprise pour le run suivant.
- `HISTORY_NAMESPACE` isole états et rapports par playlist ou run manuel.
- Le run principal effectue le catch-up cumulatif après toutes les écritures principales, en
  `HISTORY_BACKGROUND`, et persiste les deux fichiers `state/listening_history.json` et
  `state/listening_history_progress.json` par écritures atomiques.
- Le workflow planifié d'historique se déclenche chaque jour à 06:00 UTC, mais
  `history_catchup.py` n'exécute réellement le catch-up que si `_background.last_run_at` est
  absent ou vieux d'au moins 48 heures. Ce timestamp est écrit au début d'une exécution
  effective, y compris avant un yield quota. Un déclenchement manuel peut forcer l'exécution
  historique de compatibilité sans attendre cette cadence ; l'input manuel
  `background_catchup=true` force le chemin canonique avec la playlist production.
- `state/listening_history.json` est la mémoire cumulative des likes et playlists possédées par
  l'utilisateur courant.
  Seule la playlist cible est exclue du catch-up. Quand les likes sont déjà rattrapés, le contrôle
  lit le préfixe récent jusqu'à la frontière connue, sans rescan complet systématique.
- `state/listening_history_progress.json` est une progression technique séparée de la mémoire
  cumulative et de l'état du run.
- L’index historique est défini par l’identité stable `track_id` et la provenance, jamais par la
  position Spotify. L’offset ne sert qu’à paginer une lecture en cours ; `snapshot_id` indique
  qu’une playlist doit être rescannée après mutation, puis les tracks sont dédupliqués par ID.
  `added_at` est utilisé lorsqu’il faut représenter la récence, y compris pour les titres likés.
- `playlist-history.yml` conserve le déclenchement manuel de compatibilité et ajoute le
  déclenchement automatique du catch-up canonique ; l'ancien scheduler horaire et
  `history_targets.json` ne sont pas l'autorité automatique.
- La migration legacy est one-shot et idempotente. Elle accepte uniquement les vrais anciens
  `processed_tracks*.json`, `processed_albums*.json` et `history_library_liked*.json` à la racine
  ou sous `state/`, ignore les fixtures/tests/scratchs et n'utilise jamais
  `state/listening_history.json`. Aucun ancien curseur ni provenance synthétique
  `listening_history` n'est migré.

## Responsabilités GitHub Actions

Le dépôt conserve exactement quatre workflows, chacun avec une responsabilité distincte :

- [`quality.yml`](../.github/workflows/quality.yml), affiché **CI - Quality**, est la CI canonique.
  Elle valide chaque push sur `main`, chaque pull request et chaque lancement manuel. Elle utilise
  Python 3.11, exécute `scripts/quality_gate.py` et ne possède aucun secret ni appel Spotify.
- [`playlist.yml`](../.github/workflows/playlist.yml), affiché **Production - Spotify Playlist**, est
  le workflow de production/CD planifié et manuel. Le « CD » désigne ici l'exécution du programme
  contre Spotify ; le projet n'a pas de déploiement serveur traditionnel.
- [`spotify-sync-reusable.yml`](../.github/workflows/spotify-sync-reusable.yml), affiché **Internal -
  Spotify Sync Reusable**, est le moteur d'exécution production partagé. Il réexécute le quality gate
  avant tout run LIVE et porte la persistance canonique autorisée.
- [`playlist-history.yml`](../.github/workflows/playlist-history.yml), affiché **Operations - Playlist
  History**, conserve son mode manuel et planifie le catch-up cumulatif automatique toutes les
  48 heures effectives via un déclenchement quotidien.

`playlist.yml` et `playlist-history.yml` appellent le reusable ; ils ne dupliquent ni la qualité ni
la logique d'exécution. Aucune branche protection ou ruleset n'est défini par ces workflows.

### Limite observée : Genius `403 Forbidden` sur les runners hébergés GitHub

Un essai sur `ubuntu-latest` (run `#52158116692`) a confirmé que `QUALITY GATE` passe sur les
runners hébergés GitHub, mais que `genius.com` répond **`403 Forbidden`** aux IP de ces runners
hébergés pour les pages de releases (`Genius-france-discographie-rap-2025-annotated` et `2026`).
Les runs qui lisent Genius (`playlist`, backfill, `audit`) nécessitent donc soit un **runner
self-hosted** (IP résidentielle, label `spotify`), soit une exécution locale. Note : GitHub
supprime automatiquement l'enregistrement d'un runner self-hosted resté déconnecté longtemps.

Installation runtime : `pip install -r requirements.txt`.
La contrainte runtime minimale est `spotipy>=2.26.0`, nécessaire au contrat
`/me/library/contains` utilisé par le contrôle frais des likes.
Installation développement/qualité : `pip install -r requirements-dev.txt`.
Validation locale : `python scripts/quality_gate.py`.

## Fichiers générés

- `state/` : états canoniques et progression technique ; la publication est limitée par allowlist
  explicite à `processed_albums*.json`, `processed_tracks*.json`, `listening_history.json`,
  `listening_history_progress.json` et `rejected_tracks.json` (plus les artefacts de contrôle
  explicitement supportés) ;
- `reports/` : `run_report.txt` et `run_summary.json`, y compris les points d'arrêt et raisons de
  skip ;
- `cache/` : caches reconstructibles Genius/Spotify, soumis à la maintenance et non utilisés
  comme autorité métier.

Avec `HISTORY_NAMESPACE`, les états et rapports concernés reçoivent le suffixe namespace
normalisé. Les anciennes queues, snapshots et l'ancien scheduler restent des compatibilités
manuelles/non canoniques ; ils ne sont pas l'autorité automatique de l'historique.
