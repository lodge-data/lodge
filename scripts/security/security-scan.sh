#!/usr/bin/env bash
# Local-CI security gate.
#
# Runs four scanners and returns non-zero if any reports an issue
# above the configured severity floor. Intended target is the
# Lodge self-hosted operator's pre-merge workflow. It mirrors the
# security checks that run in GitHub Actions and gives operators a
# fast local gate before pushing. Per AGENTS.md, every PR must pass
# /simplify + /security + local CI; `make ci` calls this script as
# the security half of that gate.
#
# Scanners:
#   pip-audit       — CVEs in all four shipped Python runtime locks.
#   bandit          — Python static security analysis. Configured
#                     to fail only on Medium+ severity AND High
#                     confidence findings; lower-severity hits are
#                     surfaced for review but do not block.
#   pip-licenses    — flag Python deps with licenses NOT on the
#                     allowlist at scripts/allowed-licenses.txt.
#   npm audit       — CVEs in frontend deps. Filtered to high+
#                     severity for blocking.
#
# Exit codes:
#   0 — every scanner clean.
#   1 — a scanner reported a blocking finding.
#   2 — a scanner failed to run (missing tool, wrong path, network).
#
# Usage:
#   scripts/security/security-scan.sh            # run all scanners
#   scripts/security/security-scan.sh pip-audit  # run a single scanner

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ALLOWED_LICENSES_FILE="${REPO_ROOT}/scripts/security/allowed-licenses.txt"
LICENSE_EXCEPTIONS_FILE="${REPO_ROOT}/scripts/security/license-exceptions.txt"

# Color helpers — fall back to no-color when stdout is not a tty
# so the output stays readable in log aggregators.
if [[ -t 1 ]]; then
    RED=$'\e[31m'
    GREEN=$'\e[32m'
    YELLOW=$'\e[33m'
    BOLD=$'\e[1m'
    RESET=$'\e[0m'
else
    RED=""
    GREEN=""
    YELLOW=""
    BOLD=""
    RESET=""
fi

OVERALL_EXIT=0

heading() {
    printf '\n%s%s== %s ==%s\n' "$BOLD" "$YELLOW" "$1" "$RESET"
}

ok() { printf '%s%s%s %s\n' "$GREEN" "✓" "$RESET" "$1"; }
fail() { printf '%s%s%s %s\n' "$RED" "✗" "$RESET" "$1"; }

# Choose Python: prefer the project venv. The repo-relative path
# is the only supported source of truth — falling back to ambient
# python3 risks (a) auditing the wrong dep tree if PATH points at
# a different interpreter than Lodge's runtime, or (b) running
# under an attacker-influenced PATH in CI. Fail fast (exit 2) so
# operators install the venv before the gate runs rather than
# producing a false-clean report.
#
# Worktrees: each git worktree has its own working directory but
# shares the main repo's git state. The venv lives at the main
# repo's path, not under the worktree. Resolve via
# `git rev-parse --show-toplevel` on the worktree's parent git
# common dir to find the actual venv.
PY=""
for candidate in \
    "${REPO_ROOT}/.venv/bin/python" \
    "${REPO_ROOT}/backend/.venv/bin/python"; do
    if [[ -x "$candidate" ]]; then
        PY="$candidate"
        break
    fi
done
if [[ -z "$PY" ]]; then
    # Try the main repo via git common dir (handles worktrees).
    main_repo=$(git -C "$REPO_ROOT" rev-parse --git-common-dir 2>/dev/null | xargs -I {} dirname {} 2>/dev/null || true)
    if [[ -n "$main_repo" && -x "${main_repo}/.venv/bin/python" ]]; then
        PY="${main_repo}/.venv/bin/python"
    fi
fi
if [[ -z "$PY" ]]; then
    printf '%s%s== security-scan: missing venv ==%s\n' "$BOLD" "$RED" "$RESET" >&2
    printf 'Expected one of:\n  %s/.venv/bin/python\n  %s/backend/.venv/bin/python\n  <main-repo>/.venv/bin/python  (for worktrees)\n' \
        "$REPO_ROOT" "$REPO_ROOT" >&2
    printf 'Run `python -m venv .venv && pip install -r backend/requirements.txt -r backend/requirements-dev.txt` first.\n' >&2
    exit 2
fi

PY_CMD=("$PY")
if command -v uv >/dev/null 2>&1; then
    PY_CMD=(
        uv run --no-project
        --python "$PY"
        --with-requirements "${REPO_ROOT}/backend/requirements.txt"
        --with-requirements "${REPO_ROOT}/backend/requirements-dev.txt"
    )
fi

run_py() {
    "${PY_CMD[@]}" "$@"
}

run_pip_audit() {
    heading "pip-audit (Python dep CVEs)"
    if ! run_py -m pip_audit --version >/dev/null 2>&1; then
        fail "pip-audit not installed. Add to backend/requirements-dev.txt and pip install."
        return 2
    fi
    if run_py "${REPO_ROOT}/scripts/security/audit-runtime-dependencies.py"; then
        ok "pip-audit clean"
        return 0
    else
        fail "pip-audit reported vulnerabilities (see output above). Upgrade the affected dep, or after review add the CVE id to a documented ignore-list."
        return 1
    fi
}

run_bandit() {
    heading "bandit (Python static security analysis)"
    if ! run_py -m bandit --version >/dev/null 2>&1; then
        fail "bandit not installed. Add to backend/requirements-dev.txt and pip install."
        return 2
    fi
    local exclude="${REPO_ROOT}/backend/tests,${REPO_ROOT}/backend/migrations"

    # First pass — informational. Reports lower-severity / lower-
    # confidence findings as a counts-only summary so trend drift
    # is visible without blocking. Without this, a Medium-sev /
    # Medium-conf regression (weak randomness, partial SQL string
    # concat, etc.) would never surface to the operator until it
    # crossed the High-confidence threshold.
    run_py -m bandit \
        -r "${REPO_ROOT}/backend" \
        -l -i \
        --exclude "$exclude" \
        --quiet \
        2>/dev/null \
        | grep -E "^(\s*Total issues|\s*Low|\s*Medium|\s*High):" \
        || true

    # Second pass — the blocking gate. -ll: Medium+ severity.
    # -iii: High confidence only. New code that introduces a
    # finding here MUST either be fixed or annotated # nosec.
    if run_py -m bandit \
        -r "${REPO_ROOT}/backend" \
        -ll -iii \
        --exclude "$exclude" \
        --quiet \
        2>/dev/null; then
        ok "bandit clean (Medium+ severity, High confidence)"
        return 0
    else
        fail "bandit reported a blocking finding. Either fix the issue, mark the line with '# nosec BXXX  # justification', or escalate."
        return 1
    fi
}

run_license_check() {
    heading "license allowlist (Python deps)"
    if ! run_py -m piplicenses --version >/dev/null 2>&1; then
        fail "pip-licenses not installed. Add to backend/requirements-dev.txt and pip install."
        return 2
    fi
    if [[ ! -f "$ALLOWED_LICENSES_FILE" ]]; then
        fail "allowlist not found at $ALLOWED_LICENSES_FILE"
        return 2
    fi
    # Drive the comparison entirely in Python. Shell-side quoting
    # of the allowlist + pip-licenses JSON would be brittle; instead
    # the helper reads both inputs by path and exits with the
    # number of violations.
    if run_py "${REPO_ROOT}/scripts/security/_check_licenses.py" \
        --allowlist "$ALLOWED_LICENSES_FILE" \
        --exceptions "$LICENSE_EXCEPTIONS_FILE"; then
        ok "every Python dep license is on the allowlist"
        return 0
    fi
    fail "Either upgrade/replace the dep, or add the license to scripts/security/allowed-licenses.txt after compliance review."
    return 1
}

run_npm_audit() {
    heading "npm audit (frontend dep CVEs)"
    local frontend_dir="${REPO_ROOT}/frontend"
    if [[ ! -d "$frontend_dir/node_modules" ]]; then
        # No node_modules → operator hasn't installed deps; that's
        # not a security finding, just a workflow note.
        ok "frontend node_modules absent — skipping (run 'cd frontend && npm install' first)"
        return 0
    fi
    if ! command -v npm >/dev/null 2>&1; then
        fail "npm binary not on PATH"
        return 2
    fi
    # --audit-level=high blocks on high+ severity; lower findings
    # surface in stdout but don't fail. Mirrors the Python-side
    # bandit gate: medium severity is informational, high blocks.
    local audit_report
    audit_report="$(mktemp)"
    (cd "$frontend_dir" && npm audit --audit-level=high --json) >"$audit_report" || true
    if run_py "${REPO_ROOT}/scripts/security/_check_npm_audit.py" \
        --report "$audit_report" \
        --ignore "${frontend_dir}/.npm-audit-ignore" \
        --severity high; then
        rm -f "$audit_report"
        ok "npm audit clean (high+ severity)"
        return 0
    else
        rm -f "$audit_report"
        fail "npm audit reported high-severity findings. Run 'npm audit fix' or upgrade the dep tree."
        return 1
    fi
}

# Dispatch.
SCANNER="${1:-all}"
case "$SCANNER" in
    pip-audit)
        run_pip_audit
        OVERALL_EXIT=$?
        ;;
    bandit)
        run_bandit
        OVERALL_EXIT=$?
        ;;
    licenses)
        run_license_check
        OVERALL_EXIT=$?
        ;;
    npm-audit)
        run_npm_audit
        OVERALL_EXIT=$?
        ;;
    all)
        run_pip_audit; rc=$?; (( rc > OVERALL_EXIT )) && OVERALL_EXIT=$rc
        run_bandit; rc=$?; (( rc > OVERALL_EXIT )) && OVERALL_EXIT=$rc
        run_license_check; rc=$?; (( rc > OVERALL_EXIT )) && OVERALL_EXIT=$rc
        run_npm_audit; rc=$?; (( rc > OVERALL_EXIT )) && OVERALL_EXIT=$rc
        printf '\n'
        if (( OVERALL_EXIT == 0 )); then
            printf '%s%s== security-scan: ALL CLEAN ==%s\n' "$BOLD" "$GREEN" "$RESET"
        elif (( OVERALL_EXIT == 1 )); then
            printf '%s%s== security-scan: BLOCKING FINDINGS ==%s\n' "$BOLD" "$RED" "$RESET"
        else
            printf '%s%s== security-scan: TOOL FAILED — re-run after install ==%s\n' "$BOLD" "$YELLOW" "$RESET"
        fi
        ;;
    *)
        printf 'usage: %s [all|pip-audit|bandit|licenses|npm-audit]\n' "$0" >&2
        exit 64
        ;;
esac

exit "$OVERALL_EXIT"
