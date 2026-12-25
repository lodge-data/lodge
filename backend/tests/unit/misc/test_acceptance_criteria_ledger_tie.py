"""table_ties_to_entities: the delivered DOCX must tie to live ledger rows."""

from __future__ import annotations

from base64 import b64encode
from io import BytesIO
from typing import Any

import pytest
from docx import Document as DocxDocument
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.agent_task_acceptance_criteria import (
    normalized_acceptance_criteria,
    validate_acceptance_criteria,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.fixture(autouse=True)
def _acting_person(project, db_session):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        yield


def _ledger_entity(
    session: Session,
    project: Project,
    *,
    name: str,
    properties: dict[str, Any],
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="journal_entry",
        canonical_name=name,
        properties=properties,
    )
    session.add(entity)
    session.commit()
    return entity


def _docx_asset(document: Any, filename: str = "support.docx") -> dict[str, Any]:
    buffer = BytesIO()
    document.save(buffer)
    return {
        "asset_kind": "file",
        "role": "deliverable",
        "filename": filename,
        "content_type": _DOCX_MIME,
        "content_base64": b64encode(buffer.getvalue()).decode("ascii"),
    }


def _support_docx(rows: list[tuple[str, str]]) -> Any:
    document = DocxDocument()
    document.add_heading("PBC Support Package", level=0)
    document.add_heading("Journal Entries", level=1)
    table = document.add_table(rows=1 + len(rows), cols=2)
    table.rows[0].cells[0].text = "JE ID"
    table.rows[0].cells[1].text = "Amount (USD)"
    for index, (je_id, amount) in enumerate(rows, start=1):
        table.rows[index].cells[0].text = je_id
        table.rows[index].cells[1].text = amount
    return document


_CRITERIA = [
    {
        "kind": "table_ties_to_entities",
        "section": "Journal Entries",
        "entity_type": "journal_entry",
        "filter_property": "account_number",
        "filter_value_from_trigger": "account_number",
        "sum_column": "Amount (USD)",
        "sum_property": "amount_usd",
    }
]


def _seed_ledger(db_session: Session, project: Project) -> None:
    _ledger_entity(
        db_session,
        project,
        name="JE-1",
        properties={"account_number": 5100, "amount_usd": 1200},
    )
    _ledger_entity(
        db_session,
        project,
        name="JE-2",
        properties={"account_number": 5100, "amount_usd": -350.5},
    )
    _ledger_entity(
        db_session,
        project,
        name="JE-OTHER",
        properties={"account_number": 9999, "amount_usd": 42},
    )


def test_ledger_tie_passes_when_rows_and_totals_match(
    db_session: Session, project: Project
) -> None:
    _seed_ledger(db_session, project)
    # Accounting-format cells: currency symbol, thousands separator, and a
    # parenthesized negative must all parse into the tied total.
    document = _support_docx([("JE-1", "$1,200.00"), ("JE-2", "(350.50)")])
    validate_acceptance_criteria(
        db_session,
        project=project,
        output_contract={"acceptance_criteria": _CRITERIA},
        generated_assets=[_docx_asset(document)],
        trigger_payload={"account_number": "5100"},
    )


def test_ledger_tie_fails_on_missing_row(db_session: Session, project: Project) -> None:
    _seed_ledger(db_session, project)
    document = _support_docx([("JE-1", "$1,200.00")])
    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={"acceptance_criteria": _CRITERIA},
            generated_assets=[_docx_asset(document)],
            trigger_payload={"account_number": "5100"},
        )
    message = str(excinfo.value)
    assert "1 data rows" in message
    assert "2 journal_entry rows" in message


def test_ledger_tie_fails_on_wrong_total(db_session: Session, project: Project) -> None:
    _seed_ledger(db_session, project)
    document = _support_docx([("JE-1", "$1,200.00"), ("JE-2", "350.50")])
    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={"acceptance_criteria": _CRITERIA},
            generated_assets=[_docx_asset(document)],
            trigger_payload={"account_number": "5100"},
        )
    message = str(excinfo.value)
    assert "totals 1,550.50" in message
    assert "849.50" in message


def test_ledger_tie_fails_without_trigger_field(db_session: Session, project: Project) -> None:
    _seed_ledger(db_session, project)
    document = _support_docx([("JE-1", "$1,200.00"), ("JE-2", "(350.50)")])
    with pytest.raises(ManagedPipelineValidationError, match="trigger payload has no field"):
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={"acceptance_criteria": _CRITERIA},
            generated_assets=[_docx_asset(document)],
            trigger_payload={},
        )


def test_ledger_tie_criteria_validate_shape() -> None:
    normalized = normalized_acceptance_criteria(_CRITERIA)
    assert normalized[0]["entity_type"] == "journal_entry"
    with pytest.raises(ValueError, match="sum_column and"):
        normalized_acceptance_criteria(
            [{**_CRITERIA[0], "sum_property": None}],
        )
    with pytest.raises(ValueError, match="must be a non-empty string"):
        normalized_acceptance_criteria(
            [{**_CRITERIA[0], "entity_type": ""}],
        )


@pytest.mark.parametrize("property_name", ["account_number", "amount_usd"])
def test_ledger_requires_readable_protected_filter_and_total(db_session, project, property_name):
    import uuid

    from backend.core.middleware.principal_context import AccessPrincipal
    from backend.modules.assets import AssetKind
    from backend.modules.permissions.data_access.property_values import set_rule_properties
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
    from backend.tests.support.guest_access import define_dimension, grant_principal, owner_role

    entity = _ledger_entity(
        db_session,
        project,
        name="Protected entry",
        properties={"account_number": 5100, "amount_usd": 1200},
    )
    defined = define_dimension(db_session, project, "ledger", ["approved"])
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            entity.id,
            uuid.uuid4(),
            {
                property_name: AccessRequirements(
                    frozenset(
                        {ScopeRequirement(defined.dimension, frozenset({defined.keys["approved"]}))}
                    )
                )
            },
        )
    db_session.commit()

    def validate():
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={"acceptance_criteria": _CRITERIA},
            generated_assets=[_docx_asset(_support_docx([("Protected entry", "$1,200.00")]))],
            trigger_payload={"account_number": "5100"},
        )

    with pytest.raises(ManagedPipelineValidationError, match="values you cannot read"):
        validate()
    grant_principal(db_session, defined, AccessPrincipal("user", str(project.owner_id)), "approved")
    db_session.commit()
    validate()


def test_heading_names_trigger_field(db_session: Session, project: Project) -> None:
    _seed_ledger(db_session, project)
    document = _support_docx([("JE-1", "$1,200.00"), ("JE-2", "(350.50)")])
    criteria = _CRITERIA + [{"kind": "heading_names_trigger_field", "trigger_field": "request_id"}]
    # The fixture doc's headings never mention PBC-9999: a deliverable drafted
    # for the wrong object must fail even when its numbers tie.
    with pytest.raises(
        ManagedPipelineValidationError, match="nothing in the document names 'PBC-9999'"
    ):
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={"acceptance_criteria": criteria},
            generated_assets=[_docx_asset(document)],
            trigger_payload={"account_number": "5100", "request_id": "PBC-9999"},
        )
    document = _support_docx([("JE-1", "$1,200.00"), ("JE-2", "(350.50)")])
    document.add_heading("Appendix for PBC-9999", level=1)
    validate_acceptance_criteria(
        db_session,
        project=project,
        output_contract={"acceptance_criteria": criteria},
        generated_assets=[_docx_asset(document)],
        trigger_payload={"account_number": "5100", "request_id": "PBC-9999"},
    )
