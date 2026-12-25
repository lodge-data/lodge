"""Review-band anomaly thresholds: an adjudicator-discrimination signal.

Split out of ``candidates.py``. Consumed by ``_probabilistic_candidates_from_db``
(still in ``candidates.py``) and by the e2e path-audit / scale gates.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# Review-band candidates are never capped (dropping an undecided merge is data
# loss), but a review band that is a large share of all adjudicated pairs means the
# adjudicator is barely discriminating. Two thresholds on that fraction, never a cap:
# above the WARN line we flag it loudly (the adjudicator is not discriminating --
# retrain or serve a stronger one); above the higher GATE_FAIL line the band is wide
# enough that the run's auto-merges cannot be trusted, so an audit gate fails the run.
REVIEW_BAND_ANOMALY_FRACTION = 0.5
REVIEW_BAND_GATE_FAIL_FRACTION = 0.75


def review_band_is_anomalous(
    review_count: int,
    candidate_pairs_considered: int,
    threshold: float = REVIEW_BAND_ANOMALY_FRACTION,
) -> bool:
    """True when review-band pairs are more than ``threshold`` of all scored
    pairs -- a scorer-discrimination signal, not a reason to drop anything. One
    predicate so the runtime log, the path-audit finding, and the scale gate
    cannot disagree about what "anomalous" means.
    """

    return candidate_pairs_considered > 0 and review_count / candidate_pairs_considered > threshold


def warn_on_review_band(
    contract: Any,
    *,
    review_total: int,
    total_pairs: int,
) -> None:
    if not review_band_is_anomalous(review_total, total_pairs):
        return
    logger.warning(
        "review band for %s is %.0f%% of adjudicated pairs (%d of %d) -- above the "
        "%.0f%% anomaly line; the adjudicator is barely discriminating. All review "
        "candidates were persisted; retrain or serve a stronger adjudicator.",
        contract.entity_type_name,
        100.0 * review_total / total_pairs,
        review_total,
        total_pairs,
        100.0 * REVIEW_BAND_ANOMALY_FRACTION,
    )
