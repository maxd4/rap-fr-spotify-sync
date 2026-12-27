# Qualité et validation

La commande canonique est :

```powershell
python scripts/quality_gate.py
```

Le script exécute les outils avec l'interpréteur courant. La CI qualité utilise explicitement
Python 3.11 et installe `requirements-dev.txt`. La dépendance runtime minimale est
`spotipy>=2.26.0`, requise pour le contrôle frais des likes via `/me/library/contains`.

## Outils

- `pytest` exécute la suite offline ; les tests ne déclenchent pas d'appel Spotify ou Genius réel.
- `pytest-cov` mesure la couverture des lignes et des branches de `src/spotify_automation`.
- `ruff` applique la configuration de `pyproject.toml` : cible Python 3.11, erreurs de syntaxe,
  pyflakes/pycodestyle essentiels et Bugbear, sans imposer une famille de style massive.
- `bandit` cherche les problèmes de sécurité ; les findings `HIGH` sont bloquants, les niveaux
  `LOW` et `MEDIUM` sont suivis comme advisory.
- `vulture` signale le code potentiellement mort comme advisory, notamment les exports de
  compatibilité conservés intentionnellement.
- `deptry` vérifie les dépendances runtime/dev et les imports first-party déclarés.
- `radon` mesure la complexité cyclomatique maximale comme indicateur de tendance advisory.
- `pip-audit` vérifie les vulnérabilités connues des dépendances. Une indisponibilité réseau est
  classée `BLOCKED (network unavailable)` et ne devient pas un faux échec du gate.

## Bloquant contre advisory

Le code de sortie est non nul uniquement pour les gates bloquants :

- échec de `pytest` ;
- échec Ruff ;
- rapport de couverture absent ou régression de ligne/branche ;
- finding Bandit `HIGH` ;
- rapport Bandit manquant.

Les résultats Vulture, deptry, Bandit `LOW/MEDIUM`, Radon et pip-audit sont affichés même s'ils
régressent ou si leur outil échoue. Ils alimentent l'audit sans déclencher à eux seuls une
publication bloquée.

## Baseline et ratchet

[`quality-baseline.json`](../quality-baseline.json) est l'autorité des métriques de départ :

- `line_coverage` et `branch_coverage` ;
- `max_cyclomatic_complexity` ;
- `vulture_findings` ;
- `deptry_findings` ;
- `bandit_low_medium_findings`.

La couverture suit un ratchet : une baisse de ligne ou de branche est bloquante. Les autres
champs indiquent une tendance `improvement`, `stable` ou `regression`, mais ne sont pas des
seuils bloquants dans ce lot. Il ne faut pas abaisser la baseline pour masquer une régression.

## Local et CI

Installation runtime seule :

```powershell
python -m venv .venv
. .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Installation développement/qualité :

```powershell
pip install -r requirements-dev.txt
python scripts/quality_gate.py
```

Validation locale minimale :

```powershell
py -3.11 -m pytest -q
python scripts/quality_gate.py
git diff --check
```

Le workflow [`quality.yml`](../.github/workflows/quality.yml) s'exécute sur push vers `main`,
pull request ou déclenchement manuel. Il est en lecture seule (`contents: read`), n'a pas de
secrets Spotify et utilise une concurrence qui annule un run qualité obsolète. Le workflow de
synchronisation installe également `requirements-dev.txt` car il exécute les tests avant le run
Spotify.

## Nature des preuves

- Une preuve locale montre le résultat des tests et outils dans le checkout courant et avec les
  dépendances effectivement installées sur cette machine.
- Une preuve CI montre qu'un runner GitHub avec Python 3.11 a exécuté le workflow versionné. Elle
  n'est pas remplacée par une exécution locale sur une autre version de Python.
- Une preuve offline ne prouve ni l'authentification Spotify, ni les quotas, ni la visibilité
  différée d'une playlist.
- Les tests du contrôle frais des likes vérifient hors réseau le contrat Spotipy réel : route
  `me/library/contains`, paramètre `uris`, URI `spotify:track:*`, batches de 40 maximum et
  remappage des booléens ; aucune méthode mockée spécifique aux anciens tracks ne remplace cette
  preuve.
- Une preuve live Spotify exige un run externe explicitement autorisé avec des credentials valides.
  Aucun test de cette chaîne qualité n'effectue ce run.
