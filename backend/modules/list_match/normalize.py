"""Record normalization for the public two-list matcher.

Visitors map up to four columns per file: a name (required), a street
address, a city and a postal code. Before anything is compared, each value is
reduced to the form two clerks would agree on: case, accents and punctuation
removed, a trailing legal form dropped from names ("Acme Corp." and "ACME
Corporation" are one company), and street-type abbreviations spelled out
("12 Main St" and "12 Main Street" are one address). Postal codes keep their
characters only, and US ZIP codes reduce to 5 digits with any leading zero a
spreadsheet dropped restored.

The original values never leave the visitor's browser beyond the request:
the normalized forms are what the scorer compares and the embedder blocks on.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

#: The fields a visitor can map, in comparison order. ``name`` is required.
FIELDS: tuple[str, ...] = ("name", "address", "city", "postal_code")

_NON_WORD = re.compile(r"[^0-9a-z]+")

# Legal forms that say nothing about which company a row names. Removed only
# from the end of a name, and never when removing them would leave nothing.
_LEGAL_FORMS = frozenset(
    {
        "inc",
        "incorporated",
        "llc",
        "llp",
        "lp",
        "ltd",
        "limited",
        "corp",
        "corporation",
        "co",
        "company",
        "plc",
        "gmbh",
        "ag",
        "sa",
        "srl",
        "bv",
        "nv",
        "pty",
        "pc",
        "pllc",
    }
)

# USPS street suffixes and unit designators, plus compass directions, as the
# long form. Applied to the street address only: in a city "St" is "Saint".
_ADDRESS_WORDS = {
    "st": "street",
    "str": "street",
    "ave": "avenue",
    "av": "avenue",
    "rd": "road",
    "blvd": "boulevard",
    "dr": "drive",
    "ln": "lane",
    "ct": "court",
    "pl": "place",
    "pkwy": "parkway",
    "hwy": "highway",
    "cir": "circle",
    "ter": "terrace",
    "sq": "square",
    "trl": "trail",
    "ste": "suite",
    "apt": "apartment",
    "fl": "floor",
    "bldg": "building",
    "n": "north",
    "s": "south",
    "e": "east",
    "w": "west",
    "ne": "northeast",
    "nw": "northwest",
    "se": "southeast",
    "sw": "southwest",
}


@dataclass(frozen=True)
class MatchRecord:
    """One row of a visitor's list, normalized. A blank field is ``""``."""

    name: str
    address: str = ""
    city: str = ""
    postal_code: str = ""

    def snapshot(self) -> dict[str, str]:
        """The shape the Fellegi-Sunter comparison levels read fields from."""
        return {field: getattr(self, field) for field in FIELDS}

    def blocking_text(self) -> str:
        """The text the embedder sees: every mapped field, in a fixed order."""
        return ", ".join(value for value in self.snapshot().values() if value)


def _plain(value: str) -> str:
    """Casefold, strip accents, turn every run of punctuation into a space."""
    decomposed = unicodedata.normalize("NFKD", value.replace("&", " and "))
    ascii_only = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(_NON_WORD.sub(" ", ascii_only.casefold()).split())


def normalize_name(value: str) -> str:
    tokens = _plain(value).split()
    if tokens and tokens[0] == "the" and len(tokens) > 1:
        tokens = tokens[1:]
    while len(tokens) > 1 and tokens[-1] in _LEGAL_FORMS:
        tokens = tokens[:-1]
    return " ".join(tokens)


def normalize_address(value: str) -> str:
    return " ".join(_ADDRESS_WORDS.get(token, token) for token in _plain(value).split())


def normalize_city(value: str) -> str:
    return _plain(value)


def normalize_postal_code(value: str) -> str:
    """US ZIP and ZIP+4 reduce to the 5-digit ZIP; any other code keeps its characters.

    Spreadsheets store ZIP codes as numbers and drop the leading zero, so
    "02110" arrives as "2110" and "01608-7995" as "1608-7995". Both are
    padded back before the ZIP+4 extension is dropped.
    """
    tokens = _plain(value).split()
    if (
        len(tokens) == 2
        and all(token.isdigit() for token in tokens)
        and 3 <= len(tokens[0]) <= 5
        and len(tokens[1]) == 4
    ):
        return tokens[0].zfill(5)
    compact = "".join(tokens)
    if compact.isdigit():
        if len(compact) in (3, 4):
            return compact.zfill(5)
        if len(compact) in (8, 9):
            return compact.zfill(9)[:5]
    return compact


def normalize_record(raw: dict[str, str]) -> MatchRecord:
    """Normalize one visitor row; absent keys are blank fields."""
    return MatchRecord(
        name=normalize_name(raw.get("name", "")),
        address=normalize_address(raw.get("address", "")),
        city=normalize_city(raw.get("city", "")),
        postal_code=normalize_postal_code(raw.get("postal_code", "")),
    )


__all__ = [
    "FIELDS",
    "MatchRecord",
    "normalize_address",
    "normalize_city",
    "normalize_name",
    "normalize_postal_code",
    "normalize_record",
]
