import argparse

from backend.scripts.ontology.ontology_e2e_scale_harness import (
    _effective_min_free_disk_mib,
    _estimated_scale_disk_mib,
)


def test_scale_harness_estimates_default_disk_preflight_floor() -> None:
    args = _scale_args(min_free_disk_mib=None)

    assert _estimated_scale_disk_mib(args) == 15517.0
    assert _effective_min_free_disk_mib(args) == 15517.0


def test_scale_harness_honors_explicit_disk_preflight_floor() -> None:
    args = _scale_args(min_free_disk_mib=128.0)

    assert _effective_min_free_disk_mib(args) == 128.0


def test_scale_harness_estimates_document_heavy_disk_preflight_floor() -> None:
    baseline = _scale_args(min_free_disk_mib=None)
    document_heavy = _scale_args(
        min_free_disk_mib=None,
        document_hard_id_groups=20_000,
        document_ambiguous_groups=30_000,
        document_duplicates=2,
        document_mentions_per_doc=2,
        document_relationships=100_000,
    )

    assert _estimated_scale_disk_mib(document_heavy) == 18388.0
    assert _estimated_scale_disk_mib(document_heavy) > _estimated_scale_disk_mib(baseline)


def _scale_args(*, min_free_disk_mib: float | None, **overrides: int) -> argparse.Namespace:
    values = {
        "min_free_disk_mib": min_free_disk_mib,
        "author_groups": 100_000,
        "author_duplicates": 2,
        "publication_groups": 50_000,
        "publication_duplicates": 2,
        "institution_groups": 10_000,
        "institution_duplicates": 2,
        "relationships": 300_000,
        "derived_mentions": 50_000,
        "publication_conflict_groups": 100,
        "semantic_fact_lift_rows": 0,
        "document_hard_id_groups": 0,
        "document_ambiguous_groups": 0,
        "document_duplicates": 2,
        "document_mentions_per_doc": 2,
        "document_relationships": 0,
    }
    values.update(overrides)
    return argparse.Namespace(**values)
