"""Pytest evidence for mutation kills at the selected test's own assertion."""

import json
from pathlib import Path


def pytest_addoption(parser):
    parser.addoption("--boundary-report", required=True)


def pytest_configure(config):
    config._boundary_reports = []


def pytest_runtest_makereport(item, call):
    error = call.excinfo
    item.config._boundary_reports.append(
        {
            "nodeid": item.nodeid,
            "phase": call.when,
            "error": error.type.__name__ if error else None,
            "assertion_in_test": bool(
                error
                and error.type is AssertionError
                and Path(error.traceback[-1].path).resolve() == Path(item.path).resolve()
            ),
        }
    )


def pytest_sessionfinish(session, exitstatus):
    Path(session.config.getoption("--boundary-report")).write_text(
        json.dumps(session.config._boundary_reports)
    )
