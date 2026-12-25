# Contributing

Thanks for helping. A few rules keep the library trustworthy.

## Setup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m pytest
ruff check . && ruff format --check .
mypy
```

CI runs the same lint job, then builds the sdist and wheel and tests the
installed wheel on Python 3.10 to 3.13. The README examples are tests too
(`tests/test_readme.py`), so update both together.

## Rules

- Standard library only. A new runtime dependency needs a strong reason in the pull
  request.
- A change to what folds comes with tests for both sides: the quote that should now match, and a near miss (a changed number, a dropped word) that must still not match.
- Tests use invented text only.
- Public behaviour is documented in the README. A change to it updates the
  README and adds a `CHANGELOG.md` entry under `Unreleased`.

## Security issues

Do not open a public issue for a vulnerability. See [SECURITY.md](SECURITY.md).

## Releases

See [RELEASING.md](RELEASING.md).
