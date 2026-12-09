import asyncio
import logging
import re

from bs4 import BeautifulSoup
from crawl4ai import (
    AsyncWebCrawler,
    BrowserConfig,
    CacheMode,
    CrawlerRunConfig,
)
from mongo_store import make_document_id, store_records
from record_utils import normalize_text


URL = "https://www.minesup.gov.cm/index.php/missions-du-minesup/"
SITE_MINESUP = "https://www.minesup.gov.cm/"
COLLECTION = "tutelles"


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


async def collect():
    config = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        page_timeout=60000,
        check_robots_txt=True,
    )

    try:
        async with AsyncWebCrawler(
            config=BrowserConfig(headless=True)
        ) as crawler:
            logger.info("Chargement de la page MINESUP : %s", URL)
            result = await crawler.arun(url=URL, config=config)
    except Exception:
        logger.exception(
            "Erreur réseau ou navigateur pendant le chargement de %s. "
            "Vérifie la connexion Internet.",
            URL,
        )
        return [], []

    if not result or not result.success:
        error_message = (
            result.error_message if result else "Aucun résultat reçu"
        )
        logger.error("Échec du crawl de %s : %s", URL, error_message)
        return [], []

    soup = BeautifulSoup(result.html or "", "html.parser")
    paragraphs = [
        re.sub(r"\s+", " ", tag.get_text(" ", strip=True))
        for tag in soup.select("main p, article p, .entry-content p, p")
    ]

    evidence = [
        text[:350]
        for text in paragraphs
        if (
            "tutelle" in text.casefold()
            or "accréditation" in text.casefold()
            or "accreditation" in text.casefold()
        )
    ][:5]

    item = {
        "id": None,
        "nomTutelle": "Ministère de l'Enseignement Supérieur",
        "nomTutelleTech": "MINESUP",
        "tutelleBio": None,
        "siteTutelle": SITE_MINESUP,
        "logoTutelle": None,
        "paysId": None,
        "paysSource": "Cameroun",
        "sourceUrl": URL,
        "sourceEvidence": evidence,
    }

    logger.info(
        "Page extraite ; %d élément(s) de preuve trouvé(s)",
        len(evidence),
    )
    return [item], evidence


async def main():
    records, evidence = await collect()

    if not records:
        raise RuntimeError(
            "Aucune donnée collectée ; l’enregistrement MongoDB est ignoré."
        )

    key_function = lambda item: make_document_id(
        "tutelle",
        normalize_text(item.get("nomTutelle")),
        normalize_text(item.get("nomTutelleTech")),
    )

    try:
        store_records(COLLECTION, records, key_function)
    except Exception:
        logger.exception(
            "Échec de l’enregistrement dans MongoDB. "
            "Vérifie MONGODB_URI, la connexion réseau et l’accès à la base."
        )
        raise

    logger.info(
        "Traitement terminé : %d tutelle(s) enregistrée(s), "
        "%d élément(s) de preuve.",
        len(records),
        len(evidence),
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.warning("Traitement interrompu par l’utilisateur")
    except Exception:
        logger.exception("Erreur inattendue pendant l’exécution")
        raise