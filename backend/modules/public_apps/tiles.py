"""Tile and section audiences, declared as keys in the app's manifest.

An app declares who each tile is for in ``lodge.app.json`` at the root of its
source::

    {"tiles": {"team-view": {"audience": ["department:coaching"]},
               "my-stats": {"audience": ["@linked"]}}}

A tile with no audience, or one the manifest does not name, is for everyone who
can open the app. An audience lists alternatives: the viewer holds the tile when
they hold any entry. An entry is a data key ``dimension:value`` (``dimension:*``
for any key of that dimension, as a person holding the whole dimension does) or
one of two built-ins: ``@signed_in`` (any signed-in guest) and ``@linked`` (a
guest linked to a record that represents them).

The manifest is read when the app is published and stored with the
publication. The viewer route evaluates it for the person asking, so the
browser receives a yes or no per declared tile, never the keys of other
audiences. Hiding a tile is a presentation decision: the data behind it is
filtered for the viewer whatever the app renders.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

MANIFEST_PATH = "lodge.app.json"
MAX_MANIFEST_BYTES = 64 * 1024
MAX_TILES = 200
MAX_AUDIENCE_ENTRIES = 50
LINKED = "@linked"
SIGNED_IN = "@signed_in"
BUILT_IN_AUDIENCES = (LINKED, SIGNED_IN)
_TILE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_KEY = re.compile(r"^([A-Za-z0-9_.-]{1,128}):([^\s:][^\s]{0,255}|\*)$")


class InvalidTileManifest(ValueError):
    """The app's tile manifest cannot be published; the message says why."""


def parse_tile_manifest(source_files: Mapping[str, str]) -> dict[str, list[str]]:
    """The declared tile audiences of an app's source, ``{tile id: [audience entries]}``."""

    raw = source_files.get(MANIFEST_PATH)
    if raw is None:
        return {}
    if len(raw.encode()) > MAX_MANIFEST_BYTES:
        raise InvalidTileManifest(f"{MANIFEST_PATH} is larger than {MAX_MANIFEST_BYTES} bytes.")
    try:
        document = json.loads(raw)
    except ValueError as exc:
        raise InvalidTileManifest(f"{MANIFEST_PATH} is not valid JSON.") from exc
    if not isinstance(document, dict) or not isinstance(document.get("tiles", {}), dict):
        raise InvalidTileManifest(f'{MANIFEST_PATH} must be an object with a "tiles" object.')
    tiles = document.get("tiles", {})
    if len(tiles) > MAX_TILES:
        raise InvalidTileManifest(f"{MANIFEST_PATH} may declare at most {MAX_TILES} tiles.")
    declared: dict[str, list[str]] = {}
    for tile_id, tile in tiles.items():
        if not _TILE_ID.fullmatch(tile_id):
            raise InvalidTileManifest(
                f"Tile id {tile_id!r} must be lowercase letters, digits, - or _, "
                "up to 64 characters."
            )
        entries = tile.get("audience", []) if isinstance(tile, dict) else None
        if not isinstance(entries, list) or len(entries) > MAX_AUDIENCE_ENTRIES:
            raise InvalidTileManifest(
                f"Tile {tile_id!r} needs an audience list of at most {MAX_AUDIENCE_ENTRIES} keys."
            )
        for entry in entries:
            if not isinstance(entry, str) or not (
                entry in BUILT_IN_AUDIENCES or _KEY.fullmatch(entry)
            ):
                raise InvalidTileManifest(
                    f"Tile {tile_id!r} audience {entry!r} is not a key like department:quality, "
                    "department:*, @linked or @signed_in."
                )
        declared[tile_id] = list(dict.fromkeys(entries))
    return declared


def audience_holds(
    entries: list[str],
    *,
    keys: set[tuple[str, str]],
    whole_dimensions: set[str],
    linked: bool,
    signed_in: bool,
) -> bool:
    """Whether a viewer holding these keys is in the audience. No entries: everyone."""

    if not entries:
        return True
    for entry in entries:
        if entry == LINKED:
            if linked:
                return True
        elif entry == SIGNED_IN:
            if signed_in:
                return True
        else:
            dimension, _, value = entry.partition(":")
            if dimension in whole_dimensions:
                return True
            if value == "*":
                if any(held[0] == dimension for held in keys):
                    return True
            elif (dimension, value) in keys:
                return True
    return False


def visible_tiles(
    declared: Mapping[str, list[str]],
    *,
    keys: set[tuple[str, str]],
    whole_dimensions: set[str],
    linked: bool,
    signed_in: bool,
) -> dict[str, bool]:
    return {
        tile_id: audience_holds(
            entries,
            keys=keys,
            whole_dimensions=whole_dimensions,
            linked=linked,
            signed_in=signed_in,
        )
        for tile_id, entries in declared.items()
    }


__all__ = [
    "BUILT_IN_AUDIENCES",
    "InvalidTileManifest",
    "MANIFEST_PATH",
    "audience_holds",
    "parse_tile_manifest",
    "visible_tiles",
]
