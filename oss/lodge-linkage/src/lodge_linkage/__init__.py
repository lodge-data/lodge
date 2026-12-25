"""lodge-linkage: Fellegi-Sunter record linkage that knows when it does not know.

Typical use::

    from lodge_linkage import Comparison, block_on, candidate_pairs, link

    comparisons = [Comparison("name", required=True), Comparison("city"), Comparison("dob", None)]
    pairs = candidate_pairs(records, [block_on("postcode"), block_on("surname", prefix=3)])
    result = link(records, pairs, comparisons)
    result.matches, result.non_matches, result.undecided
"""

from __future__ import annotations

from .blocking import BlockingRule, BlockTooLargeError, block_on, candidate_pairs
from .comparisons import (
    LEVEL_CLOSE,
    LEVEL_DISAGREE,
    LEVEL_EXACT,
    LEVEL_MISSING,
    Comparison,
    compare_pair,
)
from .linker import (
    MATCH,
    MIN_UNCERTAIN_BAND,
    NON_MATCH,
    UNDECIDED,
    Decision,
    LinkResult,
    Thresholds,
    link,
)
from .model import FSModel, estimate_u_from_random_pairs, fit_em, match_probability

__version__ = "0.1.0"

__all__ = [
    "LEVEL_CLOSE",
    "LEVEL_DISAGREE",
    "LEVEL_EXACT",
    "LEVEL_MISSING",
    "MATCH",
    "MIN_UNCERTAIN_BAND",
    "NON_MATCH",
    "UNDECIDED",
    "BlockTooLargeError",
    "BlockingRule",
    "Comparison",
    "Decision",
    "FSModel",
    "LinkResult",
    "Thresholds",
    "block_on",
    "candidate_pairs",
    "compare_pair",
    "estimate_u_from_random_pairs",
    "fit_em",
    "link",
    "match_probability",
]
