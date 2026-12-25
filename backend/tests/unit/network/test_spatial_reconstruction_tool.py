from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from backend.api.deps import ProjectPolicyOperation
from backend.api.network.site_model_spatial import ReconstructionEntityRequest
from backend.core.agent.spatial_reconstruction_tool import (
    RefineSpatialReconstructionTool,
)
from backend.core.spatial.reconstruction import parse_reconstruction_entities


def _tool() -> RefineSpatialReconstructionTool:
    return RefineSpatialReconstructionTool(None, uuid.uuid4())


def test_reconstruction_tool_is_a_reviewed_reversible_write() -> None:
    tool = _tool()
    assert tool.is_read_only() is False
    assert tool.mutation_kind({}) == "ontology_write"
    preview = tool.preview(
        {
            "site_model_id": str(uuid.uuid4()),
            "revision_name": "Kitchen baseline 1",
            "entities": [{"name": "Kitchen island"}, {"name": "Dining table"}],
        }
    )
    assert preview.reversible is True
    assert "2 entities" in preview.summary
    assert ("entities", "Kitchen island, Dining table") in preview.details


def test_reconstruction_schema_requires_complete_evidenced_entities() -> None:
    properties = _tool().schema()["parameters"]["properties"]
    assert properties["observed_at"]["format"] == "date-time"
    entity_schema = properties["entities"]
    assert entity_schema["maxItems"] == 100
    assert set(entity_schema["items"]["required"]) == {
        "entity_id",
        "name",
        "position_m",
        "confidence",
        "evidence",
    }
    assert entity_schema["items"]["oneOf"] == [
        {"required": ["dimensions_m"]},
        {"required": ["geometry_file_id"]},
    ]


def test_vector_rejects_non_positive_dimensions() -> None:
    with pytest.raises(ValueError, match="must be positive"):
        parse_reconstruction_entities(
            [
                {
                    "entity_id": str(uuid.uuid4()),
                    "name": "Invalid box",
                    "position_m": [0, 0, 0],
                    "dimensions_m": [1, 0, 2],
                    "confidence": 0.5,
                    "evidence": "test",
                }
            ]
        )


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), True, "1"])
def test_vector_rejects_non_finite_or_non_numeric_coordinates(invalid: object) -> None:
    with pytest.raises(ValueError, match="finite numbers"):
        parse_reconstruction_entities(
            [
                {
                    "entity_id": str(uuid.uuid4()),
                    "name": "Invalid position",
                    "position_m": [invalid, 0, 0],
                    "dimensions_m": [1, 1, 1],
                    "confidence": 0.5,
                    "evidence": "test",
                }
            ]
        )


def test_reconstruction_accepts_governed_geometry_file_instead_of_box() -> None:
    geometry_file_id = uuid.uuid4()

    parsed = parse_reconstruction_entities(
        [
            {
                "entity_id": str(uuid.uuid4()),
                "name": "Measured counter mesh",
                "position_m": [1, 2, 0],
                "geometry_file_id": str(geometry_file_id),
                "confidence": 0.92,
                "evidence": "Geometry reconstructed from calibrated observations.",
            }
        ]
    )

    assert parsed[0]["dimensions"] is None
    assert parsed[0]["geometry_file_id"] == geometry_file_id
    assert parsed[0]["render_mode"] == "overlay_and_reconstruction"


def test_reconstruction_accepts_exact_visual_node_part_bindings() -> None:
    camera_id = uuid.uuid4()
    parsed = parse_reconstruction_entities(
        [
            {
                "entity_id": str(uuid.uuid4()),
                "name": "Vehicle assembly",
                "position_m": [0, 0, 0],
                "geometry_file_id": str(uuid.uuid4()),
                "visual_node_bindings": [
                    {"entity_id": str(camera_id), "node_path": ["Vehicle", "Camera"]}
                ],
                "confidence": 0.97,
                "evidence": "Pinned vendor CAD node path.",
            }
        ]
    )

    assert parsed[0]["visual_node_bindings"] == [
        {"entity_id": camera_id, "node_path": ["Vehicle", "Camera"]}
    ]


def test_reconstruction_accepts_source_covered_geometry_for_reconstruction_only() -> None:
    parsed = parse_reconstruction_entities(
        [
            {
                "entity_id": str(uuid.uuid4()),
                "name": "Semantic chassis",
                "position_m": [0, 0, 0],
                "geometry_file_id": str(uuid.uuid4()),
                "render_mode": "reconstruction_only",
                "confidence": 1,
                "evidence": "Pinned manufacturer robot description.",
            }
        ]
    )

    assert parsed[0]["render_mode"] == "reconstruction_only"


def test_reconstruction_rejects_unknown_render_mode() -> None:
    with pytest.raises(ValueError, match="invalid render_mode"):
        parse_reconstruction_entities(
            [
                {
                    "entity_id": str(uuid.uuid4()),
                    "name": "Semantic chassis",
                    "position_m": [0, 0, 0],
                    "dimensions_m": [1, 1, 1],
                    "render_mode": "replace_everything",
                    "confidence": 1,
                    "evidence": "test",
                }
            ]
        )


def test_reconstruction_request_rejects_ambiguous_geometry() -> None:
    common = {
        "entity_id": uuid.uuid4(),
        "name": "Ambiguous geometry",
        "position_m": (0.0, 0.0, 0.0),
        "confidence": 0.5,
        "evidence": "test",
    }

    with pytest.raises(ValidationError, match="exactly one"):
        ReconstructionEntityRequest(**common)
    with pytest.raises(ValidationError, match="exactly one"):
        ReconstructionEntityRequest(
            **common,
            dimensions_m=(1.0, 1.0, 1.0),
            geometry_file_id=uuid.uuid4(),
        )


@pytest.mark.parametrize(
    "geometry",
    [
        {},
        {"dimensions_m": [1, 1, 1], "geometry_file_id": str(uuid.uuid4())},
    ],
)
def test_reconstruction_requires_exactly_one_geometry_source(geometry: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="exactly one"):
        parse_reconstruction_entities(
            [
                {
                    "entity_id": str(uuid.uuid4()),
                    "name": "Ambiguous geometry",
                    "position_m": [0, 0, 0],
                    "confidence": 0.5,
                    "evidence": "test",
                    **geometry,
                }
            ]
        )


def test_reconstruction_tool_rejects_entities_withheld_from_agents(
    monkeypatch: pytest.MonkeyPatch, db_session, session_factory, project, normal_user
) -> None:
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.knowledge.entities import Entity
    from backend.tests.support.guest_access import define_dimension, restrict_operation

    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="room",
        canonical_name="Withheld room",
    )
    db_session.add(entity)
    db_session.flush()
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "entity", entity.id, "agent", "staff")
    monkeypatch.setattr(
        "backend.core.agent.spatial_reconstruction_tool.require_project_capabilities",
        lambda *_args, **_kwargs: frozenset({"ontology.data.write"}),
    )
    tool = RefineSpatialReconstructionTool(
        session_factory, project.id, user_id=normal_user.id, auth_user=object()
    )

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
        pytest.raises(ValueError, match="missing or inaccessible"),
    ):
        tool._run(
            {
                "site_model_id": str(uuid.uuid4()),
                "revision_name": "Denied reconstruction",
                "entities": [
                    {
                        "entity_id": str(entity.id),
                        "name": "Denied entity",
                        "position_m": [0, 0, 0],
                        "dimensions_m": [1, 1, 1],
                        "confidence": 0.8,
                        "evidence": "test",
                    }
                ],
            }
        )


def test_tool_records_provenance_after_revision_commit_expires_inherited_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    facility_id = uuid.uuid4()
    revision_id = uuid.uuid4()

    class Source:
        def __init__(self) -> None:
            self._id = uuid.uuid4()
            self.project_id = project_id
            self.status = "ready"
            self.expired = False

        @property
        def id(self) -> uuid.UUID:
            if self.expired:
                raise RuntimeError("source model expired after commit")
            return self._id

        @property
        def facility_entity_id(self) -> uuid.UUID:
            if self.expired:
                raise RuntimeError("source model expired after commit")
            return facility_id

    source = Source()

    class Result:
        @staticmethod
        def first():
            return source

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def exec(self, _statement):
            return Result()

        def commit(self) -> None:
            return None

    recorded_targets: list[uuid.UUID] = []
    policy_checks: list[ProjectPolicyOperation] = []

    def create_revision(*_args, **_kwargs):
        source.expired = True
        return SimpleNamespace(
            id=revision_id,
            version=2,
            observed_at=datetime(2026, 8, 25, 15, 30, tzinfo=timezone.utc),
        )

    monkeypatch.setattr(
        "backend.core.agent.spatial_reconstruction_tool.require_project_capabilities",
        lambda *_args, **_kwargs: frozenset(),
    )
    monkeypatch.setattr(
        "backend.core.agent.spatial_reconstruction_tool.verify_project_export_controls",
        lambda *_args, **kwargs: policy_checks.append(kwargs["operation"]),
    )
    monkeypatch.setattr(
        "backend.core.agent.spatial_reconstruction_tool.agent_hidden_ids",
        lambda *_args, **_kwargs: set(),
    )
    monkeypatch.setattr(
        "backend.core.agent.spatial_reconstruction_tool.visible_site_model_query",
        lambda _model_id: object(),
    )
    monkeypatch.setattr(
        "backend.core.agent.spatial_reconstruction_tool.create_reconstruction_revision",
        create_revision,
    )
    monkeypatch.setattr(
        "backend.core.agent.spatial_reconstruction_tool.get_project_tenant_id",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        "backend.core.agent.spatial_reconstruction_tool.record_agent_action",
        lambda _session, **kwargs: recorded_targets.append(kwargs["target_id"]) or True,
    )

    tool = RefineSpatialReconstructionTool(
        lambda: Session(), project_id, user_id=uuid.uuid4(), auth_user=object()
    )
    result = tool._run(
        {
            "site_model_id": str(uuid.uuid4()),
            "revision_name": "Branch reconstruction",
            "entities": [
                {
                    "entity_id": str(uuid.uuid4()),
                    "name": "Counter",
                    "position_m": [0, 0, 0],
                    "geometry_file_id": str(uuid.uuid4()),
                    "confidence": 0.8,
                    "evidence": "Observed in the scan.",
                }
            ],
        }
    )

    assert result == {
        "ok": True,
        "site_model_id": str(revision_id),
        "version": 2,
        "observed_at": "2026-08-25T15:30:00+00:00",
        "entity_count": 1,
        "provenance_records": 2,
    }
    assert recorded_targets == [facility_id]
    assert policy_checks == [ProjectPolicyOperation.ASSET_READ_CONTENT]
