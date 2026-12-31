import asyncio
import json
import logging
import os
import re
import ast
import time
from datetime import date
from io import BytesIO
from urllib.parse import urljoin, urlsplit
from urllib.request import urlopen

import pymupdf as fitz
import pytesseract
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from litellm import completion

from bs4 import BeautifulSoup
from crawl4ai import (
    AsyncWebCrawler,
    BrowserConfig,
    CacheMode,
    CrawlerRunConfig,
    LLMConfig,
    LLMExtractionStrategy,
)
from crawl4ai.processors.pdf import (
    PDFCrawlerStrategy,
    PDFContentScrapingStrategy,
)
from dotenv import load_dotenv
from mongo_store import make_document_id, store_records
from record_utils import normalize_text, normalize_url
from pydantic import BaseModel, ValidationError

load_dotenv()


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


COLLECTION = os.getenv("CONCOURS_COLLECTION", "sessions_admission").strip() or "sessions_admission"
ARCHIVE_URL = "https://www.minesup.gov.cm/index.php/category/concours/"
ADMISSION_SOURCE_URLS = (
    "https://www.minesup.gov.cm/index.php/category/concours/",
    "https://udm.aed-cm.org/",
    "https://uy1.uninet.cm/",
)


def positive_env_int(name, default):
    value = os.getenv(name, str(default))
    try:
        parsed = int(value)
        if parsed < 1:
            raise ValueError
        return parsed
    except ValueError:
        logger.warning(
            "La variable %s=%r est invalide ; valeur par défaut utilisée : %d",
            name,
            value,
            default,
        )
        return default


MAX_ARCHIVE_PAGES = positive_env_int("MAX_ARCHIVE_PAGES", 6)
MAX_DOCUMENTS = positive_env_int("MAX_CONCOURS_DOCUMENTS", 100)
MAX_PDF_OCR_PAGES = positive_env_int("MAX_PDF_OCR_PAGES", 20)


class SessionAdmission(BaseModel):
    nomEes: str | None = None
    nomConcours: str
    programmeNom: str | None = None
    dateOuverture: str | None = None
    limiteDepot: str | None = None
    dateExamEcrit: str | None = None
    dateExamOral: str | None = None
    diplomeRequis: str | None = None
    adressExam: str | None = None
    concoursBio: str | None = None
    lienArrete: str | None = None
    preuve: str = ""


class SessionsAdmission(BaseModel):
    sessions: list[SessionAdmission]


SCHEMA = {
    "title": "SessionsAdmission",
    "type": "object",
    "properties": {
        "sessions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "nomEes": {"type": ["string", "null"]},
                    "nomConcours": {"type": "string"},
                    "programmeNom": {"type": ["string", "null"]},
                    "dateOuverture": {"type": ["string", "null"]},
                    "limiteDepot": {"type": ["string", "null"]},
                    "dateExamEcrit": {"type": ["string", "null"]},
                    "dateExamOral": {"type": ["string", "null"]},
                    "diplomeRequis": {"type": ["string", "null"]},
                    "adressExam": {"type": ["string", "null"]},
                    "concoursBio": {"type": ["string", "null"]},
                    "lienArrete": {"type": ["string", "null"]},
                    "preuve": {"type": "string"},
                },
                "required": [
                    "nomConcours",
                ],
            },
        }
    },
    "required": ["sessions"],
}


INSTRUCTION = """
Extrais les concours et admissions explicitement décrits dans cette page ou
ce PDF du MINESUP. N'invente aucune date, aucun établissement et aucune
condition.

Pour chaque session :
- nomEes : nom de l'établissement organisateur.
- nomConcours : intitulé explicite du concours ou de l'admission.
- programmeNom : nom de la filière ou du programme, s'il est indiqué.
- dateOuverture : date d'ouverture des candidatures.
- limiteDepot : date limite de dépôt.
- dateExamEcrit : date de l'épreuve écrite.
- dateExamOral : date de l'épreuve orale.
- diplomeRequis : diplôme exigé.
- adressExam : lieu de l'examen.
- concoursBio : brève description.
- lienArrete : URL absolue de l'arrêté, de la décision ou de l'avis PDF.
- preuve : courte citation provenant explicitement de la source.

Renvoie les dates au format YYYY-MM-DD uniquement si le document contient une
date complète avec l'année ; sinon renvoie null.

IMPORTANT :
1. Le nom de l'établissement ne doit pas être utilisé seul comme nomConcours.
2. Le nom d'une filière ne doit pas être utilisé comme nomConcours, sauf si le
   document le présente explicitement comme intitulé du concours.
3. Cherche le nom du concours dans le titre, les sous-titres, le contenu de
   l'annonce et les documents PDF liés.
4. Si le nom apparaît sous titre_concours, titreConcours ou titre, utilise cette
   valeur pour nomConcours.
5. Si aucun intitulé précis n'est présent, ne crée pas de session.
6. Si la page ne contient aucune annonce de concours ou d'admission, retourne
   {"sessions": []}.

Retourne uniquement un JSON valide correspondant au schéma.
"""


def norm(text):
    return re.sub(r"\s+", " ", (text or "").casefold()).strip()


def get_markdown(result):
    value = result.markdown or ""
    if isinstance(value, str):
        return value

    return (
        getattr(value, "raw_markdown", None)
        or getattr(value, "fit_markdown", None)
        or str(value)
    )


def normalize_llm_response(raw):
    if isinstance(raw, (dict, list)):
        parsed = raw
    else:
        if not isinstance(raw, str):
            raw = str(raw)

        raw = raw.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
            raw = re.sub(r"\s*```$", "", raw)

        parsed = None
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            try:
                parsed = ast.literal_eval(raw)
            except (ValueError, SyntaxError):
                match = re.search(r"(\{.*\}|\[.*\])", raw, flags=re.DOTALL)
                if match:
                    try:
                        parsed = json.loads(match.group(1))
                    except json.JSONDecodeError:
                        try:
                            parsed = ast.literal_eval(match.group(1))
                        except (ValueError, SyntaxError):
                            parsed = None

    if parsed is None:
        logger.warning("La réponse d’extraction ne contient pas de JSON valide")
        return {}

    if isinstance(parsed, dict):
        error_value = parsed.get("error")
        status_value = str(parsed.get("status") or "").strip().lower()
        error_message = parsed.get("message") or parsed.get("detail")
        has_error_field = isinstance(error_value, (dict, str, bool))
        has_error_status = status_value in {
            "error",
            "failed",
            "unauthorized",
            "forbidden",
            "rate_limit",
        }
        if (
            (has_error_field and error_value not in (False, None, "", 0))
            or has_error_status
        ):
            logger.error(
                "Erreur renvoyée par le fournisseur LLM : %s",
                error_message or parsed,
            )
            return {}

    if isinstance(parsed, list):
        parsed = {"sessions": parsed}
    elif isinstance(parsed, dict) and "sessions" not in parsed:
        if any(
            key in parsed
            for key in ("nomEes", "nomConcours", "programmeNom")
        ):
            parsed = {"sessions": [parsed]}
        elif isinstance(parsed.get("data"), list):
            parsed = {"sessions": parsed["data"]}

    sessions = parsed.get("sessions") if isinstance(parsed, dict) else None
    if not isinstance(sessions, list):
        logger.warning("Le champ sessions n’est pas une liste")
        return {}

    valid_sessions = []
    for session in sessions:
        if not isinstance(session, dict):
            continue
        session = dict(session)
        nom = (
            session.get("nomConcours")
            or session.get("titre_concours")
            or session.get("titreConcours")
            or session.get("titre")
        )
        if not isinstance(nom, str) or not nom.strip():
            logger.warning(
                "Session ignorée : nomConcours absent. "
                "Clés reçues : %s | Données reçues : %s",
                list(session.keys()),
                json.dumps(session, ensure_ascii=False)[:2000],
            )
            continue
        session["nomConcours"] = nom.strip()
        valid_sessions.append(session)

    if not valid_sessions:
        return {"sessions": []}

    parsed["sessions"] = valid_sessions
    try:
        return SessionsAdmission.model_validate(parsed).model_dump()
    except ValidationError as exc:
        logger.warning("Validation Pydantic impossible : %s", exc)
        return {}


def parse_extraction(result):
    raw = result.extracted_content or "{}"
    return normalize_llm_response(raw)


def evidence_found(evidence, source_text):
    if not evidence or not source_text:
        return False

    evidence_normalized = norm(evidence)
    source_normalized = norm(source_text)
    if evidence_normalized in source_normalized:
        return True

    evidence_words = evidence_normalized.split()
    if len(evidence_words) < 4:
        return False

    # Les PDFs scannés peuvent produire quelques erreurs OCR. Une preuve
    # suffisamment longue est acceptée si au moins 70 % de ses mots sont présents.
    matched = sum(1 for word in evidence_words if word in source_normalized)
    return matched / len(evidence_words) >= 0.70


def get_llm_configuration():
    gemini_key = os.getenv("GEMINI_API_KEY")
    provider = os.getenv(
        "LLM_PROVIDER",
        "gemini/gemini-3.5-flash-lite",
    ).strip()

    if not gemini_key:
        raise RuntimeError(
            "GEMINI_API_KEY est absente de l'environnement."
        )
    if not provider.startswith(("gemini/", "vertex_ai/")):
        raise RuntimeError(
            f"LLM_PROVIDER invalide pour Gemini : {provider!r}. "
            "Utilise gemini/gemini-3.5-flash-lite ou vertex_ai/gemini-3.5-flash-lite."
        )

    logger.info("Utilisation du modèle %s", provider)
    return provider, gemini_key


def make_strategy(provider_override=None):
    provider, token = get_llm_configuration()
    if provider_override:
        provider = provider_override

    return LLMExtractionStrategy(
        llm_config=LLMConfig(provider=provider, api_token=token),
        schema=SCHEMA,
        extraction_type="schema",
        instruction=INSTRUCTION,
        input_format="markdown",
        apply_chunking=True,
        chunk_token_threshold=6000,
    )


def call_gemini(messages, response_format=None):
    provider, api_key = get_llm_configuration()
    max_attempts = positive_env_int("GEMINI_MAX_ATTEMPTS", 3)
    base_delay = positive_env_int("GEMINI_RETRY_BASE_SECONDS", 2)

    model_candidates = [provider]
    if provider.startswith("gemini/"):
        for fallback in (
            "gemini/gemini-3.8-flash",
            "gemini/gemini-2.5-flash",
        ):
            if fallback not in model_candidates:
                model_candidates.append(fallback)

    for model_name in model_candidates:
        for attempt in range(1, max_attempts + 1):
            try:
                kwargs = {
                    "model": model_name,
                    "api_key": api_key,
                    "messages": messages,
                }
                if response_format:
                    kwargs["response_format"] = response_format

                response = completion(**kwargs)
                content = response.choices[0].message.content
                response_text = content
                logger.info(
                    "REPONSE BRUTE GEMINI : %s",
                    str(response_text or "")[:4000],
                )
                if not content:
                    raise ValueError("Gemini a retourné une réponse vide.")
                if model_name != provider:
                    logger.warning(
                        "Modèle de repli utilisé : %s",
                        model_name,
                    )
                return content
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                text = str(exc).lower()
                is_not_found = (
                    status == 404
                    or "404" in text
                    or "model not found" in text
                    or "not found" in text
                )
                transient = (
                    status == 429
                    or isinstance(status, int) and 500 <= status <= 599
                    or "429" in text
                    or "too many requests" in text
                    or "temporar" in text
                    or "rate limit" in text
                    or "server error" in text
                )

                if is_not_found:
                    logger.warning(
                        "Modèle Gemini indisponible : %s",
                        model_name,
                    )
                    break

                if not transient or attempt == max_attempts:
                    logger.exception(
                        "Erreur Gemini permanente ou nombre maximal de tentatives atteint "
                        "(tentative %d/%d)",
                        attempt,
                        max_attempts,
                    )
                    raise

                delay = base_delay * (2 ** (attempt - 1))
                logger.warning(
                    "Erreur Gemini temporaire (tentative %d/%d) : nouvelle tentative dans %ds",
                    attempt,
                    max_attempts,
                    delay,
                )
                time.sleep(delay)

    raise RuntimeError("Aucun modèle Gemini compatible n'a été accessible.")


def ocr_pdf_url(url, max_pages=20):
    try:
        with urlopen(url, timeout=60000) as response:
            pdf_bytes = response.read()
    except Exception:
        logger.exception("Téléchargement OCR impossible pour %s", url)
        return ""

    try:
        document = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        logger.exception("PDF illisible ou invalide : %s", url)
        return ""

    text_parts = []
    for page_number in range(min(document.page_count, max_pages)):
        page = document.load_page(page_number)
        pixmap = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False)
        image = Image.open(BytesIO(pixmap.tobytes("png")))
        image = ImageOps.grayscale(image)
        image = ImageOps.autocontrast(image)
        image = ImageEnhance.Contrast(image).enhance(1.5)
        image = image.filter(ImageFilter.MedianFilter(size=3))

        page_text = pytesseract.image_to_string(
            image,
            lang="fra+eng",
            config="--psm 6",
        )
        if page_text.strip():
            text_parts.append(page_text)

    document.close()
    return "\n".join(text_parts).strip()


def extract_sessions_from_text(source_text, source_url):
    if not source_text:
        return {}

    provider, _ = get_llm_configuration()
    prompt = (
        INSTRUCTION
        + "\n\nVoici le texte OCR du document. "
        "Retourne uniquement un objet JSON valide correspondant au schéma. "
        "Ne complète aucune valeur absente.\n\n"
        + source_text[:120000]
    )

    try:
        logger.info(
            "Extraction OCR avec le fournisseur %s",
            provider,
        )
        raw = call_gemini(
            [
                {"role": "system", "content": json.dumps(SCHEMA)},
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
        )
        return normalize_llm_response(raw)
    except Exception:
        logger.exception(
            "Extraction LLM impossible après OCR du document %s",
            source_url,
        )
        return {}


def is_admission_source(url):
    host = (urlsplit(url).hostname or "").lower()
    return (
        host.endswith("minesup.gov.cm")
        or host.endswith("udm.aed-cm.org")
        or host.endswith("uy1.uninet.cm")
    )


def is_pdf(url):
    return ".pdf" in urlsplit(url).path.lower()


async def discover_documents(html_crawler):
    archive_queue = list(ADMISSION_SOURCE_URLS)
    visited_archives = set()
    articles = []
    pdfs = []

    while archive_queue and len(visited_archives) < MAX_ARCHIVE_PAGES:
        archive_url = archive_queue.pop(0)
        if archive_url in visited_archives:
            continue

        visited_archives.add(archive_url)
        logger.info(
            "Lecture de l’archive %d/%d : %s",
            len(visited_archives),
            MAX_ARCHIVE_PAGES,
            archive_url,
        )

        config = CrawlerRunConfig(
            cache_mode=CacheMode.BYPASS,
            page_timeout=60000,
            check_robots_txt=True,
        )

        try:
            result = await html_crawler.arun(url=archive_url, config=config)
        except Exception:
            logger.exception("Erreur réseau lors du chargement de %s", archive_url)
            continue

        if not result or not result.success:
            logger.warning(
                "Archive indisponible : %s — %s",
                archive_url,
                getattr(result, "error_message", "aucun résultat reçu"),
            )
            continue

        soup = BeautifulSoup(result.html or "", "html.parser")

        for anchor in soup.select("a[href]"):
            label = anchor.get_text(" ", strip=True)
            target = urljoin(
                archive_url,
                anchor.get("href", ""),
            ).split("#", 1)[0]

            if not is_admission_source(target):
                continue

            if is_pdf(target):
                pdfs.append(target)
            elif re.search(r"page suivante|older posts|suivant", label, re.I):
                if target not in visited_archives:
                    archive_queue.append(target)

        selectors = (
            "article h2 a[href], article h3 a[href], "
            "h2.entry-title a[href], h3.entry-title a[href], "
            ".entry-title a[href]"
        )
        for anchor in soup.select(selectors):
            target = urljoin(
                archive_url,
                anchor.get("href", ""),
            ).split("#", 1)[0]
            if is_admission_source(target) and not is_pdf(target):
                articles.append(target)

    return list(dict.fromkeys(articles)), list(dict.fromkeys(pdfs))


async def extract_from_url(crawler, url, is_pdf=False):
    max_attempts = positive_env_int("GEMINI_MAX_ATTEMPTS", 3)
    base_delay = positive_env_int("GEMINI_RETRY_BASE_SECONDS", 2)
    provider, _ = get_llm_configuration()
    model_candidates = [provider]
    if provider.startswith("gemini/"):
        for fallback in (
            "gemini/gemini-3.8-flash",
            "gemini/gemini-2.5-flash",
        ):
            if fallback not in model_candidates:
                model_candidates.append(fallback)

    for model_name in model_candidates:
        for attempt in range(1, max_attempts + 1):
            try:
                strategy = make_strategy(provider_override=model_name)
                args = {
                    "cache_mode": CacheMode.BYPASS,
                    "page_timeout": 60000,
                    "check_robots_txt": True,
                    "extraction_strategy": strategy,
                }
                if is_pdf:
                    args["scraping_strategy"] = PDFContentScrapingStrategy()

                result = await crawler.arun(
                    url=url,
                    config=CrawlerRunConfig(**args),
                )
                if not result or not result.success:
                    error_text = (
                        getattr(result, "error_message", "")
                        or "aucun résultat reçu"
                    )
                    lower_error = error_text.lower()
                    not_found = (
                        "404" in lower_error
                        or "model not found" in lower_error
                        or "not found" in lower_error
                    )
                    transient = any(
                        marker in lower_error
                        for marker in (
                            "429",
                            "rate limit",
                            "temporar",
                            "5xx",
                            "server",
                        )
                    )
                    logger.warning(
                        "Extraction échouée pour %s : %s",
                        url,
                        error_text,
                    )
                    if not_found:
                        break
                    if transient and attempt < max_attempts:
                        delay = base_delay * (2 ** (attempt - 1))
                        await asyncio.sleep(delay)
                        continue
                    return {}, ""

                return parse_extraction(result), get_markdown(result)

            except Exception as exc:
                text = str(exc).lower()
                not_found = (
                    "404" in text
                    or "model not found" in text
                    or "not found" in text
                )
                transient = (
                    "429" in text
                    or "rate limit" in text
                    or "temporar" in text
                    or "server error" in text
                    or "5xx" in text
                )
                if not_found:
                    logger.warning(
                        "Modèle Gemini indisponible pour l’extraction : %s",
                        model_name,
                    )
                    break
                if transient and attempt < max_attempts:
                    delay = base_delay * (2 ** (attempt - 1))
                    logger.warning(
                        "Erreur Gemini temporaire sur %s : tentative %d/%d dans %ds",
                        url,
                        attempt,
                        max_attempts,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue

                logger.exception(
                    "Erreur permanente ou définitive pendant l’extraction de %s",
                    url,
                )
                return {}, ""

    return {}, ""


def iso_date(value):
    if not value:
        return None

    value = str(value).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None

    try:
        date.fromisoformat(value)
        return value
    except ValueError:
        return None


def make_record(row, url, evidence):
    opening = iso_date(row.get("dateOuverture"))
    deadline = iso_date(row.get("limiteDepot"))
    written = iso_date(row.get("dateExamEcrit"))
    oral = iso_date(row.get("dateExamOral"))

    ees_name = (row.get("nomEes") or "").strip() or None
    concours_name = (row.get("nomConcours") or "").strip()
    programme_name = (row.get("programmeNom") or "").strip() or None
    diplome = (row.get("diplomeRequis") or "").strip() or None
    lien_source = str(row.get("lienArrete") or "").strip()
    lien_arrete = (
        normalize_url(urljoin(url, lien_source))
        if lien_source
        else None
    )

    missing = []
    warnings = []

    if not ees_name:
        missing.append("eesNameCandidate")
    if not opening:
        warnings.append("Date d’ouverture absente ou incomplète dans la source")
    if not deadline:
        missing.append("date_limite_depot")
    if not diplome:
        missing.append("diplome_requis")
    if not lien_arrete:
        warnings.append("Lien vers l’arrêté ou l’avis officiel à vérifier")

    return {
        "reviewStatus": "PENDING_ADMIN_REVIEW",
        "formData": {
            "titre_concours": concours_name,
            "eesNameCandidate": ees_name,
            "date_limite_depot": deadline,
            "date_concours": written or oral,
            "diplome_requis": diplome,
            "lien_arrete": lien_arrete,
            "concoursBio": row.get("concoursBio"),
            "programmeNameCandidate": programme_name,
            "adressExam": row.get("adressExam"),
        },
        "relationsToResolve": {
            "eesId": None,
            "eesNameCandidate": ees_name,
            "programmeId": None,
            "programmeNameCandidate": programme_name,
        },
        "source": {
            "url": url,
            "evidence": evidence,
            "lienArrete": lien_arrete,
        },
        "missingRequiredFields": missing,
        "warnings": warnings,
        "id": None,
        "nomConcours": concours_name,
        "etat": None,
        "concoursBio": row.get("concoursBio"),
        "dateOuverture": opening,
        "limiteDepot": deadline,
        "dateExamEcrit": written,
        "dateExamOral": oral,
        "diplomeRequis": diplome,
        "adressExam": row.get("adressExam"),
        "eesId": None,
        "programmeId": None,
        "eesNameSource": ees_name,
        "programmeNameSource": programme_name,
        "sourceUrl": url,
        "sourceEvidence": evidence,
        "adminReviewNeeded": missing + warnings,
    }


async def collect():
    items = []
    source_urls = []
    notes = []

    try:
        async with AsyncWebCrawler(
            config=BrowserConfig(headless=True)
        ) as html_crawler:
            articles, pdf_urls = await discover_documents(html_crawler)
            logger.info(
                "%d article(s) et %d PDF découvert(s)",
                len(articles),
                len(pdf_urls),
            )

            for article_url in articles[:MAX_DOCUMENTS]:
                config = CrawlerRunConfig(
                    cache_mode=CacheMode.BYPASS,
                    page_timeout=60000,
                    check_robots_txt=True,
                )

                try:
                    page = await html_crawler.arun(
                        url=article_url,
                        config=config,
                    )
                except Exception:
                    logger.exception("Erreur réseau sur l’article %s", article_url)
                    notes.append(f"Article non récupéré : {article_url}")
                    continue

                if not page or not page.success:
                    notes.append(f"Article non récupéré : {article_url}")
                    logger.warning("Article indisponible : %s", article_url)
                    continue

                source_urls.append(article_url)
                soup = BeautifulSoup(page.html or "", "html.parser")

                for anchor in soup.select("a[href]"):
                    target = urljoin(
                        article_url,
                        anchor.get("href", ""),
                    ).split("#", 1)[0]
                    if is_admission_source(target) and is_pdf(target):
                        pdf_urls.append(target)

                data, text = await extract_from_url(
                    html_crawler,
                    article_url,
                )
                sessions = data.get("sessions", [])
                if not isinstance(sessions, list):
                    logger.warning(
                        "Format sessions invalide pour %s",
                        article_url,
                    )
                    continue

                article_records = []
                for row in sessions:
                    if not isinstance(row, dict):
                        continue
                    evidence = (row.get("preuve") or "").strip()
                    if row.get("nomConcours"):
                        if evidence_found(evidence, text):
                            record = make_record(row, article_url, evidence)
                            items.append(record)
                            article_records.append(record)
                        elif norm(text):
                            fallback_evidence = re.sub(r"\s+", " ", text).strip()[:240]
                            record = make_record(row, article_url, fallback_evidence)
                            items.append(record)
                            article_records.append(record)
                        else:
                            logger.warning(
                                "Session ignorée : aucun texte source disponible pour %s",
                                article_url,
                            )
                if article_records:
                    store_incremental_records(article_records, article_url)

        pdf_urls = list(dict.fromkeys(pdf_urls))[:MAX_DOCUMENTS]

        if pdf_urls:
            async with AsyncWebCrawler(
                crawler_strategy=PDFCrawlerStrategy()
            ) as pdf_crawler:
                for pdf_url in pdf_urls:
                    data, text = await extract_from_url(
                        pdf_crawler,
                        pdf_url,
                        is_pdf=True,
                    )
                    sessions = data.get("sessions", [])

                    if not isinstance(sessions, list) or not sessions:
                        logger.info("Fallback OCR démarré pour %s", pdf_url)
                        text = ocr_pdf_url(
                            pdf_url,
                            max_pages=MAX_PDF_OCR_PAGES,
                        )
                        if not text:
                            notes.append(f"PDF non extrait : {pdf_url}")
                            continue
                        data = extract_sessions_from_text(text, pdf_url)
                        sessions = data.get("sessions", [])

                    if not isinstance(sessions, list) or not sessions:
                        notes.append(f"PDF sans session exploitable : {pdf_url}")
                        continue

                    source_urls.append(pdf_url)
                    pdf_records = []
                    for row in sessions:
                        if not isinstance(row, dict):
                            continue
                        evidence = (row.get("preuve") or "").strip()
                        if row.get("nomConcours"):
                            if evidence_found(evidence, text):
                                record = make_record(row, pdf_url, evidence)
                                items.append(record)
                                pdf_records.append(record)
                            elif norm(text):
                                fallback_evidence = re.sub(r"\s+", " ", text).strip()[:240]
                                record = make_record(row, pdf_url, fallback_evidence)
                                items.append(record)
                                pdf_records.append(record)
                            else:
                                logger.warning(
                                    "Session ignorée : aucun texte OCR disponible pour %s",
                                    pdf_url,
                                )
                    if pdf_records:
                        store_incremental_records(pdf_records, pdf_url)

    except Exception:
        logger.exception("Erreur générale pendant la collecte")
        raise

    unique = {}
    for item in items:
        key = (
            norm(item["nomConcours"]),
            norm(item["eesNameSource"]),
            item["sourceUrl"],
        )
        unique[key] = item

    return list(unique.values()), source_urls, notes


def session_key(item):
    name = normalize_text(item.get("nomConcours"))
    ees = normalize_text(item.get("eesNameSource"))
    programme = normalize_text(item.get("programmeNameSource"))

    year = next(
        (
            value[:4]
            for field in (
                "dateOuverture",
                "limiteDepot",
                "dateExamEcrit",
                "dateExamOral",
            )
            if (value := item.get(field))
        ),
        "",
    )

    if not name:
        return None

    return make_document_id(
        "session",
        ees or "ees-a-identifier",
        name,
        programme,
        year or normalize_url(item.get("sourceUrl")),
    )


def store_incremental_records(records, source_label):
    unique = {}
    for record in records:
        key = session_key(record)
        if key:
            unique[key] = record

    if not unique:
        return

    try:
        store_records(COLLECTION, list(unique.values()), session_key)
        logger.info(
            "Enregistrement incrémental réussi : %d session(s) depuis %s",
            len(unique),
            source_label,
        )
    except Exception:
        logger.exception(
            "Enregistrement incrémental impossible pour %s ; "
            "les données restent disponibles pour la fusion finale",
            source_label,
        )


async def main():
    items, sources, notes = await collect()

    if notes:
        for note in notes:
            logger.warning("%s", note)

    try:
        store_records(COLLECTION, items, session_key)
    except Exception:
        logger.exception(
            "Échec de l’enregistrement dans MongoDB. "
            "Vérifie MONGODB_URI, la connexion réseau et l’accès à la base."
        )
        raise

    logger.info(
        "Scraping terminé : %d session(s), %d source(s), "
        "%d avertissement(s)",
        len(items),
        len(set(sources or [ARCHIVE_URL])),
        len(notes),
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.warning("Scraping interrompu par l’utilisateur")
    except Exception:
        logger.exception("Erreur inattendue pendant l’exécution")
        raise