"""Resolution-contract authoring for the Ontology Studio control tool.

Moved out of ``control_tool.py`` so the contract surface has room to expose the
fields that actually decide whether a resolution run does anything useful.
Validation is not re-implemented here: ``create_resolution_contract`` is the
same service the admin REST route calls, so an invalid blocking config is
refused with the identical message on both surfaces. The one place the agent
surface is deliberately narrower than the admin route is
:data:`AGENT_SETTABLE_BLOCKING_KEYS`, which keeps embedding endpoint and
credential selection out of agent-authored input.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import col, select

from backend.core.agent.provenance import provenance_marker
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.contract_policy_columns import (
    CONTRACT_DELEGATION_METADATA_KEYS,
)

from .resolution_selection import resolution_selection, source_resolution_guidance
from .shared import (
    _dict_field,
    _list_field,
    _ontology_definition_locator,
    _optional_text,
    _require_text,
)

# The ONLY ``splink_blocking_config`` keys the agent may author. Exactly the
# tuning knobs the control tool's schema documents, and deliberately not the
# keys that decide WHERE entity text is sent and WHICH process-env secret
# travels with it: ``embedding_base_url``, ``embedding_api_key_env``,
# ``embedding_provider``, ``embedding_ann_backend``, and the artifact pin
# ``embedding_artifact_sha256``.
#
# Why the split: the embedder POSTs every entity's rendered text to
# ``embedding_base_url`` with ``os.environ[embedding_api_key_env]`` attached.
# Validation cannot save this pair -- the URL guard only refuses cloud-metadata
# hosts, so any public host passes -- which makes an agent-authored endpoint an
# exfiltration channel reachable by prompt injection. Choosing an endpoint and a
# credential is deployment configuration, so it stays with human operators on
# the admin REST route, which is unchanged. Omitting the field entirely is still
# the normal path: the service then injects the deployment's own embedding_ann
# lane.
# Metadata keys the agent may NOT author, for the same reason the blocking-config
# split exists above: this one decides how customer records get merged.
#
# ``binary_fs_scorer`` switches on the Fellegi-Sunter lane, which merges pairs
# without a categorical adjudicator ever seeing them. Its own contract is that a
# human asserts the entity type has no parent/child facets before it runs -- an
# assertion an agent cannot make, and one that document-driven prompt injection
# must not be able to forge. An agent that could write this key could also widen
# its thresholds, so the whole block is operator-only -- except in "propose"
# mode, where every verdict becomes a review item and nothing is decided.
#
# The signed model-use receipts (M2 encoder and configured M3 scorer) are minted
# by the server from the saving person's own session; an agent never supplies one.
AGENT_FORBIDDEN_METADATA_KEYS = frozenset({"binary_fs_scorer"}) | CONTRACT_DELEGATION_METADATA_KEYS


def _proposes_only(block: object) -> bool:
    from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
        FS_DECISIONS_PROPOSE,
    )

    return isinstance(block, dict) and block.get("decisions") == FS_DECISIONS_PROPOSE


def _agent_metadata_json(metadata: dict) -> dict:
    """Refuse operator-only keys in agent-authored contract metadata."""
    from backend.modules.ontology.identity_resolution.types import (
        InvalidResolutionContractError,
    )

    forbidden = sorted(
        key
        for key in AGENT_FORBIDDEN_METADATA_KEYS & set(metadata)
        if not (key == "binary_fs_scorer" and _proposes_only(metadata[key]))
    )
    if not forbidden:
        return metadata
    raise InvalidResolutionContractError(
        "The agent cannot set contract metadata key(s) "
        + ", ".join(repr(key) for key in forbidden)
        + ". These are operator-only; an administrator sets them on the contract."
    )


AGENT_SETTABLE_BLOCKING_KEYS = frozenset(
    {
        "blocking_rules",
        "embedding_max_distance",
        "embedding_top_k",
        "max_block_size",
        "max_candidate_pairs",
        "embedding_model_version",
        "embedding_reservoir_ceiling",
        "embedding_frontier_k",
        "blocking_shards",
        "allow_sql_only_blocking",
    }
)


def agent_blocking_config(requested: dict[str, Any]) -> dict[str, Any]:
    """The blocking keys an agent edit may persist, refusing every other key.

    Returned as an OVERLAY, not a whole config: the service applies these keys
    on top of the blocking config already in force and leaves the rest alone.
    Two failure modes share that one rule: an agent tuning ``embedding_top_k``
    must not wipe the endpoint an admin configured, and an agent editing one
    tuning knob must not reset the other knobs an operator set in the UI back
    to service defaults. A key is changed only by naming it.
    """

    from backend.modules.ontology.identity_resolution import (
        InvalidResolutionContractError,
    )

    rejected = sorted(key for key in requested if key not in AGENT_SETTABLE_BLOCKING_KEYS)
    if rejected:
        raise InvalidResolutionContractError(
            "splink_blocking_config key(s) "
            + ", ".join(repr(key) for key in rejected)
            + " cannot be set from the agent: embedding endpoint and credential "
            "selection is deployment configuration, not agent-authored. An "
            "operator sets those on the admin resolution-contract API. Settable "
            "here: " + ", ".join(sorted(AGENT_SETTABLE_BLOCKING_KEYS)) + "."
        )
    return dict(requested)


def resolution_contract_payload(row: EntityResolutionContract) -> dict[str, Any]:
    metadata = dict(row.metadata_json or {})
    selection = resolution_selection(row)
    return {
        "contract_id": str(row.id),
        "entity_type": row.entity_type_name,
        "version": row.version,
        "strategy": row.strategy,
        **selection,
        "resolution_model": (
            {
                "model_asset_id": metadata.get("learned_scorer_model_asset_id"),
                "name": metadata.get("learned_scorer_display_name"),
                "served_model_id": metadata.get("learned_scorer_served_model_id"),
                "model_version_id": metadata.get("learned_scorer_model_version_id"),
                "deployment_id": metadata.get("learned_scorer_deployment_id"),
                "model_card_id": metadata.get("learned_scorer_model_card_id"),
                "render_version": metadata.get("learned_scorer_render_version"),
            }
            if selection.get("categorical_scorer") == "pinned_model"
            else None
        ),
        "hard_identifier_namespaces": row.hard_identifier_namespaces,
        "weak_identifier_namespaces": row.weak_identifier_namespaces,
        "identifier_role_config": dict(row.identifier_role_config or {}),
        "composite_key_config": dict(row.composite_key_config or {}),
        "source_definitions": list(metadata.get("source_definition_fragments") or []),
        "activation_gate_config": dict(row.activation_gate_config or {}),
        "auto_apply_confidence": row.auto_apply_confidence,
        "review_mode": row.review_mode,
        "splink_blocking_config": dict(row.splink_blocking_config or {}),
        "cannot_link_rules": list(row.cannot_link_rules or []),
        "survivorship_policy": dict(row.survivorship_policy or {}),
        "application_policy": (row.metadata_json or {}).get("application_policy"),
    }


def list_resolution_contracts(tool: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    from backend.models.knowledge.identity_resolution import RESOLUTION_STRATEGIES
    from backend.modules.ontology.identity_resolution.candidates.merge_policy import (
        AUTO_APPLY_ALL_M3_POLICY,
    )
    from backend.modules.ontology.identity_resolution.profiles import RESOLUTION_PROFILES

    configured_models: list[dict[str, Any]] = []
    configured_model_status = "not_configured"
    with tool._session_factory() as session:
        project = tool._require_admin_write(session)
        rows = session.exec(
            select(EntityResolutionContract)
            .where(
                EntityResolutionContract.project_id == project.id,
                col(EntityResolutionContract.enabled).is_(True),
            )
            .order_by(col(EntityResolutionContract.entity_type_name))
        ).all()
        contracts = [resolution_contract_payload(row) for row in rows]
        from backend.modules.ontology.identity_resolution.scoring_models import (
            list_ready_resolution_models,
        )

        ready = list_ready_resolution_models(session, project_id=project.id)
        configured_models = [
            {
                "id": str(model.model_id),
                "label": model.display_name,
                "served_model_id": model.served_model_id,
                "render_version": model.render_version,
                "is_default": model.is_default,
            }
            for model in ready
        ]
        configured_model_status = "ready" if ready else "not_configured"

    return {
        "contracts": contracts,
        "count": len(contracts),
        "options": {
            "strategies": sorted(RESOLUTION_STRATEGIES),
            "resolution_profiles": [
                {"id": profile.name, "label": profile.display_name}
                for profile in RESOLUTION_PROFILES.values()
            ],
            "profile_selects_scorer": False,
            # Agents may enable the lane only to sort the review queue.
            "binary_fs_agent_configurable": "decisions=propose only",
            "pair_review_options": ["all"],
            "configured_models": configured_models,
            "configured_model_status": configured_model_status,
            "review_modes": ["manual", "llm"],
            "application_policies": [AUTO_APPLY_ALL_M3_POLICY],
            "blocking_rules": [
                "canonical_name_normalized",
                "weak_identifier",
                "embedding_ann",
            ],
        },
        "selection_guidance": source_resolution_guidance(),
        "note": (
            "Choose per source within existing identity policy, permissions and budgets. "
            "Ask only for missing semantic, approval or spending decisions. Profiles are "
            "descriptive: inspect each contract's actual scoring_method and configured "
            "stages. A probabilistic contract needs current entity embeddings; use "
            "reconcile_entity_embeddings before starting. Model discovery and preflight "
            "must confirm availability; an empty model list is not permission to invent "
            "a model, bypass resolution with a transform, or silently incur LLM cost."
        ),
    }


def configure_resolution(tool: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    from backend.modules.ontology.identity_resolution import (
        InvalidResolutionContractError,
    )
    from backend.modules.ontology.identity_resolution.contract_admin import (
        create_resolution_contract,
    )

    entity_type_name = _require_text(tool_input, "entity_type_name", max_length=64)
    # Forward ONLY the keys the caller actually sent. Every argument the service
    # does not receive is carried forward from the contract in force, so an
    # agent tweaking one knob cannot reset review mode, the auto-apply gate, the
    # identifier namespaces, the blocking config or the approved name rules --
    # each of which this call used to destroy by restating a default.
    stated: dict[str, Any] = {}
    if "splink_blocking_config" in tool_input:
        # An overlay, not a replacement: the agent may author only the tuning
        # keys, so the endpoint and credential keys an operator configured have
        # to survive an agent edit.
        stated["splink_blocking_overrides"] = agent_blocking_config(
            _dict_field(tool_input, "splink_blocking_config", {})
        )
    if "cannot_link_rules" in tool_input:
        stated["cannot_link_rules"] = _list_field(tool_input, "cannot_link_rules", [])
    if "survivorship_policy" in tool_input:
        stated["survivorship_policy"] = _dict_field(tool_input, "survivorship_policy", {})
    if "metadata_json" in tool_input:
        stated["metadata_json"] = _agent_metadata_json(_dict_field(tool_input, "metadata_json", {}))
    if "hard_identifier_namespaces" in tool_input:
        stated["hard_identifier_namespaces"] = _list_field(
            tool_input, "hard_identifier_namespaces", []
        )
    if "weak_identifier_namespaces" in tool_input:
        stated["weak_identifier_namespaces"] = _list_field(
            tool_input, "weak_identifier_namespaces", []
        )
    if tool_input.get("auto_apply_confidence") is not None:
        try:
            stated["auto_apply_confidence"] = float(tool_input["auto_apply_confidence"])
        except (TypeError, ValueError):
            return {"error": "auto_apply_confidence must be a number"}
    review_mode = _optional_text(tool_input, "review_mode", max_length=32)
    if review_mode is not None:
        stated["review_mode"] = review_mode
    strategy = _optional_text(tool_input, "strategy", max_length=32)
    if strategy is not None:
        stated["strategy"] = strategy

    with tool._session_factory() as session:
        project = tool._require_admin_write(session)
        workspace = tool._anchor_workspace(session, tool_input)
        from backend.core.middleware.tenant_context import get_tenant_id

        tenant_id = project.tenant_id or get_tenant_id()
        resolution_model_id = _optional_text(tool_input, "resolution_model_id", max_length=64)
        if resolution_model_id is not None:
            import uuid

            from backend.modules.ontology.identity_resolution.scoring_models import (
                list_ready_resolution_models,
                resolution_model_metadata,
            )

            try:
                requested_model_id = uuid.UUID(resolution_model_id)
            except ValueError:
                return {"error": "resolution_model_id must be a Model Asset UUID"}
            ready_models = list_ready_resolution_models(session, project_id=project.id)
            selected_model = next(
                (model for model in ready_models if model.model_id == requested_model_id),
                None,
            )
            if selected_model is None:
                return {
                    "error": (
                        "resolution_model_id is not an approved, released, ready Model "
                        "Asset for this project; call list_resolution_contracts again"
                    )
                }
            stated["metadata_json"] = {
                **dict(stated.get("metadata_json") or {}),
                **resolution_model_metadata(selected_model),
            }
            stated["strategy"] = "probabilistic_auto"
            tool_input = {**tool_input, "resolution_profile": "hybrid_semantic"}
        try:
            row = create_resolution_contract(
                session,
                tenant_id=tenant_id,
                project_id=project.id,
                entity_type_name=entity_type_name,
                resolution_profile=_optional_text(tool_input, "resolution_profile", max_length=64),
                actor_id=tool._user_id,
                **stated,
            )
        except InvalidResolutionContractError as exc:
            return {"error": str(exc)}
        session.flush()
        records = tool._record_workspace_action(
            session,
            workspace,
            action="configure_resolution",
            target_locator=_ontology_definition_locator(
                definition_kind="entity_type",
                definition_id=row.id,
                name=row.entity_type_name,
            ),
        )
        session.commit()
        payload = {
            "action": "configure_resolution",
            **resolution_contract_payload(row),
        }
    return provenance_marker(payload, records=records)


__all__ = [
    "AGENT_SETTABLE_BLOCKING_KEYS",
    "agent_blocking_config",
    "configure_resolution",
    "list_resolution_contracts",
    "resolution_contract_payload",
]
