# Open-source packages

Each directory here is a standalone Apache-2.0 Python package that Lodge itself
runs on. Lodge installs these directories from source, so the code Lodge runs is
the code you see here. The packages are not on PyPI yet; from the repository
root, install one with:

```bash
pip install ./oss/lodge-egress
```

| Package | Import | What it is | How Lodge uses it |
| --- | --- | --- | --- |
| [`lodge-egress`](lodge-egress) | `lodge_egress` | SSRF-safe outbound HTTP: per-hop redirect authorization, connect-time address checks, capped bodies | Every server-side fetch of a caller-named URL. `backend/core/sandbox/egress.py` adds Lodge's conversation and project allowlist policy on top. |
| [`lodge-linkage`](lodge-linkage) | `lodge_linkage` | Fellegi-Sunter record linkage with random-pair u, a blocking-conditioned posterior, and an explicit undecided band | The binary FS pre-stage of entity resolution (`identity_resolution/candidates/probabilistic_fs.py` adds Lodge's contract config) and the free match-two-lists tool (`backend/modules/list_match`). |
| [`lodge-verbatim`](lodge-verbatim) | `lodge_verbatim` | Normalized verbatim quote matching with exact source offsets | Citation verification in `backend/modules/document_citations` and single-pass extraction. |
| [`lodge-mutation-gate`](lodge-mutation-gate) | `lodge_mutation_gate` | Mutation-tests only the guard lines a change adds (`lodge-mutation-gate` command) | `make mutation-gate`, `make mutate`, and the CI mutation gate, configured by `[tool.mutation-gate]` in the root `pyproject.toml`. |

## Rules for these directories

- A package never imports `backend`, `frontend`, or anything else in this
  repository. It depends only on what its own `pyproject.toml` declares.
- Tests and fixtures use placeholder data only (`example.com`, synthetic
  text). No customer, partner, or project names.
- A behavior change lands in the package, with its test in the package. Lodge
  keeps tests for its own policy and configuration on top.

## How Lodge installs them

- `backend/requirements.txt` and `backend/requirements.lock` list
  `./oss/lodge-egress`, `./oss/lodge-linkage` and `./oss/lodge-verbatim`.
  Paths resolve from the repository root, the same as the vendored wheels.
- `backend/requirements-dev.txt` lists `./oss/lodge-mutation-gate`. The Make
  targets and CI run it with `PYTHONPATH=oss/lodge-mutation-gate/src` (the
  `MUTATION_GATE` Make variable), so it needs no install there.
- The backend and sandbox-runner images copy all of `oss/` and install the
  `./oss/` lines of the lock in their own layer, after the third-party
  dependencies, so editing a package rebuilds only that layer.
  `oss/build-constraints.txt` pins the build backend used for that step.
- `scripts/dev-local-backend-runtime.sh` installs the same lock lines
  editable, so a source edit applies at once. Only a package's
  `pyproject.toml` is part of the venv key.
- `[tool.mutation-gate]` in the root `pyproject.toml` has one suite per
  package, so guard lines added here are mutation-tested against the
  package's own tests.

After adding a runtime package, list it in `backend/requirements.txt`, run
`make lock`, and add a mutation-gate suite for it. The images, release
manifest, and dev runtime pick it up from the lock.

## Testing

```bash
make oss-test
```

runs each package's suite in its own environment. CI runs the same in the
`Open-source packages` job whenever `oss/` files change.

## Publishing a package

The public repository of a package is a mirror of its directory here. Copy it
in as one fresh commit. Copy the
committed tree, never the working directory: a mutation run in progress (or
one that was killed) can leave a neutralized line on disk, and a surviving
mutant passes CI by definition.

```bash
git clone git@github.com:lodge-data/<package>.git /tmp/<package>
git -C /tmp/<package> rm -rq --ignore-unmatch .
git archive HEAD:oss/<package> | tar -x -C /tmp/<package>
cd /tmp/<package> && git add -A && git commit -m "<package> <version>" && git push origin main
```

Then follow the package's own `RELEASING.md`. Its workflows live in
`oss/<package>/.github/workflows`, which GitHub only reads from a repository
root, so they run in the mirror and not here.

A change to `lodge-linkage` statistics changes Lodge's verdicts too. Bump
`BINARY_FS_SCORER_REVISION` in
`backend/modules/ontology/identity_resolution/candidates/probabilistic_fs.py`
in the same change, so Lodge re-scores the verdicts the old version made.
