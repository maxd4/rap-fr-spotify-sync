# Spotify Playlist Automation

Ce projet repère les sorties rap FR publiées sur Genius, cherche leur album sur Spotify, puis ajoute la première piste à une playlist cible.

```text
Genius → matching d’album Spotify → déduplication globale → playlist cible
```

## Règles principales

- Genius (rap FR) est la source utilisée par défaut. Les entrées non publiées ou ambiguës sont écartées.
- Pour chaque album Spotify, seule `tracks.items[0]` est retenue. Aucune piste suivante ne la remplace.
- Le run GitHub Actions de production est add-only : il ajoute les titres sans nettoyer la playlist.
- Le matching et les vérifications sont fail-closed : si l’identité ou la disponibilité d’un titre est incertaine, le script s’abstient.
- `DRY_RUN=1` est strict : le run n’écrit pas dans Spotify et ne fait pas avancer l’état de complétion.

## Démarrage local

1. Clone le dépôt et entre dans son dossier :

   ```bash
   git clone <URL_DU_DEPOT>
   cd spotify
   ```

2. Crée et active un environnement Python 3.11 :

   ```bash
   python -m venv .venv
   # macOS / Linux
   source .venv/bin/activate
   # Windows PowerShell : .\.venv\Scripts\Activate.ps1
   ```

3. Installe les dépendances :

   ```bash
   pip install -r requirements.txt
   ```

4. Copie [`.env.example`](.env.example) vers `.env`, renseigne les identifiants de ton application Spotify et l’ID de ta playlist. Ajoute `http://127.0.0.1:8888/callback` dans les Redirect URIs de l’application Spotify. Le fichier `.env` est un aide-mémoire : le projet ne le charge pas automatiquement. Dans PowerShell, importe ses valeurs dans la session courante :

   ```powershell
   Get-Content .env | ForEach-Object {
     if ($_ -match '^\s*([^#=]+)=(.*)$') {
       Set-Item -Path ("Env:" + $matches[1]) -Value $matches[2]
     }
   }
   ```

5. Récupère un refresh token avec le callback loopback, ajoute le token affiché dans `.env`, puis réimporte le fichier et lance une simulation :

   ```powershell
   python .\get_refresh_token.py
   # Ajoute le token affiché dans .env, puis réimporte .env avec la commande ci-dessus.
   $env:DRY_RUN = "1"
   python .\main.py
   ```

   Le callback loopback ne nécessite pas Cloudflared. Cloudflared est une option uniquement si tu as besoin d’un callback HTTPS distant. Le refresh token est un secret : ne le commite pas et ne le partage pas.

## GitHub Actions sur ton fork

Active GitHub Actions sur le fork et ajoute dans **Settings → Secrets and variables → Actions** :

- `SPOTIFY_CLIENT_ID`
- `SPOTIFY_CLIENT_SECRET`
- `SPOTIFY_REFRESH_TOKEN`
- `SPOTIFY_PLAYLIST_ID` (ID de la playlist cible, requis par le workflow de production)

Le workflow **Production - Spotify Playlist** tourne chaque lundi à 06:00 UTC et peut aussi être lancé manuellement depuis l’onglet **Actions**. Il utilise `SPOTIFY_SKIP_CLEANUP=1` pour rester add-only. Le workflow qualité peut être lancé séparément pour vérifier le dépôt.

## Limites et maintenance

- Spotify indique une durée de vie de six mois pour les refresh tokens concernés ; une nouvelle autorisation peut être nécessaire. Voir la [documentation Spotify sur les refresh tokens](https://developer.spotify.com/business/documentation/web-api/concepts/refresh-tokens).
- Les applications Personal sont limitées à l’usage personnel, aux utilisateurs autorisés et aux quotas du compte développeur. Les limites de requêtes peuvent évoluer ; consulte la [documentation des tiers](https://developer.spotify.com/personal/documentation/web-api/concepts/access-tiers) et des [quotas](https://developer.spotify.com/personal/documentation/web-api/concepts/rate-limits-personal).
- Genius peut modifier la structure de ses pages. Si l’extraction casse, adapte les pages configurées et leurs tests avant de relancer un run live.

## Variables d’environnement

| Variable | Rôle | Valeur initiale / remarque |
| --- | --- | --- |
| `SPOTIFY_CLIENT_ID` | Identifiant de l’application Spotify | Requis |
| `SPOTIFY_CLIENT_SECRET` | Secret de l’application Spotify | Requis, confidentiel |
| `SPOTIFY_REFRESH_TOKEN` | Autorisation Spotify renouvelable | Requis, confidentiel |
| `SPOTIFY_PLAYLIST_ID` | Playlist cible | Requis pour la production |
| `SPOTIFY_REDIRECT_URI` | Callback OAuth | `http://127.0.0.1:8888/callback` |
| `DRY_RUN` | Simulation sans écriture Spotify | `1` pour simuler |
| `SPOTIFY_SKIP_CLEANUP` | Désactive le nettoyage de playlist | `1` pour ignorer le nettoyage |
| `GENIUS_MIN_RELEASES` | Seuil de releases Genius attendu | `20` dans `.env.example` |
| `SPOTIFY_NOT_FOUND_COOLDOWN_DAYS` | Délai avant une nouvelle recherche d’un album introuvable | `6` dans `.env.example` |
| `HISTORY_NAMESPACE` | Namespace d’état pour l’historique | Vide par défaut |

## Documentation

- [Architecture](docs/architecture.md)
- [Exploitation](docs/operations.md)
- [Qualité et validations](docs/quality.md)
- [Guide pour agents IA](docs/ai-agent-guide.md)
- [Politique de sécurité](SECURITY.md)
- [Licence](LICENSE)
