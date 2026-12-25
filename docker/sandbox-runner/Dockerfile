FROM ghcr.io/astral-sh/uv:0.10.2@sha256:94a23af2d50e97b87b522d3cea24aaf8a1faedec1344c952767434f69585cbf9 AS package-resolver

FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

# Build tools never ship: no security refresh here, so pip stays cached.
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        build-essential \
        libpq-dev \
        libxml2-dev \
        libxslt-dev \
        zlib1g-dev && \
    rm -rf /var/lib/apt/lists/*

COPY backend/requirements.lock ./
COPY backend/vendor/unstructured-0.27.5-py3-none-any.whl ./backend/vendor/
COPY backend/vendor/en_core_web_sm-3.8.0-py3-none-any.whl ./backend/vendor/
RUN echo "1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85  backend/vendor/en_core_web_sm-3.8.0-py3-none-any.whl" | sha256sum -c -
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

FROM python:3.12-slim AS community-backend-src
COPY backend/ /src/backend/
RUN rm -rf /src/backend/enterprise

FROM python:3.12-slim AS runtime-base

ARG SECURITY_REFRESH=manual

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN : "$SECURITY_REFRESH" && \
    apt-get update && \
    apt-get upgrade -y && \
    apt-get install -y --no-install-recommends \
        bubblewrap \
        build-essential \
        util-linux \
        libpq5 \
        libxml2 \
        libxslt1.1 \
        pandoc && \
    rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local
COPY --from=package-resolver /uv /usr/local/bin/uv
RUN python -m pip uninstall --yes pip

# Pure Apache-2.0 Community sandbox runner (backend/enterprise/ absent from every OCI layer)
FROM runtime-base AS community
COPY --from=community-backend-src /src/backend/ ./backend/
COPY LICENSE /licenses/LICENSE
ENV LODGE_EDITION=community
LABEL org.opencontainers.image.title="lodge-sandbox-runner" \
      org.opencontainers.image.licenses="Apache-2.0"
CMD ["python", "-m", "backend.core.sandbox.runner_service"]

# Default production runtime stage (kept last so un-targeted builds default to full runtime)
FROM runtime-base AS runtime
COPY backend/ ./backend/
CMD ["python", "-m", "backend.core.sandbox.runner_service"]
