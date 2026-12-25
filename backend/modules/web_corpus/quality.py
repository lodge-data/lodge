"""Quality scoring for crawl frontier candidates and fetched pages.

The scoring shape follows the production crawler pattern used by systems like
Nutch and Frontera: URLs enter a broad candidate frontier, then generic URL,
link-context, content, and optional vertical-focus signals determine fetch and
sync priority. There are no source-domain allowlists here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from backend.models.web_corpus import WebCrawlUrl
from backend.modules.web_corpus.extract import ExtractedLink, ExtractedPage
from backend.modules.web_corpus.quality_signals import (
    HIGH_VALUE_PATH_TERMS,
    LOW_VALUE_EXTENSIONS,
    LOW_VALUE_PATH_TERMS,
    focus_matches,
    focus_tokens,
    has_strong_focus_match,
    looks_like_amateur_sports_profile,
    looks_like_app_store_utility,
    looks_like_archive_capture_listing,
    looks_like_comment_or_print_url,
    looks_like_commerce_or_betting_url,
    looks_like_discussion_or_media_url,
    looks_like_embedded_social_path,
    looks_like_listing_or_archive_url,
    looks_like_malformed_embedded_target,
    looks_like_media_or_app_utility_host,
    looks_like_media_proxy_url,
    looks_like_pagination_variant_query,
    looks_like_pro_sports_noise,
    looks_like_redirect_or_affiliate,
    looks_like_share_redirect,
    looks_like_social_action,
    low_value_query_keys,
    path_extension,
    query_keys,
    query_values,
    tokens,
)
from backend.modules.web_corpus.url import CanonicalUrl


@dataclass(frozen=True)
class QualityScore:
    score: float
    signals: dict[str, float | int | str | bool | list[str]] = field(default_factory=dict)
    reasons: tuple[str, ...] = ()


def score_seed_url(url: CanonicalUrl, *, focus_terms: tuple[str, ...] = ()) -> QualityScore:
    """Score an operator seed highly while still recording URL-shape signals."""

    scored = score_url_candidate(
        source=None,
        target=url,
        link=None,
        focus_terms=focus_terms,
    )
    return QualityScore(
        score=max(0.85, scored.score),
        signals={**scored.signals, "seed": True},
        reasons=(*scored.reasons, "operator_seed"),
    )


def score_url_candidate(
    *,
    source: WebCrawlUrl | None,
    target: CanonicalUrl,
    link: ExtractedLink | None,
    focus_terms: tuple[str, ...] = (),
) -> QualityScore:
    """Score a discovered URL before fetch.

    The score is intentionally generic: it rewards crawlable, content-looking
    paths and optional focus-term matches, then propagates some parent quality
    to keep good neighborhoods alive without letting one host monopolize the
    SQL frontier queue.
    """

    parts = urlsplit(target.url)
    path = parts.path.lower()
    decoded_path = unquote(path)
    path_tokens = tokens(decoded_path.replace("/", " ").replace("-", " ").replace("_", " "))
    host_tokens = tokens(parts.netloc.replace(".", " ").replace("-", " "))
    anchor_tokens = tokens(link.anchor_text or "") if link else set()
    url_context_tokens = host_tokens | path_tokens | anchor_tokens
    candidate_focus_tokens = focus_tokens(focus_terms)
    reasons: list[str] = []
    score = 0.45

    if source is not None:
        parent = source.quality_score
        if parent is None:
            parent = source.frontier_score if source.frontier_score else source.priority / 100.0
        score += min(max(parent, 0.0), 1.0) * 0.25
        if target.host == source.host:
            score += 0.04
            reasons.append("same_host")
        else:
            score -= 0.02
            reasons.append("external_host")
        depth = source.depth + 1
    else:
        depth = 0

    extension = path_extension(path)
    if extension in LOW_VALUE_EXTENSIONS:
        score -= 0.55
        reasons.append("low_value_extension")

    matched_low = sorted(path_tokens & LOW_VALUE_PATH_TERMS)
    matched_high = sorted((path_tokens | anchor_tokens) & HIGH_VALUE_PATH_TERMS)
    if matched_low:
        score -= min(0.30, 0.08 * len(matched_low))
        reasons.append("low_value_path")
    if "mailto" in matched_low:
        score -= 0.45
        reasons.append("malformed_contact_url")
    if matched_high:
        score += min(0.20, 0.05 * len(matched_high))
        reasons.append("content_path")

    query_pairs = 0 if not parts.query else parts.query.count("&") + 1
    if query_pairs:
        score -= min(0.20, 0.04 * query_pairs)
        reasons.append("query_penalty")
    keys = query_keys(parts.query)
    values = query_values(parts.query)
    matched_low_query = sorted(low_value_query_keys(keys))
    if matched_low_query:
        score -= min(0.35, 0.10 * len(matched_low_query))
        reasons.append("low_value_query")
    if looks_like_pagination_variant_query(keys):
        score -= 0.25
        reasons.append("pagination_variant_query")

    if looks_like_social_action(parts.netloc, path_tokens, keys):
        score -= 0.65
        reasons.append("social_action_url")
    if looks_like_share_redirect(keys, values):
        score -= 0.65
        reasons.append("share_redirect_url")
    if looks_like_embedded_social_path(path_tokens):
        score -= 0.45
        reasons.append("embedded_social_path")
    if looks_like_redirect_or_affiliate(parts.netloc, path_tokens, keys):
        score -= 0.55
        reasons.append("redirect_or_affiliate_url")
    if looks_like_app_store_utility(parts.netloc, path_tokens, keys):
        score -= 0.45
        reasons.append("app_store_utility_url")
    if looks_like_media_or_app_utility_host(parts.netloc):
        score -= 0.45
        reasons.append("media_or_app_utility_host")
    if looks_like_comment_or_print_url(path_tokens, keys, values):
        score -= 0.45
        reasons.append("comment_or_print_url")
    if looks_like_discussion_or_media_url(path_tokens):
        score -= 0.35
        reasons.append("discussion_or_media_url")
    if looks_like_listing_or_archive_url(path, path_tokens, keys):
        score -= 0.30
        reasons.append("listing_or_archive_url")
    if looks_like_archive_capture_listing(parts.netloc, path, path_tokens):
        score -= 0.50
        reasons.append("archive_capture_listing")
    if looks_like_malformed_embedded_target(decoded_path, path_tokens):
        score -= 0.45
        reasons.append("malformed_embedded_target")
    if looks_like_media_proxy_url(parts.netloc, path, path_tokens, keys):
        score -= 0.55
        reasons.append("media_proxy_url")
    if looks_like_commerce_or_betting_url(url_context_tokens):
        score -= 0.35
        reasons.append("commerce_or_betting_url")
    if looks_like_amateur_sports_profile(candidate_focus_tokens) and looks_like_pro_sports_noise(
        url_context_tokens,
    ):
        score -= 0.42
        reasons.append("pro_sports_noise")

    matches = focus_matches(path_tokens | anchor_tokens, focus_terms)
    if has_strong_focus_match(matches):
        score += min(0.30, 0.08 * len(matches))
        reasons.append("focus_match")
    elif matches:
        score = min(score, 0.34)
        reasons.append("weak_focus_match")
    elif focus_terms:
        score = min(score, 0.34)
        reasons.append("no_focus_match")

    score -= min(0.20, depth * 0.03)
    score = _clamp(score)
    return QualityScore(
        score=score,
        signals={
            "depth": depth,
            "query_pairs": query_pairs,
            "extension": extension,
            "focus_matches": matches,
            "high_value_terms": matched_high,
            "low_value_query_keys": matched_low_query,
            "low_value_terms": matched_low,
            "query_values": sorted(values),
        },
        reasons=tuple(dict.fromkeys(reasons)),
    )


def score_extracted_page(
    *,
    url: str,
    page: ExtractedPage,
    content_type: str | None,
    content_length: int,
    status_code: int | None,
    focus_terms: tuple[str, ...] = (),
) -> QualityScore:
    """Score a fetched page for downstream asset materialization."""

    if status_code is None or not (200 <= status_code < 300):
        return QualityScore(
            score=0.0,
            signals={"status_code": status_code or 0},
            reasons=("bad_status",),
        )

    text = page.text or ""
    words = tokens(text)
    path_tokens = tokens(urlsplit(url).path.replace("/", " "))
    title_tokens = tokens(page.title or "")

    text_chars = len(text)
    unique_words = len(words)
    line_count = len([line for line in text.splitlines() if line.strip()])
    markdown_chars = len(page.markdown or "")

    score = 0.15
    reasons: list[str] = []
    if "html" in (content_type or "").lower():
        score += 0.05
    if page.title:
        score += 0.08
    if text_chars >= 800:
        score += min(0.30, math.log10(text_chars / 200) * 0.16)
    elif text_chars < 200:
        score -= 0.18
        reasons.append("short_text")
    if unique_words >= 120:
        score += min(0.18, unique_words / 3000)
    elif unique_words < 40:
        score -= 0.12
        reasons.append("low_vocabulary")
    if line_count > 4:
        score += 0.04
    if page.structured_elements:
        score += min(0.16, len(page.structured_elements) / 200)
    if markdown_chars >= text_chars:
        score += 0.03

    matches = focus_matches(words | path_tokens | title_tokens, focus_terms)
    if matches:
        score += min(0.25, 0.06 * len(matches))
        reasons.append("focus_match")

    boilerplate_hits = len(words & LOW_VALUE_PATH_TERMS)
    if boilerplate_hits >= 4:
        score -= min(0.20, boilerplate_hits * 0.03)
        reasons.append("boilerplate_terms")

    if content_length and text_chars and content_length / max(text_chars, 1) > 80:
        score -= 0.05
        reasons.append("html_heavy")

    return QualityScore(
        score=_clamp(score),
        signals={
            "text_chars": text_chars,
            "unique_words": unique_words,
            "line_count": line_count,
            "structured_elements": len(page.structured_elements),
            "content_length": content_length,
            "focus_matches": matches,
        },
        reasons=tuple(dict.fromkeys(reasons)),
    )


def _clamp(score: float) -> float:
    return round(min(1.0, max(0.0, score)), 4)


__all__ = [
    "QualityScore",
    "score_extracted_page",
    "score_seed_url",
    "score_url_candidate",
]
