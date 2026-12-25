# Contributing

Thanks for helping. A few rules keep the library trustworthy.

## Setup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[lint]"
python -m pytest
ruff check . && ruff format --check .
mypy
```

CI runs the same lint job, then tests the built wheel on Python 3.10 to 3.13.
The README examples are tests too: `tests/test_readme.py` runs each one and
compares its output to the block under it, so update both together.

## Rules

- Standard library only at runtime. A new runtime dependency needs a strong
  reason in the pull request.
- A change to the statistics or a decision guard comes with a test that fails
  without the change.
- Tests use synthetic data only: invented names, no real people or companies.
- The same input must give the same verdicts. Keep sampling seeded and
  iteration order deterministic.
- If a change alters verdicts on FEBRL4, rerun `benchmarks/febrl4.py` and
  update `benchmarks/febrl4_results.json` and the README table.

## Releases

Maintainers tag `v<version>` and publish a GitHub release. The `publish`
workflow uploads to PyPI through trusted publishing.
