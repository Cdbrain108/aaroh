"""Normalize legacy SQLite text fields at the job data boundary."""
import json


def string_list(value, *, comma_separated=True):
    """Return strings from lists, JSON lists or legacy comma-separated text.

    JSON objects/scalars and malformed JSON collections are not skill labels.
    Bounded decoding also handles older, accidentally double-encoded exports.
    """
    for _ in range(3):
        if not isinstance(value, str):
            break
        value = value.strip()
        if value.lower() in {"", "null", "none", "nan", "nat"}:
            return []
        try:
            value = json.loads(value)
        except ValueError:
            if value.startswith(('[', '{', '"')):
                return []
            value = value.split(',') if comma_separated else [value]
            break
    if not isinstance(value, (list, tuple)):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def json_object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}
