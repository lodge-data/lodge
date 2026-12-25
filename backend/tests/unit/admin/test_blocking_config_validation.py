"""Contract blocking-config validation (ANN serving coherence)."""

from __future__ import annotations

import logging

import pytest

from backend.modules.ontology.identity_resolution.contracts import (
    validate_blocking_config,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
)


def test_no_config_and_non_ann_config_pass() -> None:
    validate_blocking_config(None)
    validate_blocking_config({})
    validate_blocking_config({"blocking_rules": ["canonical_name_normalized", "weak_identifier"]})


def test_embedding_ann_requires_model_version() -> None:
    with pytest.raises(InvalidResolutionContractError, match="embedding_model_version"):
        validate_blocking_config({"blocking_rules": ["embedding_ann"]})
    with pytest.raises(InvalidResolutionContractError, match="embedding_model_version"):
        validate_blocking_config(
            {"blocking_rules": ["embedding_ann"], "embedding_model_version": "  "}
        )


def test_valid_ann_config_passes() -> None:
    validate_blocking_config(
        {
            "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
            "embedding_model_version": "encoder-v1",
            "embedding_artifact_sha256": "a" * 64,
            "embedding_top_k": 10,
            "embedding_max_distance": 0.25,
        }
    )


@pytest.mark.parametrize("value", ["short", "g" * 64, 123])
def test_embedding_ann_rejects_invalid_artifact_digest(value: object) -> None:
    with pytest.raises(InvalidResolutionContractError, match="embedding_artifact_sha256"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "encoder-v1",
                "embedding_artifact_sha256": value,
            }
        )


def test_high_top_k_accepted_for_scale() -> None:
    # Petabyte-scale corpora need a generous per-entity backstop; 1500 is
    # valid (ceiling 2000), only <1 or >2000 are rejected.
    validate_blocking_config(
        {
            "blocking_rules": ["embedding_ann"],
            "embedding_model_version": "v1",
            "embedding_top_k": 1500,
        }
    )


def test_embedding_ann_accepts_fixed_reservoir_ceiling() -> None:
    validate_blocking_config(
        {
            "blocking_rules": ["embedding_ann"],
            "embedding_model_version": "v1",
            "embedding_top_k": 64,
            "embedding_reservoir_ceiling": 64,
        }
    )


@pytest.mark.parametrize("value", [0, 2001, True, "64"])
def test_embedding_ann_rejects_invalid_reservoir_ceiling(value: object) -> None:
    with pytest.raises(InvalidResolutionContractError, match="embedding_reservoir_ceiling"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "v1",
                "embedding_reservoir_ceiling": value,
            }
        )


def test_embedding_ann_rejects_reservoir_ceiling_below_base() -> None:
    with pytest.raises(InvalidResolutionContractError, match="embedding_reservoir_ceiling"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "v1",
                "embedding_top_k": 65,
                "embedding_reservoir_ceiling": 64,
            }
        )


def test_out_of_range_ann_params_rejected() -> None:
    for bad_top_k in (0, 2001):
        with pytest.raises(InvalidResolutionContractError, match="embedding_top_k"):
            validate_blocking_config(
                {
                    "blocking_rules": ["embedding_ann"],
                    "embedding_model_version": "v1",
                    "embedding_top_k": bad_top_k,
                }
            )
    with pytest.raises(InvalidResolutionContractError, match="embedding_max_distance"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "v1",
                "embedding_max_distance": 2.0,
            }
        )


@pytest.mark.parametrize("value", [0, 2001, True, "50"])
def test_embedding_ann_rejects_invalid_frontier_size(value: object) -> None:
    with pytest.raises(InvalidResolutionContractError, match="embedding_frontier_k"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "v1",
                "embedding_frontier_k": value,
            }
        )


@pytest.mark.parametrize("value", [0, 1025, True, "16"])
def test_embedding_ann_rejects_invalid_batch_size(value: object) -> None:
    with pytest.raises(InvalidResolutionContractError, match="embedding_batch_size"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "v1",
                "embedding_batch_size": value,
            }
        )


def test_embedding_ann_accepts_profiled_remote_refresh_batch_size() -> None:
    validate_blocking_config(
        {
            "blocking_rules": ["embedding_ann"],
            "embedding_model_version": "v1",
            "embedding_batch_size": 1024,
        }
    )


@pytest.mark.parametrize("value", [0, 33, True, "8"])
def test_embedding_ann_rejects_invalid_request_concurrency(value: object) -> None:
    with pytest.raises(InvalidResolutionContractError, match="embedding_request_concurrency"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "v1",
                "embedding_request_concurrency": value,
            }
        )


def test_embedding_ann_accepts_bounded_request_concurrency() -> None:
    validate_blocking_config(
        {
            "blocking_rules": ["embedding_ann"],
            "embedding_model_version": "v1",
            "embedding_request_concurrency": 8,
        }
    )


def test_remote_embedding_ann_requires_valid_backend_and_base_url() -> None:
    with pytest.raises(InvalidResolutionContractError, match="embedding_ann_backend"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "encoder-v2",
                "embedding_ann_backend": "other",
            }
        )
    with pytest.raises(InvalidResolutionContractError, match="requires embedding_base_url"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "encoder-v2",
                "embedding_ann_backend": "remote",
            }
        )


@pytest.mark.parametrize("value", [0, 4097, True, "512"])
def test_remote_embedding_ann_rejects_invalid_search_batch_size(value: object) -> None:
    with pytest.raises(InvalidResolutionContractError, match="embedding_ann_batch_size"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "encoder-v2",
                "embedding_ann_batch_size": value,
            }
        )


def test_unknown_blocking_rule_rejected() -> None:
    with pytest.raises(InvalidResolutionContractError, match="unknown blocking rule"):
        validate_blocking_config({"blocking_rules": ["nonsense_rule"]})


def test_loose_embedding_max_distance_warns_but_does_not_reject(caplog) -> None:
    # A distance ceiling far past the discriminating band (true dups
    # <=~0.24, different entities >=~0.53) floods candidate generation.
    # The operator may want it, so it must NOT be rejected -- but it must
    # be loud, never a silent recall/precision hazard.
    with caplog.at_level(
        logging.WARNING,
        logger="backend.modules.ontology.identity_resolution.contracts",
    ):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "encoder-v1",
                "embedding_max_distance": 0.89,
            }
        )
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("embedding_max_distance" in r.getMessage() for r in warnings)
    assert any("floods candidate generation" in r.getMessage() for r in warnings)


def test_sane_embedding_max_distance_does_not_warn(caplog) -> None:
    # The production setting (0.35) and the exact threshold (0.6) sit at or
    # below the discriminating band, so neither emits the flood warning.
    for distance in (0.35, 0.6):
        caplog.clear()
        with caplog.at_level(
            logging.WARNING,
            logger="backend.modules.ontology.identity_resolution.contracts",
        ):
            validate_blocking_config(
                {
                    "blocking_rules": ["embedding_ann"],
                    "embedding_model_version": "encoder-v1",
                    "embedding_max_distance": distance,
                }
            )
        assert not [r for r in caplog.records if r.levelno == logging.WARNING]
