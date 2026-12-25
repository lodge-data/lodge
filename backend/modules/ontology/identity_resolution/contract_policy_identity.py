"""When two contract versions are the same policy for adjudication purposes.

An automated rejection is terminal only for the contract that produced it: a
new contract version has to be able to reconsider a pair it once called
distinct, or a policy edit would be unable to change anything already scored.
That rule was implemented as ``source_run.contract_id = :contract_id`` -- an
identity test standing in for a policy test -- and identity is the wrong
question when nothing about the policy changed.

Every branch the agent creates authors its own contract for the type, which
mints a new row and therefore a new id. On the archive corpus that made all 8,223
of Main's automated organization rejections non-terminal for every branch, so
each branch rescored the entire pass-1 frontier to reach the same verdicts
under identical policy. The waste was not the branch predicate (fixed
separately, in ``decisions/branch_visibility.py``); it was this.

The fingerprint below asks the question the rule meant to ask, over
``comparable_contract_policy`` -- the same "are these the same policy?" answer
branch merge uses, so the two cannot drift.

Everything here is shaped as a DENYLIST, both the columns (there) and the
metadata keys (here). A field added later joins the fingerprint automatically
and so invalidates prior automated decisions until someone decides otherwise;
an allowlist would silently reuse decisions taken under a policy the new field
had since changed. Failing closed costs a rescore. Failing open ships a wrong
merge.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.contract_policy_columns import (
    comparable_contract_policy,
    without_delegations,
)
from backend.modules.ontology.identity_resolution.profiles import (
    RESOLUTION_PROFILE_METADATA_KEY,
    resolution_profile_from_metadata,
)
from backend.modules.ontology.identity_resolution.types_constants import (
    InvalidResolutionContractError,
)

#: Annotation keys inside ``metadata_json``, and the ONLY part of that blob the
#: fingerprint ignores.
#:
#: The blob is free-form and caller-writable, so the tempting move is to exempt
#: it whole. That fails open: several real adjudication knobs live in there
#: (``application_policy``, ``learned_scorer_render_version``,
#: ``learned_scorer_threshold_policy``, ``learned_scorer_cannot_link_min_confidence``),
#: and exempting the blob would let an operator flip the auto-apply gate with
#: every column byte-identical while every rejection taken under the old gate
#: stayed terminal.
#:
#: So the exemption is per key and named, and an unclassified key counts as
#: policy -- a knob added to this blob later joins the fingerprint the way a new
#: column does. The cost is that a genuine free-form note, written under a key
#: not listed here, needlessly invalidates the corpus. That is the right side to
#: err on, and no such note is written today: the only keys in use are
#: ``default_contract``, ``resolution_profile``, ``activation_gate_config`` and
#: ``learned_scorer_render_version``.
_ANNOTATION_METADATA_KEYS = frozenset({"default_contract"})


def _policy_metadata(contract: EntityResolutionContract) -> dict[str, Any]:
    metadata = without_delegations(contract.metadata_json)
    policy = {
        key: value
        for key, value in metadata.items()
        if key not in _ANNOTATION_METADATA_KEYS and key != RESOLUTION_PROFILE_METADATA_KEY
    }
    # The profile is normalized rather than taken raw, so an absent key and the
    # strategy's default written out explicitly fingerprint alike.
    #
    # The normalizer VALIDATES, and this is a read on the resolution hot path,
    # so its rejection cannot be allowed to propagate: a contract holding an
    # unrecognized profile is a contract to fingerprint differently, not a
    # reason to kill the run that merely asked what it had already decided.
    try:
        policy[RESOLUTION_PROFILE_METADATA_KEY] = resolution_profile_from_metadata(
            metadata,
            strategy=contract.strategy,
        )
    except InvalidResolutionContractError:
        policy[RESOLUTION_PROFILE_METADATA_KEY] = (
            f"invalid:{metadata.get(RESOLUTION_PROFILE_METADATA_KEY)!r}"
        )
    return policy


def adjudication_policy_fingerprint(contract: EntityResolutionContract) -> str:
    """A stable digest of everything on ``contract`` that can change an outcome.

    Canonical JSON with sorted keys, so two contracts whose JSONB blobs hold the
    same content in a different key order fingerprint the same. Equal
    fingerprints mean the adjudicator would reach the same verdict on any pair.

    Fields that cannot change a verdict but are hashed anyway -- ``qa_sample_size``,
    ``candidate_storage_policy``, ``survivorship_policy`` -- are the cost of the
    denylist. Editing one rescores the corpus needlessly. That is the side to
    err on, and none of them is edited during normal operation.
    """

    policy: dict[str, Any] = dict(comparable_contract_policy(contract))
    policy["metadata_json"] = _policy_metadata(contract)
    encoded = json.dumps(policy, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def policy_equivalent_contract_ids(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    entity_type_name: str,
    contract_id: uuid.UUID | None,
) -> list[str]:
    """Every contract whose decisions ``contract_id`` may treat as its own.

    The result always contains ``contract_id`` itself -- a contract is
    fingerprint-equal to itself -- so substituting this for the old single-id
    equality can only ever widen what counts as terminal, never narrow it. No
    pair that used to be reusable stops being reusable.

    Returned as strings because the sole consumer binds them into a
    ``CAST(... AS uuid[])`` parameter.

    Branch scope is the ambient overlay, applied to this bare select by the
    session hook rather than written here: Main plus the current branch. That
    is the right set and not merely a tolerable one -- a decision is visible
    only under that same overlay, so a contract outside it cannot have produced
    a decision this caller can see. Contracts are not a registered asset kind,
    so the overlay is the plain one and a branch's own contract does not hide
    Main's; if that ever changes, Main's contract drops out of this set and
    every branch silently resumes rescoring from scratch.

    The wildcard type is included alongside the concrete one because the
    terminal lookups are deliberately cross-keyspace: a pre-cutover decision
    stamped ``*`` is a fact about the pair, and its producing contract has to be
    in this set for that fact to survive.
    """

    if contract_id is None:
        return []

    statement = select(EntityResolutionContract).where(
        col(EntityResolutionContract.project_id) == project_id,
        col(EntityResolutionContract.entity_type_name).in_({entity_type_name, "*"}),
    )
    if tenant_id is None:
        statement = statement.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        statement = statement.where(col(EntityResolutionContract.tenant_id) == tenant_id)

    contracts = list(session.exec(statement))
    current = next((row for row in contracts if row.id == contract_id), None)
    if current is None:
        # Pinned by a run but outside this type's scope, or purged. Fall back to
        # the old exact rule rather than guessing at an equivalence.
        return [str(contract_id)]

    fingerprint = adjudication_policy_fingerprint(current)
    return [
        str(contract.id)
        for contract in contracts
        if contract.id is not None and adjudication_policy_fingerprint(contract) == fingerprint
    ]


__all__ = [
    "adjudication_policy_fingerprint",
    "policy_equivalent_contract_ids",
]
