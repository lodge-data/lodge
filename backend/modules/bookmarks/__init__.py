"""Per-user asset bookmarks (starring / favorites)."""

from backend.modules.bookmarks.service import (
    BookmarkAlreadyExistsError,
    InvalidBookmarkError,
    bookmark_asset,
    bookmark_statuses_for_refs,
    is_bookmarked,
    list_user_bookmarks,
    unbookmark_asset,
)

__all__ = [
    "BookmarkAlreadyExistsError",
    "InvalidBookmarkError",
    "bookmark_asset",
    "bookmark_statuses_for_refs",
    "is_bookmarked",
    "list_user_bookmarks",
    "unbookmark_asset",
]
