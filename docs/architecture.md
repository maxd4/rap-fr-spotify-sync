# Architecture

Le dépôt sépare les règles métier, les sources externes, les intégrations Spotify, les
opérations techniques et l'orchestration CLI. Le code sous `src/spotify_automation/` est
la source canonique ; les scripts Python à la racine ne font que démarrer ou exposer cette
implémentation.

## Cartographie des modules

### Domaine

- [`domain/releases.py`](../src/spotify_automation/domain/releases.py) porte la normalisation
  des textes, les clés d'album, l'extraction d'identifiants de track, les dates, les règles de
  reissue, l'historique et la sérialisation des releases. `legacy_album_key` conserve le contrat
  historique `lower().strip()` pour les clés persistées ; les clés existantes ne sont pas
  réécrites silencieusement.
- [`domain/playlist.py`](../src/spotify_automation/domain/playlist.py) contient les règles
  pures de représentation et d'éligibilité des tracks : état `unplayable`, extraction d'IDs,
  artistes simples ou en collaboration, sélection du track le plus récent et pruning après
  suppression.
- [`domain/rejections.py`](../src/spotify_automation/domain/rejections.py) valide le registre
  `state/rejected_tracks.json` des seuls rejets utilisateur explicites ; il ne les déduit ni de
  l'état Spotify, ni de `already_seen`, ni de `unplayable`.
- [`domain/sync.py`](../src/spotify_automation/domain/sync.py) sélectionne la queue hebdomadaire,
  applique les skips d'historique album/track, calcule les statistiques de queue et construit les
  messages associés. Seul un run terminé peut fournir un nouveau cutoff.
- [`domain/scan_window.py`](../src/spotify_automation/domain/scan_window.py) parse la
  configuration de fenêtre de dates, le backfill et les dates ISO, puis vérifie qu'une date est
  dans la fenêtre active et n'est pas future. Il lit la configuration environnementale via
  `config`, mais ne réalise aucune I/O de service ou de fichier.

Le domaine ne dépend ni de la CLI, ni de `services`, ni de `infrastructure`, ni de `sources`.

### Sources

- [`sources/genius.py`](../src/spotify_automation/sources/genius.py) récupère et parse les
  pages Genius, déduplique les releases, normalise les dates et applique la validation de volume
  minimal. La validation conserve le seuil et l'exception du comportement actuel.
- [`sources/spotify.py`](../src/spotify_automation/sources/spotify.py) encapsule l'ancienne
  discovery Spotify : pagination des nouveautés, parsing de dates, cache de genres et filtres
  rap/francophone. Elle réutilise `services.spotify`, `domain.scan_window`, `config` et les
  chemins d'infrastructure. Elle est disponible comme source secondaire, mais n'est pas appelée
  par `cli/main.py` : Genius reste la seule source active du run principal.

### Services Spotify

- [`services/spotify/client.py`](../src/spotify_automation/services/spotify/client.py) est l'adaptateur
  technique commun : client/token Spotify, rate limiting, pacing configurable de
  `HISTORY_BACKGROUND`, retries bornés pour `429` et `5xx`, identification de
  `reason=QUOTA_EXCEEDED`/403, logs et redaction des secrets, headers, requêtes et réponses
  sensibles. Un `429` ordinaire respecte `Retry-After` ou attend `31` secondes par défaut ; un
  `QUOTA_EXCEEDED` arrête `PRIMARY` et fait yield à `HISTORY_BACKGROUND` sans retry.
- [`services/spotify/catalog.py`](../src/spotify_automation/services/spotify/catalog.py)
  gère le cache de recherche, le TTL/cooldown des résultats trouvés ou absents, le matching
  album par requêtes de fallback et scoring titre/artiste, ainsi que la sélection stricte de
  `items[0]` pour le premier track.
- [`services/spotify/playlist.py`](../src/spotify_automation/services/spotify/playlist.py)
  gère la playlist cible : résolution ou création, preflight lecture/écriture, lecture paginée,
  ajout, suppression, remplacement d'artiste/collaboration, vérification post-écriture et
  cleanup. Les règles pures sont déléguées à `domain/playlist.py`.
- [`services/spotify/library.py`](../src/spotify_automation/services/spotify/library.py)
  parcourt les titres likés et les playlists possédées par l'utilisateur courant avec pagination,
  agrège les IDs pour la déduplication globale et ignore fail-closed les playlists tierces ou dont
  `owner.id` est absent/ambigu avant tout appel `playlist_items`. Le
  contrôle frais précédant l'ajout d'un candidat inconnu utilise Spotipy `current_user_saved_items`
  et `GET /me/library/contains`, avec des URI `spotify:track:<track_id>` et 40 URI maximum par
  appel. Toute réponse invalide ou erreur ambiguë reste fail-closed.
- [`services/spotify/history.py`](../src/spotify_automation/services/spotify/history.py) réalise
  le catch-up secondaire et progressif de l’index cumulatif : découverte dynamique des playlists
  possédées par l'utilisateur courant,
  pagination round-robin, reprise par curseur/ancre, tolérance 403 et yield immédiat sur
  `QUOTA_EXCEEDED` de la phase basse priorité. Il intervient après les écritures principales,
  sous la phase `HISTORY_BACKGROUND` ; un `429` ordinaire respecte `Retry-After` ou le fallback
  de `31` secondes puis reprend avec les retries bornés. Un quota ne peut pas prendre la priorité
  sur `PRIMARY`. Il exclut uniquement la playlist cible par son ID, après le filtre
  d'ownership. Pour les likes déjà
  rattrapés, il lit le préfixe récent jusqu'à la frontière connue au lieu d'un rescan complet
  systématique. L’identité est toujours le `track_id` ; l’offset reste local à une page,
  `added_at` porte la récence et `snapshot_id` ne sert qu’à déclencher une réévaluation après
  mutation ou réordonnancement.

### Infrastructure

- [`infrastructure/paths.py`](../src/spotify_automation/infrastructure/paths.py) centralise les
  chemins des états, rapports, caches, namespaces et opérations de rétention. La publication des
  états passe par une allowlist explicite incluant `processed_albums*.json`, `processed_tracks*.json`,
  `listening_history.json`, `listening_history_progress.json` et `rejected_tracks.json`.
- [`infrastructure/run_state.py`](../src/spotify_automation/infrastructure/run_state.py) lit
  et écrit l'état et `processed_tracks` avec compatibilité legacy, tri et écriture temporaire.
- [`infrastructure/listening_history.py`](../src/spotify_automation/infrastructure/listening_history.py)
  persiste atomiquement `state/listening_history.json` et
  `state/listening_history_progress.json`. Le premier est la mémoire cumulative versionnée des
  likes et playlists possédées par l'utilisateur courant ; le second est une progression technique séparée contenant les
  curseurs, ancres et snapshots nécessaires à la reprise.
- [`infrastructure/run_reporting.py`](../src/spotify_automation/infrastructure/run_reporting.py)
  produit `run_report.txt` et `run_summary.json` à partir des métriques et décisions du run.
- [`infrastructure/run_lifecycle.py`](../src/spotify_automation/infrastructure/run_lifecycle.py)
  regroupe les métriques explicites, la progression `_meta`, la détermination de `completed`,
  `failed` ou `quota_reached`, les skips/missing, les rapports et la persistance finale. Un run
  `quota_reached` n'avance jamais `last_completed_run_at`; seul `completed` peut l'avancer.
- [`infrastructure/maintenance.py`](../src/spotify_automation/infrastructure/maintenance.py)
  orchestre la rotation des caches Genius/Spotify et le nettoyage des fichiers temporaires, avec
  l’adaptateur historique basé sur le répertoire courant lorsque nécessaire.

### Configuration et CLI

- [`config.py`](../src/spotify_automation/config.py) est l'autorité des variables d'environnement
  et des paramètres Spotify, avec des fallbacks tolérants aux valeurs absentes, vides ou invalides.
- [`cli/main.py`](../src/spotify_automation/cli/main.py) assemble les dépendances, initialise le
  lifecycle, récupère les releases Genius, précharge les index Spotify, orchestre la boucle de
  synchronisation et conserve les règles qui n'ont pas de frontière plus spécialisée. Les
  écritures principales sont terminées avant le catch-up `HISTORY_BACKGROUND`, et le contrôle frais
  des likes est effectué avant l'ajout d'un candidat inconnu. La sélection possède aussi une
  fenêtre de recovery de releases indépendante de `last_completed_run_at`, bornée par la date de
  sortie précise du track ajouté le plus récemment dans la playlist cible Spotify et refermée
  uniquement par un run `completed` lié à cette ancre; les entrées pré-cutoff sans état dans cette
  fenêtre portent `late_source_entry`. Il garde aussi les réexports
  historiques utilisés par les tests et callers.
- [`runtime.py`](../src/spotify_automation/runtime.py) est une façade de compatibilité pour les
  exports domaine, chemins et services historiquement importés sous `main`.
- Les wrappers racine [`main.py`](../main.py), [`get_refresh_token.py`](../get_refresh_token.py),
  [`history_liked_songs.py`](../history_liked_songs.py),
  [`history_playlist_snapshot.py`](../history_playlist_snapshot.py),
  [`history_scheduler.py`](../history_scheduler.py) et [`history_catchup.py`](../history_catchup.py)
  ajoutent `src/` au chemin puis délèguent à `spotify_automation.cli`. Ils ne contiennent pas
  d'implémentation métier.

## Sens des dépendances

Le sens opérationnel actuel est le suivant :

```text
config
   ↑
domain ← sources ← cli
   ↑       ↓       ↑
infrastructure ← services ← cli
        ↑          ↑
        └──────── runtime
```

Règles vérifiées par les tests d'architecture :

- `domain/` ne dépend pas de `services/`, `infrastructure/`, `sources` ou `cli/` ;
- les couches canoniques ne dépendent pas de la CLI ;
- les wrappers racine ne définissent ni fonction ni classe locale ;
- les appels Spotify restent derrière `services/`, et aucune opération réseau ne descend dans
  `domain/` ;
- `state/` distingue les états métier canoniques et la progression technique ; `reports/` expose
  les résultats d'exécution ; `cache/` contient des données reconstructibles. La frontière de
  publication est une allowlist explicite et ne doit jamais s'étendre à tout le répertoire
  `state/`.

La CLI peut dépendre des frontières canoniques pour l'assemblage. Les dépendances techniques
ponctuelles de l'infrastructure vers des services (par exemple le writer du search cache ou les
logs de maintenance) restent des adaptateurs d'I/O ; elles ne doivent pas réintroduire de logique
métier dans l'infrastructure.
