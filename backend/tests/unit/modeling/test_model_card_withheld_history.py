"""Model cards withhold quoted history whose original inputs no longer verify."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.modules.modeling import card_access
from backend.modules.modeling.hugging_face_cards import render_hugging_face_card

MODEL, PROJECT = uuid.uuid4(), uuid.uuid4()
KEPT, CHANGED = str(uuid.uuid4()), str(uuid.uuid4())


class _Session:
    def get(self, _model, identity):
        return SimpleNamespace(id=identity, model_id=MODEL, project_id=PROJECT)


def _revision():
    return SimpleNamespace(
        model_id=MODEL,
        project_id=PROJECT,
        evidence_snapshot={
            "schema": "lodge.model-card-evidence.v1",
            "runs": [{"id": KEPT}, {"id": CHANGED}],
            "versions": [],
        },
    )


def _guard(error):
    def require(_session, row, *, operation="read"):
        if str(row.id) == CHANGED:
            raise error

    return require


def test_readable_card_withholds_runs_whose_original_rows_changed(monkeypatch):
    error = HTTPException(409, {"code": "model_input_identity_unavailable"})
    monkeypatch.setattr(card_access, "require_run", _guard(error))
    revision = _revision()
    evidence = card_access.readable_card_evidence(_Session(), revision)
    assert evidence["runs"] == [{"id": KEPT}]
    assert evidence["withheld"] == {"runs": 1, "versions": 0}
    assert revision.evidence_snapshot["runs"] == [{"id": KEPT}, {"id": CHANGED}]
    with pytest.raises(HTTPException) as strict:
        card_access.require_card(_Session(), revision, operation="export")
    assert strict.value is error


@pytest.mark.parametrize("status,code", [(403, "model_input_unavailable"), (409, "other")])
def test_readable_card_never_withholds_denied_or_invalid_history(monkeypatch, status, code):
    error = HTTPException(status, {"code": code})
    monkeypatch.setattr(card_access, "require_run", _guard(error))
    with pytest.raises(HTTPException) as denied:
        card_access.readable_card_evidence(_Session(), _revision())
    assert denied.value is error


def test_rendered_card_reports_withheld_history():
    _metadata, readme = render_hugging_face_card(
        evidence={"model": {"name": "Possessions"}, "runs": [], "withheld": {"runs": 2}},
        summary="Finds events in video.",
        intended_uses=[],
        out_of_scope_uses=[],
        limitations=[],
        ethical_considerations=[],
        owners=[],
        tags=[],
        review_status="draft",
        risk_rating="medium",
        revision=1,
    )
    assert "**Withheld history:** 2 saved versions or runs" in readme
