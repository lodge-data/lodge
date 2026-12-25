# Keep GPU serving sources in a verified archive, outside the API import path.
# Public open-core builds omit the private `training/` tree; when absent, emit
# empty placeholders so the backend image still builds cleanly while private
# builds keep strict SHA-256 verification of every reviewed training file.
FROM python:3.12-slim AS standard-runtime-source
WORKDIR /source
COPY backend/scripts/ops/package_standard_runtime.py ./package_standard_runtime.py
COPY backend/modules/modeling/native_verifier_sources.json ./native_verifier_sources.json
COPY backend/modules/modeling/standard_runtime_sources.json ./standard_runtime_sources.json
RUN --mount=type=bind,source=.,target=/ctx \
    mkdir -p /native/training && \
    if [ -d /ctx/training ] && [ -n "$(ls -A /ctx/training 2>/dev/null)" ]; then \
      python package_standard_runtime.py --source-root /ctx \
        --native-manifest /source/native_verifier_sources.json \
        --runtime-manifest /source/standard_runtime_sources.json \
        --native-root /native --archive /standard_runtime.tar.gz; \
    else \
      touch /standard_runtime.tar.gz; \
    fi

# ---------------------------------------------------------------------------
# Stage 1 -- Build the frontend
# ---------------------------------------------------------------------------
FROM node:25-alpine AS frontend

WORKDIR /build/frontend

# Cache frontend compilation by its source, SDK and dependency inputs.
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
COPY frontend/vendor/ ./vendor/
# npm 11.12.1 rejects the vendored file overrides in this npm 10 lockfile.
RUN npm install --global npm@10.9.2 && npm ci --ignore-scripts

COPY frontend/ ./
COPY sdks/typescript/src/ /build/sdks/typescript/src/
# The GPU graph renderer package; the network panes import its source.
COPY packages/gpu-graph/src/ /build/packages/gpu-graph/src/
ARG VITE_LODGE_DOCS_URL=https://docs.lodgelabs.ai
ENV VITE_LODGE_DOCS_URL=${VITE_LODGE_DOCS_URL}
# PostHog's public browser project key (phc_...) for the web app's product
# analytics. It ships in the page's JavaScript, so it is not a secret. The name
# keeps Docker's secret check meaningful for real ones. Empty (the default, and
# every self-hosted build) leaves analytics off in the browser.
ARG POSTHOG_PUBLIC_PROJECT=""
RUN NODE_OPTIONS="--max-old-space-size=4096" VITE_POSTHOG_KEY="$POSTHOG_PUBLIC_PROJECT" npm run build && node scripts/build-app-compiler.mjs /build/app-compiler

# ---------------------------------------------------------------------------
# Stage 2 -- Build Python wheels (build-essential stays here only)
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

# Build tools never ship, so this stage takes no security refresh: keeping it
# cached keeps the pip layer below cached whenever the lockfile is unchanged.
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        build-essential \
        libpq-dev \
        libxml2-dev \
        libxslt-dev \
        zlib1g-dev && \
    rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt backend/requirements.lock ./
COPY backend/vendor/unstructured-0.27.5-py3-none-any.whl ./backend/vendor/
COPY backend/vendor/en_core_web_sm-3.8.0-py3-none-any.whl ./backend/vendor/
RUN echo "1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85  backend/vendor/en_core_web_sm-3.8.0-py3-none-any.whl" | sha256sum -c -
# Install from the fully-resolved lockfile, not requirements.txt.
# Pip 26's backtracking resolver gives up with ``resolution-too-deep``
# on Lodge's combined dep graph (the spacy/unstructured chain plus
# airbyte-cdk's ~30 transitives push the search past pip's hard
# depth cap), even though a valid solution exists. The lockfile is
# pre-resolved by uv (`make lock`) and pinned to exact versions,
# so pip skips resolution entirely and installs in seconds.
RUN grep -vE '^\./oss/' requirements.lock > requirements.third-party.lock && \
    pip install --no-cache-dir --no-compile --timeout 120 --retries 10 --prefix=/install -r requirements.third-party.lock
# Lodge's own open-source packages (the ./oss/ lines of the lock) go in their
# own layer after the third-party install, with --no-deps because their
# dependencies are pinned in the lock. Editing a package then rebuilds only
# this layer, not the whole dependency install. PIP_CONSTRAINT pins the
# build backend pip installs to build them.
COPY oss/ ./oss/
RUN grep -E '^\./oss/' requirements.lock | awk '{print $1}' \
    | PIP_CONSTRAINT=oss/build-constraints.txt \
      xargs pip install --no-cache-dir --no-compile --timeout 120 --retries 10 --prefix=/install --no-deps

# ---------------------------------------------------------------------------
# Stage 3 -- Lean runtime image
# ---------------------------------------------------------------------------
# Copy only the supported Node executable needed for graph layout. Debian's
# nodejs package pulls an unused JavaScript toolchain into the Python service.
FROM node:24.21.0-bookworm-slim@sha256:0e0ff40c39bc087845bfb27465a0df4ea419520094bc35842ff83dd8cbe6f9b6 AS graph-runtime

FROM ghcr.io/astral-sh/uv:0.10.2@sha256:94a23af2d50e97b87b522d3cea24aaf8a1faedec1344c952767434f69585cbf9 AS package-resolver

# Strip commercial backend/enterprise/ in a disposable build stage so the
# Apache-2.0 Community image never contains enterprise files in any OCI layer.
FROM python:3.12-slim AS community-backend-src
COPY backend/ /src/backend/
RUN rm -rf /src/backend/enterprise

FROM python:3.12-slim AS backend-base

# The release sets this to a fingerprint of Debian's security and updates
# archives, so the upgrade below reruns exactly when Debian publishes fixes.
ARG SECURITY_REFRESH=manual

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Runtime libraries: libpq5 for psycopg, curl for healthcheck,
# postgresql-client for pg_dump (admin backup endpoint + scripts/dr/backup.sh).
# The copied Node binary runs d3-force-3d graph layout precompute.
# poppler-utils + tesseract-ocr provide the bounded page-level fallback for
# scanned PDFs that contain no embedded text. Lodge invokes OCR only after the
# fast Unstructured/pypdf paths return zero text.
# pandoc is the markdown → docx converter for the one-shot
# blocknote → docx migration script (backend/scripts/ops/migrate_blocknote_to_docx.py).
# It's ~120MB on disk but it's the only converter that round-trips
# markdown's GFM extensions (tables, footnotes, fenced code) into
# docx without lossy fallbacks — soffice's markdown import is far
# weaker on the same content shapes.
# bubblewrap + util-linux confine the run_python agent sandbox: bwrap gives
# the agent subprocess mount + network namespaces (read-only system tree,
# only the session jail writable); unshare is the network-only fallback.
# See backend/core/agent/run_python/sandbox_launch.py.
RUN : "$SECURITY_REFRESH" && \
    apt-get update && \
    apt-get upgrade -y && \
    apt-get install -y --no-install-recommends \
        libpq5 \
        libxml2 \
        libxslt1.1 \
        curl \
        poppler-utils \
        tesseract-ocr \
        pandoc \
        bubblewrap \
        util-linux \
        postgresql-client && \
    rm -rf /var/lib/apt/lists/*

# Create the non-root user and pre-create the backup and document blob mount
# points with the right ownership so the docker-compose named volumes inherit
# it on first mount (Docker named volumes inherit ownership from the mount
# point's existing permissions).
#
# /app/data is the local-filesystem object-storage root (default
# Settings.storage_root). The api + worker share a documentdata volume mounted
# here; pre-creating + chowning it ensures both uid-1000 services can write
# blobs without a manual post-deploy chown. Copies below use --chown instead of
# a trailing `chown -R`, which duplicated every file of /app into a new layer.
RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid 1000 --shell /bin/bash --create-home appuser && \
    mkdir -p /backups /app/data /worker-owners && \
    chown appuser:appuser /app /app/data /backups /worker-owners

# Copy pre-built Python packages from builder
COPY --from=builder /install /usr/local
COPY --from=graph-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=package-resolver /uv /usr/local/bin/uv
# Runtime dependencies are immutable; the build-stage installer is not needed.
RUN python -m pip uninstall --yes pip

# Bake the cl100k_base vocabulary that embedding input limits and chunk token
# counts use, so no container downloads it at runtime.
ENV TIKTOKEN_CACHE_DIR=/usr/local/share/tiktoken
RUN mkdir -p "$TIKTOKEN_CACHE_DIR" && \
    python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')" && \
    chmod -R a+rX "$TIKTOKEN_CACHE_DIR"

# Shared runtime assets (docs, runner host package, graph runtime, built frontend).
# Backend source trees are copied only in the target-specific stages below so
# the Community image never inherits backend/enterprise/ in any lower OCI layer.
# Served by the MCP server as its operating-instructions prompt (backend/api/mcp/prompts.py).
COPY --chown=appuser:appuser docs/api/coding-agent-prompt.md docs/api/coding-agents.md docs/api/public-apps.md ./docs/api/
COPY --chown=appuser:appuser docs/auth/authorization.md docs/auth/data-access.md ./docs/auth/
COPY --chown=appuser:appuser docs/project-branches.md ./docs/project-branches.md
COPY --chown=appuser:appuser pyproject.toml ./
# Served to customer GPU machines by /api/model-runners/host-package (sources and lock only).
COPY --chown=appuser:appuser services/lodge_runner_host/ ./services/lodge_runner_host/
COPY --from=standard-runtime-source --chown=appuser:appuser /standard_runtime.tar.gz ./services/lodge_runner_host/standard_runtime.tar.gz

# Copy the small d3-force runtime used by backend/core/network/d3_force_layout.mjs.
# The frontend build stage already installs the pinned package graph from
# package-lock.json; copying only these modules avoids shipping the whole
# frontend node_modules tree in the Python runtime image.
COPY --chown=appuser:appuser --from=frontend /build/frontend/node_modules/d3-force-3d ./node_modules/d3-force-3d
COPY --chown=appuser:appuser --from=frontend /build/frontend/node_modules/d3-binarytree ./node_modules/d3-binarytree
COPY --chown=appuser:appuser --from=frontend /build/frontend/node_modules/d3-dispatch ./node_modules/d3-dispatch
COPY --chown=appuser:appuser --from=frontend /build/frontend/node_modules/d3-octree ./node_modules/d3-octree
COPY --chown=appuser:appuser --from=frontend /build/frontend/node_modules/d3-quadtree ./node_modules/d3-quadtree
COPY --chown=appuser:appuser --from=frontend /build/frontend/node_modules/d3-timer ./node_modules/d3-timer
COPY --chown=appuser:appuser --from=frontend /build/frontend/node_modules/esbuild-wasm ./node_modules/esbuild-wasm
COPY --chown=appuser:appuser --from=frontend /build/app-compiler ./build/app-compiler

# Copy the compiled frontend into the static directory
COPY --chown=appuser:appuser --from=frontend /build/frontend/dist ./static/

EXPOSE 8000

# ---------------------------------------------------------------------------
# Stage 3a -- Full runtime image (Enterprise / source-visible)
# ---------------------------------------------------------------------------
FROM backend-base AS backend

# Copy full backend source code + audited native verifier training files
COPY --chown=appuser:appuser backend/ ./backend/
# Only the audited native verifier is importable by the API process.
COPY --from=standard-runtime-source --chown=appuser:appuser /native/training/ ./training/

# Add revision metadata after every expensive dependency and copy layer. A new
# commit SHA must identify the image without invalidating npm, pip, or apt cache.
ARG GIT_SHA=""
ENV LODGE_GIT_SHA=${GIT_SHA}
LABEL org.opencontainers.image.revision=${GIT_SHA} \
      org.opencontainers.image.source="https://github.com/lodge-data/lodge" \
      org.opencontainers.image.title="lodge-backend"

USER appuser

# `--proxy-headers` makes uvicorn honor X-Forwarded-Proto / X-Forwarded-For
# from nginx. Without it, request.url_for() generates http:// URLs even
# behind HTTPS, which breaks OAuth redirect URIs (Google rejects them).
# `--forwarded-allow-ips=*` is safe here: the api service has no `ports:`
# in docker-compose.yml, so :8000 is only reachable from nginx on the
# internal compose network. Never publish this port externally.
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "4", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-access-log"]


# The live-editing server for docker-compose.core.yml, which runs it from this
# image; the full stack builds docker/realtime/Dockerfile instead.
FROM node:25-alpine AS realtime-service
WORKDIR /realtime
COPY services/realtime/package.json services/realtime/package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts
COPY services/realtime/src ./src

# ---------------------------------------------------------------------------
# Stage 3b -- Pure Apache-2.0 Community Edition runtime image
# Copies only the stripped backend tree from community-backend-src so
# backend/enterprise/ is absent from every OCI layer.
# ---------------------------------------------------------------------------
FROM backend-base AS community

COPY --from=community-backend-src --chown=appuser:appuser /src/backend/ ./backend/
COPY --from=realtime-service --chown=appuser:appuser /realtime ./services/realtime/
COPY LICENSE /licenses/LICENSE
# Mount point for the secret key docker-compose.core.yml generates on first boot;
# a new named volume takes its ownership and mode from here.
# The realtime token has its own, so that service never sees the secret key.
RUN install -d -o appuser -g appuser -m 0700 /var/lib/lodge-secrets /var/lib/lodge-realtime

ARG GIT_SHA=""
ENV LODGE_GIT_SHA=${GIT_SHA} \
    LODGE_EDITION=community
LABEL org.opencontainers.image.revision=${GIT_SHA} \
      org.opencontainers.image.source="https://github.com/lodge-data/lodge" \
      org.opencontainers.image.title="lodge-core" \
      org.opencontainers.image.licenses="Apache-2.0"

USER appuser

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "4", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-access-log"]


# ---------------------------------------------------------------------------
# Stage 4 -- Nginx image with the frontend dist baked in
# ---------------------------------------------------------------------------
# Config-only nginx image. The frontend build is deliberately NOT baked in —
# it lives in the `frontend_dist` volume rewritten each deploy by the
# frontend-sync one-shot — so a frontend change never changes this image and
# the container holding ports 80/443 is never recreated by an ordinary
# deploy (docs/operations/zero-downtime-deploys.md §6).
#
# nginx.conf is mounted as a directory by Compose so a reviewed config change
# lands through `nginx -t` plus a graceful reload. The image contains only the
# patched nginx runtime; ordinary releases never replace the process holding
# ports 80/443.
FROM nginx:alpine@sha256:df221db836e1754089190208cee7eeda94f233197056426eda74a43ab1abeac2 AS nginx

# Upgrade alpine packages at build time to pick up CVE patches that
# nginx:alpine itself hasn't republished yet (e.g. zlib 1.3.2-r0 vs
# the 1.3.1-r2 the upstream tag still ships). Trivy in CI blocks on
# fixable HIGH/CRITICAL, so any unpatched base would fail the scan.
# ca-certificates: the /ingest proxy verifies PostHog's TLS chain against
# /etc/ssl/certs/ca-certificates.crt.
RUN apk upgrade --no-cache && apk add --no-cache ca-certificates && rm -rf /var/cache/apk/*
