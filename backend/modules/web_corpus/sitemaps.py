"""Sitemap XML extraction for web-corpus discovery."""

from __future__ import annotations

from defusedxml import ElementTree

from backend.modules.web_corpus.extract import (
    MAX_ANCHOR_TEXT_CHARS,
    ExtractedElement,
    ExtractedLink,
    ExtractedPage,
)
from backend.modules.web_corpus.text_cleaning import strip_nul_text

MAX_SITEMAP_LINKS = 50_000
MAX_MARKDOWN_LINKS = 1_000


def extract_sitemap(content: bytes, content_type: str | None) -> ExtractedPage | None:
    if not _looks_like_xml(content, content_type):
        return None
    try:
        root = ElementTree.fromstring(content)
    except ElementTree.ParseError:
        return None
    root_name = _local_name(root.tag)
    if root_name not in {"urlset", "sitemapindex"}:
        return None

    rel = "sitemap-index" if root_name == "sitemapindex" else "sitemap-url"
    urls: list[str] = []
    for element in root.iter():
        if _local_name(element.tag) != "loc" or not element.text:
            continue
        url = strip_nul_text(element.text.strip())
        if url:
            urls.append(url)
        if len(urls) >= MAX_SITEMAP_LINKS:
            break

    if not urls:
        return None

    title = "Sitemap index" if root_name == "sitemapindex" else "Sitemap"
    description = f"{len(urls)} URL(s) listed"
    links = tuple(
        ExtractedLink(href=url, anchor_text=_anchor_text_for_url(url), rel=rel) for url in urls
    )
    markdown = "\n".join([f"# {title}", "", *[f"- {url}" for url in urls[:MAX_MARKDOWN_LINKS]]])
    text = "\n".join(urls[:MAX_MARKDOWN_LINKS])
    return ExtractedPage(
        title=title,
        description=description,
        canonical_url=None,
        text=text,
        markdown=markdown,
        links=links,
        structured_elements=(
            ExtractedElement(
                element_id="sitemap-0",
                element_index=0,
                element_type="NarrativeText",
                text=description,
                metadata={
                    "source": "web_sitemap",
                    "sitemap_kind": root_name,
                    "url_count": len(urls),
                },
            ),
        ),
    )


def _looks_like_xml(content: bytes, content_type: str | None) -> bool:
    lowered = (content_type or "").lower()
    if "xml" in lowered:
        return True
    prefix = content[:256].lstrip().lower()
    return prefix.startswith(b"<urlset") or prefix.startswith(b"<sitemapindex")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _anchor_text_for_url(url: str) -> str:
    return url[:MAX_ANCHOR_TEXT_CHARS]


__all__ = ["extract_sitemap"]
