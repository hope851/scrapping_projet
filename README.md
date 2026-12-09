# Scrapers MongoDB

Les cinq scripts enregistrent leurs résultats dans MongoDB au lieu de générer
ou modifier des fichiers JSON :

| Script | Collection |
| --- | --- |
| `scapActuUy1.py` | `actualites_uy1` |
| `scrapActuMinsup.py` | `actualites_minesup` |
| `scrape_ees.py` | `ees_programmes` |
| `scrape_sessions_admission.py` | `sessions_admission` |
| `scrape_tutelles.py` | `tutelles` |

Chaque résultat est enregistré comme document. Un `_id` déterministe empêche
les doublons : les actualités utilisent leur URL normalisée, les EES leur nom
et leur type, les sessions leur établissement, concours, programme et année
(ou URL source), et les tutelles leur nom et nom technique. Les données
existantes sont fusionnées avec les nouvelles ; les champs nouveaux non vides
mettent à jour le document sans effacer les valeurs existantes par des valeurs
vides.

## Configuration sous Windows PowerShell

Installe les dépendances dans l’environnement Python du projet :

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-scraper.txt
```

Configure l’URI MongoDB dans ta session PowerShell, sans la placer dans le
dépôt ni la partager :

```powershell
$env:MONGODB_URI = "URI_DE_CONNEXION_MONGODB"
$env:MONGODB_DATABASE = "balepahope_db_user"
```

L’URI peut désigner une instance MongoDB locale ou MongoDB Atlas. Les scripts
créent les collections à la première écriture si elles n’existent pas.

Lance ensuite le script voulu, par exemple :

```powershell
.\venv\Scripts\python.exe .\scrapActuMinsup.py
```

En l’absence d’`MONGODB_URI`, ou si MongoDB est inaccessible, le script échoue
explicitement au lieu de créer un fichier de repli.

## Déploiement de l’API FastAPI sur Vercel

Le dossier `api/` contient l’application FastAPI. À la racine du dépôt, importe
le projet dans Vercel, puis déploie-le sans changer le répertoire racine.
Vercel installera les dépendances de `requirements.txt` et utilisera Python
3.12.

Après le déploiement :

- `/` renvoie l’état de l’API ;
- `/api/health` est le contrôle de santé ;
- `/api/docs` ouvre la documentation interactive.

Les scripts de scraping ne sont pas lancés par ces routes. Ils utilisent
Crawl4AI et un navigateur headless, et certains peuvent dépasser la durée
d’exécution d’une fonction serverless Vercel. Exécute-les dans un worker ou
sur un hébergement adapté aux tâches longues ; installe alors aussi
`requirements-scraper.txt` et configure `MONGODB_URI` et, si nécessaire,
`MONGODB_DATABASE` dans l’environnement du worker. Les fichiers Vercel
excluent l’environnement virtuel et les artefacts locaux du déploiement.
