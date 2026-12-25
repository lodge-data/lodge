"""Entity- and relationship-type actions for the Ontology Studio.

Moved verbatim out of ``control_tool.py``. These write through the ontology
validators (``entity_types`` / ``relationship_types`` services), which is what
makes them safe to share with the surfaces the Operations workspace used to own.
"""

from __future__ import annotations

import uuid
from functools import partial
from typing import Any

from backend.core.agent.provenance import provenance_marker
from backend.core.auth.base import AuthUser
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.entity_types import (
    create_type_definition,
    deprecate_type_definition,
    undeprecate_type_definition,
    update_type_definition,
)
from backend.modules.ontology.foreign_inbound import TypeDependentsError
from backend.modules.ontology.geo import place_type_definition_page
from backend.modules.ontology.overlap import overlapping_relationship_types
from backend.modules.ontology.relationship_types import (
    create_relationship_type,
    deprecate_relationship_type,
    undeprecate_relationship_type,
    update_relationship_type,
)

from .shared import (
    _entity_type_create_kwargs,
    _entity_type_payload,
    _entity_type_update_kwargs,
    _list_field,
    _optional_text,
    _relationship_type_create_kwargs,
    _relationship_type_payload,
    _relationship_type_update_kwargs,
    _require_text,
    _resolve_type_by_id_or_name,
    _uuid,
)


class OntologyDefinitionActionsMixin:
    _session_factory: Any
    _project_id: uuid.UUID
    _user_id: uuid.UUID | None
    _auth_user: AuthUser | None
    _require_admin_write: Any
    _anchor_workspace: Any
    _record_workspace_action: Any
    _record_definition_generation: Any

    def _create_entity_type(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            row = create_type_definition(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                # See ``_entity_type_update_kwargs`` for the other half of this
                # ladder. ``defer_geo_placement`` stays out of both builders:
                # it is a promise to finish the placement, and only this
                # workspace has the action that keeps it.
                defer_geo_placement=tool_input.get("defer_geo_placement") is True,
                created_by=self._user_id,
                **_entity_type_create_kwargs(tool_input),
            )
            records = self._record_definition_generation(
                session,
                workspace,
                action="create_entity_type",
                definition_kind="entity_type",
                definition_id=row.id,
                name=row.name,
            )
            session.commit()
            session.refresh(row)
            return provenance_marker(
                {"action": "create_entity_type", "entity_type": _entity_type_payload(row)},
                records=records,
            )

    def _update_entity_type(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        with self._session_factory() as session:
            self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            row = _resolve_type_by_id_or_name(
                session,
                EntityTypeDefinition,
                project_id=self._project_id,
                type_id=tool_input.get("type_id"),
                name=tool_input.get("name"),
                label="entity_type",
            )
            # ``name`` addresses the row here, it does not write it. Refused
            # rather than ignored, because a rename silently reported as
            # succeeded reads back as the old name and teaches the caller that
            # renaming is broken -- the same trap a dropped field sets.
            #
            # The remedy named here matters as much as the refusal. Renaming a
            # type IS supported, by a migration that backfills records and
            # project schemas in one transaction; deprecate-and-recreate is
            # not the same thing and is not recoverable, because a deprecated
            # name keeps its slot in the unique index forever.
            rename = _optional_text(tool_input, "name", max_length=64)
            if tool_input.get("type_id") and rename and rename != row.name:
                return {
                    "error": (
                        f"update_entity_type cannot rename {row.name!r} to {rename!r}: it "
                        "addresses the type by name rather than writing it. Renaming is a "
                        "migration that also rewrites existing records, and an operator runs "
                        "it from Data Map > Backups & import > Migrate. Do NOT deprecate this "
                        "type and create a replacement instead -- a deprecated name stays "
                        "reserved and cannot be reused."
                    )
                }
            updated = update_type_definition(
                session,
                type_id=row.id,
                # Passed here rather than in the shared kwargs builder: this is
                # the only workspace with place_entity_type_geometry, so it is
                # the only one that can keep the promise deferring makes.
                defer_geo_placement=tool_input.get("defer_geo_placement") is True,
                **_entity_type_update_kwargs(tool_input, row),
            )
            if updated is None:
                return {"error": f"entity type {row.id} not found"}
            records = self._record_definition_generation(
                session,
                workspace,
                action="update_entity_type",
                definition_kind="entity_type",
                definition_id=updated.id,
                name=updated.name,
            )
            session.commit()
            session.refresh(updated)
            return provenance_marker(
                {"action": "update_entity_type", "entity_type": _entity_type_payload(updated)},
                records=records,
            )

    def _place_entity_type_geometry(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Place one bounded slice of a geo-bound type's entities.

        The resumable route onto the map for types above
        ``GEO_INLINE_PLACEMENT_LIMIT``, which the type write refuses. Each call
        commits its own slice, so a stopped agent turn leaves committed progress
        and a cursor rather than a rolled-back hour of work.

        No provenance record is emitted per page: this applies a declaration
        that was already recorded when the binding was written, and a record per
        slice would bury that one real event under hundreds of duplicates.
        """

        with self._session_factory() as session:
            project = self._require_admin_write(session)
            # No _anchor_workspace: placement touches no workspace row and emits
            # no provenance, and this runs once per slice, so resolving one to
            # discard it would be a wasted SELECT on every page.
            row = _resolve_type_by_id_or_name(
                session,
                EntityTypeDefinition,
                project_id=self._project_id,
                type_id=tool_input.get("type_id"),
                name=tool_input.get("name"),
                label="entity_type",
            )
            cursor = tool_input.get("cursor")
            # Shared with the admin API's place-geometry route: the binding
            # lookup, the unbound refusal, and the definition-tenant rule are
            # one behaviour, not one per surface.
            page = place_type_definition_page(
                session,
                row=row,
                project_id=project.id,
                after_id=_uuid(cursor, "cursor") if cursor else None,
            )
            session.commit()
            return {
                "action": "place_entity_type_geometry",
                "entity_type": row.name,
                "processed": page.placed,
                "rows_changed": page.changed,
                "next_cursor": str(page.next_after_id) if page.next_after_id else None,
                "done": page.done,
                "meaning": (
                    "processed counts entities visited, not coordinates resolved; "
                    "inspect the geographic placement report for resolved and failure counts"
                ),
            }

    def _deprecate_entity_type(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        # Other projects' relationship types and mappings that use the type are
        # listed in the refusal until the agent repeats with acknowledge_dependents.
        return self._set_deprecation(
            tool_input,
            model=EntityTypeDefinition,
            label="entity_type",
            action="deprecate_entity_type",
            mutate=partial(
                deprecate_type_definition,
                acknowledge_dependents=tool_input.get("acknowledge_dependents") is True,
            ),
            payload=_entity_type_payload,
        )

    def _undeprecate_entity_type(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        return self._set_deprecation(
            tool_input,
            model=EntityTypeDefinition,
            label="entity_type",
            action="undeprecate_entity_type",
            mutate=undeprecate_type_definition,
            payload=_entity_type_payload,
        )

    def _create_relationship_type(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            kwargs = _relationship_type_create_kwargs(tool_input)
            overlaps = overlapping_relationship_types(
                session,
                project_id=project.id,
                from_entity_type=kwargs["from_entity_type"],
                to_entity_type=kwargs["to_entity_type"],
                exclude_name=kwargs["name"],
                scope="active",
            )
            if overlaps and not bool(tool_input.get("allow_overlap")):
                names = ", ".join(item["name"] for item in overlaps[:5])
                return {
                    "error": (
                        f"Relationship type '{kwargs['name']}' "
                        f"({kwargs['from_entity_type']} -> {kwargs['to_entity_type']}) shares "
                        f"endpoints with {len(overlaps)} existing relationship type(s): {names}. "
                        "Reuse an existing relationship type when it models the same link "
                        "(including cross-project types), or retry with allow_overlap=true "
                        "if a distinct semantic relationship is genuinely required."
                    ),
                    "code": "overlapping_relationship_type",
                    "existing_relationship_types": overlaps,
                }
            row = create_relationship_type(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                created_by=self._user_id,
                **kwargs,
            )
            records = self._record_definition_generation(
                session,
                workspace,
                action="create_relationship_type",
                definition_kind="relationship_type",
                definition_id=row.id,
                name=row.name,
            )
            session.commit()
            session.refresh(row)
            payload: dict[str, Any] = {
                "action": "create_relationship_type",
                "relationship_type": _relationship_type_payload(row),
            }
            if overlaps:
                payload["existing_similar_relationship_types"] = overlaps
            return provenance_marker(payload, records=records)

    def _update_relationship_type(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        with self._session_factory() as session:
            self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            row = _resolve_type_by_id_or_name(
                session,
                RelationshipTypeDefinition,
                project_id=self._project_id,
                type_id=tool_input.get("relationship_type_id"),
                name=tool_input.get("name"),
                label="relationship_type",
            )
            updated = update_relationship_type(
                session,
                type_id=row.id,
                **_relationship_type_update_kwargs(tool_input, row),
            )
            if updated is None:
                return {"error": f"relationship type {row.id} not found"}
            records = self._record_definition_generation(
                session,
                workspace,
                action="update_relationship_type",
                definition_kind="relationship_type",
                definition_id=updated.id,
                name=updated.name,
            )
            session.commit()
            session.refresh(updated)
            return provenance_marker(
                {
                    "action": "update_relationship_type",
                    "relationship_type": _relationship_type_payload(updated),
                },
                records=records,
            )

    def _deprecate_relationship_type(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        return self._set_deprecation(
            tool_input,
            model=RelationshipTypeDefinition,
            label="relationship_type",
            action="deprecate_relationship_type",
            mutate=deprecate_relationship_type,
            payload=_relationship_type_payload,
        )

    def _undeprecate_relationship_type(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        return self._set_deprecation(
            tool_input,
            model=RelationshipTypeDefinition,
            label="relationship_type",
            action="undeprecate_relationship_type",
            mutate=undeprecate_relationship_type,
            payload=_relationship_type_payload,
        )

    def _set_deprecation(
        self,
        tool_input: dict[str, Any],
        *,
        model,
        label: str,
        action: str,
        mutate,
        payload,
    ) -> dict[str, Any]:
        id_field = "type_id" if model is EntityTypeDefinition else "relationship_type_id"
        with self._session_factory() as session:
            self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            row = _resolve_type_by_id_or_name(
                session,
                model,
                project_id=self._project_id,
                type_id=tool_input.get(id_field),
                name=tool_input.get("name"),
                label=label,
            )
            try:
                updated = mutate(session, type_id=row.id)
            except TypeDependentsError as err:
                return {"error": str(err)}
            if updated is None:
                return {"error": f"{label} {row.id} not found"}
            records = self._record_definition_generation(
                session,
                workspace,
                action=action,
                definition_kind=label,
                definition_id=updated.id,
                name=updated.name,
            )
            session.commit()
            session.refresh(updated)
            return provenance_marker(
                {"action": action, label: payload(updated)},
                records=records,
            )

    def _merge_property_values(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        from backend.modules.ontology.property_values.merge import (
            PropertyNotFoundError,
            PropertyValueMergeError,
            merge_property_value_spellings,
        )

        property_name = _require_text(tool_input, "property_name", max_length=128)
        canonical_value = _require_text(tool_input, "canonical_value", max_length=512)
        values = [
            str(value) for value in _list_field(tool_input, "values", []) if str(value).strip()
        ]
        if not values:
            raise ValueError("values must list the spellings to merge")
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            try:
                result = merge_property_value_spellings(
                    session,
                    project=project,
                    property_name=property_name,
                    canonical_value=canonical_value,
                    values=values,
                    actor=self._auth_user,
                )
            except (PropertyNotFoundError, PropertyValueMergeError) as err:
                return {"error": str(err)}
            records = self._record_workspace_action(
                session,
                workspace,
                action="merge_property_values",
                target_locator={"surface": "vocabulary"},
            )
            session.commit()
            return provenance_marker(
                {
                    "action": "merge_property_values",
                    "property_name": property_name,
                    "canonical_value": canonical_value,
                    "aliases_learned": result.aliases_learned,
                    "entities_resynced": result.entities_resynced,
                    "relationships_resynced": result.relationships_resynced,
                },
                records=records,
            )

    # ------------------------------------------------------------------
    # Run actions (mirror the admin route semantics)
