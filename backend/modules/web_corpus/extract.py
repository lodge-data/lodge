"""HTML extraction primitives for the private web corpus crawler."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from bs4.element import PreformattedString, Tag

from backend.modules.web_corpus.html_tables import ExtractedTable, extract_tables
from backend.modules.web_corpus.text_cleaning import strip_nul_text

MAX_TEXT_CHARS = 2_000_000
MAX_ANCHOR_TEXT_CHARS = 512
MAX_MARKDOWN_CHARS = 2_500_000
MAX_ELEMENTS = 5_000
MAX_STORED_TITLE_CHARS = 1024
MAX_STORED_META_CHARS = 1024
MAX_STORED_URL_CHARS = 4096
BLOCK_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "pre", "table"}
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
INLINE_TAGS = frozenset(
    "abbr b code em font i label mark s small span strong sub sup time u".split()
)
NON_CONTENT_TAGS = {"script", "style", "noscript", "svg", "canvas", "template", "iframe"}
BOILERPLATE_TAGS = {"nav", "footer", "aside"}
BOILERPLATE_ROLES = {"banner", "navigation", "contentinfo", "search", "complementary"}
BOILERPLATE_HINTS = (
    "ad-",
    "advert",
    "breadcrumb",
    "cookie",
    "footer",
    "header",
    "masthead",
    "menu",
    "modal",
    "nav",
    "newsletter",
    "promo",
    "search",
    "share",
    "social",
    "subscribe",
)


@dataclass(frozen=True)
class ExtractedLink:
    href: str
    anchor_text: str | None = None
    rel: str | None = None


@dataclass(frozen=True)
class ExtractedElement:
    element_id: str
    element_index: int
    element_type: str
    text: str
    text_as_html: str | None = None
    section_path: tuple[str, ...] = ()
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class ExtractedPage:
    title: str | None
    text: str
    links: tuple[ExtractedLink, ...]
    markdown: str = ""
    structured_elements: tuple[ExtractedElement, ...] = ()
    tables: tuple[ExtractedTable, ...] = ()
    description: str | None = None
    canonical_url: str | None = None
    full_title: str | None = None
    full_description: str | None = None
    full_canonical_url: str | None = None


def extract_html(content: bytes) -> ExtractedPage:
    """Extract readable text, markdown, structure, and anchor links from HTML bytes."""

    soup = BeautifulSoup(content, "lxml")
    for tag in soup(NON_CONTENT_TAGS):
        tag.decompose()

    title = None
    full_title = None
    if soup.title and soup.title.string:
        normalized = strip_nul_text(" ".join(soup.title.string.split()))
        full_title = normalized or None
        title = _bounded_text(normalized, MAX_STORED_TITLE_CHARS) if normalized else None

    description, full_description = _meta_content(soup, "description")
    canonical_url, full_canonical_url = _canonical_href(soup)
    links = _extract_links(soup)
    _remove_boilerplate(soup)
    root = _readable_root(soup)
    structured_elements = _structured_elements(root)
    tables = extract_tables(root)
    markdown = _markdown_from_elements(structured_elements)
    text = strip_nul_text("\n".join(root.get_text(separator="\n", strip=True).splitlines()))
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]

    return ExtractedPage(
        title=title,
        text=text,
        markdown=markdown,
        links=tuple(links),
        structured_elements=structured_elements,
        tables=tables,
        description=description,
        canonical_url=canonical_url,
        full_title=full_title,
        full_description=full_description,
        full_canonical_url=full_canonical_url,
    )


def whole_page_markdown(content: bytes, *, base_url: str) -> str:
    """Everything a page shows, in order, with its links and pictures in place.

    For a reader that can judge the page itself. Nothing is dropped as a menu,
    card or sidebar, because which part matters depends on the question.
    """
    soup = BeautifulSoup(content, "lxml")
    for tag in soup(NON_CONTENT_TAGS):
        tag.decompose()
    text = _inline_markdown(soup.body or soup, base_url)
    lines = (" ".join(line.split()) for line in text.splitlines())
    return strip_nul_text("\n".join(line for line in lines if line))


def _inline_markdown(node: Tag | BeautifulSoup, base_url: str) -> str:
    parts: list[str] = []
    for child in node.children:
        if isinstance(child, PreformattedString):
            continue
        if not isinstance(child, Tag):
            parts.append(str(child).replace("\n", " "))
            continue
        if child.name == "br":
            parts.append("\n")
            continue
        if child.name == "img":
            source = _attribute_text(child.get("src") or child.get("data-src")).strip()
            if source and not source.startswith("data:"):
                alt = " ".join(_attribute_text(child.get("alt")).split())
                parts.append(f" ![{alt}]({urljoin(base_url, source)}) ")
            continue
        inner = _inline_markdown(child, base_url)
        if child.name == "a" and child.get("href"):
            label = " ".join(inner.split()) or _attribute_text(child.get("aria-label"))
            parts.append(f" [{label}]({urljoin(base_url, str(child['href']).strip())}) ")
        elif child.name in {"td", "th"}:
            parts.append(f" {' '.join(inner.split())} |")
        elif child.name in INLINE_TAGS:
            parts.append(inner)
        else:
            prefix = f"{'#' * int(child.name[1])} " if child.name in HEADING_TAGS else ""
            prefix = "- " if child.name == "li" else prefix
            parts.append(f"\n{prefix}{inner.lstrip()}\n")
    return "".join(parts)


def structured_page_payload(
    page: ExtractedPage,
    *,
    source_url: str | None = None,
) -> dict[str, Any]:
    """JSON-serializable extracted page payload."""

    return {
        "schema": "lodge.web_corpus.extracted_page.v1",
        "source_url": source_url,
        "title": page.title,
        "full_title": page.full_title or page.title,
        "description": page.description,
        "full_description": page.full_description or page.description,
        "canonical_url": page.canonical_url,
        "full_canonical_url": page.full_canonical_url or page.canonical_url,
        "text_chars": len(page.text),
        "markdown_chars": len(page.markdown),
        "tables": [
            {
                "table_id": table.table_id,
                "table_index": table.table_index,
                "caption": table.caption,
                "columns": list(table.columns),
                "rows": [list(row) for row in table.rows],
                "row_count": len(table.rows),
                "column_count": len(table.columns),
                "section_path": list(table.section_path),
                "metadata": table.metadata or {},
            }
            for table in page.tables
        ],
        "elements": [
            {
                "element_id": element.element_id,
                "element_index": element.element_index,
                "element_type": element.element_type,
                "text": element.text,
                "text_as_html": element.text_as_html,
                "section_path": list(element.section_path),
                "metadata": element.metadata or {},
            }
            for element in page.structured_elements
        ],
        "links": [
            {
                "href": link.href,
                "anchor_text": link.anchor_text,
                "rel": link.rel,
            }
            for link in page.links
        ],
    }


def _extract_links(soup: BeautifulSoup) -> tuple[ExtractedLink, ...]:
    links: list[ExtractedLink] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href") or "").strip()
        href = strip_nul_text(href)
        if not href:
            continue
        anchor_text = strip_nul_text(" ".join(anchor.get_text(" ", strip=True).split())) or None
        if anchor_text and len(anchor_text) > MAX_ANCHOR_TEXT_CHARS:
            anchor_text = anchor_text[:MAX_ANCHOR_TEXT_CHARS]
        raw_rel = anchor.get("rel")
        if isinstance(raw_rel, list):
            rel = " ".join(str(part) for part in raw_rel if part)
        elif raw_rel:
            rel = str(raw_rel)
        else:
            rel = None
        links.append(ExtractedLink(href=href, anchor_text=anchor_text, rel=rel))
    return tuple(links)


def _remove_boilerplate(soup: BeautifulSoup) -> None:
    for tag in list(soup.find_all(True)):
        if (
            not isinstance(tag, Tag)
            or tag.parent is None
            or tag.name is None
            or tag.attrs is None
            or _is_inside_readable_container(tag)
        ):
            continue
        role = str(tag.get("role") or "").strip().lower()
        if tag.name in BOILERPLATE_TAGS or role in BOILERPLATE_ROLES:
            tag.decompose()
            continue
        if tag.name == "header" and not _is_inside_readable_container(tag):
            tag.decompose()
            continue
        identity = " ".join(
            [
                _attribute_text(tag.get("id")),
                _attribute_text(tag.get("class")),
                _attribute_text(tag.get("aria-label")),
            ]
        ).lower()
        if identity and any(hint in identity for hint in BOILERPLATE_HINTS):
            tag.decompose()


def _is_inside_readable_container(tag: Tag) -> bool:
    parent = tag.parent
    while isinstance(parent, Tag):
        role = str(parent.get("role") or "").strip().lower()
        if parent.name in {"article", "main"} or role == "main":
            return True
        parent = parent.parent
    return False


def _readable_root(soup: BeautifulSoup) -> Tag | BeautifulSoup:
    for selector in ("main", "[role='main']", "#main", ".main", "#content", ".content"):
        tag = soup.select_one(selector)
        if isinstance(tag, Tag) and tag.get_text(" ", strip=True):
            return tag
    return soup.body or soup


def _attribute_text(value: object) -> str:
    if isinstance(value, list):
        return " ".join(str(item) for item in value if item)
    return str(value or "")


def _structured_elements(root: Tag | BeautifulSoup) -> tuple[ExtractedElement, ...]:
    elements: list[ExtractedElement] = []
    section_path: list[str] = []
    seen_text: set[tuple[str, str]] = set()

    for tag in root.find_all(BLOCK_TAGS):
        if not isinstance(tag, Tag):
            continue
        if _has_block_parent(tag):
            continue
        text = strip_nul_text(" ".join(tag.get_text(" ", strip=True).split()))
        if not text:
            continue
        if len(text) > MAX_TEXT_CHARS:
            text = text[:MAX_TEXT_CHARS]
        element_type = _element_type(tag)
        if element_type == "Title":
            level = _heading_level(tag)
            section_path = section_path[: level - 1]
            section_path.append(text[:256])
        key = (element_type, text)
        if key in seen_text:
            continue
        seen_text.add(key)
        metadata: dict[str, Any] = {}
        if tag.name and tag.name.startswith("h"):
            metadata["heading_level"] = _heading_level(tag)
        elements.append(
            ExtractedElement(
                element_id=f"web-{len(elements)}",
                element_index=len(elements),
                element_type=element_type,
                text=text,
                text_as_html=_safe_html(tag),
                section_path=tuple(section_path),
                metadata=metadata,
            )
        )
        if len(elements) >= MAX_ELEMENTS:
            break
    return tuple(elements)


def _has_block_parent(tag: Tag) -> bool:
    parent = tag.parent
    while isinstance(parent, Tag):
        if parent.name in BLOCK_TAGS:
            return True
        parent = parent.parent
    return False


def _element_type(tag: Tag) -> str:
    name = tag.name or ""
    if name.startswith("h") and len(name) == 2 and name[1].isdigit():
        return "Title"
    if name == "li":
        return "ListItem"
    if name == "blockquote":
        return "Quote"
    if name == "pre":
        return "CodeBlock"
    if name == "table":
        return "Table"
    return "NarrativeText"


def _heading_level(tag: Tag) -> int:
    name = tag.name or "h1"
    if len(name) == 2 and name[1].isdigit():
        return max(1, min(6, int(name[1])))
    return 1


def _markdown_from_elements(elements: tuple[ExtractedElement, ...]) -> str:
    lines: list[str] = []
    for element in elements:
        text = element.text.strip()
        if not text:
            continue
        if element.element_type == "Title":
            level = int((element.metadata or {}).get("heading_level", 2))
            lines.append(f"{'#' * max(1, min(6, level))} {text}")
        elif element.element_type == "ListItem":
            lines.append(f"- {text}")
        elif element.element_type == "Quote":
            lines.append(f"> {text}")
        elif element.element_type == "CodeBlock":
            lines.append(f"```\n{text}\n```")
        else:
            lines.append(text)
        lines.append("")
        if sum(len(line) + 1 for line in lines) >= MAX_MARKDOWN_CHARS:
            break
    markdown = "\n".join(lines).strip()
    return markdown[:MAX_MARKDOWN_CHARS]


def _safe_html(tag: Tag) -> str | None:
    html = strip_nul_text(str(tag))
    return html[:20_000] if html else None


def _bounded_text(value: str, max_chars: int) -> str:
    return value[:max_chars] if len(value) > max_chars else value


def _meta_content(soup: BeautifulSoup, name: str) -> tuple[str | None, str | None]:
    tag = soup.find("meta", attrs={"name": name})
    if not tag:
        tag = soup.find("meta", attrs={"property": f"og:{name}"})
    if not isinstance(tag, Tag):
        return None, None
    content = tag.get("content")
    if not content:
        return None, None
    normalized = strip_nul_text(" ".join(str(content).split()))
    if not normalized:
        return None, None
    return _bounded_text(normalized, MAX_STORED_META_CHARS), normalized


def _canonical_href(soup: BeautifulSoup) -> tuple[str | None, str | None]:
    tag = soup.find("link", attrs={"rel": "canonical"})
    if not isinstance(tag, Tag):
        return None, None
    href = tag.get("href")
    if not href:
        return None, None
    normalized = strip_nul_text(str(href).strip())
    if not normalized:
        return None, None
    return _bounded_text(normalized, MAX_STORED_URL_CHARS), normalized


def looks_extractable_text(content_type: str | None) -> bool:
    if not content_type:
        return False
    lowered = content_type.lower()
    return (
        "text/html" in lowered
        or "application/xhtml+xml" in lowered
        or lowered.startswith("text/plain")
    )


def looks_html(content_type: str | None) -> bool:
    if not content_type:
        return False
    lowered = content_type.lower()
    return "text/html" in lowered or "application/xhtml+xml" in lowered


__all__ = [
    "ExtractedElement",
    "ExtractedLink",
    "ExtractedPage",
    "ExtractedTable",
    "extract_html",
    "looks_extractable_text",
    "looks_html",
    "structured_page_payload",
    "whole_page_markdown",
]
