import pytest
import yaml

from backend.modules.modeling.hugging_face_cards import render_hugging_face_card


def test_resolution_card_is_portable_hugging_face_readme() -> None:
    metadata, readme = render_hugging_face_card(
        evidence={
            "captured_at": "2026-08-29T09:00:00Z",
            "model": {
                "id": "model-1",
                "name": "Lodge M3 Resolution",
                "task_type": "classification",
                "input_schema": {"columns": [{"name": "left_text"}]},
                "training_spec": {"manifest": {"base_model": "Qwen/Qwen3.5-4B"}},
                "release_policy": {"resolution_scorer": {"enabled": True, "default": True}},
            },
            "versions": [
                {
                    "metrics": {
                        "synthetic_accuracy": 0.9627,
                        "real_prose_test_accuracy": 0.7606,
                    }
                }
            ],
            "runs": [{"id": "run-1"}],
            "deployments": [{"id": "deployment-1"}],
        },
        summary="Scores bounded entity-resolution candidates.",
        intended_uses=["Score candidates admitted by blocking rules"],
        out_of_scope_uses=["Unbounded all-pairs search"],
        limitations=["Real-prose accuracy is lower than synthetic accuracy"],
        ethical_considerations=["Review uncertain identity decisions"],
        owners=["Lodge ML"],
        tags=["m3", "resolution"],
        review_status="approved",
        risk_rating="high",
        revision=2,
    )

    assert metadata == yaml.safe_load(readme.split("---", 2)[1])
    assert metadata["library_name"] == "transformers"
    assert metadata["pipeline_tag"] == "text-classification"
    assert metadata["base_model"] == "Qwen/Qwen3.5-4B"
    assert metadata["tags"] == [
        "m3",
        "resolution",
        "lodge",
        "governed-model",
        "resolution-scorer",
    ]
    assert "## Model Details" in readme
    assert "## Uses" in readme
    assert "## Bias, Risks, and Limitations" in readme
    assert "## Training Details" in readme
    assert "## Evaluation" in readme
    assert "| Synthetic Accuracy | 0.9627 |" in readme
    assert "| Real Prose Test Accuracy | 0.7606 |" in readme
    assert "**Evidence captured:** 2026-08-29T09:00:00Z" in readme


def test_project_model_card_uses_tabular_task_without_inventing_metadata() -> None:
    metadata, readme = render_hugging_face_card(
        evidence={
            "model": {
                "id": "model-2",
                "name": "Churn risk",
                "task_type": "regression",
                "input_schema": {"columns": []},
                "training_spec": {"mode": "no_code"},
                "release_policy": {},
            },
            "versions": [],
            "runs": [],
            "deployments": [],
        },
        summary="Predicts a retention risk score.",
        intended_uses=[],
        out_of_scope_uses=[],
        limitations=[],
        ethical_considerations=[],
        owners=[],
        tags=[],
        review_status="draft",
        risk_rating="medium",
        revision=0,
    )

    assert metadata["library_name"] == "lodge"
    assert metadata["pipeline_tag"] == "tabular-regression"
    assert "base_model" not in metadata
    assert "metrics" not in metadata
    assert "No frozen evaluation metrics" in readme


@pytest.mark.parametrize("task_type", ["video_events", "forecasting", None])
def test_unmapped_task_does_not_invent_hub_task_or_training_provenance(task_type) -> None:
    model = {"id": "external-model", "name": "Imported model", "task_type": task_type}
    metadata, readme = render_hugging_face_card(
        evidence={"model": model},
        summary="Imported weights awaiting provenance review.",
        intended_uses=["Private evaluation"],
        out_of_scope_uses=[],
        limitations=["Weight training-data provenance is unresolved."],
        ethical_considerations=[],
        owners=[],
        tags=[],
        review_status="in_review",
        risk_rating="high",
        revision=1,
    )

    assert metadata == yaml.safe_load(readme.split("---", 2)[1])
    assert "pipeline_tag" not in metadata
    assert f"**Task:** {(task_type or 'Not recorded').replace('_', ' ')}" in readme
    assert "tabular-classification" not in readme
    assert "Training procedure is not specified." in readme
    assert "input contract does not establish the provenance" in readme
    assert "Weight training-data provenance is unresolved." in readme


def test_classification_task_keeps_its_declared_hub_tag() -> None:
    metadata, readme = render_hugging_face_card(
        evidence={"model": {"task_type": "classification", "training_spec": {"mode": "no_code"}}},
        summary="Classifies rows.",
        intended_uses=[],
        out_of_scope_uses=[],
        limitations=[],
        ethical_considerations=[],
        owners=[],
        tags=[],
        review_status="draft",
        risk_rating="medium",
        revision=0,
    )
    assert metadata["pipeline_tag"] == "tabular-classification"
    assert "governed no code training path" in readme
