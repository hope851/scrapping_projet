import hashlib
import json
import logging
import os

from pymongo import MongoClient

from record_utils import merge_values


DEFAULT_DATABASE = "balepahope_db_user"
logger = logging.getLogger(__name__)


def make_document_id(*parts):
    value = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def store_records(collection_name, records, key_function, merge_function=None):
    uri = os.getenv("MONGODB_URI")
    if not uri:
        raise RuntimeError(
            "La variable d'environnement MONGODB_URI doit contenir "
            "l'URI de connexion MongoDB."
        )

    database_name = os.getenv("MONGODB_DATABASE", DEFAULT_DATABASE).strip()
    if not database_name:
        raise RuntimeError(
            "La variable MONGODB_DATABASE ne peut pas être vide."
        )

    client = MongoClient(uri, serverSelectionTimeoutMS=10000)

    try:
        client.admin.command("ping")
        collection = client[database_name][collection_name]
        count = 0

        for index, record in enumerate(records, start=1):
            if not isinstance(record, dict):
                raise ValueError(
                    f"Enregistrement invalide numéro {index} pour "
                    f"{collection_name} : un objet est attendu."
                )

            document_id = key_function(record)
            if not document_id:
                raise ValueError(
                    f"Impossible de créer une clé stable pour "
                    f"l’enregistrement numéro {index} de {collection_name}."
                )

            previous = collection.find_one({"_id": document_id})

            if previous:
                previous.pop("_id", None)
                document = (
                    merge_function(previous, record)
                    if merge_function
                    else merge_values(previous, record)
                )
            else:
                document = dict(record)

            document["_id"] = document_id
            collection.replace_one(
                {"_id": document_id},
                document,
                upsert=True,
            )
            count += 1

        logger.info(
            "%d document(s) fusionné(s) dans %s.%s",
            count,
            database_name,
            collection_name,
        )
    finally:
        client.close()