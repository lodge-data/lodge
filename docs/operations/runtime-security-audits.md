# Python runtime vulnerability checks

Run `python scripts/security/audit-runtime-dependencies.py` with `pip-audit` installed.
The local security gate and GitHub security job use this same entry point.

The check audits the backend, app editor, model runner and model serving
`requirements.lock` files separately. It does not install packages or resolve
floating requirements to newer versions. A missing lock or failed scanner
cannot produce a successful result. All runtime checks continue after a
finding so one failure does not hide the remaining coverage.

Existing reviewed exceptions live in `backend/.pip-audit-ignore`. The spaCy
model wheel is excluded from the package-advisory query because it is not a
PyPI distribution; its pinned URL and checksum still require artifact review.
Developer-only dependencies and operating-system packages are outside this
check. Production release image scans cover a different surface and remain
required.

A clean source-lock audit does not prove that production is running those
versions. Verify deployed image identities and package versions after release.
