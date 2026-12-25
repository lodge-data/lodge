"""Carrying model history is the merge worker's own act, whoever started the merge.

A merge a person starts restores their authority for its input writes
(``merge_input_write``). The model history guard admits only a system worker
with no principal, so the merge step that promotes a model's versions steps out
of the person's scope, the same as a merge the worker started itself.
"""

import uuid
from unittest.mock import MagicMock

import pytest

from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    principal_scope,
)
from backend.models.modeling.lifecycle import ModelAsset
from backend.modules.project_branches import merge_children

PERSON = AccessPrincipal("user", str(uuid.uuid4()))


@pytest.fixture
def promoted(monkeypatch: pytest.MonkeyPatch) -> list[AccessPrincipal | None]:
    """The principal model history promotion ran under, once per call."""

    seen: list[AccessPrincipal | None] = []
    monkeypatch.setattr(
        merge_children,
        "promote_model_versions",
        lambda *_args, **_kwargs: seen.append(get_access_principal()),
    )
    monkeypatch.setattr(merge_children, "fence_collab_documents", lambda *_a, **_k: None)
    monkeypatch.setattr(merge_children, "_promote_asset_versions", lambda *_a, **_k: None)
    return seen


def _promote(row: ModelAsset) -> AccessPrincipal | None:
    with principal_scope(PERSON):
        merge_children.promote_committed_asset_children(
            MagicMock(), branch_id=uuid.uuid4(), resource_kind="model", row=row
        )
        return get_access_principal()


def test_a_person_started_merge_promotes_model_history_with_no_principal(
    promoted: list[AccessPrincipal | None],
) -> None:
    after = _promote(ModelAsset(id=uuid.uuid4(), name="Lodge M3 Resolution"))

    assert promoted == [None]
    # The person's authority is back for the merge's remaining input writes.
    assert after == PERSON
