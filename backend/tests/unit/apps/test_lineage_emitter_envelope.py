"""Tests for the lineage emitter envelope + locator.

Covers the schema-foundation PR:

- ``record_edge`` accepts the new ``emitter`` + ``locator`` kwargs
  while requiring callers to provide tenant scope.
- The emitter envelope's column fields land in the promoted
  ``asset_edges`` columns; its metadata-side fields merge into
  ``edge_metadata`` under reserved keys.
- ``EmitterEnvelope.extra`` overrides auto-merged keys so callers
  retain final-say semantics.
- The ``asset_edge_type_definitions`` registry and the
  ``asset_edge_corrections`` audit table accept their canonical
  shapes.

Edge-type validation against the registry is deferred (lands once
the citation vocabulary is seeded), so this module does not test
rejection of unknown edge types — that test belongs with the
validation enforcement work.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.edge_corrections import AssetEdgeCorrection
from backend.models.assets.edge_type_definitions import (
    CATEGORY_CITATION,
    CATEGORY_SYSTEM,
    AssetEdgeTypeDefinition,
)
from backend.models.assets.edges import (
    EMITTER_KIND_AGENT,
    EMITTER_KIND_SYSTEM,
    EMITTER_KIND_USER_DIRECT,
    EmitterEnvelope,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import (
    EMITTER_METADATA_KEY_RUN_ID,
    EMITTER_METADATA_KEY_TOOL_NAME,
    EMITTER_METADATA_KEY_TURN_INDEX,
    record_edge,
)
from backend.modules.provenance import PROVENANCE_ENVELOPE_KEY


def _edge_kwargs(
    db_session: Session, admin_user: User, *, tenant_id: uuid.UUID | None = None
) -> dict:
    """Minimal kwargs for a valid record_edge call."""
    tenant_id = tenant_id or uuid.uuid4()
    project = Project(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        name=f"lineage-edge-{uuid.uuid4()}",
        owner_id=admin_user.id,
    )
    upstream = DataTable(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project.id,
        display_name="upstream",
        pg_table_name=f"lineage_up_{uuid.uuid4().hex}",
    )
    downstream = DataTable(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project.id,
        display_name="downstream",
        pg_table_name=f"lineage_down_{uuid.uuid4().hex}",
    )
    db_session.add(project)
    db_session.add(upstream)
    db_session.add(downstream)
    db_session.flush()
    return dict(
        upstream_kind=AssetKind.DATATABLE,
        upstream_id=upstream.id,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=downstream.id,
        edge_type="derived_from",
        tenant_id=tenant_id,
    )


# ----------------------------------------------------------------------
# record_edge defaults with explicit tenant scope
# ----------------------------------------------------------------------


class TestRecordEdgeBackwardCompat:
    """Calling ``record_edge`` without emitter/locator uses system defaults."""

    def test_omitting_emitter_defaults_to_system_kind(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        edge = record_edge(db_session, **_edge_kwargs(db_session, admin_user))

        assert edge.emitter_kind == EMITTER_KIND_SYSTEM
        assert edge.model_id is None
        assert edge.conversation_id is None
        assert edge.locator is None

    def test_created_by_param_still_populates_user_id_column(
        self, db_session: Session, admin_user: User
    ) -> None:
        edge = record_edge(
            db_session, created_by=admin_user.id, **_edge_kwargs(db_session, admin_user)
        )

        assert edge.created_by == admin_user.id

    def test_edge_metadata_passthrough_when_no_emitter(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        edge = record_edge(
            db_session,
            edge_metadata={"transform_id": "abc"},
            **_edge_kwargs(db_session, admin_user),
        )

        assert edge.edge_metadata is not None
        assert edge.edge_metadata["transform_id"] == "abc"
        assert edge.edge_metadata[PROVENANCE_ENVELOPE_KEY]["emitter"] == {
            "kind": EMITTER_KIND_SYSTEM
        }


# ----------------------------------------------------------------------
# Emitter envelope: column fields
# ----------------------------------------------------------------------


class TestEmitterEnvelopeColumns:
    """Promoted column fields on the envelope land in their columns."""

    def test_agent_emitter_populates_all_promoted_columns(
        self, db_session: Session, admin_user: User
    ) -> None:
        convo_id = uuid.uuid4()

        edge = record_edge(
            db_session,
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_AGENT,
                user_id=admin_user.id,
                model_id="claude-opus-4-7",
                conversation_id=convo_id,
            ),
            **_edge_kwargs(db_session, admin_user),
        )

        assert edge.emitter_kind == EMITTER_KIND_AGENT
        assert edge.created_by == admin_user.id
        assert edge.model_id == "claude-opus-4-7"
        assert edge.conversation_id == convo_id

    def test_user_direct_emitter_with_only_user_id(
        self, db_session: Session, admin_user: User
    ) -> None:
        edge = record_edge(
            db_session,
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_USER_DIRECT,
                user_id=admin_user.id,
            ),
            **_edge_kwargs(db_session, admin_user),
        )

        assert edge.emitter_kind == EMITTER_KIND_USER_DIRECT
        assert edge.created_by == admin_user.id
        assert edge.model_id is None
        assert edge.conversation_id is None

    def test_emitter_user_id_wins_over_created_by_param(
        self, db_session: Session, admin_user: User, normal_user: User
    ) -> None:
        """When both are passed, the envelope's value takes precedence.

        Reason: new callers may pass the envelope rich while a stale
        wrapper still forwards a stale ``created_by``. The envelope is
        the authoritative source.
        """
        edge = record_edge(
            db_session,
            created_by=normal_user.id,
            emitter=EmitterEnvelope(user_id=admin_user.id),
            **_edge_kwargs(db_session, admin_user),
        )

        assert edge.created_by == admin_user.id


# ----------------------------------------------------------------------
# Emitter envelope: metadata-side fields
# ----------------------------------------------------------------------


class TestEmitterEnvelopeMetadata:
    """Drill-down fields on the envelope merge into ``edge_metadata``."""

    def test_tool_name_merged_under_reserved_key(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        edge = record_edge(
            db_session,
            emitter=EmitterEnvelope(tool_name="entity_extract_v2"),
            **_edge_kwargs(db_session, admin_user),
        )

        assert edge.edge_metadata is not None
        assert edge.edge_metadata[EMITTER_METADATA_KEY_TOOL_NAME] == "entity_extract_v2"

    def test_turn_index_merged_under_reserved_key(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        edge = record_edge(
            db_session,
            emitter=EmitterEnvelope(turn_index=42),
            **_edge_kwargs(db_session, admin_user),
        )

        assert edge.edge_metadata is not None
        assert edge.edge_metadata[EMITTER_METADATA_KEY_TURN_INDEX] == 42

    def project_branch_id_serialized_as_string(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        """``run_id`` is a UUID on the dataclass but stored as a string
        in JSONB so it round-trips through asyncpg/psycopg without
        custom adapters."""
        run_id = uuid.uuid4()

        edge = record_edge(
            db_session,
            emitter=EmitterEnvelope(run_id=run_id),
            **_edge_kwargs(db_session, admin_user),
        )

        assert edge.edge_metadata is not None
        assert edge.edge_metadata[EMITTER_METADATA_KEY_RUN_ID] == str(run_id)

    def test_extra_overrides_auto_merged_keys(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        """``extra`` is the caller's escape hatch — it wins over any
        auto-merged emitter key so callers retain final-say semantics.
        """
        edge = record_edge(
            db_session,
            emitter=EmitterEnvelope(
                tool_name="auto-merged-name",
                extra={EMITTER_METADATA_KEY_TOOL_NAME: "caller-override"},
            ),
            **_edge_kwargs(db_session, admin_user),
        )

        assert edge.edge_metadata is not None
        assert edge.edge_metadata[EMITTER_METADATA_KEY_TOOL_NAME] == "caller-override"

    def test_caller_metadata_preserved_alongside_envelope_metadata(
        self, db_session: Session, admin_user: User
    ) -> None:
        edge = record_edge(
            db_session,
            edge_metadata={"transform_id": "abc"},
            emitter=EmitterEnvelope(tool_name="agent_extract"),
            **_edge_kwargs(db_session, admin_user),
        )

        assert edge.edge_metadata is not None
        assert edge.edge_metadata["transform_id"] == "abc"
        assert edge.edge_metadata[EMITTER_METADATA_KEY_TOOL_NAME] == "agent_extract"

    def test_caller_edge_metadata_not_mutated(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        """``record_edge`` must not mutate the caller's metadata dict —
        callers may reuse the same reference across emissions."""
        caller_metadata = {"transform_id": "abc"}

        record_edge(
            db_session,
            edge_metadata=caller_metadata,
            emitter=EmitterEnvelope(tool_name="agent_extract"),
            **_edge_kwargs(db_session, admin_user),
        )

        # Caller's original dict should be untouched.
        assert caller_metadata == {"transform_id": "abc"}


# ----------------------------------------------------------------------
# Locator
# ----------------------------------------------------------------------


class TestLocator:
    """Locator is a free-form JSONB payload — shape is per-kind and
    validated at the producer, not at the schema layer."""

    def test_locator_stored_verbatim(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        locator = {"row_ids": [1, 2, 3]}

        edge = record_edge(db_session, locator=locator, **_edge_kwargs(db_session, admin_user))

        assert edge.locator == locator

    def test_locator_with_nested_structure(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        locator = {"layer_id": "buildings", "feature_id": "f-42"}

        edge = record_edge(db_session, locator=locator, **_edge_kwargs(db_session, admin_user))

        assert edge.locator == locator


# ----------------------------------------------------------------------
# AssetEdgeTypeDefinition model
# ----------------------------------------------------------------------


class TestAssetEdgeTypeDefinition:
    """The registry table stores both system seeds and tenant-defined
    types, distinguished by ``tenant_id`` (NULL = system) and
    ``category``."""

    def test_system_definition_round_trips(self, db_session: Session) -> None:
        # ``cites`` is already seeded by conftest. Use a fresh name
        # so this round-trip test isn't fighting the session-scoped
        # seed.
        defn = AssetEdgeTypeDefinition(
            tenant_id=None,
            name="round_trip_probe",
            display_name="Round Trip Probe",
            description="Round-trip test row.",
            category=CATEGORY_CITATION,
        )
        db_session.add(defn)
        db_session.commit()
        db_session.refresh(defn)

        stmt = select(AssetEdgeTypeDefinition).where(
            AssetEdgeTypeDefinition.name == "round_trip_probe"
        )
        loaded = db_session.scalars(stmt).one()
        assert loaded.tenant_id is None
        assert loaded.category == CATEGORY_CITATION
        assert loaded.deprecated_at is None

    def test_tenant_scoped_definition_round_trips(self, db_session: Session) -> None:
        tenant_id = uuid.uuid4()
        defn = AssetEdgeTypeDefinition(
            tenant_id=tenant_id,
            name="legal_basis_for",
            display_name="Legal basis for",
            category=CATEGORY_SYSTEM,
        )
        db_session.add(defn)
        db_session.commit()
        db_session.refresh(defn)

        assert defn.tenant_id == tenant_id


# ----------------------------------------------------------------------
# AssetEdgeCorrection model
# ----------------------------------------------------------------------


class TestAssetEdgeCorrection:
    """Corrections snapshot the pre-correction downstream + locator so
    user fixes preserve the original agent claim as the training-data
    label."""

    def test_correction_snapshots_previous_state(
        self, db_session: Session, admin_user: User
    ) -> None:
        edge = record_edge(db_session, **_edge_kwargs(db_session, admin_user))

        correction = AssetEdgeCorrection(
            edge_id=edge.id,
            previous_downstream_kind=AssetKind.DATATABLE.value,
            previous_downstream_id=edge.downstream_id,
            previous_locator={"row_ids": [1]},
            created_by=admin_user.id,
            note="user moved citation to a different row",
        )
        db_session.add(correction)
        db_session.commit()
        db_session.refresh(correction)

        stmt = select(AssetEdgeCorrection).where(AssetEdgeCorrection.edge_id == edge.id)
        loaded = db_session.scalars(stmt).one()
        assert loaded.previous_locator == {"row_ids": [1]}
        assert loaded.note == "user moved citation to a different row"
        assert loaded.created_by == admin_user.id

    def test_correction_cascade_deletes_with_edge(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        edge = record_edge(db_session, **_edge_kwargs(db_session, admin_user))
        # No created_by — this test exercises cascade, not user attribution.
        correction = AssetEdgeCorrection(
            edge_id=edge.id,
            previous_downstream_kind=AssetKind.DATATABLE.value,
            previous_downstream_id=uuid.uuid4(),
        )
        db_session.add(correction)
        db_session.commit()
        correction_id = correction.id

        # Delete the parent edge; the correction should go too.
        db_session.delete(edge)
        db_session.commit()

        stmt = select(AssetEdgeCorrection).where(AssetEdgeCorrection.id == correction_id)
        remaining = db_session.scalars(stmt).first()
        assert remaining is None
