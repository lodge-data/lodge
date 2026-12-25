# Unstructured compatibility wheel

`unstructured-0.27.5-py3-none-any.whl` is the upstream 0.27.5 wheel with
one dependency-metadata change: `filelock>=3.12.0,<4.0.0` is widened to
`filelock>=4.2.6,<5.0.0`. No Python code or other packaged content changes.
Lodge pins `filelock` 4.2.6 to include the fixes for CVE-2026-112909 and
CVE-2026-112910. The upstream package uses `FileLock` only for spaCy model
installation; Lodge ships that model in the runtime image.

The original wheel's PyPI SHA-256 is
`4624145cb102296425ed0c4917711f8068746680f73718ac819b54568a5d293e`.
To rebuild the compatibility wheel, download that exact upstream wheel and run:

```bash
python3 backend/vendor/rebuild_unstructured_wheel.py /path/to/unstructured-0.27.5-py3-none-any.whl /tmp/unstructured-0.27.5-py3-none-any.whl
```

The script verifies the upstream hash, changes the one declared requirement,
and recalculates wheel RECORD hashes. Compare the rebuilt wheel with the
checked-in artifact and run the Unstructured ingestion and lock tests before
changing either version. Replace this wheel with an upstream release when its
published dependency supports the patched `filelock` major version.

## spaCy English model

`en_core_web_sm-3.8.0-py3-none-any.whl` is the unchanged upstream 3.8.0 release asset
from https://github.com/explosion/spacy-models/releases/tag/en_core_web_sm-3.8.0.
Its SHA-256 is `1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85`.
Both runtime image builds verify this digest before installation.
