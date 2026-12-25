"""Which contract columns are policy, and which merely name or date the row.

Extracted to a leaf module because three callers need this vocabulary and they
sit on opposite sides of the package: contract authoring, branch merge, and the
identity-resolution candidate path. Importing it from ``contract_admin`` -- which
reaches the candidate lane through blocking and embedding -- closed an import
cycle. Nothing here imports anything but the model.
"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy.orm import class_mapper

from backend.models.knowledge.identity_resolution import EntityResolutionContract

#: Columns the successor version must NOT inherit from its predecessor: its own
#: primary key, its own timestamps, and its branch namespace -- which the branch
#: write guard stamps from the checked-out scope at flush. ``version``,
#: ``enabled`` and ``main_base_version`` are excluded too because
#: ``supersede_contract`` mints them. Everything else is policy and is carried
#: forward by reflection over the mapper, so a column added to the model cannot
#: be dropped by one supersede path and kept by another.
_MINTED_CONTRACT_COLUMNS = frozenset(
    {
        "id",
        "project_branch_id",
        "created_at",
        "updated_at",
        "version",
        "enabled",
        "main_base_version",
    }
)


def carried_contract_values(contract: EntityResolutionContract) -> dict[str, Any]:
    """Every policy value the successor version inherits, deep-copied.

    Deep-copied because the JSONB columns are mutable containers: sharing them
    with the superseded row would make a later edit to one version rewrite the
    other, and the whole point of versioning is that a run can recover the exact
    policy it ran under.
    """

    return {
        column.key: copy.deepcopy(getattr(contract, column.key))
        for column in class_mapper(EntityResolutionContract).columns
        if column.key not in _MINTED_CONTRACT_COLUMNS
    }


#: Which contract this is, not what it says. ``supersede_contract`` takes these
#: as named arguments, so passing them through ``**overrides`` too is a
#: duplicate-keyword TypeError.
_CONTRACT_SCOPE_COLUMNS = frozenset({"tenant_id", "project_id", "entity_type_name"})

#: Authorship, not policy. Two versions holding the same policy authored by
#: different people are the same policy, and comparing these made the
#: already-on-Main merge check miss almost every time -- minting an identical
#: Main version on every merge, and putting every merge through the ancestry
#: gate for a delta that does not exist. Entity resolution learned the same
#: lesson a second time: every branch contract carries ``updated_by`` while
#: Main's originals do not, so hashing it made a branch rescore its whole
#: frontier against decisions it should have inherited.
_AUTHORSHIP_COLUMNS = frozenset({"created_by", "updated_by"})

#: Signed model-use authority inside ``metadata_json``: which person authorized
#: automatic use of the M2 encoder (``model_requester_delegation``) and of the
#: configured M3 scorer (``model_scorer_delegation``) for one exact contract
#: version. Authorship, for the same reason as the columns above: every save
#: re-signs the receipt for the new contract id, so comparing it would make
#: identical policies differ on every version. The model pins it covers stay
#: in the comparison through the blocking config and the ``learned_scorer_*``
#: keys.
CONTRACT_MODEL_DELEGATION_KEY = "model_requester_delegation"
CONTRACT_SCORER_DELEGATION_KEY = "model_scorer_delegation"
CONTRACT_DELEGATION_METADATA_KEYS = frozenset(
    {CONTRACT_MODEL_DELEGATION_KEY, CONTRACT_SCORER_DELEGATION_KEY}
)


def without_delegations(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """``metadata_json`` with the signed model-use receipts removed."""

    return {
        key: value
        for key, value in (metadata or {}).items()
        if key not in CONTRACT_DELEGATION_METADATA_KEYS
    }


def comparable_contract_policy(contract: EntityResolutionContract) -> dict[str, Any]:
    """What this contract SAYS, with everything naming or dating it removed.

    Two contracts with equal results here are the same policy, whatever their
    ids, versions, branches, or authors. This is the single answer to "are these
    the same policy?" -- branch merge asks it to avoid minting a no-op Main
    version, and identity resolution hashes it to decide whether a decision
    taken under one version still stands under another. They must not drift:
    a column that is policy for one of them is policy for both.
    """

    policy = {
        key: value
        for key, value in carried_contract_values(contract).items()
        if key not in _CONTRACT_SCOPE_COLUMNS and key not in _AUTHORSHIP_COLUMNS
    }
    if isinstance(policy.get("metadata_json"), dict):
        policy["metadata_json"] = without_delegations(policy["metadata_json"])
    return policy


__all__ = [
    "CONTRACT_DELEGATION_METADATA_KEYS",
    "CONTRACT_MODEL_DELEGATION_KEY",
    "CONTRACT_SCORER_DELEGATION_KEY",
    "carried_contract_values",
    "comparable_contract_policy",
    "without_delegations",
]
