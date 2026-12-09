import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit


def normalize_text(value):
    value = unicodedata.normalize("NFKD", str(value or "").casefold())
    value = "".join(
        character
        for character in value
        if not unicodedata.combining(character)
    )
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def normalize_url(value):
    if not value:
        return ""
    parts = urlsplit(value.strip())
    return urlunsplit(
        (
            parts.scheme.casefold(),
            parts.netloc.casefold(),
            parts.path.rstrip("/"),
            "",
            "",
        )
    )


def merge_values(previous, current):
    if current is None or current == "" or current == [] or current == {}:
        return previous
    if isinstance(previous, dict) and isinstance(current, dict):
        merged = dict(previous)
        for key, value in current.items():
            merged[key] = (
                merge_values(previous[key], value)
                if key in previous
                else value
            )
        return merged
    return current


def merge_records(previous, current, key_function, merge_function=None):
    merged = []
    positions = {}

    for record in previous:
        key = key_function(record)
        if key is None:
            merged.append(record)
            continue
        if key in positions:
            index = positions[key]
            merged[index] = (
                merge_function(merged[index], record)
                if merge_function
                else merge_values(merged[index], record)
            )
        else:
            positions[key] = len(merged)
            merged.append(record)

    for record in current:
        key = key_function(record)
        if key is None:
            merged.append(record)
            continue
        if key in positions:
            index = positions[key]
            merged[index] = (
                merge_function(merged[index], record)
                if merge_function
                else merge_values(merged[index], record)
            )
        else:
            positions[key] = len(merged)
            merged.append(record)

    return merged
