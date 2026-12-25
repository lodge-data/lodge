"""The one definition of ``network_graph_projection_edges.evidence_class``.

On a defense-industrial-base map an LLM's guess at a supply link and a link
with a contract row behind it must not look the same, so the projection carries
the distinction as a column and the renderer draws the two differently. That is
only worth anything if every writer of the column agrees on the rule, which is
why the rule lives here and nowhere else.

The rule: an edge is MODEL-INFERRED (0) iff the inferred relationship proposer
stamped it AND nothing else corroborates it. Everything else is SOURCE-BACKED
(1). The distinction is model inference vs everything traceable, not document
vs human: a tabular join-derived link and a named operator's manual assertion
are both 1, because in each case there is a cell or a review record you can go
look at.

Two consumers interpolate this SQL and they must classify identically:

  - ``sql/stages.py`` evaluates it once per relationship while building the
    relationship stage table, which is the only point in the materializer where
    ``entity_relationships.properties`` is still in scope. The projection edge
    insert reads the stage table, which otherwise carries no properties column,
    so evaluating the predicate any later would mean joining back to
    ``entity_relationships`` from a set that has already been canonicalised
    through revision memberships -- a different row source, which is exactly
    how a backfill and a fresh materialization end up disagreeing.
  - migration ``0406_geo_projection_space.py`` backfills existing rows. It
    imports ``MODEL_INFERRED_PREDICATE_SQL`` from here, function-locally at
    backfill time, so there is no second copy of the rule to keep in step.

Both bind ``:project_id`` and ``:tenant_id`` and both alias
``entity_relationships`` as ``rel``.

The RULE lives here and nowhere else; the ENCODING (which integer means which)
is stated here as ``EVIDENCE_CLASS_MODEL_INFERRED`` /
``EVIDENCE_CLASS_SOURCE_BACKED`` and interpolated into the SQL below, so the two
cannot drift apart. Two places outside this module restate the same two values
and neither can import them: migration ``0406`` is frozen at the schema it
wrote, and the browser reads the packed array through its own pair in
``frontend/src/modules/network-analysis/network-binary-format.ts``. The binary
packers normalise the column to 0/1 on the way into a ``uint8`` array
(``binary/packing.py``, ``binary/builders_full.py``,
``binary/builders_overview.py``); that is a coercion of the column's own two
values, not a second classification.

The projector ids the predicate names are the registered constants, not
literals: ``graph_fact_review`` and ``inferred_relationship_proposer`` are what
the projectors register themselves as, and a spelling that drifts from the
registry silently reclassifies every accepted model inference as source-backed.
"""

from __future__ import annotations

from backend.modules.ontology.graph_facts.projectors import GRAPH_FACT_REVIEW_PROJECTOR_ID
from backend.modules.ontology.inferred_relationships.contracts import (
    INFERRED_RELATIONSHIP_PROJECTOR_KEY,
)

# The two values the column holds. Named here and interpolated into the SQL
# below rather than written as bare literals, so the encoding and the rule move
# together: this is the only place in the backend that decides which integer
# means which, and the frontend's copy in ``network-binary-format.ts`` mirrors
# these across the wire boundary.
EVIDENCE_CLASS_MODEL_INFERRED = 0
EVIDENCE_CLASS_SOURCE_BACKED = 1

# The corroboration probe is an anti-EXISTS with an explicit exclusion list,
# and each exclusion is load-bearing:
#
#   - ``_inferred``: ``upsert_inferred_proposal`` stamps ``properties._inferred``
#     unconditionally, the accept path copies proposal properties onto the edge,
#     and edge property merges are additive -- so this is a durable, join-free,
#     edge-level marker of "a model proposed this", and it is the only path by
#     which a model guess becomes an edge.
#   - The anti-EXISTS is the UPGRADE clause. Because the marker is never
#     stripped, an edge that a document or a datatable cell later corroborates
#     would stay flagged forever without it.
#   - ``graph_fact_review`` is excluded from corroboration deliberately: a human
#     ACCEPTING an inferred proposal is the normal inference path and must not
#     launder the inference into evidence.
#   - The proposer's own projector id is excluded for the same reason, and it is
#     the term that matters most: ``accept_relationship_fact`` computes
#     ``projector_id = proposal.projector_id or <review/manual>``, and the
#     proposal always carries ``inferred_relationship_proposer:<type_id>``, so
#     without this term every accepted model inference would read as
#     source-backed. ``strpos(...) <> 1`` rather than ``NOT LIKE`` because a
#     literal ``%`` in a parameterized statement is a driver escaping trap.
#   - ``manual_graph_fact_assertion`` DOES corroborate: it is attributable to a
#     named human with a review record.
#
# The marker test is ``->`` rather than ``jsonb_exists``, and that is a
# performance decision with a semantic argument behind it.
# ``entity_relationships.properties`` is physically ``json`` (created that way
# by 0008 and never migrated), even though the model declares ``JSONB``. There
# is no implicit json -> jsonb cast, so ``jsonb_exists`` needed an explicit
# ``::jsonb``, and that cast fully parses and re-serialises every relationship's
# properties document on every materialization just to test one key.
# ``json -> text`` is defined on the physical type, needs no cast, and stops at
# the key it is looking for.
#
# The two agree on every document this column holds. For a JSON object, ``->``
# returns SQL NULL exactly when the key is absent, and a present key with a
# JSON ``null`` value returns the JSON null -- which is NOT SQL NULL, so
# ``IS NOT NULL`` is true, matching ``jsonb_exists``. They differ only for a
# properties value that is not an object: on an ARRAY ``jsonb_exists`` is a
# membership test over the elements, so it would answer true for the array
# ``["_inferred"]``. That is not a document this column carries (the writers
# all build objects) and the array reading was never the intent -- the rule
# above is "the proposer stamped a key on this edge", not "the properties
# mention the word".
#
# Because migration 0406's backfill imports this same constant, both consumers
# move together and no backfilled row can disagree with a fresh one.
#
# No branch term. Contributions are branch-scoped but a branch projection sees
# Main's relationships through the branch overlay, so scoping the corroboration
# search to the exact branch would demote every corroborated Main edge to
# "inferred" inside a branch. Any corroboration anywhere in the project counts;
# the conservative direction for this column is towards 1.
MODEL_INFERRED_PREDICATE_SQL = f"""
    (rel.properties -> '_inferred') IS NOT NULL
    AND NOT EXISTS (
        SELECT 1
          FROM ontology_relationship_contributions c
         WHERE c.relationship_id = rel.id
           AND c.project_id = :project_id
           AND c.tenant_id IS NOT DISTINCT FROM :tenant_id
           AND c.status = 'active'
           AND c.polarity = 'asserted'
           AND c.projector_id IS NOT NULL
           AND c.projector_id <> '{GRAPH_FACT_REVIEW_PROJECTOR_ID}'
           AND strpos(c.projector_id, '{INFERRED_RELATIONSHIP_PROJECTOR_KEY}:') <> 1
    )
    AND NOT EXISTS (
        SELECT 1
          FROM tabular_relationship_assertions compact
          JOIN entity_tabular_contributions source_row
            ON source_row.id = compact.entity_tabular_contribution_id
         WHERE compact.relationship_id = rel.id
           AND source_row.project_id = :project_id
           AND source_row.tenant_id IS NOT DISTINCT FROM :tenant_id
    )
"""

# The classified value, ready to select into a ``smallint`` column. Cast
# explicitly so the staging temp table's column type matches the projection
# edge column and no implicit widening happens on insert.
EVIDENCE_CLASS_SQL = f"""
    CASE WHEN {MODEL_INFERRED_PREDICATE_SQL}
         THEN {EVIDENCE_CLASS_MODEL_INFERRED}
         ELSE {EVIDENCE_CLASS_SOURCE_BACKED}
    END
"""

__all__ = [
    "EVIDENCE_CLASS_MODEL_INFERRED",
    "EVIDENCE_CLASS_SOURCE_BACKED",
    "EVIDENCE_CLASS_SQL",
    "MODEL_INFERRED_PREDICATE_SQL",
]
