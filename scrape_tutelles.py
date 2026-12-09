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
COLLECTION = "tutelles"

UNIVERSITIES = [
    {
        "nomTutelle": "Université de Bamenda",
        "nomTutelleTech": "UBa",
        "siteTutelle": "https://www.uniba.cm/",
    },
    {
        "nomTutelle": "Université de Bertoua",
        "nomTutelleTech": "UB",
        "siteTutelle": "https://www.univ-bertoua.cm/",
    },
    {
        "nomTutelle": "Université de Buea",
        "nomTutelleTech": "UB",
        "siteTutelle": "https://www.ubuea.cm/",
    },
    {
        "nomTutelle": "Université de Douala",
        "nomTutelleTech": "UDla",
        "siteTutelle": "https://www.univ-douala.cm/",
    },
    {
        "nomTutelle": "Université de Dschang",
        "nomTutelleTech": "UDs",
        "siteTutelle": "https://www.univ-dschang.org/",
    },
    {
        "nomTutelle": "Université d'Ebolowa",
        "nomTutelleTech": "UEb",
        "siteTutelle": "https://www.univ-ebolowa.cm/",
    },
    {
        "nomTutelle": "Université de Garoua",
        "nomTutelleTech": "UGa",
        "siteTutelle": "https://www.univ-garoua.cm/",
    },
    {
        "nomTutelle": "Université de Maroua",
        "nomTutelleTech": "UMa",
        "siteTutelle": "https://www.univ-maroua.cm/",
    },
    {
        "nomTutelle": "Université de Ngaoundéré",
        "nomTutelleTech": "UN",
        "siteTutelle": "https://www.univ-ndere.cm/",
    },
    {
        "nomTutelle": "Université de Yaoundé I",
        "nomTutelleTech": "UY1",
        "siteTutelle": "https://www.uy1.uninet.cm/",
    },
    {
        "nomTutelle": "Université de Yaoundé II",
        "nomTutelleTech": "UY2",
        "siteTutelle": "https://www.univ-yaounde2.org/",
    },
]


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
            "Erreur réseau ou navigateur pendant le chargement de %s",
            URL,
        )
        raise

    if not result or not result.success:
        message = (
            result.error_message if result else "Aucun résultat reçu"
        )
        raise RuntimeError(f"Échec du crawl de {URL} : {message}")

    soup = BeautifulSoup(result.html or "", "html.parser")
    paragraphs = [
        re.sub(r"\s+", " ", tag.get_text(" ", strip=True))
        for tag in soup.select("main p, article p, .entry-content p, p")
    ]

    evidence = [
        text[:350]
        for text in paragraphs
        if any(
            keyword in text.casefold()
            for keyword in ("tutelle", "accréditation", "accreditation")
        )
    ][:5]

    records = []
    for university in UNIVERSITIES:
        records.append({
            "id": None,
            "nomTutelle": university["nomTutelle"],
            "nomTutelleTech": university["nomTutelleTech"],
            "tutelleBio": (
                "Université d'État exerçant une tutelle académique "
                "sur des institutions privées d’enseignement supérieur."
            ),
            "siteTutelle": university["siteTutelle"],
            "logoTutelle": None,
            "paysId": None,
            "paysSource": "Cameroun",
            "sourceUrl": URL,
            "sourceEvidence": evidence,
        })

    logger.info(
        "%d universités préparées ; %d élément(s) de preuve extraits",
        len(records),
        len(evidence),
    )
    return records


def tutelle_key(item):
    return make_document_id(
        "tutelle",
        normalize_text(item.get("nomTutelle")),
        normalize_text(item.get("nomTutelleTech")),
    )


async def main():
    records = await collect()

    try:
        store_records(COLLECTION, records, tutelle_key)
    except Exception:
        logger.exception(
            "Échec de l’enregistrement dans MongoDB. "
            "Vérifie MONGODB_URI, la connexion réseau et l’accès à la base."
        )
        raise

    logger.info(
        "Traitement terminé : %d tutelles enregistrées dans MongoDB",
        len(records),
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.warning("Traitement interrompu par l’utilisateur")
    except Exception:
        logger.exception("Erreur inattendue pendant l’exécution")
        raise