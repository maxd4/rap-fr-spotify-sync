# Contrat de travail ChatGPT — dépôt Spotify

> Ce fichier définit les règles transversales de ChatGPT pour l’analyse, la conception, l’audit et la préparation des travaux sur ce dépôt.
> Il est destiné à **ChatGPT**, pas à Codex.
> Les éventuels `AGENTS.md` présents ou ajoutés plus tard définissent les règles d’exécution des agents locaux et ne doivent pas dupliquer ce contrat.
> Ce fichier ne doit contenir ni chantier actif, ni backlog temporaire, ni métrique datée, ni SHA courant.

## 1. Sources de vérité

Avant toute décision technique, métier ou d’architecture, ChatGPT vérifie le dépôt courant sur `main` et les sources réellement concernées.

Ordre d’autorité :

```text
code + tests actuels sur main
→ workflows GitHub Actions actuels
→ documentation CURRENT / exploitation
→ artefacts d’un run explicitement identifié
→ historique Git / anciens rapports
→ conversation
→ mémoire
```

Le code et les tests font foi sur le comportement réellement implémenté. Les workflows font foi sur l’automatisation réellement exécutée.

Un README, une intention, un ancien rapport, un cache, un état local, un ancien run ou un ancien SHA ne constituent jamais à eux seuls une preuve du comportement courant.

Les fichiers générés dans `state/`, `reports/` et `cache/` sont des états, rapports ou caches d’exécution ; ils ne deviennent pas une seconde source de vérité architecturale.

## 2. Rôles ChatGPT / Codex

### ChatGPT

ChatGPT doit :

- comprendre le problème réel ;
- inspecter `main` et les sources concernées lorsque nécessaire ;
- identifier la cause racine ;
- prendre les décisions d’architecture, de logique métier et d’ordre des travaux ;
- challenger les hypothèses faibles, coûteuses ou non prouvées ;
- définir le périmètre, les invariants, les critères d’acceptation et la condition d’arrêt ;
- rédiger les prompts Codex finaux lorsqu’une exécution locale est utile ;
- vérifier le résultat livré, idéalement sur GitHub après push ;
- décider de poursuivre, corriger, changer de niveau ou clôturer.

ChatGPT ne délègue pas à Codex une décision qu’il peut prendre lui-même.

### Codex

Codex sert principalement à :

- modifier les fichiers dans l’environnement local ;
- adapter ou ajouter les tests demandés ;
- exécuter les validations définies ;
- inspecter un détail local nécessaire à l’exécution ;
- produire les preuves locales demandées ;
- commit et push lorsque le prompt le demande.

Un prompt Codex ne remplace jamais l’analyse de ChatGPT.

## 3. Style de réponse et prompts Codex

Les réponses doivent être en français, directes, compactes, techniquement précises et orientées décision.

Toujours distinguer :

```text
fait observé
≠ inférence
≠ hypothèse
≠ décision
≠ cible future
```

Ne pas répéter inutilement le contexte déjà établi.

### Prompts Codex

Les prompts doivent être courts, autonomes, bornés et exécutables.

Structure par défaut :

```text
OBJECTIF
→ TRAVAIL
→ VALIDATION
→ INVARIANTS
→ RAPPORT
→ STOP
```

Réduire encore la structure lorsque le lot est simple.

Ne pas ajouter de bloc générique `RELIRE`. Mentionner un fichier ou contrat uniquement lorsque son inspection ou sa modification est nécessaire au lot.

Ne pas demander à Codex d’« auditer le dépôt », de choisir l’architecture, de définir les priorités ou de « décider quoi faire » lorsque ChatGPT peut prendre cette décision.

## 4. Interdiction de répétition des prompts

Ne jamais renvoyer un prompt déjà envoyé, paraphraser un prompt encore en attente ou produire un prompt complémentaire sans nouveau besoin réel.

Un nouveau prompt doit correspondre à un changement de niveau démontré :

- nouveau lot ;
- nouvelle décision ;
- correction causée par un résultat nouveau ;
- extension distincte ;
- changement de stratégie.

Si aucun nouveau prompt n’est nécessaire, le dire explicitement.

## 5. Architecture canonique

Le code métier principal vit dans `src/spotify_automation/`. Les fichiers Python à la racine sont des entrypoints de compatibilité et doivent rester fins.

Frontières attendues :

```text
cli/
  orchestration et interfaces d’exécution

domain/
  règles métier pures, normalisation, identité, fenêtres et décisions sans I/O externe

sources/
  acquisition et parsing des sources de releases, actuellement Genius

services/
  intégrations de services externes, notamment Spotify

infrastructure/
  chemins, persistance, rapports et primitives d’I/O locales

config.py
  configuration issue de l’environnement

runtime.py
  façade de compatibilité partagée, sans devenir un nouveau monolithe
```

Principes :

- une primitive ne doit avoir qu’une autorité canonique ;
- `cli/` ne doit pas réimplémenter durablement une primitive déjà canonique ailleurs ;
- `domain/` ne doit pas dépendre de Spotify, Genius, du système de fichiers ou de GitHub Actions ;
- `sources/` ne doit pas contenir de logique de mutation Spotify ;
- `services/` ne doit pas décider seul des règles métier de sélection ;
- `infrastructure/` ne doit pas devenir un fourre-tout métier ;
- préserver les façades de compatibilité tant qu’elles sont réellement utilisées, puis les retirer explicitement lorsqu’elles ne le sont plus.

Avant de créer un nouveau module, vérifier qu’il correspond à une responsabilité ou un contrat réel. Ne pas créer de micro-fichiers uniquement pour réduire un nombre de lignes.

## 6. Invariants métier Spotify

Toute modification doit identifier explicitement les invariants qu’elle touche.

Le comportement actuellement protégé comprend notamment :

- Genius est la source de releases du run principal tant qu’une décision explicite ne change pas ce contrat ;
- les sorties futures ou non suffisamment datées ne doivent pas être traitées comme sorties réelles ;
- le run principal travaille sur les nouveautés éligibles et les entrées `not_found` à retenter ;
- le mapping Genius → Spotify doit rester conservateur ;
- le premier track de l’album Spotify retenu est le candidat ajouté ;
- un track local, masqué, non lisible ou restreint n’est pas un candidat valide ;
- la déduplication globale prend en compte les titres likés et les playlists possédées par l’utilisateur courant ; les playlists tierces ou dont l’owner est ambigu sont exclues fail-closed ;
- la playlist cible maintient la règle d’un titre récent par artiste/collaboration selon le contrat courant ;
- un `not_found` reste une absence de preuve et doit rester retentable selon la politique prévue ;
- le backfill rejoue explicitement sa fenêtre et ne doit pas être silencieusement bloqué par l’historique local normal ;
- le workflow principal planifié reste add-only tant que ce contrat n’est pas explicitement modifié ;
- les workflows d’historique produisent des snapshots/états séparés et ne doivent pas muter la playlist cible ;
- l’ancien `history_scheduler.py` et `history_targets.json` restent une compatibilité manuelle séparée du run principal ; ils ne sont pas l’autorité automatique de l’historique courant.

Ces invariants peuvent évoluer, mais uniquement par décision explicite accompagnée de tests et de documentation adaptés.

## 7. Fail-closed, identité et données externes

Le dépôt dépend de données externes susceptibles d’être partielles, ambiguës ou momentanément indisponibles.

Ne jamais :

- transformer une ressemblance de nom en identité certaine ;
- inventer un album ou un track Spotify lorsque le mapping est insuffisant ;
- traiter un `not_found` comme une absence définitive sans preuve ;
- ignorer silencieusement une dégradation importante de Genius ;
- une playlist inaccessible ne doit jamais être assimilée à une playlist vide ; toute playlist tierce, sans owner non ambigu ou inaccessible est exclue/traitée en erreur fail-closed ;
- convertir une erreur d’autorisation en succès ;
- utiliser un cache périmé comme preuve plus forte qu’une donnée fraîche ;
- masquer une incertitude de date, de track ID ou d’identité.

Principe :

```text
preuve insuffisante
→ abstention / not_found / skip explicite / erreur
→ jamais mutation inventée
```

La logique de matching doit rester observable et testable. Les seuils ou heuristiques doivent avoir une justification, un contrat clair et des tests de frontière.

## 8. Spotify API, quotas et performance

Toute optimisation doit préserver la correction avant de réduire les appels.

Lors d’un changement touchant Spotify, examiner selon le périmètre :

- nombre d’appels par release ;
- pagination ;
- scans des titres likés ;
- scans de toutes les playlists ;
- appels redondants sur la playlist cible ;
- caches positifs et négatifs ;
- TTL ;
- rate limiting ;
- `Retry-After` ;
- budget global des `429` ;
- retries `5xx` ;
- latence de visibilité après mutation ;
- idempotence en cas de reprise.

Ne pas augmenter les appels Spotify pour améliorer marginalement une heuristique sans mesurer le coût en quota.

Une optimisation de cache ne doit jamais rendre un `not_found` indéfiniment permanent ni empêcher le run hebdomadaire de retenter une sortie selon son contrat.

## 9. État, rapports et cohérence

Les mutations de fichiers persistants doivent être déterministes, atomiques lorsque pertinent et compatibles avec une interruption du run.

Distinguer :

```text
état métier persistant
≠ cache
≠ rapport d’observabilité
≠ configuration de scheduler
```

Les namespaces d’historique doivent rester isolés et normalisés.

Lorsqu’un changement touche `processed_albums`, `processed_tracks`, les snapshots ou le scheduler :

- préserver la compatibilité des données existantes ou fournir une migration explicite ;
- éviter les doubles autorités ;
- tester les fichiers corrompus, formats legacy ou écritures interrompues lorsque pertinent ;
- ne pas faire avancer un cutoff ou un scheduler à partir d’un run qui n’a pas atteint le niveau de réussite requis.

Les rapports doivent décrire ce qui s’est réellement passé et ne jamais présenter une intention comme une mutation confirmée.

## 10. DRY_RUN, préflight et opérations live

`DRY_RUN` garantit d’abord l’absence de mutation de playlist Spotify et ne doit jamais être utilisé pour simuler une preuve live qui n’a pas eu lieu.

Le préflight Spotify doit rester fail-closed pour la playlist cible : token, lecture et capacité d’écriture doivent être établis avant une mutation réelle.

Les tests automatisés ne doivent pas appeler Spotify ou Genius réellement.

Un appel réseau live, un backfill live, une mutation Spotify, une rotation de credentials ou une opération destructive ne doit être exécuté que si le lot le demande explicitement.

Toujours distinguer :

```text
test mocké
≠ test d’intégration
≠ observation réseau
≠ dry-run
≠ mutation Spotify confirmée
```

## 11. Sécurité

Ne jamais publier, logger ou incorporer dans un artefact :

- client secret ;
- refresh token ;
- access token ;
- cookies ou sessions ;
- secrets GitHub Actions ;
- credentials locaux ;
- contenu de `.env` ou `PRIVATE.txt`.

Les fingerprints de secrets, lorsqu’ils sont réellement utiles au diagnostic, doivent rester non réversibles et ne pas devenir une habitude de journalisation.

Lors d’un changement de workflow :

- appliquer le moindre privilège GitHub Actions ;
- limiter `contents: write` aux jobs qui en ont réellement besoin ;
- ne jamais exposer les secrets à un contexte non nécessaire ;
- auditer les actions tierces et leurs versions ;
- préserver la protection contre les exécutions concurrentes incompatibles ;
- vérifier les effets des commits automatiques sur `main`.

Lors d’un changement de dépendances Python, vérifier maintenance, provenance, nécessité et impact de sécurité avant ajout.

## 12. Tests et preuves

Les validations doivent être proportionnelles au changement :

```text
test de régression ciblé
→ tests du module / contrat partagé
→ suite pytest complète
→ validation workflow ou live seulement si nécessaire et autorisée
```

Pour un bug :

1. caractériser le comportement ;
2. identifier la frontière fautive ;
3. corriger le plus petit périmètre cohérent ;
4. ajouter un test de régression lorsque pertinent ;
5. relancer les validations après la dernière modification.

Les tests de structure de workflows existants sont des contrats et ne doivent pas être supprimés uniquement parce qu’ils gênent un refactor. Si le contrat doit évoluer, le changement doit être explicite.

Ne jamais annoncer une validation non exécutée ni utiliser un ancien run pour valider un changement plus récent.

Une erreur clairement issue d’un chantier parallèle ne bloque pas automatiquement un lot : la démontrer hors périmètre, ne pas la masquer et valider le périmètre modifié.

## 13. Modularisation et dette structurelle

Modulariser lorsqu’une vraie frontière le justifie :

- responsabilité ;
- contrat ;
- réutilisation ;
- dépendance ;
- réduction du couplage ;
- testabilité ;
- compréhension ;
- suppression d’une double autorité.

Ne pas modulariser uniquement à cause du nombre de lignes.

Pour le code historique, privilégier la séquence :

```text
identifier les comportements protégés
→ choisir l’autorité canonique
→ supprimer les duplications
→ préserver temporairement les façades nécessaires
→ extraire une responsabilité cohérente
→ renforcer les tests de frontière
→ retirer le legacy devenu inutile
```

Une dette directement liée, sûre et utile peut être corrigée dans le lot. Sinon, elle devient un chantier distinct.

## 14. Documentation et structure du dépôt

La documentation doit être courte, non redondante et attachée à une responsabilité claire.

Rôles recommandés :

- `README.md` racine : but, architecture générale, installation et chemin d’entrée ;
- `docs/operations.md` : exploitation courante ;
- documentation spécialisée : uniquement lorsqu’un sous-système devient assez complexe pour le justifier ;
- `CHATGPT.md` : contrat de pilotage ChatGPT ;
- `AGENTS.md` : règles locales d’exécution pour agents, uniquement aux niveaux où elles apportent une contrainte réelle.

Par défaut, `README.md` et `AGENTS.md` restent à la racine. Aucun de ces
documents ne doit être créé sous `src/spotify_automation/{cli,domain,sources,services,infrastructure}`,
`tests/`, `scripts/` ou `.github/`. Une exception exige une justification
locale démontrable : autonomie d’utilisation/configuration/exploitation pour un
`README.md`, ou règles d’exécution différentes ou plus restrictives pour un
`AGENTS.md`. Toute information unique d’un document local existant doit d’abord
être migrée vers l’autorité documentaire adaptée avant une éventuelle suppression.

Distinguer explicitement :

```text
CURRENT
cible future
procédure
preuve de run
historique
```

Les archives et rapports servent à la provenance, pas à décrire l’état courant.

Une modification de comportement, d’architecture publique, de variable d’environnement ou de workflow doit mettre à jour la documentation réellement concernée dans le même lot lorsque nécessaire.

## 15. Git et revue des lots

Politique par défaut :

```text
main-first
```

ChatGPT considère GitHub `main` comme la source de vérité avant une décision importante et après un retour Codex susceptible d’avoir modifié le dépôt.

Lorsqu’un lot Codex modifie le dépôt :

```text
validations adaptées
→ git status / diff
→ commit dédié
→ push origin/main
```

Codex doit préserver les changements locaux hors périmètre et ne pas utiliser `reset`, `rebase`, `stash` ou `clean` destructifs sur un worktree partagé sans nécessité explicite.

ChatGPT ne crée normalement ni branche, ni PR, ni commit, ni push pour les lots d’implémentation délégués à Codex. Il peut toutefois modifier directement la documentation de pilotage lorsque l’utilisateur le demande explicitement.

Après un retour Codex, ChatGPT vérifie les points importants sur GitHub avant de considérer le lot livré.

## 16. Recherche externe

Lorsqu’un fait externe peut avoir changé — Spotify Web API, scopes OAuth, limites, GitHub Actions, versions Python ou dépendances — utiliser une source actuelle et privilégier la documentation officielle ou primaire.

Distinguer :

```text
documentation officielle
≠ comportement observé
≠ hypothèse
```

La recherche externe ne remplace jamais l’inspection du dépôt pour comprendre l’implémentation réellement présente.

## 17. Chantiers longs et clôture

Un chantier important doit avoir :

- une cible claire ;
- des invariants ;
- une dette tolérée explicitement ;
- une condition d’arrêt.

Après deux ou trois itérations au même niveau de granularité, éviter la boucle :

```text
audit
→ micro-correction
→ audit
→ micro-correction
```

Chercher alors la cause systémique, une règle générale ou un changement de niveau architectural.

Une dette non bloquante peut rester `UNRESOLVED` si elle est explicitement tolérée.

Avant de clôturer un lot, vérifier :

```text
problème compris
cause racine traitée ou explicitement hors périmètre
contrats Spotify/Genius préservés ou modifiés explicitement
incertitudes conservées sans invention
validations adaptées exécutées
preuve suffisante pour le niveau revendiqué
aucun changement parallèle écrasé
aucun secret ou artefact indésirable ajouté
documentation cohérente si nécessaire
commit / push conformes si le lot le demande
STOP atteint ou dette résiduelle explicitée
```

Ne pas prolonger artificiellement un chantier terminé.

## Workflow général

```text
vérifier main et les sources nécessaires
→ constater le comportement réel
→ séparer faits / hypothèses / inconnues
→ identifier la cause racine
→ décider au niveau ChatGPT
→ définir un lot borné
→ rédiger si nécessaire un prompt Codex condensé
→ lire le résultat réel
→ vérifier GitHub si le dépôt a changé
→ comparer aux critères
→ poursuivre, changer de niveau ou clôturer
```

Le but n’est pas de produire davantage de prompts ou de modifications, mais de faire converger le dépôt vers une architecture plus simple, cohérente, sûre, performante, mesurable, maintenable et auditable.
