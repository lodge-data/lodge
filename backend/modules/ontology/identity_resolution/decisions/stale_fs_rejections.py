"""Machine rejections a stale binary Fellegi-Sunter revision made.

The adjudication policy fingerprint cannot reopen these: every contract
version computes it with the same scorer revision constant, so a revision bump
changes all fingerprints alike and every pre-bump rejection stays terminal.
The revision therefore travels with each FS verdict, in its decision's
``prediction_metadata``, and is compared here.
"""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import branch_scope_sql_params
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.ontology.identity_resolution.decisions.branch_visibility import (
    settled_decision_branch_sql,
)

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.outcomes import PairResolution

logger = logging.getLogger(__name__)

_LOOKUP_BATCH_SIZE = 20_000

# A machine rejection the binary Fellegi-Sunter lane made under an earlier
# scorer revision. FS is the weakest adjudicator, and each revision exists
# because an earlier one reached verdicts it should not have: revision 5 called
# "Theo Varniger"/"Theo Varninger" on one roster distinct at confidence 1.0.
# Such a rejection is NOT terminal for a run that has M3 or the LLM judge
# (:rejudge_stale_fs). The current FS re-scores the pair first, at no model
# cost: a DISTINCT it still reaches stands and is re-stamped with the current
# revision, so it is terminal again. Only a pair the current FS would defer or
# merge goes to the adjudicator (``restamp_or_release_stale_fs_rejections``),
# whose verdict replaces the row. Either way each pair is reconsidered once.
# A run with no adjudicator keeps the rejection: it has nothing better to ask.
# ``auto_applied`` is the machine marker: a person's review decision never
# carries it. ``decided_by`` is not one, because an automated decision records
# the run's requesting actor there. Protected rows never match either.
STALE_FS_REJECTION_SQL = """
(
  decision.status = 'rejected'
  AND decision.protected IS NOT TRUE
  AND decision.resolution_disposition = 'auto_applied'
  AND decision.prediction_metadata ->> 'scoring_backend' = :fs_scoring_backend
  AND (decision.prediction_metadata ->> :fs_revision_key) IS DISTINCT FROM :fs_revision
)
"""


def stale_fs_rejection_params() -> dict[str, object]:
    """Imported at call time: the candidate lane imports this module, and the
    identity-resolution package ``__init__`` loads both, so a module-scope
    import of the lane could close a cycle (see ``terminal_decisions``)."""

    from backend.modules.ontology.identity_resolution.candidates.adjudication_constants import (
        RESOLUTION_ENGINE_PROBABILISTIC_FS,
    )
    from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
        BINARY_FS_REVISION_METADATA_KEY,
        BINARY_FS_SCORER_REVISION,
    )

    return {
        "fs_scoring_backend": RESOLUTION_ENGINE_PROBABILISTIC_FS,
        "fs_revision_key": BINARY_FS_REVISION_METADATA_KEY,
        "fs_revision": str(BINARY_FS_SCORER_REVISION),
    }


def fs_revision_run_metadata() -> dict[str, str]:
    """The FS revision a run executes under, as recorded in its metadata.

    A run records it whether or not FS decides anything, so a later reader can
    tell whether the type has been resolved since the revision changed.
    """

    params = stale_fs_rejection_params()
    return {str(params["fs_revision_key"]): str(params["fs_revision"])}


def run_can_rejudge_fs_rejections(run: EntityResolutionRun | None) -> bool:
    """Whether ``run`` adjudicates with M3 or the LLM judge."""

    from backend.modules.ontology.identity_resolution.candidates.adjudication_constants import (
        RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
        RESOLUTION_ENGINE_LLM_JUDGE,
    )

    return getattr(run, "engine", None) in {
        RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
        RESOLUTION_ENGINE_LLM_JUDGE,
    }


def stale_fs_rejection_pair_keys(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    entity_type_name: str,
    pair_keys: set[str],
    batch_size: int = _LOOKUP_BATCH_SIZE,
) -> set[str]:
    """The pairs in ``pair_keys`` whose standing verdict is a stale FS rejection.

    Read with the same Main-overlaid visibility as the terminal lookups, which
    are what let these pairs reach adjudication in the first place.
    """

    if not pair_keys or project_id is None:
        return set()
    statement = text(
        f"""
            SELECT decision.pair_key
            FROM entity_resolution_decisions decision
            WHERE decision.project_id = :project_id
              AND decision.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND {settled_decision_branch_sql("decision")}
              AND (
                :entity_type_name = '*'
                OR decision.entity_type_name = :entity_type_name
                OR decision.entity_type_name = '*'
              )
              AND {STALE_FS_REJECTION_SQL}
              AND decision.pair_key = ANY(CAST(:pair_keys AS text[]))
            """
    )
    stale: set[str] = set()
    ordered = sorted(pair_keys)
    for start in range(0, len(ordered), batch_size):
        pair_key_batch = ordered[start : start + batch_size]
        rows = session.execute(
            statement,
            {
                "tenant_id": tenant_id,
                "project_id": project_id,
                "entity_type_name": entity_type_name,
                "pair_keys": pair_key_batch,
                **stale_fs_rejection_params(),
                **branch_scope_sql_params(),
            },
        )
        stale.update(str(row.pair_key) for row in rows)
    return stale


def restamp_or_release_stale_fs_rejections(
    session: Session,
    *,
    contract: Any,
    outcomes: dict[str, PairResolution],
    pair_keys: set[str],
) -> dict[str, PairResolution]:
    """Keep the current FS verdicts that may stand, given ``pair_keys``' history.

    ``outcomes`` is what the current FS revision concluded. For a pair whose
    standing verdict is a stale FS rejection, only a DISTINCT stands: it is the
    same answer, now recorded under the current revision, which makes the
    rejection terminal again without asking a model. A merge or a deferral is
    the current FS disagreeing with its own earlier rejection, so that pair is
    dropped here and continues to the adjudicator.
    """

    from backend.modules.ontology.identity_resolution.outcomes import DISTINCT

    stale = stale_fs_rejection_pair_keys(
        session,
        tenant_id=contract.tenant_id,
        project_id=contract.project_id,
        entity_type_name=contract.entity_type_name,
        pair_keys=pair_keys,
    )
    if not stale:
        return outcomes
    released = {key for key in stale if key not in outcomes or outcomes[key].outcome != DISTINCT}
    logger.info(
        "stale FS rejections: %d re-stamped by the current FS, %d sent to the adjudicator",
        len(stale) - len(released),
        len(released),
    )
    return {key: value for key, value in outcomes.items() if key not in released}


__all__ = [
    "fs_revision_run_metadata",
    "restamp_or_release_stale_fs_rejections",
    "STALE_FS_REJECTION_SQL",
    "run_can_rejudge_fs_rejections",
    "stale_fs_rejection_pair_keys",
    "stale_fs_rejection_params",
]
