.PHONY: dev dev-detach dev-local dev-local-down dev-local-clean dev-local-status dev-local-logs dev-local-firecrawl dev-local-firecrawl-down dev-local-api dev-local-frontend dev-local-realtime dev-local-db ontology-scale-disposable-db-local build up down external-check external-up-control external-up-worker external-down migrate migrate-local seed seed-local test test-backend test-backend-local test-branch-sacred test-access-boundaries test-frontend lint lint-backend lint-backend-local lint-frontend architecture-check architecture-check-local typecheck typecheck-backend-local agent-test-plan hooks-install agent-env-install workspace-create workspace-list impact who mutation-gate oss-test dev-stacks nginx-verify verify-webkit mutate check-deployed-config public-sdk-generate public-sdk-check clean logs shell db-shell security-scan ci

UV_RUN_BACKEND = uv run --no-project --python 3.12 --with-requirements backend/requirements.lock
UV_RUN_BACKEND_DEV = $(UV_RUN_BACKEND) --with-requirements backend/requirements-dev.txt
UV_RUN_RUFF = uv run --no-project --with ruff
UV_RUN_MYPY = $(UV_RUN_BACKEND_DEV) --with mypy --with types-aiofiles
BACKEND_TEST_SUITES = acceptance api contracts core integration modules ontology perf scripts unit workers

# Targets that need tooling the public repository does not carry.
-include Makefile.private

.PHONY: database-diagram database-diagram-check database-diagram-test
DATABASE_DIAGRAM_PYTHON = uv run --no-project --python 3.12 --with-requirements backend/requirements.lock python

# ---------------------------------------------------------------------------
# Development
# ---------------------------------------------------------------------------

dev: ## Start the full stack in development mode (hot-reload, no nginx)
	docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build

database-diagram: ## Regenerate the private database ER diagrams
	$(DATABASE_DIAGRAM_PYTHON) scripts/database_diagram.py

database-diagram-check: ## Check that database ER diagrams match the models
	$(DATABASE_DIAGRAM_PYTHON) scripts/database_diagram.py --check

database-diagram-test: ## Verify ER diagram relationship semantics
	$(DATABASE_DIAGRAM_PYTHON) -m unittest discover -s scripts/tests -p test_database_diagram.py

dev-detach: ## Same as dev, but detached
	docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build -d

dev-local: ## Start host-native API/worker/scheduler/frontend/realtime plus Firecrawl
	./scripts/dev-local-stack.sh up

dev-local-down: ## Stop host-native local stack processes, Redis, and Firecrawl
	./scripts/dev-local-stack.sh down

dev-local-clean: ## Stop host-native local stack and remove local pid/log files
	./scripts/dev-local-stack.sh clean

dev-local-status: ## Show host-native local stack and Firecrawl status
	./scripts/dev-local-stack.sh status

dev-local-logs: ## Tail host-native local API/worker/scheduler/frontend/realtime logs
	./scripts/dev-local-stack.sh logs

dev-local-firecrawl: ## Start local Firecrawl sidecar on 127.0.0.1:3002
	./scripts/dev-local-firecrawl.sh up

dev-local-firecrawl-down: ## Stop local Firecrawl sidecar
	./scripts/dev-local-firecrawl.sh down

dev-local-db: ## Create the per-worktree local Postgres database/extensions
	./scripts/dev-local-db.sh

ontology-scale-disposable-db-local: ## Run ontology scale harness in a temporary migrated local DB; pass args via ARGS="..."
	@./scripts/dev-local-env.sh -- $(UV_RUN_BACKEND) python -m backend.scripts.ontology.ontology_e2e_scale_disposable_db $(ARGS)

dev-local-api: ## Start the FastAPI app on a host-native auto-selected port
	./scripts/dev-local-api.sh

dev-local-frontend: ## Start Vite on a host-native auto-selected port
	./scripts/dev-local-frontend.sh

dev-local-realtime: ## Start the Hocuspocus realtime server host-native
	./scripts/dev-local-realtime.sh

# ---------------------------------------------------------------------------
# Production
# ---------------------------------------------------------------------------

build: ## Build all Docker images
	docker compose build

up: ## Start the production stack
	docker compose up -d

down: ## Stop the stack (preserve volumes)
	docker compose down

external-check: ## Validate the external data-plane Compose topology and cloud settings
	python3 scripts/external_data_plane_check.py

external-up-control: external-check ## Start the lean API/control plane without local DB, Redis, OpenSearch, or workers
	docker compose -f docker-compose.yml -f docker-compose.external.yml up -d --build api uno collabora sandbox-runner scheduler realtime nginx

external-up-worker: external-check ## Start worker compute separately from the API host
	docker compose -f docker-compose.yml -f docker-compose.external.yml up -d --build worker uno sandbox-runner

external-down: ## Stop external-topology services on this host (preserve volumes)
	docker compose -f docker-compose.yml -f docker-compose.external.yml down

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

migrate: ## Run Alembic database migrations
	docker compose -f docker-compose.yml -f docker-compose.dev.yml exec api alembic -c backend/alembic.ini upgrade head

migrate-local: ## Run Alembic migrations against the host-native local DB
	./scripts/dev-local-env.sh -- $(UV_RUN_BACKEND) alembic -c backend/alembic.ini upgrade head

migration: ## Auto-generate a new Alembic migration (usage: make migration msg="add users table")
	docker compose -f docker-compose.yml -f docker-compose.dev.yml exec api alembic -c backend/alembic.ini revision --autogenerate -m "$(msg)"

seed: ## Seed the database with default admin user and project
	docker compose -f docker-compose.yml -f docker-compose.dev.yml exec -e LODGE_SEED_ADMIN_PASSWORD=admin -e LODGE_SEED_USER_PASSWORD=password api python -m backend.scripts.seeds.seed

seed-local: ## Seed the host-native local DB with admin@lodge.local/admin
	# Seeding sets up the database, like migrations, so it connects as the owner.
	LODGE_LOCAL_RUNTIME_ROLE= ./scripts/dev-local-env.sh -- $(UV_RUN_BACKEND) python -m backend.scripts.seeds.seed

db-shell: ## Open a psql shell inside the database container
	docker compose exec db psql -U $${POSTGRES_USER:-lodge} -d $${POSTGRES_DB:-lodge}

# ---------------------------------------------------------------------------
# Dependency lockfile
# ---------------------------------------------------------------------------
# The Docker build installs from backend/requirements.lock (not
# requirements.txt) because pip 26's resolver hits resolution-too-deep
# on Lodge's combined dep graph. Regenerate the lockfile any time you
# edit requirements.txt:

lock: ## Regenerate backend/requirements.lock from requirements.txt
	docker run --rm -v "$$(pwd):/app" -w /app python:3.12-slim sh -c \
	  "pip install --quiet uv==0.5.11 && uv pip compile backend/requirements.txt --python-version 3.12 -o backend/requirements.lock"

# ---------------------------------------------------------------------------
# Testing
# ---------------------------------------------------------------------------

test: test-backend test-frontend ## Run all tests

test-backend: ## Run backend tests with pytest
	@set -e; for suite in $(BACKEND_TEST_SUITES); do \
		docker compose exec api python -m pytest backend/tests/$$suite -v --tb=short; \
	done

test-backend-local: ## Run backend tests from the host against the per-worktree test DB
	./scripts/dev-local-env.sh -- bash -c 'set -e; for suite in $(BACKEND_TEST_SUITES); do TEST_DATABASE_URL="$${TEST_DATABASE_URL:-$$LODGE_TEST_DATABASE_URL}" $(UV_RUN_BACKEND_DEV) pytest backend/tests/$$suite -v --tb=short; done'

test-branch-sacred: ## Branch/merge release gate: Main must read what the branch showed (never skipped)
	./scripts/dev-local-env.sh -- bash -c 'TEST_DATABASE_URL="$${TEST_DATABASE_URL:-$$LODGE_TEST_DATABASE_URL}" $(UV_RUN_BACKEND_DEV) pytest backend/tests/acceptance/branches backend/tests/contracts/architecture/test_branch_sacred_gate_contract.py -m sacred --strict-markers -p no:cacheprovider -q -rfEXx'

test-access-boundaries: ## Access release gate: contracts plus behavioral bypass mutations
	./scripts/dev-local-env.sh -- bash -c 'set -e; export TEST_DATABASE_URL="$${TEST_DATABASE_URL:-$$LODGE_TEST_DATABASE_URL}"; $(UV_RUN_BACKEND_DEV) pytest backend/tests/contracts/access backend/tests/contracts/agent backend/tests/contracts/architecture/test_api_surface_inventory_contract.py backend/tests/contracts/architecture/test_access_boundary_gate_contract.py backend/tests/integration/access/test_release_access_activation.py backend/tests/integration/admin/test_worker_principal_pool.py backend/tests/integration/branches/test_branch_data_access_inheritance.py backend/tests/integration/access/test_history_data_access_inheritance.py backend/tests/integration/access/test_history_payload_access.py backend/tests/integration/access/test_history_graph_input_access.py backend/tests/integration/access/test_history_access_concurrency.py backend/tests/integration/access/test_history_access_mutations.py backend/tests/integration/access/test_history_access_upgrade.py backend/tests/integration/branches/test_history_branch_promotion.py backend/tests/integration/misc/test_history_write_lock_budget.py backend/tests/integration/access/test_runtime_role_authority.py scripts/tests/test_access_boundary_evidence.py -q; $(UV_RUN_BACKEND_DEV) python scripts/security/verify-agent-access-boundaries.py --evidence-dir /tmp/lodge-access-boundary-mutations-$(notdir $(CURDIR))'

test-frontend: ## Run frontend tests with vitest
	cd frontend && npm run test -- --run

# ---------------------------------------------------------------------------
# Linting & Formatting
# ---------------------------------------------------------------------------

lint: lint-backend lint-frontend ## Run all linters

lint-backend: ## Lint Python code with ruff
	docker compose exec api python -m ruff check backend/ scripts/check_architecture.py

lint-backend-local: ## Lint Python code and the migration chain from the host
	./scripts/dev-local-env.sh -- $(UV_RUN_RUFF) ruff check backend/ scripts/check_architecture.py
	python3 scripts/check_migrations.py

lint-frontend: ## Lint frontend code with eslint
	cd frontend && npx eslint src/

architecture-check: ## Check backend import boundaries
	docker compose exec api python scripts/check_architecture.py

architecture-check-local: ## Check backend import boundaries from the host
	python3 scripts/check_architecture.py

format: ## Auto-format all code
	docker compose exec api python -m ruff format backend/ scripts/check_architecture.py
	cd frontend && npx prettier --write "src/**/*.{ts,tsx,css}"

typecheck: ## Run type checks (mypy + tsc against tsconfig.app.json)
	docker compose exec api python -m mypy backend/ --ignore-missing-imports
	# tsconfig.json is a references-only root with "files": [] -- a bare
	# `tsc --noEmit` against it checks nothing and always passes. The build
	# checks tsconfig.app.json, so this must too.
	cd frontend && npm run typecheck

typecheck-backend-local: ## Run backend mypy from the host
	./scripts/dev-local-env.sh -- $(UV_RUN_MYPY) mypy backend/ --ignore-missing-imports

# ---------------------------------------------------------------------------
# Security scanning
# ---------------------------------------------------------------------------
# Runs pip-audit + bandit + license-allowlist + npm audit. Exit
# 0 only when every scanner is clean. The wrapper runs against
# the host venv (not inside docker) so an operator can invoke it
# during a PR without the stack running.

security-scan: ## Run dep CVE / SAST / license scanners
	bash scripts/security/security-scan.sh

agent-test-plan: ## Suggest focused local checks for changed files
	./scripts/agent-test-plan.py --base origin/main

# ---------------------------------------------------------------------------
# Local CI. Mirrors the required GitHub Actions gates and remains
# the fastest way to prove a PR before pushing to the self-hosted runner.

ci: lint architecture-check typecheck test security-scan ## Run the full local CI gate

# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

logs: ## Tail logs from all services
	docker compose logs -f

shell: ## Open a bash shell inside the api container
	docker compose exec api bash

clean: ## Stop the stack and remove all volumes
	docker compose down -v --remove-orphans

agent-env-install: hooks-install ## Install the `lodge` command on PATH and the git hooks
	@mkdir -p $(HOME)/.local/bin
	@cp scripts/lodge-shim $(HOME)/.local/bin/lodge
	@chmod +x $(HOME)/.local/bin/lodge
	@echo "installed: $(HOME)/.local/bin/lodge"
	@command -v lodge >/dev/null || echo "WARNING: $(HOME)/.local/bin is not on PATH"
	@lodge doctor || true

workspace-create: ## Warm isolated worktree with its own ports and database (usage: make workspace-create NAME=x)
	@python3 scripts/lodge/main.py workspace create $(NAME)

# The gate runs from source: it has no runtime dependencies, so it needs no install.
MUTATION_GATE := PYTHONPATH=oss/lodge-mutation-gate/src python3 -m lodge_mutation_gate

mutation-gate: ## Check the guard lines this change ADDS are actually covered
	@$(MUTATION_GATE) gate --base $(or $(BASE),origin/main)

oss-test: ## Run the test suite of every package Lodge publishes from oss/
	@set -e; for pkg in oss/*/; do \
	  echo "== $$pkg"; \
	  (cd "$$pkg" && uv run --no-project --python 3.12 --with-editable . --with 'pytest>=8' python -m pytest -q -p no:cacheprovider); \
	done

impact: ## What the current change puts at risk, as commands to run
	@python3 scripts/lodge/main.py impact

who: ## Every place a concept lives, in every spelling (usage: make who TERM=app_ide_public_origin)
	@python3 scripts/lodge/main.py who $(TERM)

workspace-list: ## List agent workspaces and the ports they own
	@python3 scripts/lodge/main.py workspace list

hooks-install: ## Install the repo's git hooks for every worktree
	git config core.hooksPath scripts/hooks
	@echo "core.hooksPath -> scripts/hooks (shared by every worktree of this repo)"

dev-stacks: ## Show which worktrees are currently serving a live dev stack
	@./scripts/dev-stack-registry.sh list

nginx-verify: ## Boot the real nginx.conf, assert host routing, and run the production smoke against it
	python3 scripts/nginx/nginx_verify.py --smoke
	python3 scripts/nginx/nginx_verify_replay.py

check-deployed-config: ## Check a deployed host's policies name origins a browser can load
	python3 scripts/check_deployed_config.py --host $(or $(HOST),lodgeplatform.com)

verify-webkit: ## Load URLs in WebKit, the engine Lodge keeps breaking on (usage: make verify-webkit URLS="https://...")
	node scripts/smoke/verify-webkit.mjs $(URLS)

mutate: ## Check a line is actually covered (usage: make mutate FILE=... CONTAINS=... TEST="..." CWD=frontend)
	$(MUTATION_GATE) mutate --file $(FILE) --contains $(CONTAINS) --test $(TEST) --cwd $(or $(CWD),.)

public-sdk-generate: ## Regenerate the reviewed customer spec and TypeScript/Python clients
	./scripts/generate-public-sdks

public-sdk-check: ## Fail when the reviewed spec or generated clients drifted
	./scripts/generate-public-sdks
	git diff --exit-code -- docs/public-openapi.json sdks/generated
	@untracked="$$(git ls-files --others --exclude-standard -- sdks/generated)"; \
	if [ -n "$$untracked" ]; then echo "Generated files not committed:"; echo "$$untracked"; exit 1; fi

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

.DEFAULT_GOAL := help
