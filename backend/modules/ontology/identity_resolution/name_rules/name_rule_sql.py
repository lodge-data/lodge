"""The canonical-name normalisation used by name blocking and by name rules.

Blocking groups entities by this expression, so a rule approved for a name group
MUST be stored and matched under the identical expression. Two copies of it would
drift on the first change, and the failure is silent: the rule simply stops
matching the group it was approved for, the pairs go back to the adjudicator, and
nothing raises. It lives here once and both sides import it.
"""

from __future__ import annotations

import re


def normalized_name_sql(column: str) -> str:
    """SQL that normalises a canonical-name column for name blocking."""

    return f"btrim(regexp_replace(lower({column}), '[^a-z0-9]+', ' ', 'g'))"


def normalize_name(value: str) -> str:
    """Python mirror of ``normalized_name_sql`` for rule writes and lookups.

    Kept beside the SQL rather than in a utility module so a change to one is
    made staring at the other.
    """

    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()
