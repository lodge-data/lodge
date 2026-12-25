"""Atom feed parsing for the arXiv source."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

from lxml import etree

from backend.core.connectors.sources.arxiv.config import ARXIV_PDF_BASE, ArxivConfigError
from backend.core.connectors.sources.arxiv.models import ArxivPaper

ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}


def _parse_feed(feed_xml: bytes, *, estimated_size: int) -> list[ArxivPaper]:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
    try:
        root = etree.fromstring(feed_xml, parser=parser)
    except etree.XMLSyntaxError as exc:
        raise ArxivConfigError("arXiv API returned malformed Atom XML") from exc

    papers: list[ArxivPaper] = []
    for entry in root.xpath("./atom:entry", namespaces=ATOM_NS):
        arxiv_id = _compact_arxiv_id(_text(entry, "atom:id"))
        if not arxiv_id:
            continue
        title = _normalize_space(_text(entry, "atom:title")) or arxiv_id
        summary = _normalize_space(_text(entry, "atom:summary"))
        authors = tuple(
            name
            for author in entry.xpath("./atom:author", namespaces=ATOM_NS)
            if (name := _normalize_space(_text(author, "atom:name")))
        )
        categories = tuple(
            category
            for node in entry.xpath("./atom:category", namespaces=ATOM_NS)
            if (category := str(node.get("term") or "").strip())
        )
        published = _parse_datetime(_text(entry, "atom:published"))
        updated = _parse_datetime(_text(entry, "atom:updated")) or published
        pdf_url = f"{ARXIV_PDF_BASE}/{arxiv_id}.pdf"
        source_url = f"https://arxiv.org/abs/{arxiv_id}"
        papers.append(
            ArxivPaper(
                arxiv_id=arxiv_id,
                title=title,
                summary=summary,
                authors=authors,
                categories=categories,
                published=published or datetime.now(timezone.utc),
                updated=updated or datetime.now(timezone.utc),
                pdf_url=pdf_url,
                source_url=source_url,
                estimated_size=estimated_size,
            )
        )
    return papers


def _text(node: Any, path: str) -> str:
    found = node.find(path, namespaces=ATOM_NS)
    if found is None or found.text is None:
        return ""
    return found.text


def _normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _compact_arxiv_id(value: str) -> str:
    raw = value.strip().rstrip("/")
    if not raw:
        return ""
    if "/abs/" in raw:
        return raw.split("/abs/", 1)[1]
    return raw.removeprefix("abs/")


def _parse_datetime(value: str) -> Optional[datetime]:
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = f"{raw[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
