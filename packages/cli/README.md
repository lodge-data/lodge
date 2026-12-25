# `@lodge-labs/cli`

Developer and coding-agent CLI for Lodge.

Use `@lodge-labs/cli` when building or editing Lodge App Workspaces or external `@lodge-labs/sdk` applications from a local repository with your editor or coding agent (Claude Code, Codex, Cursor).

## Quick start

```bash
# Authenticate with a Lodge API key (Admin -> API Keys)
npx @lodge-labs/cli login --url https://your-lodge.example.com --api-key exk_...

# Or link an existing repo / pull a Lodge App Workspace
npx @lodge-labs/cli init --project <project-id> --branch <branch-id>
npx @lodge-labs/cli app pull <workspace-id-or-name>

# Regenerate strict TypeScript (or Python) ontology & operation types
npx @lodge-labs/cli types

# Run local dev proxy + Vite preview, validate guardrails, and push changes
npx @lodge-labs/cli app dev
npx @lodge-labs/cli app check
npx @lodge-labs/cli app push --verify-build
npx @lodge-labs/cli app publish --access organization
```

## Commands

- `lodge login` / `lodge whoami` — store or verify credentials (`~/.config/lodge/credentials.json` with `0600` permissions, or `LODGE_API_KEY` + `LODGE_BASE_URL`).
- `lodge status` — inspect active project, branch, project setup goal, and branch readiness warnings.
- `lodge init` — bind a local repo to a Lodge project/branch, generate typed ontology/operation bindings, and install `.lodge/AGENT_GUIDE.md` + `AGENTS.md`/`CLAUDE.md` pointers.
- `lodge instructions [topic]` — fetch Lodge's live canonical operating guidance (`apps`, `ontology`, `branches`, `access`, `library`, `platform`, `ui`, `learn`).
- `lodge types [--lang ts|python] [--out path]` — generate strict entity, relationship, and operation types from `GET /api/projects/{id}/ontology/effective` and `GET /api/ontology/operation-types`.
- `lodge branch list | create <name> | use <branch-id|main> | diff` — manage Lodge review branches and detect unnamed draft operations, unstaged changes, or untested operations before merge.
- `lodge app list | pull | dev | check | push | publish` — sync App Workspace source locally, run a localhost-only credential-safe proxy for Vite HMR, run mechanical pre-push guardrails, push exact file deltas with revision checks and `source_findings`, and publish with explicit access policy.
- `lodge fn list | pull | check | test | push` — pull Python ontology functions into `functions/*.py` alongside `functions/lodge_types.py`, run local syntax + transform-only policy checks, execute Lodge's remote `dry-run` / `dry-run-jobs` against unsaved local source, and push changes onto the active review branch (tracking branch copy-on-write IDs automatically).
