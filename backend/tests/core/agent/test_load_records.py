"""``load_records``: one plan becomes types, links, mappings and loaded records."""

from __future__ import annotations

import asyncio
import io
import os
import uuid
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.record_setup import LoadRecordsTool, sources
from backend.core.agent.record_setup import tool as tool_module
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _complete_queued_materialization,
)
from backend.tests.support.database_roles import system_scope
from backend.tests.support.materialization_dispatch import dispatches as dispatches  # noqa: F401
from backend.workers import access_context

pytestmark = [
    pytest.mark.unit,
    pytest.mark.usefixtures("native_scratch_for_small_tests", "dispatches"),
]

WEIGHTS = pd.DataFrame(
    [
        {"ear_tag": tag, "lot": lot, "date": date, "weight_lb": weight}
        for tag, lot in (("T1", "Lot 1"), ("T2", "Lot 2"), ("T3", "Lot 1"))
        for date, weight in (("2026-08-15", 610), ("2026-09-15", 688))
    ]
)
LOTS = pd.DataFrame(
    [
        {"lot": "Lot 1", "pen": "North", "head_target": 40, "sale_date": "2027-01-10"},
        {"lot": "Lot 2", "pen": "North", "head_target": 35, "sale_date": "2027-02-01"},
    ]
)


def _plan() -> list[dict[str, Any]]:
    """Weigh-ins first on purpose: the order of a plan must not matter."""
    return [
        {
            "name": "weigh_in",
            "display_name": "Weigh-in",
            "icon": "scale",
            "from": "weights.csv",
            "key": ["ear_tag", "date"],
            "title": "{ear_tag} · {date}",
            "fields": [{"column": "date", "type": "date"}, {"column": "weight_lb"}],
            "links": [
                {"to": "cattle", "columns": ["ear_tag"]},
                {"to": "lot", "columns": ["lot"], "name": "weighed_in_lot"},
            ],
        },
        {
            "name": "cattle",
            "display_name": "Cattle",
            "icon": "tag",
            "from": "weights.csv",
            "key": ["ear_tag"],
            "title": "ear_tag",
            "fields": [{"column": "ear_tag"}],
        },
        {
            "name": "lot",
            "display_name": "Lot",
            "icon": "layers",
            "from": "lots.csv",
            "key": ["lot"],
            "title": "lot",
            "links": [{"to": "pen", "columns": ["pen"]}],
        },
        {
            "name": "pen",
            "display_name": "Pen",
            "icon": "warehouse",
            "from": "lots.csv",
            "key": ["pen"],
            "title": "pen",
            "fields": [{"column": "pen"}],
        },
    ]


@pytest.fixture
def loader(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> LoadRecordsTool:
    conversation = Conversation(
        tenant_id=project.tenant_id, project_id=project.id, user_id=admin_user.id, title="Load"
    )
    db_session.add(conversation)
    db_session.commit()

    def load_now(entry: dict[str, Any]) -> None:
        if entry["status"] == "queued":
            # As the worker, not the person: loads never run with the caller's access.
            monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
            mode = access_context._mode.set("system")
            try:
                with system_scope(db_session):
                    _complete_queued_materialization(
                        db_session, uuid.UUID(entry["run_id"]), session_factory, monkeypatch
                    )
            finally:
                access_context._mode.reset(mode)

    monkeypatch.setattr(tool_module, "dispatch_table_mapping_materialization", load_now)
    monkeypatch.setattr(tool_module.steering, "has_steering", lambda _id: False)

    class _DetachesRows:
        """A real session's rows are unreadable once it closes; the shared one's are not."""

        def __enter__(self) -> Session:
            return db_session

        def __exit__(self, *_exc: object) -> None:
            for row in list(db_session):
                if isinstance(row, RelationshipTypeDefinition):
                    db_session.expunge(row)

    tool = LoadRecordsTool(
        _DetachesRows,
        project.id,
        conversation_id=conversation.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="test",
            tool_name=tool.name(),
            tool_call_id="call-1",
            turn_index=0,
            user_id=admin_user.id,
        )
    )
    return tool


@pytest.fixture
def tables(db_session: Session, project: Project) -> None:
    for name, frame in (("weights.csv", WEIGHTS), ("lots.csv", LOTS)):
        create_table_from_dataframe(db_session, project.id, name, frame, source_filename=name)
    db_session.commit()


def _load(tool: LoadRecordsTool, plan: Any) -> dict[str, Any]:
    return asyncio.run(tool.execute({"record_types": plan}))


def _names(session: Session, project: Project, model: Any) -> set[str]:
    return set(session.exec(select(model.name).where(model.project_id == project.id)).all())


def test_one_call_loads_every_type_and_link(
    loader: LoadRecordsTool, tables: None, db_session: Session, project: Project
) -> None:
    result = _load(loader, _plan())

    assert "error" not in result, result
    assert result["_provenance"]["emitted"] is True
    assert {e["type"]: (e["status"], e["records"], e["links"]) for e in result["loaded"]} == {
        "pen": ("completed", 1, 0),
        "cattle": ("completed", 3, 0),
        "lot": ("completed", 2, 2),
        "weigh_in": ("completed", 6, 12),
    }
    weigh_in = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.entity_type == "weigh_in")
    ).first()
    assert weigh_in is not None and "·" in weigh_in.canonical_name
    definition = db_session.exec(
        select(EntityTypeDefinition).where(
            EntityTypeDefinition.project_id == project.id,
            EntityTypeDefinition.name == "weigh_in",
        )
    ).one()
    assert {p["name"]: p["type"] for p in definition.properties} == {
        "date": "date",
        "weight_lb": "number",
    }
    assert definition.icon == "scale"


def test_every_mistake_comes_back_at_once_and_nothing_is_saved(
    loader: LoadRecordsTool, tables: None, db_session: Session, project: Project
) -> None:
    plan = _plan()
    plan[0]["key"] = ["ear_tag", "day"]
    plan[1]["title"] = "ear_tags"
    plan[2]["links"] = [{"to": "yard", "columns": ["pen"]}]
    plan[3]["colour"] = "red"

    result = _load(loader, plan)

    problems = "\n".join(result["problems"])
    assert "no column 'day'" in problems
    assert "Did you mean 'ear_tag'" in problems
    assert "'yard'" in problems
    assert "unknown key(s) ['colour']" in problems
    assert not _names(db_session, project, EntityTypeDefinition)
    assert not _names(db_session, project, RelationshipTypeDefinition)
    assert not _names(db_session, project, TabularOntologyMapping)


def test_rows_that_disagree_are_refused_not_flattened(
    loader: LoadRecordsTool, tables: None, db_session: Session, project: Project
) -> None:
    plan = [{**_plan()[1], "fields": [{"column": "ear_tag"}, {"column": "weight_lb"}]}]

    result = _load(loader, plan)

    assert "weight_lb" in result["error"] and "hold different values" in result["error"]
    assert not _names(db_session, project, EntityTypeDefinition)

    plan[0]["fields"][1]["history_by"] = "date"
    kept = _load(loader, plan)
    assert "error" not in kept, kept
    assert kept["loaded"][0]["records"] == 3


def test_sending_the_same_plan_again_loads_nothing_twice(
    loader: LoadRecordsTool, tables: None, db_session: Session, project: Project
) -> None:
    first = _load(loader, _plan())
    again = _load(loader, _plan())

    assert {e["run_id"] for e in again["loaded"]} == {e["run_id"] for e in first["loaded"]}
    runs = db_session.exec(
        select(TabularOntologyMaterializationRun).where(
            TabularOntologyMaterializationRun.project_id == project.id
        )
    ).all()
    assert len(runs) == 4


def test_a_later_plan_can_link_to_types_already_loaded(
    loader: LoadRecordsTool, tables: None
) -> None:
    plan = _plan()
    assert "error" not in _load(loader, plan[1:])

    result = _load(loader, plan[:1])

    assert "error" not in result, result
    assert result["loaded"][0]["links"] == 12


def test_an_attached_file_needs_no_conversion_first(
    loader: LoadRecordsTool,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blobs: dict[str, bytes] = {}
    monkeypatch.setattr(sources, "get_object_storage", lambda: SimpleNamespace(get=blobs.get))

    def attach(frame: pd.DataFrame) -> None:
        buffer = io.BytesIO()
        frame.to_csv(buffer, index=False)
        key = f"files/{uuid.uuid4()}"
        blobs[key] = buffer.getvalue()
        db_session.add(
            FileAsset(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="lots.csv",
                filename="lots.csv",
                content_type="text/csv",
                size_bytes=len(blobs[key]),
                blob_key=key,
                created_by=admin_user.id,
            )
        )
        db_session.commit()

    attach(LOTS)
    first = _load(loader, _plan()[2:])
    assert "error" not in first, first
    assert first["loaded"][1]["records"] == 2

    # A newer upload of the same name is what "lots.csv" now means.
    attach(pd.concat([LOTS, LOTS.assign(lot=["Lot 3", "Lot 4"])]))
    newer = _load(loader, _plan()[2:])
    assert newer["loaded"][1]["rows"] == 4
    assert "also loaded from" in " ".join(newer["notes"])

    attach(LOTS.head(0))
    empty = _load(loader, _plan()[2:])
    assert "column headings but no rows" in empty["error"]


def test_a_sheet_of_an_attached_workbook_can_be_named(
    loader: LoadRecordsTool,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer) as book:
        WEIGHTS.to_excel(book, sheet_name="Weigh - ins", index=False)
        LOTS.to_excel(book, sheet_name="Lots", index=False)
    blobs = {"files/book": buffer.getvalue()}
    monkeypatch.setattr(sources, "get_object_storage", lambda: SimpleNamespace(get=blobs.get))
    db_session.add(
        FileAsset(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="farm - 2026.xlsx",
            filename="farm - 2026.xlsx",
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            size_bytes=len(blobs["files/book"]),
            blob_key="files/book",
            created_by=admin_user.id,
        )
    )
    db_session.commit()
    plan = _plan()

    plan[0]["from"] = "farm - 2026.xlsx"
    plan[1]["from"] = "farm - 2026.xlsx - Weights"
    plan[2]["from"] = plan[3]["from"] = "farm - 2026.xlsx - Lots"
    refused = _load(loader, plan)
    assert "holds several tables" in refused["error"]
    assert "no sheet named 'Weights'" in refused["error"]
    assert "'farm - 2026.xlsx - Lots'" in refused["error"]

    plan[0]["from"] = plan[1]["from"] = "farm - 2026.xlsx - weigh - ins"
    result = _load(loader, plan)
    assert "error" not in result, result
    assert {e["type"]: e["records"] for e in result["loaded"]} == {
        "pen": 1,
        "cattle": 3,
        "lot": 2,
        "weigh_in": 6,
    }


def test_a_name_that_matches_nothing_lists_what_there_is(
    loader: LoadRecordsTool, tables: None
) -> None:
    result = _load(loader, [{**_plan()[1], "from": "cattle.csv"}])

    assert "no file or table is named 'cattle.csv'" in result["error"]
    assert "weights.csv" in result["error"] and "lots.csv" in result["error"]


def test_headings_as_the_file_spells_them_are_understood(
    loader: LoadRecordsTool, db_session: Session, project: Project
) -> None:
    orders = pd.DataFrame(
        {"order": ["1", "2"], "ordered_on": ["2026-12-01"] * 2, "qty": [3, 4], "qty_1": [5, 6]}
    )
    create_table_from_dataframe(db_session, project.id, "orders", orders)
    db_session.commit()
    plan = [
        {
            "name": "order",
            "display_name": "Order",
            "icon": "package",
            "from": "orders",
            "key": ["Order #"],
            "title": "{Order #} · {Ordered On}",
            "fields": [{"column": "Ordered On", "type": "date"}, {"column": "Qty"}],
        }
    ]

    # "Qty" could be either of two columns the file spelled almost the same.
    refused = _load(loader, plan)
    assert refused["problems"] == [p for p in refused["problems"] if "'Qty'" in p]

    plan[0]["fields"][1]["column"] = "qty"
    result = _load(loader, plan)
    assert "error" not in result, result
    assert result["loaded"][0]["records"] == 2
    assert _names(db_session, project, EntityTypeDefinition) == {"order"}


def test_a_type_can_link_to_itself(
    loader: LoadRecordsTool, db_session: Session, project: Project
) -> None:
    staff = pd.DataFrame([{"email": "a@x.co", "boss": None}, {"email": "b@x.co", "boss": "a@x.co"}])
    create_table_from_dataframe(db_session, project.id, "staff", staff)
    db_session.commit()

    result = _load(
        loader,
        [
            {
                "name": "person",
                "display_name": "Person",
                "icon": "user",
                "from": "staff",
                "key": ["email"],
                "title": "email",
                "fields": [{"column": "email"}],
                "links": [{"to": "person", "columns": ["boss"], "name": "reports_to"}],
            }
        ],
    )

    assert "error" not in result, result
    assert (result["loaded"][0]["records"], result["loaded"][0]["links"]) == (2, 1)
