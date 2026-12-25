"""Where a new self-serve admin lands after signing up."""

from __future__ import annotations

import uuid

import pytest

from backend.modules.tenants.self_serve import first_login_path

pytestmark = pytest.mark.unit

_PROJECT = uuid.UUID("a0000125-0000-4000-9000-000000000125")


def test_an_organization_without_a_template_lands_on_its_setup_checklist() -> None:
    assert first_login_path(_PROJECT, starting_use_case=None) == f"/projects/{_PROJECT}/setup"


def test_an_organization_started_from_a_template_lands_where_its_copy_appears() -> None:
    assert (
        first_login_path(_PROJECT, starting_use_case="pipeline-crm")
        == f"/projects/{_PROJECT}/workspace"
    )


def test_an_organization_started_from_an_idea_lands_in_its_first_chat() -> None:
    conversation = uuid.UUID("a0000145-0000-4000-8000-000000000145")
    assert (
        first_login_path(_PROJECT, starting_use_case="pipeline-crm", conversation_id=conversation)
        == f"/projects/{_PROJECT}/research?conversation={conversation}"
    )
