"""Contracts that send every candidate pair to a person, with no model deciding.

Blocking still finds the candidates -- exact identifiers, name similarity and
embeddings -- but nothing scores them: each pair becomes a review item, and a
person (or an agent acting as the reviewer) accepts or rejects it with
evidence. This is the right shape for small, messy sources where nicknames and
partial overlaps need judgment, and the only shape available when no M3 or
LLM judge is configured.

It never merges anything by itself, which is why an agent may enable it. The
binary Fellegi-Sunter lane is operator-only because it can auto-merge; this
setting short-circuits that lane too, so a contract that asks for review of
every pair gets exactly that.
"""

from __future__ import annotations

from typing import Any

PAIR_REVIEW_KEY = "pair_review"
PAIR_REVIEW_ALL = "all"


def reviews_every_pair(metadata: Any) -> bool:
    """Whether the contract sends every candidate pair to human review.

    Raises ``ValueError`` on a value other than ``"all"``, so a typo cannot
    silently fall back to model adjudication.
    """

    if not isinstance(metadata, dict) or PAIR_REVIEW_KEY not in metadata:
        return False
    value = metadata[PAIR_REVIEW_KEY]
    if value == PAIR_REVIEW_ALL:
        return True
    raise ValueError(
        f"metadata_json.{PAIR_REVIEW_KEY} must be {PAIR_REVIEW_ALL!r} or absent, got {value!r}"
    )


__all__ = ["PAIR_REVIEW_ALL", "PAIR_REVIEW_KEY", "reviews_every_pair"]
