"""Synthetic record-table extraction for pages without HTML tables."""

from __future__ import annotations

from urllib.parse import urlsplit

from backend.modules.web_corpus.html_tables import ExtractedTable
from backend.modules.web_corpus.text_cleaning import strip_nul_text

SPORT_TERMS = {
    "baseball",
    "basketball",
    "cross-country",
    "field-hockey",
    "football",
    "golf",
    "gymnastics",
    "hockey",
    "lacrosse",
    "soccer",
    "softball",
    "swimming",
    "tennis",
    "track",
    "volleyball",
    "wrestling",
}

PROFILE_COLUMNS = (
    "entity_name",
    "entity_type",
    "sport",
    "team",
    "position",
    "height",
    "weight",
    "class_year",
    "hometown",
    "high_school",
    "jersey_number",
    "page_title",
)

PROFILE_FIELD_LABELS = {
    "position": ("position", "pos"),
    "height": ("height", "ht"),
    "weight": ("weight", "wt"),
    "class_year": ("class", "year"),
    "hometown": ("hometown", "home town"),
    "high_school": ("high school", "highschool", "last school", "previous school"),
}


def record_tables_for_page(
    *,
    title: str | None,
    text: str,
    source_url: str | None,
    start_index: int = 0,
) -> tuple[ExtractedTable, ...]:
    """Return synthetic evidence tables inferred from page-level structure."""

    profile = _sports_person_profile(title=title, text=text, source_url=source_url)
    if profile is None:
        return ()
    rows = (tuple(profile.get(column, "") for column in PROFILE_COLUMNS),)
    return (
        ExtractedTable(
            table_id="synthetic-sports-person-profile",
            table_index=start_index,
            caption="Sports person profile",
            columns=PROFILE_COLUMNS,
            rows=rows,
            metadata={
                "source": "synthetic_record_table",
                "record_table_type": "sports_person_profile",
                "record_extractor": "sports_person_profile_v1",
            },
        ),
    )


def _sports_person_profile(
    *,
    title: str | None,
    text: str,
    source_url: str | None,
) -> dict[str, str] | None:
    url = source_url or ""
    parsed = urlsplit(url)
    path_parts = [part for part in parsed.path.lower().split("/") if part]
    joined_path = " ".join(path_parts)
    normalized_title = strip_nul_text(title or "").strip()
    normalized_text = strip_nul_text(text or "")
    combined = " ".join([joined_path, normalized_title.lower(), normalized_text[:500].lower()])
    sport = _sport_from_signals(path_parts=path_parts, title=normalized_title)
    if sport is None:
        return None
    if not _looks_like_person_profile(combined, path_parts=path_parts):
        return None
    name = _profile_name(title=normalized_title)
    if not name:
        return None
    entity_type = (
        "coach"
        if any(part in {"coach", "coaches", "staff"} for part in path_parts)
        else "player"
    )
    fields = _profile_fields(normalized_text)
    if not _has_profile_evidence(fields, combined):
        return None
    return {
        "entity_name": name,
        "entity_type": entity_type,
        "sport": sport,
        "team": _team_name(title=normalized_title, sport=sport, host=parsed.netloc),
        "position": fields.get("position", ""),
        "height": fields.get("height", ""),
        "weight": fields.get("weight", ""),
        "class_year": fields.get("class_year", ""),
        "hometown": fields.get("hometown", ""),
        "high_school": fields.get("high_school", ""),
        "jersey_number": _jersey_number(normalized_text),
        "page_title": normalized_title,
    }


def _looks_like_person_profile(combined: str, *, path_parts: list[str]) -> bool:
    if any(
        part in {"roster", "player", "players", "coach", "coaches", "staff"}
        for part in path_parts
    ):
        return True
    return " roster " in f" {combined} " and any(
        term in combined for term in ("position", "height", "weight", "hometown", "bio")
    )


def _sport_from_signals(*, path_parts: list[str], title: str) -> str | None:
    lowered_title = title.lower()
    for part in path_parts:
        if part in SPORT_TERMS:
            return part.replace("-", " ").title()
    for sport in SPORT_TERMS:
        if sport.replace("-", " ") in lowered_title:
            return sport.replace("-", " ").title()
    return None


def _profile_name(*, title: str) -> str:
    for separator in (" | ", " - ", " :: ", " / "):
        if separator in title:
            return title.split(separator, 1)[0].strip()[:256]
    return title.strip()[:256]


def _team_name(*, title: str, sport: str, host: str) -> str:
    pieces = [piece.strip() for piece in title.replace(" - ", " | ").split("|") if piece.strip()]
    lowered_sport = sport.lower()
    for piece in reversed(pieces[1:]):
        if lowered_sport not in piece.lower():
            return piece[:256]
    return host.lower().removeprefix("www.")[:256]


def _profile_fields(text: str) -> dict[str, str]:
    lines = [_clean_line(line) for line in text.splitlines()]
    lines = [line for line in lines if line]
    fields: dict[str, str] = {}
    for index, line in enumerate(lines):
        lowered = line.lower().rstrip(":")
        next_value = lines[index + 1] if index + 1 < len(lines) else ""
        for field, labels in PROFILE_FIELD_LABELS.items():
            if field in fields:
                continue
            value = _inline_label_value(line, labels)
            if not value and lowered in labels and next_value:
                value = next_value
            if value:
                fields[field] = value[:256]
    return fields


def _inline_label_value(line: str, labels: tuple[str, ...]) -> str:
    lowered = line.lower()
    for label in labels:
        for separator in (":", "-"):
            prefix = f"{label}{separator}"
            if lowered.startswith(prefix):
                return line[len(prefix) :].strip()
            spaced_prefix = f"{label} {separator}"
            if lowered.startswith(spaced_prefix):
                return line[len(spaced_prefix) :].strip()
    return ""


def _clean_line(value: str) -> str:
    return " ".join(strip_nul_text(value).split())[:512]


def _has_profile_evidence(fields: dict[str, str], combined: str) -> bool:
    if fields:
        return True
    return any(term in combined for term in (" roster ", " bio ", " hometown ", " position "))


def _jersey_number(text: str) -> str:
    for line in text.splitlines()[:40]:
        cleaned = _clean_line(line)
        if cleaned.startswith("#") and len(cleaned) <= 4 and cleaned[1:].isdigit():
            return cleaned[1:]
    return ""


__all__ = ["record_tables_for_page"]
