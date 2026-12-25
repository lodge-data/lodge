"""Property conflict rules shared by registry merge operations."""

from collections.abc import Iterable


def preserve_time_series_properties(properties: dict, sources: Iterable[dict]) -> dict:
    """Retain temporal classifications when values from multiple sources survive.

    Other tabular metadata keeps the caller's ordinary conflict precedence.
    Source statistics remain stored; their classification prevents consumers
    from mistaking a temporal shadow for an identity attribute.
    """
    names: set[str] = set()
    found = False
    for source in (properties, *sources):
        tabular = source.get("_tabular")
        if isinstance(tabular, dict):
            values = tabular.get("time_series_properties")
            if isinstance(values, list):
                found = True
                names.update(value for value in values if isinstance(value, str))
    if not found:
        return properties
    tabular = properties.get("_tabular")
    metadata = dict(tabular) if isinstance(tabular, dict) else {}
    metadata["time_series_properties"] = sorted(names)
    return {**properties, "_tabular": metadata}


def merge_mention_properties(current: dict, incoming: dict) -> dict:
    merged = dict(current)
    for key, value in incoming.items():
        if not value:
            continue
        existing = merged.get(key)
        if not existing:
            merged[key] = value
        elif existing == value:
            continue
        elif isinstance(existing, list):
            if value not in existing:
                merged[key] = [*existing, value]
        elif isinstance(value, str) and isinstance(existing, str):
            if len(existing) + len(value) < 500 and value not in existing:
                merged[key] = f"{existing}; {value}"
    return preserve_time_series_properties(merged, (current, incoming))
