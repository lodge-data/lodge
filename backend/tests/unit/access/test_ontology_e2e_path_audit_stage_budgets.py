from backend.modules.ontology.e2e_path_audit import _add_runtime_budget_findings
from backend.scripts.ontology.ontology_e2e_path_audit import _parse_args


def test_path_audit_reports_stage_budget_failures() -> None:
    findings: list[dict[str, object]] = []

    _add_runtime_budget_findings(
        findings,
        stage_timings={"materialization": 6.358, "relationships": 2.241},
        max_stage_seconds={"materialization": 6.0, "relationships": 3.0},
    )

    assert findings == [
        {
            "severity": "error",
            "code": "ontology_path_audit_stage_budget_exceeded",
            "message": (
                "Ontology path audit stage materialization took 6.358s, "
                "exceeding budget 6.000s."
            ),
            "stage": "materialization",
            "elapsed_seconds": 6.358,
            "budget_seconds": 6.0,
        }
    ]


def test_path_audit_cli_parses_stage_budgets() -> None:
    args = _parse_args(
        [
            "--max-stage-seconds",
            "materialization=6",
            "--max-stage-seconds",
            "relationships=3.5",
        ]
    )

    assert args.max_stage_seconds == {
        "materialization": 6.0,
        "relationships": 3.5,
    }
