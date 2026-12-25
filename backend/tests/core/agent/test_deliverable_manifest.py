"""Deliverable section state, the mark_section_drafted action, and manifests.

Pins the state layer of the continuation cascade: plans carry per-section
drafted/pending status with digests, marking a section requires the
deliverable file's bytes to have actually changed (hash gate), deliveries
land in a ledger, and the manifest joins it all for the loop and the
completion audit.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import contextmanager

import pytest

from backend.core.agent.deliverable_manifest import (
    incomplete_reasons,
    load_deliverable_manifests,
    render_manifest,
)
from backend.core.agent.run_python.deliverable_plan import mark_section_drafted
from backend.core.agent.run_python.provenance_records import (
    conversation_provenance_path,
    load_conversation_provenance,
    record_deliverable_plan,
    record_delivery,
    record_documents_read,
)
from backend.core.agent.run_python.session_executor import session_workdir
from backend.core.agent.run_python.tool import RunPythonTool

pytestmark = pytest.mark.unit

_DIGEST = "Establishes the dispute timeline and defines the settlement classes."


def _plan(sections: list[dict], target_pages: int | None = None) -> dict:
    return {"target_pages": target_pages, "sections": sections}


def _section(title: str, document_ids: list[str] | None = None) -> dict:
    return {"title": title, "document_ids": document_ids or []}


def _write_deliverable(conversation_id: uuid.UUID, content: bytes) -> None:
    workdir = session_workdir(conversation_id)
    (workdir / "outputs" / "memo.docx").write_bytes(content)


class TestPlanState:
    def test_legacy_plan_normalizes_to_pending(self) -> None:
        conversation_id = uuid.uuid4()
        path = conversation_provenance_path(conversation_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "deliverable_plans": {
                        "memo.docx": {
                            "target_pages": 10,
                            "sections": [{"title": "Overview", "document_ids": []}],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

        record = load_conversation_provenance(conversation_id)

        section = record["deliverable_plans"]["memo.docx"]["sections"][0]
        assert section["status"] == "pending"
        assert section["digest"] == ""
        assert record["deliverable_plans"]["memo.docx"]["registered_at"] == ""

    def test_registration_stamps_and_reregistration_carries_drafted(self) -> None:
        conversation_id = uuid.uuid4()
        workdir = session_workdir(conversation_id)
        record_deliverable_plan(
            workdir,
            filename="memo.docx",
            plan=_plan([_section("Overview"), _section("History")]),
        )
        _write_deliverable(conversation_id, b"overview text")
        marked = mark_section_drafted(
            conversation_id=conversation_id,
            tool_input={
                "path": "outputs/memo.docx",
                "section_title": "Overview",
                "summary": _DIGEST,
            },
        )
        assert marked["ok"] is True

        record_deliverable_plan(
            workdir,
            filename="memo.docx",
            plan=_plan([_section("Overview"), _section("Renamed History")]),
        )

        record = load_conversation_provenance(conversation_id)
        plan = record["deliverable_plans"]["memo.docx"]
        by_title = {s["title"]: s for s in plan["sections"]}
        assert by_title["Overview"]["status"] == "drafted"
        assert by_title["Overview"]["digest"] == _DIGEST
        assert by_title["Renamed History"]["status"] == "pending"
        assert plan["registered_at"]


class TestMarkSectionDrafted:
    def test_requires_registered_plan_and_existing_file(self) -> None:
        conversation_id = uuid.uuid4()
        session_workdir(conversation_id)

        no_plan = mark_section_drafted(
            conversation_id=conversation_id,
            tool_input={
                "path": "outputs/memo.docx",
                "section_title": "Overview",
                "summary": _DIGEST,
            },
        )
        assert "no plan is registered" in no_plan["error"]

        record_deliverable_plan(
            session_workdir(conversation_id),
            filename="memo.docx",
            plan=_plan([_section("Overview")]),
        )
        no_file = mark_section_drafted(
            conversation_id=conversation_id,
            tool_input={
                "path": "outputs/memo.docx",
                "section_title": "Overview",
                "summary": _DIGEST,
            },
        )
        assert "does not exist yet" in no_file["error"]

    def test_hash_gate_demands_new_bytes_per_mark(self) -> None:
        conversation_id = uuid.uuid4()
        workdir = session_workdir(conversation_id)
        record_deliverable_plan(
            workdir,
            filename="memo.docx",
            plan=_plan([_section("Overview"), _section("History")]),
        )
        _write_deliverable(conversation_id, b"overview written")

        first = mark_section_drafted(
            conversation_id=conversation_id,
            tool_input={
                "path": "outputs/memo.docx",
                "section_title": "Overview",
                "summary": _DIGEST,
            },
        )
        assert first["ok"] is True
        assert first["sections_drafted"] == 1
        assert "History" in first["message"]

        unchanged = mark_section_drafted(
            conversation_id=conversation_id,
            tool_input={
                "path": "outputs/memo.docx",
                "section_title": "History",
                "summary": _DIGEST,
            },
        )
        assert "has not changed" in unchanged["error"]

        _write_deliverable(conversation_id, b"overview written + history written")
        second = mark_section_drafted(
            conversation_id=conversation_id,
            tool_input={
                "path": "outputs/memo.docx",
                "section_title": "History",
                "summary": _DIGEST,
            },
        )
        assert second["ok"] is True
        assert "All sections drafted" in second["message"]

    def test_rejects_bad_titles_remarks_and_digest_bounds(self) -> None:
        conversation_id = uuid.uuid4()
        workdir = session_workdir(conversation_id)
        record_deliverable_plan(
            workdir,
            filename="memo.docx",
            plan=_plan([_section("Overview"), _section("History")]),
        )
        _write_deliverable(conversation_id, b"text")

        short_digest = mark_section_drafted(
            conversation_id=conversation_id,
            tool_input={
                "path": "outputs/memo.docx",
                "section_title": "Overview",
                "summary": "too short",
            },
        )
        assert "30-500 characters" in short_digest["error"]

        unknown = mark_section_drafted(
            conversation_id=conversation_id,
            tool_input={
                "path": "outputs/memo.docx",
                "section_title": "Intro",
                "summary": _DIGEST,
            },
        )
        assert "does not match" in unknown["error"]
        assert "Overview" in unknown["error"] and "History" in unknown["error"]

        mark_section_drafted(
            conversation_id=conversation_id,
            tool_input={
                "path": "outputs/memo.docx",
                "section_title": "Overview",
                "summary": _DIGEST,
            },
        )
        again = mark_section_drafted(
            conversation_id=conversation_id,
            tool_input={
                "path": "outputs/memo.docx",
                "section_title": "Overview",
                "summary": _DIGEST,
            },
        )
        assert "already marked drafted" in again["error"]

    def test_action_inferred_from_section_title(self) -> None:
        conversation_id = uuid.uuid4()
        session_workdir(conversation_id)

        @contextmanager
        def session_factory():  # never opened by mark_section_drafted
            raise AssertionError("mark_section_drafted must not open a session")
            yield

        tool = RunPythonTool(
            session_factory=session_factory,
            conversation_id=conversation_id,
            project_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            auth_user=None,
        )
        result = asyncio.run(
            tool.execute(
                {
                    "path": "outputs/memo.docx",
                    "section_title": "Overview",
                    "summary": _DIGEST,
                }
            )
        )

        assert "no plan is registered" in result["error"]


class TestManifest:
    def test_incomplete_reasons_cover_all_three_conditions(self) -> None:
        conversation_id = uuid.uuid4()
        workdir = session_workdir(conversation_id)
        doc_id = str(uuid.uuid4())
        record_deliverable_plan(
            workdir,
            filename="memo.docx",
            plan=_plan([_section("Overview", [doc_id]), _section("History")]),
        )

        manifest = load_deliverable_manifests(conversation_id)[0]
        reasons = incomplete_reasons(manifest)
        assert any("undrafted" in r for r in reasons)
        assert any("unread" in r for r in reasons)
        assert any("no delivered asset" in r for r in reasons)

        record_documents_read(conversation_id, [doc_id])
        _write_deliverable(conversation_id, b"all content")
        for title in ("Overview", "History"):
            _write_deliverable(conversation_id, f"content for {title}".encode())
            mark_section_drafted(
                conversation_id=conversation_id,
                tool_input={
                    "path": "outputs/memo.docx",
                    "section_title": title,
                    "summary": _DIGEST,
                },
            )
        record_delivery(
            workdir,
            filename="memo.docx",
            sha256="abc",
            version=1,
            rendered_pages=4,
        )

        manifest = load_deliverable_manifests(conversation_id)[0]
        assert incomplete_reasons(manifest) == []

    def test_delivery_before_reregistration_reads_undelivered(self) -> None:
        conversation_id = uuid.uuid4()
        workdir = session_workdir(conversation_id)
        record_deliverable_plan(workdir, filename="memo.docx", plan=_plan([_section("Overview")]))
        record_delivery(workdir, filename="memo.docx", sha256="abc", version=1, rendered_pages=2)
        assert load_deliverable_manifests(conversation_id)[0].delivered is True

        # Deliver-then-expand: a fresh registration demands a fresh delivery.
        record_deliverable_plan(
            workdir,
            filename="memo.docx",
            plan=_plan([_section("Overview"), _section("Expansion")]),
        )
        assert load_deliverable_manifests(conversation_id)[0].delivered is False

    def test_render_stays_compact_and_orders_by_recency(self) -> None:
        conversation_id = uuid.uuid4()
        workdir = session_workdir(conversation_id)
        record_deliverable_plan(
            workdir,
            filename="big.docx",
            plan=_plan(
                [_section(f"Section {n} with a fairly long title") for n in range(40)],
                target_pages=50,
            ),
        )
        record_deliverable_plan(workdir, filename="recent.docx", plan=_plan([_section("Only")]))

        manifests = load_deliverable_manifests(conversation_id)
        assert [m.filename for m in manifests] == ["recent.docx", "big.docx"]
        rendered = render_manifest(manifests[1])
        assert len(rendered) <= 1024
        assert "target 50 pages" in rendered
        assert "and 36 more" in rendered


def test_registration_rejects_duplicate_section_titles(db_session, project, admin_user) -> None:
    from backend.tests.core.agent.test_research_coverage import (
        _conversation,
        _tool,
    )

    conversation = _conversation(db_session, project, admin_user)
    tool = _tool(db_session, project, admin_user, conversation)

    result = asyncio.run(
        tool.execute(
            {
                "action": "plan_deliverable",
                "path": "outputs/memo.docx",
                "sections": [
                    {"title": "Overview", "source_document_ids": [str(uuid.uuid4())]},
                    {"title": "Overview", "source_document_ids": []},
                ],
            }
        )
    )

    assert "must be unique" in result["error"]
