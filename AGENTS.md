# Contrat d’exécution — agents locaux

> Ce fichier définit les règles d’exécution applicables à Codex et aux autres agents locaux travaillant dans ce dépôt.
> Il complète `CHATGPT.md`, qui définit le rôle de pilotage, d’audit et de décision de ChatGPT.
> Il ne contient ni backlog actif, ni priorité temporaire, ni SHA courant.

## 1. Autorité et périmètre

Travailler sur l’état local courant, normalement synchronisé avec `origin/main` avant le début du lot.

Ordre d’autorité pour l’exécution :

```text
prompt du lot
→ AGENTS.md le plus proche du fichier concerné
→ AGENTS.md racine
→ code + tests actuels
→ documentation opérationnelle pertinente
```

Un `AGENTS.md` plus profond peut préciser ou restreindre les règles de cette racine pour son sous-arbre.

Être proactif : lorsqu’un défaut réel, une régression, une incohérence ou un test manquant directement lié au périmètre est détecté pendant un lot, le corriger directement dans le lot (avec les tests et validations associés) plutôt que de simplement le signaler. Documenter clairement dans le rapport chaque correction proactive ajoutée. Ne pas élargir vers une refonte globale sans nécessité.

## 2. Rôle de l’agent

L’agent exécute le lot défini par ChatGPT ou par l’utilisateur.

Il doit :

- inspecter les fichiers nécessaires à l’exécution ;
- effectuer les modifications demandées et corriger de façon proactive les défauts réels rencontrés dans le lot ;
- préserver les comportements et invariants hors périmètre ;
- écrire ou adapter les tests nécessaires ;
- exécuter les validations demandées ;
- rapporter les résultats réels, y compris les échecs ;
- commit et push uniquement lorsque le prompt le demande.

Il ne doit pas :

- redéfinir l’architecture globale du dépôt de sa propre initiative ;
- choisir un nouveau chantier à la place de ChatGPT ;
- lancer une refonte générale non justifiée à partir d’une correction locale ;
- remplacer une règle métier par une préférence stylistique ;
- masquer un test ou une erreur pour obtenir artificiellement un état vert.

## 3. Git et worktree

Politique par défaut :

```text
main-first
```

Sauf instruction contraire :

- ne pas créer de branche ;
- ne pas faire de `reset --hard`, `clean`, stash destructif ou autre opération supprimant des changements locaux ;
- restaurer explicitement des artefacts générés obsolètes (ex. rapports locaux `DRY_RUN` incohérents avec `state/` versionné) uniquement lorsque la cohérence du dépôt l’exige et en le signalant clairement ;
- ne pas réécrire l’historique ;
- ne pas modifier des fichiers sans rapport uniquement pour normaliser le format ;
- avant commit, contrôler `git status` et le diff du lot ;
- faire un commit dédié et pousser sur `origin/main` seulement si demandé.

Si le worktree contient des changements concurrents qui empêchent une exécution sûre, ne pas les écraser. Un environnement Git isolé hors de la racine est interdit par défaut ; si le lot l’exige, arrêter et signaler `BLOCKED` tant qu’une autorisation explicite et un chemin précis ne sont pas fournis.

## 4. Environnement et commandes

Le dépôt est Python et les workflows de référence utilisent Python 3.11 sous Windows.

Privilégier des commandes compatibles PowerShell/Windows lorsque des commandes doivent être proposées ou exécutées dans cet environnement.

Validation Python de base (utiliser `.\.venv\Scripts\python.exe` en priorité lorsqu’il existe ; ne retomber sur `py -3.11` que si `.venv` est absent, et relancer dans `.venv` avant de signaler `BLOCKED` pour une dépendance manquante comme `spotipy` ou `pytest`) :

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Ne pas installer ou mettre à jour une dépendance sans nécessité explicite du lot.

Ne pas lancer d’appel réel vers Spotify, Genius ou un autre service externe sauf si le prompt l’autorise explicitement.

Un test offline ne constitue pas une preuve de comportement live.

## 5. Architecture du code

Respecter les responsabilités suivantes :

```text
src/spotify_automation/cli/
    orchestration, commandes et compatibilité CLI

src/spotify_automation/domain/
    logique métier pure et contrats indépendants des I/O

src/spotify_automation/sources/
    acquisition et parsing des sources externes, actuellement Genius

src/spotify_automation/services/
    intégrations de services, notamment Spotify

src/spotify_automation/infrastructure/
    chemins, état persistant, rapports et autres I/O techniques

src/spotify_automation/config.py
    configuration et variables d’environnement

src/spotify_automation/runtime.py
    façade de compatibilité / exports partagés
```

Les scripts Python à la racine sont des points d’entrée de compatibilité. Ne pas y réintroduire de logique métier.

Lorsqu’une primitive possède déjà une autorité canonique, la réutiliser au lieu d’en créer une seconde implémentation.

Ne pas déplacer du code uniquement pour réduire un nombre de lignes. Une extraction doit correspondre à une vraie frontière de responsabilité, de dépendance, de réutilisation ou de testabilité.

Éviter les dépendances inversées : le domaine ne doit pas dépendre de la CLI, des appels réseau ou du système de fichiers.

## 6. Invariants métier à préserver

Sauf changement explicitement demandé et validé, préserver les invariants suivants :

- Genius est la source de releases utilisée par le flux courant ;
- une release future, non publiée ou dont la date est ambiguë n’est pas traitée comme valide ;
- le mapping Genius → Spotify doit rester fail-closed en cas d’identité insuffisamment fiable ;
- pour un album Spotify valide, seule la première piste de l’album est sélectionnée ;
- ne jamais remplacer automatiquement cette première piste par une autre piste pour augmenter artificiellement la couverture ;
- une piste locale, masquée, indisponible ou restreinte ne doit pas être ajoutée ;
- la déduplication globale tient compte des playlists possédées par l’utilisateur courant et des titres likés lorsque le flux concerné l’exige ; les playlists tierces ou dont l’owner est ambigu sont exclues fail-closed ;
- le comportement « une chanson par artiste/collaboration » doit rester cohérent avec les règles et tests existants ;
- le backfill, l’historique et le run hebdomadaire ne doivent pas partager ou écraser des états qui doivent rester isolés par namespace ;
- les fichiers d’état ne doivent pas être rendus incohérents pour faire passer un run ou un test.

En cas d’ambiguïté sur l’identité d’un album, d’un artiste, d’une piste ou sur l’état distant, préférer l’abstention ou l’état explicite plutôt qu’une approximation silencieuse.

## 7. État, rapports et caches

Traiter séparément :

```text
state/   = état persistant utile aux runs
reports/ = sorties de diagnostic / preuve
cache/   = données reconstruisibles
```

Ne pas supprimer, réinitialiser ou régénérer massivement ces répertoires sans instruction explicite.

Ne pas modifier manuellement un état persistant pour simuler la réussite d’un comportement.

Toute écriture d’état doit préserver les garanties d’atomicité et de compatibilité prévues par le code.

Les fichiers générés ne doivent pas devenir une seconde implémentation du métier. Ne jamais stager ou committer un rapport local `DRY_RUN` par-dessus un rapport LIVE versionné ou incohérent avec l’état `state/` versionné (notamment `reports/not_found_retries.json` vs `state/processed_albums.json`).

## 8. Spotify, Genius, réseau et quotas

Les intégrations externes doivent rester prudentes vis-à-vis des quotas et erreurs transitoires.

Préserver ou améliorer explicitement :

- pagination correcte ;
- rate limiting ;
- gestion des `429` et `5xx` ;
- backoff borné ;
- caches dont la sémantique est démontrable ;
- traitement explicite des `403` et ressources inaccessibles ;
- absence de boucles de retry infinies.

Ne jamais transformer un échec réseau en succès métier silencieux.

Ne pas multiplier les appels API pour simplifier localement le code si le coût réseau augmente de façon significative.

## 9. Sécurité et secrets

Ne jamais afficher, committer, enregistrer dans un rapport ou recopier dans un test :

- client secret Spotify ;
- refresh token ;
- access token ;
- cookies ou sessions ;
- credentials GitHub ;
- valeurs de secrets GitHub Actions ;
- données privées sans nécessité du lot.

Les diagnostics peuvent utiliser des métadonnées non réversibles ou des fingerprints lorsqu’ils sont déjà prévus par le code, mais jamais la valeur du secret.

Ne pas ajouter de secret de test réaliste lorsqu’un placeholder suffit.

Lors d’une modification de workflow GitHub Actions :

- conserver les permissions au minimum nécessaire ;
- vérifier les conditions d’exécution et les effets d’un `if: always()` / `success()` ;
- considérer la concurrence, les commits automatiques et les risques de conflit ;
- ne pas rendre un secret accessible à une étape qui n’en a pas besoin.

## 10. Tests et validation

La validation doit suivre le périmètre réel du lot :

```text
tests directement concernés
→ tests du contrat partagé
→ suite complète si le changement peut avoir un effet transverse
```

Pour une correction de bug :

1. caractériser le comportement fautif ;
2. corriger la frontière responsable ;
3. ajouter ou adapter un test de régression lorsque pertinent ;
4. relancer les validations après la dernière modification.

Ne pas :

- supprimer un test parce qu’il échoue après une régression ;
- affaiblir une assertion sans justification fonctionnelle ;
- mocker la fonction testée au point de supprimer la preuve recherchée ;
- annoncer un test non exécuté comme réussi.

Les tests qui inspectent les workflows GitHub Actions protègent aussi des contrats opérationnels : une refonte YAML qui change volontairement le contrat doit adapter ces tests explicitement, pas les contourner.

## 11. Documentation

Mettre à jour la documentation seulement lorsqu’un changement du lot modifie réellement :

- le comportement utilisateur ou métier ;
- l’architecture comprise par un mainteneur ;
- une procédure d’exploitation ;
- une variable de configuration ;
- une commande ou un workflow ;
- un invariant durable.

Ne pas dupliquer dans le README le contenu détaillé d’un document spécialisé.

Le README racine doit rester une porte d’entrée vers le projet, pas devenir un journal de chantier.

La structure documentaire est gouvernée ainsi :

- `README.md` et `AGENTS.md` sont canoniques à la racine par défaut ; ne pas en
  créer sous `src/spotify_automation/{cli,domain,sources,services,infrastructure}`,
  `tests/`, `scripts/` ou `.github/`.
- Un `README.md` local n’est justifié que par un sous-système ayant une
  utilisation, une configuration ou une exploitation autonome suffisamment
  complexe. Un `AGENTS.md` local n’est justifié que par des règles d’exécution
  différentes ou plus restrictives que celles de la racine.
- Avant toute suppression d’un document local existant, vérifier son contenu,
  migrer seulement une information réellement unique vers l’autorité adaptée,
  puis supprimer uniquement si la nécessité locale n’est pas démontrée.

Ne pas inscrire dans `AGENTS.md` ou `CHATGPT.md` un résultat temporaire, une métrique ponctuelle, un SHA ou une dette de sprint.

## 12. Rapport et STOP

À la fin d’un lot, fournir uniquement les éléments utiles pour la décision suivante :

```text
fichiers modifiés
comportement changé ou explicitement inchangé
tests / validations réellement exécutés
résultats
risques ou dette résiduelle directement liés au lot
commit / push si demandés
```

STOP immédiat si :

- un invariant demandé ne peut pas être préservé ;
- un secret serait nécessairement exposé ;
- les changements locaux hors périmètre seraient écrasés ;
- le lot exige une décision métier ou architecturale non fournie ;
- les preuves disponibles contredisent l’objectif du prompt.

Dans ce cas, ne pas improviser une nouvelle stratégie : rapporter précisément le blocage pour décision par ChatGPT ou l’utilisateur.

## Interdiction stricte des copies hors projet

- La racine de ce dépôt est l’unique emplacement canonique de travail.
- Cette règle prévaut sur toute mention générale d’un répertoire temporaire
  système pour du contenu issu du projet.
- Il est interdit de créer, copier, cloner, snapshotter, exporter ou conserver
  hors de cette racine un fichier ou dossier issu du projet, notamment une
  copie complète, un backup, un staging, un worktree ou un clone Git.
- Cette interdiction couvre `%TEMP%`, `%TMP%`, `%LOCALAPPDATA%`, le dossier
  parent `business`, les dossiers frères et tout autre chemin externe.
- Utiliser uniquement un emplacement canonique déjà prévu sous la racine
  (`work/`, `artifacts/` ou `.artifacts/` selon le dépôt) pour les fichiers de
  travail et preuves. Ne jamais diriger volontairement un outil vers `%TEMP%`
  pour y déposer du contenu du projet.
- Si un outil exige une copie externe, arrêter l’opération et la signaler
  comme `BLOCKED`; ne pas contourner cette règle. Une exception n’est valable
  qu’avec l’autorisation explicite de l’utilisateur pour un chemin précis, et
  doit être supprimée avant la fin du lot.
- Avant de clôturer, vérifier qu’aucune copie externe n’a été créée par le lot;
  les éventuels artefacts internes générés hors du contrôle de l’agent ne
  constituent pas une autorisation de reproduire ce comportement.
