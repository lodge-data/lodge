"""Reusable URL signal helpers for web-corpus quality scoring."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, unquote

LOW_VALUE_EXTENSIONS = {
    ".7z",
    ".avi",
    ".css",
    ".gif",
    ".gz",
    ".ico",
    ".jpeg",
    ".jpg",
    ".js",
    ".m4v",
    ".mov",
    ".mp3",
    ".mp4",
    ".png",
    ".rar",
    ".svg",
    ".tar",
    ".webm",
    ".webp",
    ".zip",
}

LOW_VALUE_PATH_TERMS = {
    "account",
    "affiliate",
    "app",
    "advertise",
    "author",
    "cart",
    "category",
    "click",
    "checkout",
    "comment",
    "comments",
    "contact",
    "cookie",
    "download",
    "facebook",
    "fantasy",
    "forum",
    "forums",
    "gallery",
    "intent",
    "feed",
    "instagram",
    "login",
    "logout",
    "mailto",
    "merch",
    "oauth",
    "odds",
    "podcast",
    "podcasts",
    "paged",
    "privacy",
    "props",
    "register",
    "redirect",
    "referral",
    "search",
    "share",
    "share_channel",
    "sharer",
    "shop",
    "signin",
    "signup",
    "sso",
    "store",
    "submit",
    "tag",
    "terms",
    "ticket",
    "tickets",
    "twitter",
    "video",
    "videos",
    "wager",
    "watch",
    "youtube",
}

LOW_VALUE_QUERY_KEYS = {
    "action",
    "callback",
    "camref",
    "clickref",
    "continue",
    "cst",
    "destination",
    "fbclid",
    "gca-cat",
    "gnt-cfr",
    "gnt-djm",
    "local",
    "lookup",
    "mode",
    "order",
    "order_by",
    "print",
    "printerfriendly",
    "redirect_uri",
    "replytocom",
    "return",
    "share",
    "text",
    "u",
    "url",
    "utm_campaign",
    "utm_content",
    "utm_medium",
    "utm_source",
    "utm_term",
    "x-cust",
}

LOW_VALUE_QUERY_KEY_PREFIXES = (
    "query-",
)

HIGH_VALUE_PATH_TERMS = {
    "about",
    "article",
    "bio",
    "blog",
    "data",
    "docs",
    "event",
    "faq",
    "guide",
    "news",
    "profile",
    "report",
    "research",
    "resource",
    "result",
    "schedule",
    "stats",
    "story",
}

WEAK_SINGLE_FOCUS_TERMS = {
    "athletics",
    "athlete",
    "coach",
    "compliance",
    "conference",
    "roster",
    "schedule",
    "scores",
    "standings",
    "stats",
    "team",
}

AMATEUR_SPORTS_FOCUS_TERMS = {
    "athletic",
    "athletics",
    "college",
    "compliance",
    "d1",
    "d2",
    "d3",
    "division",
    "eligibility",
    "high",
    "hs",
    "juco",
    "naia",
    "ncaa",
    "nil",
    "portal",
    "prep",
    "recruit",
    "recruiting",
    "school",
    "student",
    "transfer",
    "varsity",
}

AMATEUR_SPORTS_CONTEXT_TERMS = AMATEUR_SPORTS_FOCUS_TERMS | {
    "academy",
    "athlete",
    "department",
    "program",
    "roster",
    "scholarship",
    "sports",
}

PRO_SPORTS_NOISE_TERMS = {
    "nba",
    "nfl",
    "mlb",
    "nhl",
    "mls",
    "wnba",
    "fantasy",
    "sportsbook",
    "betting",
    "odds",
    "props",
    "moneyline",
    "dfs",
}

COMMERCE_OR_BETTING_TERMS = {
    "bet",
    "betting",
    "cart",
    "checkout",
    "commerce",
    "fantasy",
    "jersey",
    "merch",
    "moneyline",
    "odds",
    "prop",
    "props",
    "shop",
    "shopping",
    "sportsbook",
    "store",
    "ticket",
    "tickets",
    "wager",
}

MEDIA_PROXY_TERMS = {
    "cdn",
    "crop",
    "fit",
    "format",
    "image",
    "images",
    "img",
    "media",
    "mysterio",
    "resize",
    "resizefill",
    "thumbnail",
    "upload",
    "uploads",
}

UTILITY_HOST_MARKERS = (
    "podcasts.apple.com",
    "youtube.com",
    "youtu.be",
)

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9'-]*")


def tokens(value: str) -> set[str]:
    return {match.group(0).lower() for match in _WORD_RE.finditer(value)}


def focus_matches(candidate_tokens: set[str], focus_terms: tuple[str, ...]) -> list[str]:
    matches: list[str] = []
    for term in focus_terms:
        term_tokens = tokens(term)
        if not term_tokens:
            continue
        if len(term_tokens) == 1:
            token = next(iter(term_tokens))
            if token in candidate_tokens:
                matches.append(token)
            continue
        if term_tokens.issubset(candidate_tokens):
            matches.append(term.strip().lower())
    return sorted(dict.fromkeys(matches))


def focus_tokens(focus_terms: tuple[str, ...]) -> set[str]:
    result: set[str] = set()
    for term in focus_terms:
        result.update(tokens(term))
    return result


def has_strong_focus_match(matches: list[str]) -> bool:
    return any(match not in WEAK_SINGLE_FOCUS_TERMS for match in matches)


def path_extension(path: str) -> str:
    tail = path.rsplit("/", 1)[-1]
    if "." not in tail:
        return ""
    return "." + tail.rsplit(".", 1)[-1]


def query_keys(query: str) -> set[str]:
    keys: set[str] = set()
    for pair in query.split("&"):
        if not pair:
            continue
        key = pair.split("=", 1)[0].strip().lower()
        if key:
            keys.add(key)
    return keys


def low_value_query_keys(keys: set[str]) -> set[str]:
    return {
        key
        for key in keys
        if key in LOW_VALUE_QUERY_KEYS
        or any(key.startswith(prefix) for prefix in LOW_VALUE_QUERY_KEY_PREFIXES)
    }


def query_values(query: str) -> set[str]:
    values: set[str] = set()
    for _key, value in parse_qsl(query, keep_blank_values=True):
        values.update(tokens(value))
    return values


def looks_like_social_action(host: str, path_tokens: set[str], keys: set[str]) -> bool:
    normalized_host = host.lower()
    action_tokens = {"intent", "share", "share_channel", "sharer", "submit"}
    if not (path_tokens & action_tokens or keys & {"share", "text", "u", "url"}):
        return False
    social_markers = (
        "facebook.",
        "linkedin.",
        "pinterest.",
        "reddit.",
        "threads.",
        "twitter.",
        "x.com",
    )
    return any(marker in normalized_host for marker in social_markers)


def looks_like_share_redirect(keys: set[str], values: set[str]) -> bool:
    if "share" in keys:
        return True
    return bool("action" in keys and values & {"share", "sharing"})


def looks_like_embedded_social_path(path_tokens: set[str]) -> bool:
    social_path_terms = {
        "facebook",
        "instagram",
        "linkedin",
        "pinterest",
        "reddit",
        "threads",
        "twitter",
        "youtube",
    }
    return bool(path_tokens & social_path_terms)


def looks_like_redirect_or_affiliate(
    host: str,
    path_tokens: set[str],
    keys: set[str],
) -> bool:
    normalized_host = host.lower()
    redirect_tokens = {"affiliate", "click", "redirect", "referral"}
    redirect_query_keys = {
        "camref",
        "clickref",
        "destination",
        "redirect_uri",
        "return",
        "u",
        "url",
    }
    known_redirect_hosts = ("prf.hn", "linksynergy.", "skimresources.", "awin1.")
    if any(marker in normalized_host for marker in known_redirect_hosts):
        return True
    return bool(path_tokens & redirect_tokens and keys & redirect_query_keys)


def looks_like_app_store_utility(
    host: str,
    path_tokens: set[str],
    keys: set[str],
) -> bool:
    normalized_host = host.lower()
    store_hosts = ("apps.apple.com", "itunes.apple.com", "play.google.com")
    if not any(marker in normalized_host for marker in store_hosts):
        return False
    return bool(path_tokens & {"app", "apps", "developer"} or keys & {"platform"})


def looks_like_media_or_app_utility_host(host: str) -> bool:
    normalized_host = host.lower()
    return any(marker in normalized_host for marker in UTILITY_HOST_MARKERS)


def looks_like_comment_or_print_url(
    path_tokens: set[str],
    keys: set[str],
    values: set[str],
) -> bool:
    if keys & {"replytocom"}:
        return True
    if keys & {"print", "printerfriendly"}:
        return True
    if "mode" in keys and values & {"comment", "comments"}:
        return True
    return bool(path_tokens & {"comment", "comments", "printerfriendly", "print"})


def looks_like_discussion_or_media_url(path_tokens: set[str]) -> bool:
    discussion_terms = {"forum", "forums", "paged"}
    media_terms = {"gallery", "picture", "video", "videos", "watch"}
    return bool(path_tokens & discussion_terms or path_tokens & media_terms)


def looks_like_listing_or_archive_url(path: str, path_tokens: set[str], keys: set[str]) -> bool:
    if path_tokens & {"archive", "archives", "category", "categories", "sitemap", "sitemaps"}:
        return True
    if re.search(r"/page/\d+/?$", path):
        return True
    return bool(keys & {"p", "page"})


def looks_like_archive_capture_listing(host: str, path: str, path_tokens: set[str]) -> bool:
    if host.lower() != "web.archive.org":
        return False
    if "*" in path:
        return True
    return bool(path_tokens & {"screenshot", "save"})


def looks_like_malformed_embedded_target(path: str, path_tokens: set[str]) -> bool:
    if "@" in path and path_tokens & {"com", "edu", "net", "org"}:
        return True
    decoded_path = unquote(path)
    return bool('"' in decoded_path and path_tokens & {"blank", "mailto", "target"})


def looks_like_pagination_variant_query(keys: set[str]) -> bool:
    return any(key.startswith("query-") and key.endswith("-page") for key in keys)


def looks_like_media_proxy_url(
    host: str,
    path: str,
    path_tokens: set[str],
    keys: set[str],
) -> bool:
    normalized_host = host.lower()
    if path_extension(path) in LOW_VALUE_EXTENSIONS:
        return True
    if keys & {"format", "height", "quality", "resize", "width"}:
        return True
    if path_tokens & MEDIA_PROXY_TERMS:
        return True
    return any(marker in normalized_host for marker in ("cdn.", "images.", "img.", "media."))


def looks_like_commerce_or_betting_url(candidate_tokens: set[str]) -> bool:
    return bool(candidate_tokens & COMMERCE_OR_BETTING_TERMS)


def looks_like_amateur_sports_profile(candidate_focus_tokens: set[str]) -> bool:
    return bool(candidate_focus_tokens & AMATEUR_SPORTS_FOCUS_TERMS)


def looks_like_pro_sports_noise(candidate_tokens: set[str]) -> bool:
    return bool(candidate_tokens & PRO_SPORTS_NOISE_TERMS) and not bool(
        candidate_tokens & AMATEUR_SPORTS_CONTEXT_TERMS
    )
