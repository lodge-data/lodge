"""Promote a merging branch's resolution contracts onto Main.

Resolution contracts are not copy-on-write resources: nothing forks Main's row
and edits it. A branch AUTHORS a new version -- the agent tool, the admin PATCH
route, the name-rule store, the default bootstrap and the tabular source sync
all do -- and that successor is a fresh branch-owned row that outranks Main's in
the ``version DESC`` read every resolution reader performs. So a contract change
never produces a commit entry, and the generic promotion in ``merge_resources``
never sees it.

Which meant the branch's policy died at merge: promotion ignored the contract,
the purge deleted every branch-owned row, and Main's older version, still
enabled and now the highest surviving version, came back into force. Approve
eight name rules inside a branch, merge the branch, and the report says
``rules=0`` -- the branch is where agents work, so this is the normal path, not
an edge case.

Promotion here is a supersede on Main carrying the branch version's values, so
Main gains the branch's policy under a new Main-owned version and the history of
both lineages stays readable.

Why this promoter reads live branch rows instead of the merge commit
--------------------------------------------------------------------
Every other promoter works off ``list_commit_entries`` because every resource it
touches goes through the branch change ledger. A contract does not, and putting
it there would cost more correctness than it buys:

* The ledger is keyed on ``(resource_kind, resource_id)`` and a contract edit
  MINTS A NEW ROW, so a lineage has no stable identity to key a change on. Each
  edit would enter the ledger as a separate untracked resource, and a user
  staging version 3 while the branch resolved under version 4 would promote
  policy the branch never ran.
* Promotion would then depend on an operator remembering to stage a resource
  kind that has no staging surface anywhere in the product. An agent that
  approves name rules inside a branch and merges would silently lose them --
  which is the exact failure this module was written to stop, reintroduced one
  level up.

So the boundary this promoter enforces is not the commit but the ANCESTRY it
records: a branch version may replace Main only while Main's active version is
still the one the branch's lineage was authored against (``main_base_version``).
A Main-side edit made after the branch was cut turns the merge into a named
failure instead of a silent revert. The trade this leaves standing, stated
plainly: a contract edit made inside a branch is always promoted, committed or
not, and there is no way to merge a branch while leaving its policy edit behind.
Discarding a contract edit means discarding the branch.

Progress accounting is honest about that work: ``branch_resolution_contracts``
is computed before the merge publishes its denominator, each promotion is
checkpointed like a committed change, and each one advances the progress
counter.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.authz.resolver import resolve_project_authz
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.identity_resolution import (
    InvalidResolutionContractError,
    validate_blocking_config,
    validate_resolution_contract,
)
from backend.modules.ontology.identity_resolution.candidates.property_conflicts import (
    validate_property_conflict_rules,
)
from backend.modules.ontology.identity_resolution.contract_admin import (
    active_contract_for_type,
    carried_contract_values,
    supersede_contract,
)
from backend.modules.ontology.identity_resolution.contract_policy_columns import (
    comparable_contract_policy,
)
from backend.modules.ontology.identity_resolution.contracts_blocking import (
    ensure_semantic_blocking_lane,
)

#: The identity ``supersede_contract`` takes as its own named arguments. Passing
#: them through ``**overrides`` as well is a duplicate-keyword TypeError, and
#: they are not policy: they name WHICH contract is being superseded.
_CONTRACT_IDENTITY_COLUMNS = frozenset({"tenant_id", "project_id", "entity_type_name"})


def _promoted_values(contract: EntityResolutionContract) -> dict[str, Any]:
    return {
        key: value
        for key, value in carried_contract_values(contract).items()
        if key not in _CONTRACT_IDENTITY_COLUMNS
    }


def branch_resolution_contracts(
    session: Session,
    *,
    branch: ProjectBranch,
    actor_id: uuid.UUID | None,
) -> list[EntityResolutionContract]:
    """The branch-owned contracts this merge will promote, checked up front.

    Raises before the merge does any work when the merge cannot legitimately
    carry a policy delta onto Main: the actor lacks the authority the authoring
    routes require, Main's contract moved after the branch authored its own, or
    the branch's policy no longer validates.
    """

    # Main's scope: every comparison here is against Main's active lineage, not
    # the branch's own.
    with project_branch_scope(None):
        promotable: list[EntityResolutionContract] = []
        for contract in _latest_branch_contract_per_type(session, branch=branch):
            main = main_contract(session, contract)
            unchanged = main is not None and comparable_contract_policy(
                main
            ) == comparable_contract_policy(contract)
            if unchanged:
                # Main already holds this policy verbatim. Minting an identical
                # version on every merge would bury real edits in noise.
                continue
            promotable.append(contract)
        if not promotable:
            return []
        _require_contract_authority(session, branch=branch, actor_id=actor_id)
        for contract in promotable:
            _require_unmoved_main_ancestor(session, contract)
            _validate_promoted_policy(session, contract)
    return promotable


def promote_branch_resolution_contract(
    session: Session,
    *,
    contract: EntityResolutionContract,
    actor_id: uuid.UUID | None,
) -> None:
    """Carry one branch contract's policy onto Main as a new Main version."""

    values = _promoted_values(contract)
    with project_branch_scope(None):
        values["splink_blocking_config"] = _promoted_blocking_config(session, contract)
        # Who merged, not who authored inside the branch. ``created_by`` stays
        # with the branch author, so the new Main version records both.
        values["updated_by"] = actor_id
        # The merge runs as the system, which cannot mint model authority. The
        # person who authorized the branch version's exact model pins keeps
        # that authority on Main (Main's own authority is the fallback);
        # without it every automatic run after the merge would hold until
        # someone re-saved the contract.
        current = main_contract(session, contract)
        supersede_contract(
            session,
            tenant_id=contract.tenant_id,
            project_id=_project_id(contract),
            entity_type_name=contract.entity_type_name,
            current=current,
            preserve_model_delegation=True,
            authority_sources=(contract, current),
            **values,
        )


def _project_id(contract: EntityResolutionContract) -> uuid.UUID:
    if contract.project_id is None:
        raise ValueError("a project-less resolution contract has no Main lineage to supersede")
    return contract.project_id


def main_contract(
    session: Session,
    contract: EntityResolutionContract,
) -> EntityResolutionContract | None:
    """Main's version in force of ``contract``'s lineage (read in Main's scope)."""

    with project_branch_scope(None):
        return active_contract_for_type(
            session,
            tenant_id=contract.tenant_id,
            project_id=_project_id(contract),
            entity_type_name=contract.entity_type_name,
        )


def _latest_branch_contract_per_type(
    session: Session,
    *,
    branch: ProjectBranch,
) -> list[EntityResolutionContract]:
    """One contract per type: the highest enabled version the branch owns.

    Scoped to the merging branch's OWN project and tenant, not to whatever the
    row happens to be stamped with. ``project_branch_id`` is stamped from the
    ambient branch header, and the admin contract routes are not mounted under
    ``/api/projects/{project_id}/``, so the middleware never checks the header's
    branch against the edited contract's project: a request carrying another
    project's branch id writes a row that names branch B and project P. Reading
    the project off the row would let merging branch B rewrite project P's Main
    policy with no authorization against P at all.
    """

    statement = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_branch_id) == branch.id)
        .where(col(EntityResolutionContract.project_id) == branch.project_id)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(col(EntityResolutionContract.version).asc())
        .execution_options(include_all_project_branches=True)
    )
    if branch.tenant_id is None:
        statement = statement.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        statement = statement.where(col(EntityResolutionContract.tenant_id) == branch.tenant_id)
    # One promotion per type: the branch may hold several enabled versions for a
    # type if a run authored one while an operator edited another, and only the
    # highest-numbered one is what the branch actually resolved under.
    # ``version ASC`` makes the last write win.
    latest: dict[str, EntityResolutionContract] = {}
    for row in session.exec(statement).all():
        if row.project_id is None:
            continue
        latest[row.entity_type_name] = row
    return [latest[name] for name in sorted(latest)]


def _require_contract_authority(
    session: Session,
    *,
    branch: ProjectBranch,
    actor_id: uuid.UUID | None,
) -> None:
    """Merging a policy delta demands the authority authoring one demands.

    Authoring a resolution contract requires project role ``admin`` on both
    routes that can write one. Merging a branch requires only ``branch.write``,
    which a builtin editor holds, so promoting a policy delta without this check
    hands an editor a policy write they cannot perform directly.
    """

    # The capability the resolution-contract routes require to AUTHOR one, asked
    # directly instead of narrowing to a role name and comparing it to "admin".
    # Govern grade, so the admitted set is unchanged -- but it keeps answering
    # correctly once a custom role can be granted, where narrowing would report a
    # partial holder as the weaker role or as nobody.
    user = session.get(User, actor_id) if actor_id is not None else None
    authz = (
        None
        if user is None
        else resolve_project_authz(
            session,
            branch.project_id,
            user,
        )
    )
    if authz is None or not authz.can("ontology.identity_resolution.configure"):
        raise ValueError(
            "this branch changes resolution policy, and promoting it onto Main "
            "requires the same authority the resolution-contract routes require "
            "to author one. Ask a project admin to merge."
        )


def _require_unmoved_main_ancestor(
    session: Session,
    contract: EntityResolutionContract,
) -> None:
    """Refuse to replace a Main version the branch never saw.

    The branch's policy is a whole snapshot, not a field-level diff, so
    promoting it onto a Main version authored after the branch was cut reverts
    that Main edit wholesale: a tightened review mode goes back to manual and
    every name rule approved on Main in the meantime is destroyed. That is this
    module's own bug class pointed the other way, so it fails the merge and
    names the versions instead.
    """

    current = main_contract(session, contract)
    current_version = None if current is None else current.version
    if current_version == contract.main_base_version:
        return
    raise ValueError(
        f"resolution policy for {contract.entity_type_name!r} changed on Main after this "
        f"branch edited it (Main is at version "
        f"{'none' if current_version is None else current_version}; this branch was authored "
        f"against {'none' if contract.main_base_version is None else contract.main_base_version}"
        "). Re-apply the branch's policy on top of Main's current version, then merge."
    )


def _validate_promoted_policy(
    session: Session,
    contract: EntityResolutionContract,
) -> None:
    """Run the authoring validators over the values about to land on Main.

    Promotion supersedes directly rather than going through
    ``create_resolution_contract``, so without this nothing re-checks a branch
    row that a later validator rule, or a deployment whose embedder changed,
    would now reject. Failing here names the offending field before Main is
    touched.
    """

    try:
        validate_resolution_contract(
            entity_type_name=contract.entity_type_name,
            hard_identifier_namespaces=list(contract.hard_identifier_namespaces or []),
            weak_identifier_namespaces=list(contract.weak_identifier_namespaces or []),
            strategy=contract.strategy,
            qa_sample_size=contract.qa_sample_size,
            auto_apply_confidence=contract.auto_apply_confidence,
            review_mode=contract.review_mode,
            identifier_role_config=dict(contract.identifier_role_config or {}),
            composite_key_config=dict(contract.composite_key_config or {}),
            activation_gate_config=dict(contract.activation_gate_config or {}),
        )
        validate_blocking_config(_promoted_blocking_config(session, contract))
        validate_property_conflict_rules(list(contract.cannot_link_rules or []))
    except InvalidResolutionContractError as exc:
        raise ValueError(
            f"the branch's resolution policy for {contract.entity_type_name!r} cannot be "
            f"promoted onto Main: {exc}"
        ) from exc


def _promoted_blocking_config(
    session: Session,
    contract: EntityResolutionContract,
) -> dict[str, object]:
    """The blocking config the Main version gets, never the branch row's own.

    Same guarantee the authoring routes give: a candidate-generating contract
    reaches Main carrying this deployment's semantic blocking lane, or it is
    rejected. Computed rather than assigned back onto the branch row, which
    Main scope may not write.
    """

    return ensure_semantic_blocking_lane(
        session,
        project_id=contract.project_id,
        strategy=contract.strategy,
        blocking_config=dict(contract.splink_blocking_config or {}),
    )


__all__ = [
    "branch_resolution_contracts",
    "main_contract",
    "promote_branch_resolution_contract",
]
