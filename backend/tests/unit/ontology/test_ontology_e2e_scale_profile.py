from __future__ import annotations

import sys

from backend.scripts.ontology.ontology_e2e_scale_profile import (
    _PROFILES,
    _normalize_extra_args,
    _parse_args,
    _profile_command,
    main,
)


def test_scale_profile_builds_disposable_smoke_command() -> None:
    command = _profile_command(
        _PROFILES["semantic-smoke"],
        database_name="lodge_ontology_scale_profile_smoke",
        database_url="postgresql://127.0.0.1:5432/lodge_lodge",
        admin_database_url="postgresql://127.0.0.1:5432/postgres",
        keep_database=True,
        keep_failed_database=True,
        skip_migrations=False,
        extra_harness_args=["--batch-tag", "profile-smoke"],
    )

    assert command[:4] == [
        sys.executable,
        "-m",
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db",
        "--skip-seed",
    ]
    assert command[4:] == [
        "--database-name",
        "lodge_ontology_scale_profile_smoke",
        "--database-url",
        "postgresql://127.0.0.1:5432/lodge_lodge",
        "--admin-database-url",
        "postgresql://127.0.0.1:5432/postgres",
        "--keep-database",
        "--keep-failed-database",
        "--",
        "--author-groups",
        "4",
        "--author-duplicates",
        "2",
        "--publication-groups",
        "3",
        "--publication-duplicates",
        "2",
        "--institution-groups",
        "2",
        "--institution-duplicates",
        "2",
        "--relationships",
        "6",
        "--derived-mentions",
        "3",
        "--same-name-author-groups",
        "2",
        "--pseudonym-author-groups",
        "2",
        "--asset-boundary-person-groups",
        "2",
        "--asset-boundary-person-duplicates",
        "2",
        "--asset-boundary-pseudonym-groups",
        "1",
        "--semantic-fact-lift-rows",
        "3",
        "--document-hard-id-groups",
        "2",
        "--document-ambiguous-groups",
        "2",
        "--document-duplicates",
        "2",
        "--document-mentions-per-doc",
        "2",
        "--document-relationships",
        "3",
        "--sample-size",
        "3",
        "--audit-limit",
        "10",
        "--min-semantic-edge-materialization-ratio",
        "1",
        "--min-semantic-evidence-coverage-ratio",
        "1",
        "--json",
        "--batch-tag",
        "profile-smoke",
    ]


def test_scale_profile_large_semantic_profile_has_strict_semantic_gates() -> None:
    args = list(_PROFILES["semantic-50k"].harness_args)

    assert args[args.index("--same-name-author-groups") + 1] == "45000"
    assert args[args.index("--pseudonym-author-groups") + 1] == "5000"
    assert args[args.index("--semantic-fact-lift-rows") + 1] == "50000"
    assert args[args.index("--document-hard-id-groups") + 1] == "10000"
    assert args[args.index("--document-ambiguous-groups") + 1] == "10000"
    assert args[args.index("--document-relationships") + 1] == "50000"
    assert args[args.index("--min-semantic-edge-materialization-ratio") + 1] == "1"
    assert args[args.index("--min-semantic-evidence-coverage-ratio") + 1] == "1"
    assert "--vacuum-before-storage-footprint" in args
    assert args[args.index("--max-table-estimated-dead-row-ratio") + 1] == "entities=0.30"
    assert (
        args[args.index("--max-semantic-materialization-stage-seconds") + 1]
        == "*.stale_cleanup=0.1"
    )
    assert "facts.semantic_fact_lift.delete_stale_outputs=1" in args
    assert "--progress-jsonl" in args


def test_scale_profile_deterministic_million_profile_has_no_semantic_lift_and_bloat_gate() -> None:
    args = list(_PROFILES["deterministic-1m"].harness_args)

    assert args[args.index("--author-groups") + 1] == "250000"
    assert args[args.index("--pseudonym-author-groups") + 1] == "50000"
    assert args[args.index("--publication-groups") + 1] == "200000"
    assert args[args.index("--document-hard-id-groups") + 1] == "50000"
    assert args[args.index("--document-ambiguous-groups") + 1] == "50000"
    assert args[args.index("--document-relationships") + 1] == "100000"
    assert "--vacuum-before-storage-footprint" in args
    assert args[args.index("--max-table-estimated-dead-row-ratio") + 1] == "entities=0.30"
    assert "--semantic-fact-lift-rows" not in args


def test_scale_profile_unstructured_profile_exercises_document_heavy_crawl_path() -> None:
    args = list(_PROFILES["unstructured-100k"].harness_args)

    assert args[args.index("--same-name-author-groups") + 1] == "700"
    assert args[args.index("--pseudonym-author-groups") + 1] == "300"
    assert args[args.index("--document-hard-id-groups") + 1] == "20000"
    assert args[args.index("--document-ambiguous-groups") + 1] == "30000"
    assert args[args.index("--document-duplicates") + 1] == "2"
    assert args[args.index("--document-mentions-per-doc") + 1] == "2"
    assert args[args.index("--document-relationships") + 1] == "100000"
    assert args[args.index("--document-claim-gap-severity") + 1] == "error"
    assert "--vacuum-before-storage-footprint" in args
    assert args[args.index("--max-table-estimated-dead-row-ratio") + 1] == "entities=0.30"
    assert "--progress-jsonl" in args


def test_scale_profile_probabilistic_profile_exercises_identifier_poor_linkage() -> None:
    args = list(_PROFILES["probabilistic-100k"].harness_args)

    assert args[args.index("--probabilistic-groups") + 1] == "50000"
    assert args[args.index("--probabilistic-duplicates") + 1] == "2"
    assert args[args.index("--probabilistic-review-groups") + 1] == "1000"
    assert args[args.index("--probabilistic-pseudonym-groups") + 1] == "1000"
    assert args[args.index("--pseudonym-author-groups") + 1] == "400"
    assert "--vacuum-before-storage-footprint" in args
    assert args[args.index("--max-table-estimated-dead-row-ratio") + 1] == "entities=0.30"
    # --require-splink is gone with the numeric/Splink scorers (categorical cutover).
    assert "--progress-jsonl" in args


def test_scale_profile_calibrated_probabilistic_profile_keeps_oss_runtime() -> None:
    args = list(_PROFILES["probabilistic-100k-calibrated"].harness_args)

    assert args[args.index("--probabilistic-groups") + 1] == "50000"
    assert args[args.index("--probabilistic-duplicates") + 1] == "2"
    assert args[args.index("--probabilistic-review-groups") + 1] == "1000"
    assert args[args.index("--probabilistic-pseudonym-groups") + 1] == "1000"
    assert args[args.index("--pseudonym-author-groups") + 1] == "400"
    assert "--vacuum-before-storage-footprint" in args
    assert args[args.index("--max-table-estimated-dead-row-ratio") + 1] == "entities=0.30"
    assert "--require-splink" not in args
    assert "--progress-jsonl" in args


def test_scale_profile_combined_profile_exercises_full_ontology_path() -> None:
    args = list(_PROFILES["combined-100k"].harness_args)

    assert args[args.index("--author-groups") + 1] == "10000"
    assert args[args.index("--semantic-fact-lift-rows") + 1] == "10000"
    assert args[args.index("--document-hard-id-groups") + 1] == "2500"
    assert args[args.index("--document-ambiguous-groups") + 1] == "2500"
    assert args[args.index("--document-relationships") + 1] == "10000"
    assert args[args.index("--probabilistic-groups") + 1] == "25000"
    assert args[args.index("--probabilistic-review-groups") + 1] == "500"
    assert args[args.index("--probabilistic-pseudonym-groups") + 1] == "1000"
    assert args[args.index("--same-name-author-groups") + 1] == "8000"
    assert args[args.index("--pseudonym-author-groups") + 1] == "2000"
    assert args[args.index("--asset-boundary-person-groups") + 1] == "2500"
    assert args[args.index("--asset-boundary-pseudonym-groups") + 1] == "500"
    assert args[args.index("--min-semantic-edge-materialization-ratio") + 1] == "1"
    assert args[args.index("--min-semantic-evidence-coverage-ratio") + 1] == "1"
    assert "--vacuum-before-storage-footprint" in args
    assert args[args.index("--max-table-estimated-dead-row-ratio") + 1] == "entities=0.30"
    # --require-splink is gone with the numeric/Splink scorers (categorical cutover).
    assert "--progress-jsonl" in args
    assert "facts.semantic_fact_lift.delete_stale_outputs=1" in args


def test_scale_profile_calibrated_combined_profile_exercises_full_oss_path() -> None:
    args = list(_PROFILES["combined-100k-calibrated"].harness_args)

    assert args[args.index("--author-groups") + 1] == "10000"
    assert args[args.index("--semantic-fact-lift-rows") + 1] == "10000"
    assert args[args.index("--document-hard-id-groups") + 1] == "2500"
    assert args[args.index("--document-ambiguous-groups") + 1] == "2500"
    assert args[args.index("--document-relationships") + 1] == "10000"
    assert args[args.index("--probabilistic-groups") + 1] == "25000"
    assert args[args.index("--probabilistic-review-groups") + 1] == "500"
    assert args[args.index("--probabilistic-pseudonym-groups") + 1] == "1000"
    assert args[args.index("--same-name-author-groups") + 1] == "8000"
    assert args[args.index("--pseudonym-author-groups") + 1] == "2000"
    assert args[args.index("--asset-boundary-person-groups") + 1] == "2500"
    assert args[args.index("--asset-boundary-pseudonym-groups") + 1] == "500"
    assert args[args.index("--min-semantic-edge-materialization-ratio") + 1] == "1"
    assert args[args.index("--min-semantic-evidence-coverage-ratio") + 1] == "1"
    assert "--vacuum-before-storage-footprint" in args
    assert args[args.index("--max-table-estimated-dead-row-ratio") + 1] == "entities=0.30"
    assert "--require-splink" not in args
    assert "--progress-jsonl" in args
    assert "facts.semantic_fact_lift.delete_stale_outputs=1" in args


def test_scale_profile_asset_boundary_profile_exercises_real_tabular_path() -> None:
    args = list(_PROFILES["asset-boundary-50k"].harness_args)

    assert args[args.index("--asset-boundary-person-groups") + 1] == "25000"
    assert args[args.index("--asset-boundary-person-duplicates") + 1] == "2"
    assert args[args.index("--asset-boundary-pseudonym-groups") + 1] == "5000"
    assert "--vacuum-before-storage-footprint" in args
    assert args[args.index("--max-table-estimated-dead-row-ratio") + 1] == "entities=0.30"
    assert "--progress-jsonl" in args
    assert "--semantic-fact-lift-rows" not in args


def test_scale_profile_dry_run_prints_command(capsys) -> None:
    exit_code = main(
        [
            "semantic-smoke",
            "--database-name",
            "lodge_ontology_scale_profile_dry",
            "--dry-run",
            "--",
            "--batch-tag",
            "dry-run",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "backend.scripts.ontology.ontology_e2e_scale_disposable_db" in output
    assert "--database-name lodge_ontology_scale_profile_dry" in output
    assert "--batch-tag dry-run" in output


def test_scale_profile_lists_profiles(capsys) -> None:
    exit_code = main(["--list-profiles"])

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "semantic-smoke" in output
    assert "semantic-50k" in output
    assert "deterministic-1m" in output
    assert "unstructured-100k" in output
    assert "probabilistic-100k" in output
    assert "probabilistic-100k-calibrated" in output
    assert "combined-100k" in output
    assert "combined-100k-calibrated" in output
    assert "asset-boundary-50k" in output


def test_scale_profile_normalizes_extra_separator() -> None:
    assert _normalize_extra_args(["--", "--batch-tag", "x"]) == ["--batch-tag", "x"]
    assert _normalize_extra_args(["--batch-tag", "x"]) == ["--batch-tag", "x"]


def test_scale_profile_parser_defaults_to_smoke() -> None:
    args = _parse_args([])

    assert args.profile == "semantic-smoke"
