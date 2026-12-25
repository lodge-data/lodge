"""Generic source and page-class labels for crawl frontier budgeting."""

from __future__ import annotations

from urllib.parse import urlsplit

from backend.modules.web_corpus.quality_signals import (
    LOW_VALUE_EXTENSIONS,
    path_extension,
    query_keys,
    tokens,
)

MULTIPART_PUBLIC_SUFFIXES = {
    "co.uk",
    "com.au",
    "com.br",
    "com.mx",
    "com.tr",
    "co.jp",
    "co.nz",
    "co.za",
    "org.uk",
}


def source_family_for_host(host: str) -> str:
    """Return a stable, generic registrable-domain-ish source family."""

    hostname = host.split(":", 1)[0].lower().strip(".")
    labels = [label for label in hostname.split(".") if label]
    if len(labels) <= 2:
        return hostname
    suffix = ".".join(labels[-2:])
    if suffix in MULTIPART_PUBLIC_SUFFIXES and len(labels) >= 3:
        return ".".join(labels[-3:])
    return suffix


def page_class_for_url(url: str) -> str:
    """Classify URL shape for scheduler budgets and operator reports."""

    parts = urlsplit(url)
    host = parts.netloc.lower()
    path = parts.path.lower()
    path_tokens = tokens(path.replace("/", " ").replace("-", " ").replace("_", " "))
    keys = query_keys(parts.query)
    extension = path_extension(path)

    if host == "web.archive.org" and ("*" in path or path_tokens & {"screenshot", "save"}):
        return "archive_listing"
    if host == "web.archive.org":
        return "archive_capture"
    if path_tokens & {"sitemap", "sitemaps"}:
        return "sitemap"
    if path_tokens & {"archive", "archives", "category", "categories", "tag"}:
        return "listing"
    if "/page/" in path or keys & {"p", "page"}:
        return "listing"
    if extension in LOW_VALUE_EXTENSIONS or path_tokens & {"gallery", "video", "videos"}:
        return "media"
    if path_tokens & {"login", "signin", "signup", "account", "cart", "checkout"}:
        return "utility"
    if extension == ".pdf" or path_tokens & {"document", "docs", "download"}:
        return "document"
    if path_tokens & {"roster", "schedule", "stats", "standings", "boxscore"}:
        return "structured"
    if path_tokens & {"profile", "bio", "athlete", "player", "recruiting"}:
        return "profile"
    if path_tokens & {"story", "article", "news", "blog"}:
        return "article"
    if path in {"", "/"}:
        return "home"
    return "page"


def frontier_budget_metadata(url: str, host: str) -> dict[str, str]:
    return {
        "page_class": page_class_for_url(url),
        "source_family": source_family_for_host(host),
    }


__all__ = ["frontier_budget_metadata", "page_class_for_url", "source_family_for_host"]
