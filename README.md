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

La collection des concours peut être remplacée par la variable
`CONCOURS_COLLECTION` si l’interface Next.js utilise un autre nom. La valeur
par défaut reste `sessions_admission`. Les documents y sont enregistrés avec
`reviewStatus: "PENDING_ADMIN_REVIEW"` et leurs champs administrables sont
placés dans `formData`.

Chaque résultat est enregistré comme document. Un `_id` déterministe empêche
les doublons : les actualités utilisent leur URL normalisée, les EES leur nom
et leur type, les sessions leur établissement, concours, programme et année
(ou URL source), et les tutelles leur nom et nom technique. Les données
existantes sont fusionnées avec les nouvelles ; les champs nouveaux non vides
mettent à jour le document sans effacer les valeurs existantes par des valeurs
vides.

Pour les arrêtés MINESUP scannés, `scrape_sessions_admission.py` rend les pages
en images avec PyMuPDF puis utilise Tesseract OCR en français et en anglais
avant de relancer l’extraction structurée. Sur GitHub Actions, Tesseract est
installé automatiquement avec les langues françaises. `MAX_PDF_OCR_PAGES`
limite par défaut à 20 pages le traitement OCR de chaque PDF.

Le modèle d'extraction peut être configuré avec `LLM_PROVIDER`. Gemini est le
fournisseur par défaut sur GitHub Actions (`gemini/gemini-2.5-flash`) lorsque
`GEMINI_API_KEY` est défini. Ajoute ce secret dans GitHub Actions. Si Gemini
n'est pas disponible, le script utilise OpenAI avec `OPENAI_API_KEY` ou
`LLM_API_TOKEN`.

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

Pour démarrer l’API en local depuis PowerShell :

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m uvicorn api.index:app --reload
```

Ouvre ensuite `http://127.0.0.1:8000/docs` pour essayer les routes ou
`http://127.0.0.1:8000/health` pour vérifier que l’API répond.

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

## Exécuter les scrapers avec GitHub Actions

Le workflow `.github/workflows/scraping.yml` peut être lancé manuellement
depuis l’onglet **Actions** du dépôt GitHub ou automatiquement chaque jour à
02 h, heure du Cameroun (01 h UTC). Il installe Python, Crawl4AI et Chromium,
puis exécute les cinq scripts l’un après l’autre.

Avant le premier lancement, dans **Settings > Secrets and variables > Actions** :

- crée le secret `MONGODB_URI` avec l’URI MongoDB ;
- crée le secret `OPENAI_API_KEY` ou `LLM_API_TOKEN` pour l’extraction des
  concours. Le script utilise le fournisseur LLM configuré dans
  `LLM_PROVIDER` (OpenAI par défaut) ; son utilisation peut être payante ;
- facultativement, crée la variable `MONGODB_DATABASE`. Sans elle, les scripts
  utilisent `balepahope_db_user`.

Le navigateur est lancé en mode headless dans Actions. Le workflow peut être
lancé depuis **Actions > Scraping vers MongoDB > Run workflow** ; ses journaux
et son résultat sont visibles dans l’exécution. GitHub applique des limites de
minutes et de durée qui dépendent du dépôt et de son offre. Ne publie jamais
les URI ou clés API dans le code ou les journaux.
