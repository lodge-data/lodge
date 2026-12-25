"""Configured items a sync could not read, skipped so the rest still sync.

A connection reads a list someone chose: Slack channels, Asana projects,
calendars, folders, tables. When one of them is deleted, archived, or no
longer shared, the provider refuses that one item. Failing the whole sync for
it would stop every other item too, and a refusal like that stops the
connection until its owner acts. So a source skips the item, keeps what it
already synced from it, and records it here. The sync still succeeds; the
connection page lists the skipped items and Run health flags the connection
until a sync reads everything again.

A source still fails when every item it was given is unreadable: that is an
account problem (lost access, wrong workspace), not one removed item.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass

#: Where the worker stores skipped items in a sync's result details, which
#: become the connection's ``last_sync_summary``.
SKIPPED_ITEMS_KEY = "skipped_items"
#: The code on the matching entries in the summary's ``warnings`` list.
SKIPPED_ITEM_WARNING = "configured_item_unreadable"


@dataclass(frozen=True)
class SkippedItem:
    """One configured item the provider would not return.

    ``kind`` names the item the way the provider does ("Slack channel"),
    ``item`` is the identifier from the connection's settings, and ``reason``
    is a plain sentence on what to do about it. ``label`` is how people know
    the item ("#general (C123)") when the provider gave a name; the identifier
    stays the key, so one item is recorded once however it is labelled.
    ``login`` is the provider account the sync read as when it was refused,
    so a page can tell items lost to a change of account from items deleted.
    """

    kind: str
    item: str
    reason: str
    label: str = ""
    login: str = ""

    @property
    def shown(self) -> str:
        return self.label or self.item

    @property
    def message(self) -> str:
        return f"Skipped {self.kind} {self.shown}. {self.reason}"

    def as_dict(self) -> dict[str, str]:
        entry = {"kind": self.kind, "item": self.item, "reason": self.reason}
        if self.label:
            entry["label"] = self.label
        if self.login:
            entry["login"] = self.login
        return entry

    def as_warning(self) -> dict[str, str]:
        return {"code": SKIPPED_ITEM_WARNING, "message": self.message}


class SkippedItems:
    """The items one sync skipped, once each, in the order they were skipped."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], SkippedItem] = {}
        self._names: set[str] = set()

    def add(self, kind: str, item: str, reason: str, *, label: str = "", login: str = "") -> None:
        self._items.setdefault((kind, item), SkippedItem(kind, item, reason, label, login))
        self._names.add(item)

    def __contains__(self, item: str) -> bool:
        return item in self._names

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator[SkippedItem]:
        return iter(self._items.values())

    def covers(self, items: list[str]) -> bool:
        """Whether every one of ``items`` was skipped, so nothing was read."""
        return bool(items) and self._names.issuperset(items)

    def summary(self) -> str:
        """One sentence naming every skipped item, for a sync that read none."""
        first = next(iter(self))
        named = ", ".join(skipped.shown for skipped in self)
        return f"Lodge could not read any of the selected {first.kind}s ({named}). {first.reason}"

    def unopenable_summary(self, login: str) -> str:
        """The sentence for a sync whose chosen items the login can no longer open.

        Names each item the way its owner knows it and the login that lost it,
        so the person who reads it knows what to share with whom.
        """
        names = [f"'{skipped.shown}'" for skipped in self]
        if len(names) == 1:
            return (
                f"{names[0]} can no longer be opened by {login}. "
                "Share it with that login again or pick its replacement."
            )
        return (
            f"None of the chosen items can be opened by {login} anymore: {', '.join(names)}. "
            "Share them with that login again or pick their replacements."
        )

    def fail_if_all_skipped(self, configured: list[str], error: Callable[[str], Exception]) -> None:
        """Raise ``error(summary)`` when every configured item was skipped.

        Reading none of them is an account problem (lost access, wrong
        workspace) rather than one removed item, so the sync still fails.
        """
        if self.covers(configured):
            raise error(self.summary())


def unopenable_reason(login: str) -> str:
    """What happened to a chosen file or folder and what to do, naming the login that lost it."""
    return (
        f"It was deleted, moved, or is no longer shared with {login}. "
        "Share it with that login again or pick its replacement."
    )


class ConfiguredItemsUnreadable(RuntimeError):
    """Every item a connection is set to read was refused, so the sync read nothing.

    ``status_code`` is the HTTP status of the refusal: 403 when the login lost
    access, 404 when the item is gone. Syncing nothing and calling it a success
    would leave the connection's tables and documents silently stale.
    """

    def __init__(self, message: str, *, status_code: int = 404) -> None:
        super().__init__(message)
        self.status_code = status_code


def record_skipped_items(source: object, result_details: dict) -> None:
    """Copy a finished sync's skipped items into its result details.

    Adds them under ``skipped_items`` for Run health and as warnings for the
    connection page, after any warnings the source already reported.
    """
    skipped = getattr(source, "skipped_items", None)
    if not skipped:
        return
    result_details[SKIPPED_ITEMS_KEY] = [item.as_dict() for item in skipped]
    result_details["warnings"] = [
        *result_details.get("warnings", []),
        *(item.as_warning() for item in skipped),
    ]


__all__ = [
    "ConfiguredItemsUnreadable",
    "SKIPPED_ITEMS_KEY",
    "SKIPPED_ITEM_WARNING",
    "SkippedItem",
    "SkippedItems",
    "record_skipped_items",
    "unopenable_reason",
]
