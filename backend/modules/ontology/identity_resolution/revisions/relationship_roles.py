"""The typed relationship roles an entity holds, as one SQL fragment.

Survivor ranking penalizes a candidate whose type cannot fill a role the
cluster already holds (see ``survivor_ranking``). The component path reads the
roles for a list of entities and the disjoint-pair fast path reads them for
the entities of its pairs. Both build the scan from here, so a change to which
relationships count changes both.
"""

from __future__ import annotations

from backend.modules.ontology.identity_resolution.type_scope import WILDCARD_ENTITY_TYPE

#: Only accepted relationships count as roles.
ACCEPTED_RELATIONSHIP_REVIEW_STATUS = "accepted"


def requirement_rows_sql(entity_filter: str) -> str:
    """SQL selecting ``(entity_id, required_type)``, one row per role held.

    ``entity_filter`` is a predicate on the relationship endpoint, with
    ``{column}`` standing for ``relationship.from_entity_id`` or
    ``relationship.to_entity_id``. The statement binds ``:project_id`` and
    ``:tenant_id``. A relationship contributes a role at each endpoint whose
    type definition names a concrete type.
    """

    return "\nUNION ALL\n".join(
        f"""
        SELECT relationship.{side}_entity_id AS entity_id,
               definition.{side}_entity_type AS required_type
        FROM entity_relationships relationship
        JOIN relationship_type_definitions definition
          ON definition.project_id = relationship.project_id
         AND definition.name = relationship.relationship_type
         AND definition.deprecated_at IS NULL
         AND ((:tenant_id IS NULL AND definition.tenant_id IS NULL)
              OR definition.tenant_id = :tenant_id)
        WHERE relationship.project_id = :project_id
          AND relationship.review_status = '{ACCEPTED_RELATIONSHIP_REVIEW_STATUS}'
          AND ((:tenant_id IS NULL AND relationship.tenant_id IS NULL)
               OR relationship.tenant_id = :tenant_id)
          AND {entity_filter.format(column=f"relationship.{side}_entity_id")}
          AND definition.{side}_entity_type != '{WILDCARD_ENTITY_TYPE}'
        """
        for side in ("from", "to")
    )


__all__ = ["ACCEPTED_RELATIONSHIP_REVIEW_STATUS", "requirement_rows_sql"]
