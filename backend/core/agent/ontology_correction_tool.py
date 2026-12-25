"""Agent tool for precise, governed corrections to existing ontology records."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.agent import ontology_relationship_merge
from backend.core.agent.agent_disclosure import agent_hidden_ids, agent_withheld_fields
from backend.core.agent.contracts import Tool
from backend.core.agent.ontology_correction_contract import (
    correction_preview,
    correction_schema,
)
from backend.core.agent.ontology_correction_profiles import (
    check_profile_patches,
    parse_profile_patches,
)
from backend.core.agent.ontology_correction_temporal import (
    ensure_main_observation_deletions,
    parse_observation_corrections,
    parse_observation_deletions,
    parse_relationship_corrections,
    resolve_and_delete_observation_corrections,
    resolve_observation_corrections,
    resolve_relationship_corrections,
    write_observation_corrections,
)
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.agent.provenance import provenance_marker, record_agent_action

_MAX_CORRECTIONS_PER_CALL = 400


def _uuid(value: Any, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a UUID") from exc


def _evidence(item: dict[str, Any], field: str) -> str:
    value = str(item.get("evidence") or "").strip()
    if not value:
        raise ValueError(f"{field}.evidence is required")
    if len(value) > 4000:
        raise ValueError(f"{field}.evidence must not exceed 4000 characters")
    return value


class CorrectOntologyRecordsTool(Tool):
    """Apply explicit ID-based graph corrections through reviewed boundaries."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
        auth_user: Any | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "correct_ontology_records"

    def is_read_only(self) -> bool:
        return False

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "ontology_write"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return correction_preview(tool_input)

    def search_hint(self) -> str | None:
        return "correct merge patch relate existing ontology entities by id"

    def schema(self) -> dict[str, Any]:
        return correction_schema(self.name())

    async def execute(self, tool_input: dict[str, Any]) -> Any:
        try:
            return await asyncio.to_thread(self._run, tool_input)
        except Exception as exc:  # noqa: BLE001 - tool errors are operator-facing
            return {"ok": False, "error": str(exc)}

    def _run(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        from backend.core.agent.ontology_correction_branch import (
            prepare_writable_entities,
        )
        from backend.core.policies.compliance_gates import (
            ProjectPolicyOperation,
            verify_project_export_controls,
            verify_project_irb_active,
        )
        from backend.models.knowledge.entities import Entity
        from backend.models.projects.projects import get_project_tenant_id
        from backend.modules.asset_graph.assets.network_graph_projection import (
            refresh_network_projection_after_write,
        )
        from backend.modules.assets import AssetKind
        from backend.modules.ontology.graph_facts.crud import upsert_graph_fact_proposal
        from backend.modules.ontology.graph_facts.decisions import (
            accept_graph_fact_proposal,
        )
        from backend.modules.ontology.projection.contract import REVIEW_STATUS_PROPOSED
        from backend.modules.ontology.resolution.decision_activation import (
            apply_accepted_decisions,
        )
        from backend.modules.ontology.resolution.decision_merge import accept_decision
        from backend.modules.ontology.resolution.decision_proposals import (
            record_manual_merge_decision,
        )

        groups = [
            _as_list(tool_input.get(name))
            for name in (
                "profile_patches",
                "relationship_upserts",
                "entity_merges",
                "relationship_merges",
                "time_series_observations",
                "observation_deletions",
            )
        ]
        (
            profile_patches,
            relationship_upserts,
            entity_merges,
            relationship_merges,
            time_series_observations,
            observation_deletions,
        ) = groups
        if not all(isinstance(group, list) for group in groups):
            raise ValueError("correction groups must be arrays")
        correction_count = sum(len(group) for group in groups)
        if correction_count < 1:
            raise ValueError("at least one correction is required")
        if correction_count > _MAX_CORRECTIONS_PER_CALL:
            raise ValueError(
                f"too many corrections in one call (max {_MAX_CORRECTIONS_PER_CALL}); "
                "split the proven corrections into batches"
            )

        with self._session_factory() as session:
            if self._auth_user is None:
                raise ValueError("ontology corrections require an authenticated user")
            actor_id = _uuid(self._auth_user.user_id, "authenticated user id")
            if self._user_id != actor_id:
                raise ValueError("ontology correction actor does not match authenticated user")
            # Use the same write capability as the human ontology editor.
            require_project_capabilities(
                session,
                self._project_id,
                self._auth_user,
                "ontology.data.write",
                action="correct ontology data",
            )
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            verify_project_export_controls(
                session,
                self._project_id,
                self._auth_user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            tenant_id = get_project_tenant_id(session, self._project_id)

            # Validate before writing, then resolve every entity in one query.
            relationship_specs = parse_relationship_corrections(
                relationship_upserts,
                parse_uuid=_uuid,
                parse_evidence=_evidence,
            )
            observation_specs = parse_observation_corrections(
                time_series_observations,
                parse_uuid=_uuid,
                parse_evidence=_evidence,
            )
            observation_deletion_specs = parse_observation_deletions(
                observation_deletions,
                parse_uuid=_uuid,
                parse_evidence=_evidence,
            )
            ensure_main_observation_deletions(observation_deletion_specs)
            merge_specs: list[tuple[uuid.UUID, uuid.UUID, str]] = []
            profile_specs, profile_corrections = parse_profile_patches(
                profile_patches, parse_uuid=_uuid, parse_evidence=_evidence
            )
            entity_ids: set[uuid.UUID] = {spec[0] for spec in profile_specs}
            for spec in relationship_specs:
                entity_ids.update((spec.source_id, spec.target_id))
            entity_ids.update(spec.entity_id for spec in observation_specs)
            entity_ids.update(spec.entity_id for spec in observation_deletion_specs)
            for index, item in enumerate(entity_merges):
                if not isinstance(item, dict):
                    raise ValueError(f"entity_merges[{index}] must be an object")
                keeper_id = _uuid(
                    item.get("keeper_entity_id"),
                    f"entity_merges[{index}].keeper_entity_id",
                )
                victim_id = _uuid(
                    item.get("victim_entity_id"),
                    f"entity_merges[{index}].victim_entity_id",
                )
                if keeper_id == victim_id:
                    raise ValueError("entity merge requires two different entities")
                evidence = _evidence(item, f"entity_merges[{index}]")
                merge_specs.append((keeper_id, victim_id, evidence))
                entity_ids.update((keeper_id, victim_id))
            relationship_merge_specs, relationship_ids = (
                ontology_relationship_merge.parse_relationship_merge_specs(
                    relationship_merges,
                    parse_uuid=_uuid,
                    parse_evidence=_evidence,
                )
            )

            statement = (
                select(Entity)
                .where(col(Entity.id).in_(entity_ids))
                .where(col(Entity.project_id) == self._project_id)
                .where(col(Entity.archived_at).is_(None))
            )
            statement = (
                statement.where(col(Entity.tenant_id).is_(None))
                if tenant_id is None
                else statement.where(col(Entity.tenant_id) == tenant_id)
            )
            entities = {entity.id: entity for entity in session.scalars(statement).all()}
            # An entity withheld from agents is corrected as if it did not exist.
            for withheld_id in agent_hidden_ids(
                session, self._project_id, AssetKind.ENTITY, list(entities)
            ):
                entities.pop(withheld_id)
            withheld_fields = agent_withheld_fields(
                session, self._project_id, AssetKind.ENTITY, list(entities)
            )

            def resolved(entity_id: uuid.UUID, field: str) -> Entity:
                entity = entities.get(entity_id)
                if entity is None:
                    raise ValueError(f"{field} does not identify a live entity in this project")
                return entity

            resolved_profiles = [
                (resolved(entity_id, "profile entity_id"), property_name, value, evidence)
                for entity_id, property_name, value, evidence in profile_specs
            ]
            for entity, property_name, _, _ in resolved_profiles:
                if property_name in withheld_fields.get(entity.id, frozenset()):
                    raise ValueError(
                        f"profile property {property_name!r} cannot be corrected by an agent"
                    )
            resolved_profiles = check_profile_patches(
                session,
                resolved_profiles,
                project_id=self._project_id,
                tenant_id=tenant_id,
                corrections=profile_corrections,
            )
            resolved_relationships, relationship_temporal = resolve_relationship_corrections(
                relationship_specs, resolve=resolved
            )
            resolved_observations = resolve_observation_corrections(
                session,
                observation_specs,
                resolve=resolved,
            )
            resolved_merges: list[tuple[Entity, Entity, str]] = []
            for keeper_id, victim_id, evidence in merge_specs:
                keeper = resolved(keeper_id, "merge keeper_entity_id")
                victim = resolved(victim_id, "merge victim_entity_id")
                if keeper.entity_type != victim.entity_type:
                    raise ValueError("entity merge endpoints must have the same entity type")
                resolved_merges.append((keeper, victim, evidence))
            resolved_relationship_merges = ontology_relationship_merge.resolve_relationship_merges(
                session,
                project_id=self._project_id,
                tenant_id=tenant_id,
                specs=relationship_merge_specs,
                relationship_ids=relationship_ids,
            )

            # Fork inherited Main endpoints before mutation in a project branch.
            resolved_profiles, resolved_relationships, resolved_merges = prepare_writable_entities(
                session,
                resolved_profiles,
                resolved_relationships,
                resolved_merges,
            )
            patched: list[dict[str, str]] = []
            relationships: list[dict[str, str]] = []
            merged: list[dict[str, str]] = []
            merged_relationships: list[dict[str, str]] = []
            provenance_targets: set[uuid.UUID] = set()

            def accept_proposal(proposal: Any, evidence: str) -> Any:
                if proposal.status != REVIEW_STATUS_PROPOSED:
                    return proposal
                return accept_graph_fact_proposal(
                    session,
                    proposal.id,
                    tenant_id=tenant_id,
                    project_id=self._project_id,
                    actor_id=actor_id,
                    note=evidence,
                )

            for entity, property_name, value, evidence in resolved_profiles:
                proposal = upsert_graph_fact_proposal(
                    session,
                    tenant_id=tenant_id,
                    project_id=self._project_id,
                    fact_kind="profile_fact",
                    title=f"Agent correction to {entity.canonical_name}",
                    rationale=evidence,
                    evidence_summary=evidence,
                    target_entity_id=entity.id,
                    property_name=property_name,
                    proposed_value=value,
                    proposed_by=actor_id,
                    protected=True,
                ).proposal
                accepted = accept_proposal(proposal, evidence)
                patched.append(
                    {
                        "entity_id": str(entity.id),
                        "property_name": property_name,
                        "proposal_id": str(accepted.id),
                    }
                )
                provenance_targets.add(entity.id)

            for (
                (source, target, relationship_type, properties, evidence),
                (
                    relationship_valid_from,
                    relationship_valid_to,
                    distinct_valid_from,
                ),
            ) in zip(resolved_relationships, relationship_temporal, strict=True):
                proposal = upsert_graph_fact_proposal(
                    session,
                    tenant_id=tenant_id,
                    project_id=self._project_id,
                    fact_kind="relationship",
                    title=(
                        f"Agent correction: {source.canonical_name} "
                        f"{relationship_type} {target.canonical_name}"
                    ),
                    rationale=evidence,
                    evidence_summary=evidence,
                    proposed_payload={
                        "properties": properties,
                        "valid_from": relationship_valid_from,
                        "valid_to": relationship_valid_to,
                        "distinct_valid_from": distinct_valid_from,
                    },
                    from_entity_id=source.id,
                    to_entity_id=target.id,
                    relationship_type=relationship_type,
                    proposed_by=actor_id,
                    protected=True,
                ).proposal
                accepted = accept_proposal(proposal, evidence)
                relationships.append(
                    {
                        "from_entity_id": str(source.id),
                        "to_entity_id": str(target.id),
                        "relationship_type": relationship_type,
                        "proposal_id": str(accepted.id),
                        "relationship_id": (
                            str(accepted.relationship_id)
                            if accepted.relationship_id is not None
                            else ""
                        ),
                    }
                )
                provenance_targets.update((source.id, target.id))

            observations_written, observation_targets = write_observation_corrections(
                session,
                resolved_observations,
                actor_id=actor_id,
            )
            provenance_targets.update(observation_targets)
            (
                observations_deleted,
                observation_deletion_targets,
                deletion_audit,
            ) = resolve_and_delete_observation_corrections(
                session,
                observation_deletion_specs,
                resolve=resolved,
                project_id=self._project_id,
                tenant_id=tenant_id,
                actor_id=actor_id,
            )
            provenance_targets.update(observation_deletion_targets)

            for keeper, victim, evidence in resolved_merges:
                decision = record_manual_merge_decision(
                    session,
                    project_id=self._project_id,
                    tenant_id=tenant_id,
                    duplicate_entity=victim,
                    keeper_entity=keeper,
                    note=evidence,
                )
                result = accept_decision(
                    session,
                    decision_id=decision.id,
                    tenant_id=tenant_id,
                    keeper_entity_id=keeper.id,
                    actor_id=actor_id,
                    note=evidence,
                )
                merged.append(
                    {
                        "keeper_entity_id": str(result.keeper.id),
                        "retired_entity_id": str(result.retired_entity_id),
                        "decision_id": str(result.decision.id),
                        "merge_history_id": str(result.merge_history.id),
                    }
                )
                provenance_targets.add(keeper.id)
            if merged:
                apply_accepted_decisions(
                    session,
                    tenant_id=tenant_id,
                    project_id=self._project_id,
                    decision_ids=[uuid.UUID(item["decision_id"]) for item in merged],
                    actor_id=actor_id,
                    label=f"Agent correction merges ({len(merged)} decisions)",
                )

            for relationship_keeper, relationship_victim, evidence in resolved_relationship_merges:
                merged_relationships.append(
                    ontology_relationship_merge.merge_duplicate_relationship(
                        session,
                        keeper=relationship_keeper,
                        victim=relationship_victim,
                        evidence=evidence,
                    )
                )
                provenance_targets.add(relationship_keeper.from_entity_id)
                provenance_targets.add(relationship_keeper.to_entity_id)

            provenance_records = 0
            for target_id in sorted(provenance_targets, key=str):
                if record_agent_action(
                    session,
                    context=self._invocation_context,
                    target_kind=AssetKind.ENTITY,
                    target_id=target_id,
                    action=self.name(),
                    tenant_id=tenant_id,
                    user_id=actor_id,
                    extra={
                        "correction_count": correction_count,
                        "observation_deletions": deletion_audit,
                    },
                ):
                    provenance_records += 1

            refresh_error = refresh_network_projection_after_write(
                session,
                project_id=self._project_id,
                source=self.name(),
            )
            session.commit()

        response = {
            "ok": True,
            "profile_patches": patched,
            "relationship_upserts": relationships,
            "entity_merges": merged,
            "relationship_merges": merged_relationships,
            "time_series_observations": observations_written,
            "observation_deletions": observations_deleted,
            "corrections_applied": correction_count,
        }
        if refresh_error is not None:
            response["warnings"] = [refresh_error]
        return provenance_marker(
            response,
            records=provenance_records or correction_count,
        )


__all__ = ["CorrectOntologyRecordsTool"]


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else []
