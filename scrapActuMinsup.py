import asyncio
import json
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
from crawl4ai.extraction_strategy import JsonCssExtractionStrategy
from mongo_store import make_document_id, store_records
from record_utils import normalize_text, normalize_url


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def generate_slug(text: str) -> str:
    """Génère un slug propre et valide à partir d'un titre."""
    text = text.lower()
    text = re.sub(
        r"[éèêëàâäôöûüç]",
        lambda match: {
            "é": "e",
            "è": "e",
            "ê": "e",
            "ë": "e",
            "à": "a",
            "â": "a",
            "ä": "a",
            "ô": "o",
            "ö": "o",
            "û": "u",
            "ü": "u",
            "ç": "c",
        }[match.group(0)],
        text,
    )
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


async def main():
    start_url = "https://minesup.gov.cm"
    current_url = start_url
    toutes_les_actualites = []

    browser_config = BrowserConfig(
        headless=os.getenv("CRAWL4AI_HEADLESS", "false").strip().lower()
        in {"1", "true", "yes"},
        ignore_https_errors=True,
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        ),
        extra_args=[
            "--disable-blink-features=AutomationControlled",
            "--disable-infobars",
            "--no-sandbox",
        ],
    )

    extraction_strategy = JsonCssExtractionStrategy(
        schema={
            "name": "Actualités MINESUP",
            "baseSelector": "article, .post, .blog-item",
            "fields": [
                {
                    "name": "title",
                    "selector": "h2 a, .post-title a, h3 a, .entry-title a",
                    "type": "text",
                },
                {
                    "name": "sourceUrl",
                    "selector": "h2 a, .post-title a, h3 a, .entry-title a",
                    "type": "attribute",
                    "attribute": "href",
                },
                {
                    "name": "image",
                    "selector": "img, .wp-post-image, .post-thumbnail img",
                    "type": "attribute",
                    "attribute": "src",
                },
                {
                    "name": "excerpt",
                    "selector": ".entry-summary, .post-content, p",
                    "type": "text",
                },
            ],
        }
    )

    config = CrawlerRunConfig(
        extraction_strategy=extraction_strategy,
        cache_mode=CacheMode.BYPASS,
        wait_until="domcontentloaded",
        page_timeout=30000,
    )

    max_pages = 1
    page_count = 0

    try:
        async with AsyncWebCrawler(config=browser_config) as crawler:
            while current_url and page_count < max_pages:
                page_count += 1
                logger.info(
                    "Scraping de la page %d/%d : %s",
                    page_count,
                    max_pages,
                    current_url,
                )

                try:
                    result = await crawler.arun(
                        url=current_url,
                        config=config,
                    )
                except Exception:
                    logger.exception(
                        "Erreur réseau ou navigateur sur %s. "
                        "Vérifie la connexion Internet.",
                        current_url,
                    )
                    break

                if not result or not result.success:
                    erreur = (
                        result.error_message
                        if result
                        else "Aucun résultat reçu"
                    )
                    logger.error(
                        "Échec du crawl sur %s : %s",
                        current_url,
                        erreur,
                    )
                    break

                if result.extracted_content:
                    try:
                        donnees_page = json.loads(result.extracted_content)
                    except (json.JSONDecodeError, TypeError):
                        logger.exception(
                            "Les données extraites ne sont pas un JSON valide "
                            "pour %s",
                            current_url,
                        )
                        donnees_page = []

                    if not isinstance(donnees_page, list):
                        logger.error(
                            "Format inattendu des données extraites sur %s "
                            "(une liste était attendue)",
                            current_url,
                        )
                        donnees_page = []

                    logger.info("%d article(s) détecté(s)", len(donnees_page))

                    for item in donnees_page:
                        if not isinstance(item, dict):
                            logger.warning(
                                "Élément ignoré : un objet était attendu"
                            )
                            continue

                        titre = item.get("title")
                        if not isinstance(titre, str) or not titre.strip():
                            logger.warning(
                                "Article ignoré : titre absent ou vide"
                            )
                            continue

                        titre = titre.strip()
                        resume = item.get("excerpt")
                        resume = (
                            resume.strip()
                            if isinstance(resume, str)
                            else ""
                        )
                        image = item.get("image")
                        source_url = item.get("sourceUrl")

                        news_object = {
                            "title": titre,
                            "image": (
                                urljoin(current_url, image)
                                if isinstance(image, str) and image.strip()
                                else None
                            ),
                            "excerpt": (
                                resume[:180] + "..."
                                if len(resume) > 180
                                else resume or "Pas de résumé disponible"
                            ),
                            "content": resume,
                            "category": "Diaporama",
                            "slug": generate_slug(titre),
                            "isUrgent": False,
                            "sourceName": "MINESUP",
                            "sourceUrl": (
                                urljoin(current_url, source_url)
                                if isinstance(source_url, str)
                                and source_url.strip()
                                else current_url
                            ),
                            "eesId": None,
                            "tutelleId": None,
                            "programmeId": None,
                        }
                        toutes_les_actualites.append(news_object)

                soup = BeautifulSoup(result.html or "", "html.parser")
                next_button = soup.select_one(
                    "li.next.right a, a.next, .nav-links .next, "
                    ".pagination a.next"
                )

                if next_button and next_button.get("href"):
                    current_url = urljoin(
                        current_url,
                        next_button.get("href"),
                    )
                else:
                    current_url = None

    except Exception:
        logger.exception("Erreur inattendue pendant le scraping MINESUP")
        raise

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
            "actualites_minesup",
            toutes_les_actualites,
            article_key,
        )
    except Exception:
        logger.exception(
            "Échec de l’enregistrement dans MongoDB. "
            "Vérifie MONGODB_URI, la connexion réseau et l’accès à la base."
        )
        raise

    logger.info(
        "%d actualité(s) MINESUP traitée(s) dans MongoDB",
        len(toutes_les_actualites),
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.warning("Scraping interrompu par l’utilisateur")
    except Exception:
        logger.exception("Erreur inattendue pendant l’exécution")
        raise