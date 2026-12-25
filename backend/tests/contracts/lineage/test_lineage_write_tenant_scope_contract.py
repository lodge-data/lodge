from __future__ import annotations

import uuid
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import pytest

import backend.modules.lineage.registry as lineage_registry
import backend.modules.ontology.tabular_mapping.materialization.provenance as tabular_provenance
from backend.core.agent.agent_project_assets import record_artifact_source_edges
from backend.core.connectors.lineage import emission as connector_lineage
from backend.core.transforms.lineage.emitter_helpers import _emitter_from_materialization_context
from backend.models.assets.edges import EMITTER_KIND_AGENT, EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage.bulk import insert_asset_edges_bulk, record_asset_edges_bulk
from backend.modules.lineage.service import CitationSource, record_citations
from backend.modules.lineage.service.edges import _resolve_edge_tenant_id, record_edge
from backend.modules.lineage.service.materializations import record_materialization
from backend.modules.ontology.tabular_mapping.materialization.provenance import (
    PendingTabularEntityLineage,
    write_tabular_entity_lineage,
)

pytestmark = pytest.mark.unit


class _NoopSession:
    def get(self, *_: Any, **__: Any) -> None:
        return None

    def begin_nested(self):
        return nullcontext()


class _EmptyExecResult:
    def all(self) -> list[Any]:
        return []


class _EmptyExecSession(_NoopSession):
    def exec(self, *_: Any, **__: Any) -> _EmptyExecResult:
        return _EmptyExecResult()


def test_record_edge_rejects_tenantless_write() -> None:
    with pytest.raises(ValueError, match="endpoint assets"):
        record_edge(
            _NoopSession(),  # type: ignore[arg-type]
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=uuid.uuid4(),
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=uuid.uuid4(),
            edge_type="produces",
        )


def test_record_edge_rejects_explicit_tenant_missing_endpoints() -> None:
    with pytest.raises(ValueError, match="endpoint assets"):
        record_edge(
            _NoopSession(),  # type: ignore[arg-type]
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=uuid.uuid4(),
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=uuid.uuid4(),
            edge_type="produces",
            tenant_id=uuid.uuid4(),
        )


def test_record_edge_rejects_one_sided_tenant_inference() -> None:
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    upstream_id = uuid.uuid4()

    class Session:
        def get(self, model: type[Any], row_id: uuid.UUID) -> object | None:
            if model is Project and row_id == project_id:
                return Project(id=project_id, name="Tenant project", tenant_id=tenant_id)
            if row_id == upstream_id:
                return SimpleNamespace(id=upstream_id, project_id=project_id)
            return None

    with pytest.raises(ValueError, match="endpoint assets"):
        record_edge(
            Session(),  # type: ignore[arg-type]
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=upstream_id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=uuid.uuid4(),
            edge_type="produces",
        )


def test_record_edge_allows_same_project_tenantless_endpoints() -> None:
    project_id = uuid.uuid4()
    upstream_id = uuid.uuid4()
    downstream_id = uuid.uuid4()

    class Session:
        def get(self, model: type[Any], row_id: uuid.UUID) -> object | None:
            if model is Project and row_id == project_id:
                return Project(id=project_id, name="Legacy project", tenant_id=None)
            if row_id in {upstream_id, downstream_id}:
                return SimpleNamespace(id=row_id, project_id=project_id)
            return None

    resolved_tenant_id = _resolve_edge_tenant_id(
        Session(),  # type: ignore[arg-type]
        tenant_id=None,
        upstream_kind=AssetKind.DOCUMENT,
        upstream_id=upstream_id,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=downstream_id,
    )

    assert resolved_tenant_id is None


def test_record_edge_rejects_tenantless_cross_project_endpoints() -> None:
    upstream_project_id = uuid.uuid4()
    downstream_project_id = uuid.uuid4()
    upstream_id = uuid.uuid4()
    downstream_id = uuid.uuid4()

    class Session:
        def get(self, model: type[Any], row_id: uuid.UUID) -> object | None:
            if model is Project and row_id in {
                upstream_project_id,
                downstream_project_id,
            }:
                return Project(id=row_id, name="Legacy project", tenant_id=None)
            if row_id == upstream_id:
                return SimpleNamespace(id=row_id, project_id=upstream_project_id)
            if row_id == downstream_id:
                return SimpleNamespace(id=row_id, project_id=downstream_project_id)
            return None

    with pytest.raises(ValueError, match="different projects"):
        record_edge(
            Session(),  # type: ignore[arg-type]
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=upstream_id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=downstream_id,
            edge_type="produces",
        )


def test_record_edge_rejects_non_system_emitter_without_actor() -> None:
    with pytest.raises(ValueError, match="actor user_id"):
        record_edge(
            _NoopSession(),  # type: ignore[arg-type]
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=uuid.uuid4(),
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=uuid.uuid4(),
            edge_type="produces",
            tenant_id=uuid.uuid4(),
            emitter=EmitterEnvelope(emitter_kind=EMITTER_KIND_AGENT),
        )


def test_transform_materialization_context_always_returns_explicit_emitter() -> None:
    empty = _emitter_from_materialization_context({})
    assert empty.emitter_kind == EMITTER_KIND_SYSTEM
    assert empty.tool_name == "transform_materialization"
    assert empty.extra["materialization_context_present"] is False

    run_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    populated = _emitter_from_materialization_context(
        {
            "managed_pipeline_run_id": str(run_id),
            "trigger_actor_id": str(actor_id),
            "phase": "materialize",
        }
    )
    assert populated.emitter_kind == EMITTER_KIND_SYSTEM
    assert populated.user_id == actor_id
    assert populated.run_id == run_id
    assert populated.tool_name == "transform_materialization"
    assert populated.extra["phase"] == "materialize"


def test_record_materialization_rejects_tenantless_missing_asset() -> None:
    with pytest.raises(ValueError, match="existing asset"):
        record_materialization(
            _NoopSession(),  # type: ignore[arg-type]
            asset_kind=AssetKind.DOCUMENT,
            asset_id=uuid.uuid4(),
        )


def test_record_materialization_rejects_explicit_tenant_missing_asset() -> None:
    with pytest.raises(ValueError, match="existing asset"):
        record_materialization(
            _NoopSession(),  # type: ignore[arg-type]
            asset_kind=AssetKind.DOCUMENT,
            asset_id=uuid.uuid4(),
            tenant_id=uuid.uuid4(),
        )


def test_record_citations_rejects_tenantless_missing_endpoints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        lineage_registry,
        "citation_edge_type_names",
        lambda *_args, **_kwargs: frozenset({"cites"}),
    )
    monkeypatch.setattr(
        lineage_registry,
        "validate_edge_type",
        lambda *_args, **_kwargs: None,
    )
    with pytest.raises(ValueError, match="endpoint assets"):
        record_citations(
            _NoopSession(),  # type: ignore[arg-type]
            target_kind=AssetKind.ENTITY,
            target_id=uuid.uuid4(),
            sources=[
                CitationSource(
                    kind=AssetKind.DOCUMENT,
                    id=uuid.uuid4(),
                    edge_type="cites",
                )
            ],
            emitter=EmitterEnvelope(),
        )


def test_bulk_lineage_rejects_tenantless_rows_without_endpoints() -> None:
    row = {
        "tenant_id": None,
        "upstream_kind": AssetKind.DATATABLE.value,
        "upstream_id": uuid.uuid4(),
        "downstream_kind": AssetKind.ENTITY.value,
        "downstream_id": uuid.uuid4(),
        "edge_type": "produces",
        "emitter_kind": "system",
    }

    with pytest.raises(ValueError, match="existing endpoint assets"):
        record_asset_edges_bulk(_EmptyExecSession(), values=[row])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="existing endpoint assets"):
        insert_asset_edges_bulk(_EmptyExecSession(), values=[row])  # type: ignore[arg-type]


def test_bulk_lineage_rejects_explicit_tenant_missing_endpoints() -> None:
    row = {
        "tenant_id": uuid.uuid4(),
        "upstream_kind": AssetKind.DATATABLE.value,
        "upstream_id": uuid.uuid4(),
        "downstream_kind": AssetKind.ENTITY.value,
        "downstream_id": uuid.uuid4(),
        "edge_type": "produces",
        "emitter_kind": "system",
    }

    with pytest.raises(ValueError, match="existing endpoint assets"):
        record_asset_edges_bulk(_EmptyExecSession(), values=[row])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="existing endpoint assets"):
        insert_asset_edges_bulk(_EmptyExecSession(), values=[row])  # type: ignore[arg-type]


def test_bulk_lineage_rejects_explicit_tenant_endpoint_drift(db_session, admin_user) -> None:
    tenant_id = uuid.uuid4()
    other_tenant_id = uuid.uuid4()
    project = Project(
        id=uuid.uuid4(),
        name="Lineage tenant",
        tenant_id=tenant_id,
        owner_id=admin_user.id,
    )
    other_project = Project(
        id=uuid.uuid4(),
        name="Other lineage tenant",
        tenant_id=other_tenant_id,
        owner_id=admin_user.id,
    )
    db_session.add(project)
    db_session.add(other_project)
    db_session.flush()
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project.id,
        display_name="Rows",
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        source_filename="rows.csv",
    )
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=other_tenant_id,
        project_id=other_project.id,
        entity_type="person",
        canonical_name="Jane",
    )
    db_session.add(table)
    db_session.add(entity)
    db_session.commit()
    row = {
        "tenant_id": tenant_id,
        "upstream_kind": AssetKind.DATATABLE.value,
        "upstream_id": table.id,
        "downstream_kind": AssetKind.ENTITY.value,
        "downstream_id": entity.id,
        "edge_type": "produces",
        "emitter_kind": "system",
    }

    with pytest.raises(ValueError, match="endpoint tenant"):
        record_asset_edges_bulk(db_session, values=[row])
    with pytest.raises(ValueError, match="endpoint tenant"):
        insert_asset_edges_bulk(db_session, values=[row])


def test_artifact_source_edges_reject_missing_project() -> None:
    with pytest.raises(ValueError, match="project not found"):
        record_artifact_source_edges(
            _NoopSession(),
            project_id=uuid.uuid4(),
            conversation_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            model_id="codex-test",
            artifacts=[],
            source_refs=[],
        )


def test_connector_output_lineage_rejects_connector_tenant_drift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    project_tenant_id = uuid.uuid4()
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        project_id=project_id,
        tenant_id=uuid.uuid4(),
        connector_type="coingecko",
        display_name="Tenant drift connector",
        credentials_encrypted="{}",
        status="active",
        config_json={},
    )
    project = Project(id=project_id, name="Tenant scoped", tenant_id=project_tenant_id)
    recorded: list[dict[str, Any]] = []

    class Session:
        def get(self, model: type[Any], row_id: uuid.UUID) -> object | None:
            if model is ConnectorConfig and row_id == connector.id:
                return connector
            if model is Project and row_id == project.id:
                return project
            return None

    monkeypatch.setattr(
        connector_lineage,
        "record_edge",
        lambda *_args, **kwargs: recorded.append(kwargs),
    )

    connector_lineage.emit_connector_output_lineage(
        Session(),  # type: ignore[arg-type]
        connector_config_id=connector.id,
        project_id=project_id,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=uuid.uuid4(),
    )

    assert recorded == []


def test_connector_output_lineage_uses_project_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        connector_type="coingecko",
        display_name="Tenant scoped connector",
        credentials_encrypted="{}",
        status="active",
        config_json={},
    )
    project = Project(id=project_id, name="Tenant scoped", tenant_id=tenant_id)
    recorded: list[dict[str, Any]] = []

    class Session:
        def get(self, model: type[Any], row_id: uuid.UUID) -> object | None:
            if model is ConnectorConfig and row_id == connector.id:
                return connector
            if model is Project and row_id == project.id:
                return project
            return None

    monkeypatch.setattr(
        connector_lineage,
        "record_edge",
        lambda *_args, **kwargs: recorded.append(kwargs),
    )

    connector_lineage.emit_connector_output_lineage(
        Session(),  # type: ignore[arg-type]
        connector_config_id=connector.id,
        project_id=project_id,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=uuid.uuid4(),
    )

    assert len(recorded) == 1
    assert recorded[0]["tenant_id"] == tenant_id


def test_tabular_entity_lineage_propagates_bulk_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Savepoint:
        rolled_back = False

        def rollback(self) -> None:
            self.rolled_back = True

        def commit(self) -> None:
            raise AssertionError("bulk failure must not commit")

    savepoint = Savepoint()

    class Session:
        info: dict[str, Any] = {}

        def begin_nested(self) -> Savepoint:
            return savepoint

    def fail_insert(*_: Any, **__: Any) -> int:
        raise ValueError("tenant_id missing")

    monkeypatch.setattr(lineage_registry, "validate_edge_type", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(tabular_provenance, "insert_asset_edges_bulk", fail_insert)
    pending = [
        PendingTabularEntityLineage(
            datatable_id=uuid.uuid4(),
            entity_id=uuid.uuid4(),
            row_key="row-1",
            identities={},
            mapping_id=uuid.uuid4(),
            materialization_run_id=uuid.uuid4(),
            entity_type="company",
            tenant_id=uuid.uuid4(),
            actor_id=None,
            emitter=EmitterEnvelope(),
        )
    ]

    with pytest.raises(ValueError, match="tenant_id missing"):
        write_tabular_entity_lineage(Session(), pending=pending)  # type: ignore[arg-type]
    assert savepoint.rolled_back is True
