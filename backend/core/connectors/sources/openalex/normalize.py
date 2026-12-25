"""Normalize OpenAlex Works into Lodge document, table, and graph rows."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any


class OpenAlexConfigError(ValueError):
    """Raised when the configured OpenAlex subset is invalid."""


@dataclass
class OpenAlexBatch:
    """Normalized OpenAlex batch accumulated during one bounded sync."""

    works: dict[str, dict[str, Any]] = field(default_factory=dict)
    authors: dict[str, dict[str, Any]] = field(default_factory=dict)
    institutions: dict[str, dict[str, Any]] = field(default_factory=dict)
    authorships: list[dict[str, Any]] = field(default_factory=list)
    coauthorship_edges: list[dict[str, Any]] = field(default_factory=list)

    def add_work(self, work: dict[str, Any]) -> dict[str, Any]:
        normalized = _normalize_work(work)
        work_row = normalized["work"]
        work_id = work_row["work_id"]
        if not work_id:
            raise OpenAlexConfigError("OpenAlex work response omitted id")

        if work_id in self.works:
            return normalized["document"]

        self.works[work_id] = work_row
        work_authors: list[dict[str, str]] = []

        for row in normalized["authors"]:
            author_id = row["author_id"]
            if not author_id:
                continue
            existing = self.authors.get(author_id, {})
            present_values = {k: v for k, v in row.items() if v not in ("", None)}
            self.authors[author_id] = {
                **existing,
                **present_values,
                "works_in_subset": int(existing.get("works_in_subset") or 0) + 1,
                "subset_cited_by_count": int(existing.get("subset_cited_by_count") or 0)
                + int(work_row.get("cited_by_count") or 0),
            }
            work_authors.append(
                {
                    "author_id": author_id,
                    "author_name": row.get("display_name") or author_id,
                }
            )

        for row in normalized["institutions"]:
            institution_id = row["institution_id"]
            if institution_id:
                existing = self.institutions.get(institution_id, {})
                self.institutions[institution_id] = {
                    **existing,
                    **{k: v for k, v in row.items() if v not in ("", None)},
                }

        self.authorships.extend(normalized["authorships"])
        for first, second in itertools.combinations(work_authors, 2):
            source_id = first["author_id"]
            target_id = second["author_id"]
            if source_id > target_id:
                source_id, target_id = target_id, source_id
                first, second = second, first
            self.coauthorship_edges.append(
                {
                    "source_author_id": source_id,
                    "target_author_id": target_id,
                    "source_author_name": first["author_name"],
                    "target_author_name": second["author_name"],
                    "work_id": work_id,
                    "work_title": work_row["title"],
                    "publication_year": work_row["publication_year"],
                    "weight": 1,
                }
            )

        return normalized["document"]


def compact_openalex_id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    trimmed = value.strip()
    return trimmed.rsplit("/", 1)[-1] if "/" in trimmed else trimmed


def _restore_abstract(index: Any) -> str:
    if not isinstance(index, dict):
        return ""
    positions: dict[int, str] = {}
    for word, offsets in index.items():
        if not isinstance(word, str) or not isinstance(offsets, list):
            continue
        for offset in offsets:
            if isinstance(offset, int) and offset >= 0:
                positions[offset] = word
    if not positions:
        return ""
    return " ".join(positions[idx] for idx in sorted(positions))


def _topic_name(topic: Any) -> str:
    return str(topic.get("display_name") or "") if isinstance(topic, dict) else ""


def _source_name(location: Any) -> str:
    if not isinstance(location, dict):
        return ""
    source = location.get("source")
    if not isinstance(source, dict):
        return ""
    return str(source.get("display_name") or "")


def _normalize_work(work: dict[str, Any]) -> dict[str, Any]:
    work_id = compact_openalex_id(work.get("id"))
    title = str(work.get("display_name") or work.get("title") or work_id).strip()
    abstract = _restore_abstract(work.get("abstract_inverted_index"))
    primary_topic = _topic_name(work.get("primary_topic"))
    topics = [_topic_name(topic) for topic in work.get("topics") or []]
    topics = [topic for topic in topics if topic]
    authorships = work.get("authorships") or []
    author_names: list[str] = []
    institution_names: list[str] = []

    authors: list[dict[str, Any]] = []
    institutions: list[dict[str, Any]] = []
    authorship_rows: list[dict[str, Any]] = []

    for position, authorship in enumerate(authorships, start=1):
        if not isinstance(authorship, dict):
            continue
        raw_author = authorship.get("author")
        author: dict[str, Any] = raw_author if isinstance(raw_author, dict) else {}
        author_id = compact_openalex_id(author.get("id"))
        author_name = str(author.get("display_name") or author_id).strip()
        if author_name:
            author_names.append(author_name)
        if author_id:
            authors.append(
                {
                    "author_id": author_id,
                    "display_name": author_name,
                    "orcid": str(author.get("orcid") or ""),
                    "works_count": int(author.get("works_count") or 0),
                    "cited_by_count": int(author.get("cited_by_count") or 0),
                    "works_in_subset": 0,
                    "subset_cited_by_count": 0,
                }
            )

        linked_institutions = authorship.get("institutions") or []
        if not linked_institutions:
            authorship_rows.append(
                {
                    "work_id": work_id,
                    "work_title": title,
                    "author_id": author_id,
                    "author_name": author_name,
                    "author_position": str(authorship.get("author_position") or position),
                    "institution_id": "",
                    "institution_name": "",
                    "publication_year": int(work.get("publication_year") or 0),
                    "is_corresponding": bool(authorship.get("is_corresponding") or False),
                }
            )
            continue

        for institution in linked_institutions:
            if not isinstance(institution, dict):
                continue
            institution_id = compact_openalex_id(institution.get("id"))
            institution_name = str(institution.get("display_name") or institution_id).strip()
            if institution_name:
                institution_names.append(institution_name)
            if institution_id:
                institutions.append(
                    {
                        "institution_id": institution_id,
                        "display_name": institution_name,
                        "country_code": str(institution.get("country_code") or ""),
                        "type": str(institution.get("type") or ""),
                        "ror": str(institution.get("ror") or ""),
                    }
                )
            authorship_rows.append(
                {
                    "work_id": work_id,
                    "work_title": title,
                    "author_id": author_id,
                    "author_name": author_name,
                    "author_position": str(authorship.get("author_position") or position),
                    "institution_id": institution_id,
                    "institution_name": institution_name,
                    "publication_year": int(work.get("publication_year") or 0),
                    "is_corresponding": bool(authorship.get("is_corresponding") or False),
                }
            )

    raw_open_access = work.get("open_access")
    open_access: dict[str, Any] = raw_open_access if isinstance(raw_open_access, dict) else {}
    referenced_works = work.get("referenced_works") or []
    work_row = {
        "work_id": work_id,
        "openalex_url": str(work.get("id") or ""),
        "doi": str(work.get("doi") or ""),
        "title": title,
        "abstract": abstract,
        "publication_year": int(work.get("publication_year") or 0),
        "publication_date": str(work.get("publication_date") or ""),
        "type": str(work.get("type") or ""),
        "cited_by_count": int(work.get("cited_by_count") or 0),
        "is_open_access": bool(open_access.get("is_oa") or False),
        "open_access_status": str(open_access.get("oa_status") or ""),
        "source_name": _source_name(work.get("primary_location")),
        "primary_topic": primary_topic,
        "topics": "; ".join(dict.fromkeys(topics)),
        "authors": "; ".join(dict.fromkeys(author_names)),
        "institutions": "; ".join(dict.fromkeys(institution_names)),
        "author_count": len(dict.fromkeys(author_names)),
        "institution_count": len(dict.fromkeys(institution_names)),
        "referenced_work_count": len(referenced_works) if isinstance(referenced_works, list) else 0,
        "updated_date": str(work.get("updated_date") or ""),
    }

    return {
        "work": work_row,
        "authors": authors,
        "institutions": institutions,
        "authorships": authorship_rows,
        "document": {
            **work_row,
            "_lodge_document_title": title,
            "_lodge_document_text": _build_document_text(work_row),
        },
    }


def _build_document_text(work_row: dict[str, Any]) -> str:
    parts = [
        f"Title: {work_row['title']}",
        f"OpenAlex ID: {work_row['work_id']}",
        f"Publication year: {work_row['publication_year']}",
    ]
    if work_row["doi"]:
        parts.append(f"DOI: {work_row['doi']}")
    if work_row["source_name"]:
        parts.append(f"Source: {work_row['source_name']}")
    if work_row["primary_topic"]:
        parts.append(f"Primary topic: {work_row['primary_topic']}")
    if work_row["authors"]:
        parts.append(f"Authors: {work_row['authors']}")
    if work_row["institutions"]:
        parts.append(f"Institutions: {work_row['institutions']}")
    if work_row["abstract"]:
        parts.append("")
        parts.append(work_row["abstract"])
    return "\n".join(parts)
