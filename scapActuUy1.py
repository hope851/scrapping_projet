import asyncio
import logging
import os
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from crawl4ai import (
    AsyncWebCrawler,
    BrowserConfig,
    CacheMode,
    CrawlerRunConfig,
)
from mongo_store import make_document_id, store_records
from record_utils import normalize_text, normalize_url


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def generate_slug(text: str) -> str:
    text = text.lower()
    text = re.sub(
        r"[éèêëàâäôöûüç]",
        lambda match: {
            "é": "e", "è": "e", "ê": "e", "ë": "e",
            "à": "a", "â": "a", "ä": "a",
            "ô": "o", "ö": "o", "û": "u", "ü": "u", "ç": "c",
        }[match.group(0)],
        text,
    )
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


async def main():
    liste_page_url = "https://uy1.uninet.cm/evenements-et-actualites/"

    browser_config = BrowserConfig(
        headless=os.getenv("CRAWL4AI_HEADLESS", "false").strip().lower()
        in {"1", "true", "yes"},
        ignore_https_errors=True,
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        headers={
            "Accept-Language": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7"
        },
        extra_args=[
            "--disable-blink-features=AutomationControlled",
            "--disable-infobars",
            "--no-sandbox",
        ],
    )

    config_articles = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        wait_until="domcontentloaded",
        page_timeout=180000,
    )

    try:
        async with AsyncWebCrawler(config=browser_config) as crawler:
            logger.info("Analyse de la page principale : %s", liste_page_url)

            try:
                result_principal = await crawler.arun(
                    url=liste_page_url,
                    config=config_articles,
                )
            except Exception:
                logger.exception(
                    "Impossible de charger la page principale. "
                    "Vérifie la connexion Internet et réessaie."
                )
                return

            if not result_principal or not result_principal.success:
                erreur = (
                    result_principal.error_message
                    if result_principal
                    else "Aucun résultat reçu"
                )
                logger.error("Échec de la page principale : %s", erreur)
                return

            soup_main = BeautifulSoup(
                result_principal.html or "",
                "html.parser",
            )
            liens_bruts = soup_main.select(
                "h3 a, .entry-title a, .post-title a"
            )

            urls_a_scraper = []
            for lien in liens_bruts:
                href = lien.get("href")
                if href and "category" not in href and href != "#":
                    urls_a_scraper.append(urljoin(liste_page_url, href))

            urls_a_scraper = list(dict.fromkeys(urls_a_scraper))
            logger.info("%d liens uniques trouvés", len(urls_a_scraper))

            semaphore = asyncio.Semaphore(2)
            liste_actualites = []

            async def scraper_un_article(url):
                async with semaphore:
                    logger.info("Extraction de : %s", url)
                    try:
                        resultat = await crawler.arun(
                            url=url,
                            config=config_articles,
                        )
                        await asyncio.sleep(1)
                        return resultat
                    except Exception:
                        logger.exception("Erreur pendant l’extraction de %s", url)
                        return None

            logger.info("Lancement du scraping contrôlé")
            resultats_articles = await asyncio.gather(
                *(scraper_un_article(url) for url in urls_a_scraper)
            )

            for resultat in resultats_articles:
                if not resultat:
                    continue

                if not resultat.success:
                    logger.error(
                        "Échec pour %s : %s",
                        getattr(resultat, "url", "URL inconnue"),
                        getattr(resultat, "error_message", "Erreur non précisée"),
                    )
                    continue

                try:
                    soup_article = BeautifulSoup(
                        resultat.html or "",
                        "html.parser",
                    )

                    image_url = None
                    img_tag = soup_article.select_one(
                        ".post-thumbnail img, .wp-post-image, "
                        "article img, .entry-content img"
                    )
                    if img_tag:
                        image_url = (
                            img_tag.get("src")
                            or img_tag.get("data-src")
                        )

                    metadata = resultat.metadata or {}
                    if not image_url:
                        image_url = metadata.get("og:image")

                    if image_url:
                        image_url = urljoin(resultat.url, image_url)

                    titre = metadata.get("title") or "Titre non trouvé"
                    if " - Université" in titre:
                        titre = titre.split(" - Université")[0].strip()

                    contenu = resultat.markdown or ""
                    article_data = {
                        "title": titre,
                        "image": image_url,
                        "excerpt": contenu[:180] + ("..." if len(contenu) > 180 else ""),
                        "content": contenu,
                        "category": "Actualités Académiques",
                        "slug": generate_slug(titre),
                        "isUrgent": False,
                        "sourceName": "Université de Yaoundé 1",
                        "sourceUrl": resultat.url,
                        "eesId": None,
                        "tutelleId": None,
                        "programmeId": None,
                    }
                    liste_actualites.append(article_data)
                    logger.info(
                        "Article extrait (image présente : %s) : %s",
                        image_url is not None,
                        resultat.url,
                    )
                except Exception:
                    logger.exception(
                        "Erreur pendant le traitement de l’article %s",
                        getattr(resultat, "url", "URL inconnue"),
                    )

            def article_key(article):
                source_url = normalize_url(article.get("sourceUrl"))
                if source_url:
                    return make_document_id("article", source_url)

                title = normalize_text(article.get("title"))
                if not title:
                    return None

                return make_document_id(
                    "article",
                    title,
                    normalize_text(article.get("category")),
                    normalize_text(article.get("sourceName")),
                )

            try:
                store_records(
                    "actualites_uy1",
                    liste_actualites,
                    article_key,
                )
            except Exception:
                logger.exception(
                    "Échec de l’enregistrement dans MongoDB. "
                    "Vérifie MONGODB_URI, la connexion réseau et l’accès à la base."
                )
                raise

            logger.info(
                "%d articles UY1 traités dans MongoDB",
                len(liste_actualites),
            )

    except Exception:
        logger.exception(
            "Erreur inattendue du navigateur ou du scraping"
        )
        raise


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.warning("Scraping interrompu par l’utilisateur")
    except Exception:
        logger.exception("Erreur inattendue pendant l’exécution")
        raise