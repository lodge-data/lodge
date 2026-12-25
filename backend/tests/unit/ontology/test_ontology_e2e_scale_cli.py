import argparse

import pytest

from backend.scripts.ontology.ontology_e2e_scale_harness import (
    _parse_budget_args,
    _parse_ratio_budget_args,
    _ratio_floor_arg,
)


def test_e2e_scale_harness_cli_rejects_invalid_gate_values() -> None:
    with pytest.raises(SystemExit, match="invalid negative budget"):
        _parse_budget_args(["fixture=-1"])

    with pytest.raises(argparse.ArgumentTypeError, match="between 0 and 1"):
        _ratio_floor_arg("1.1")

    with pytest.raises(SystemExit, match="invalid ratio budget"):
        _parse_ratio_budget_args(["network_graph_projection_edges=1.1"])
