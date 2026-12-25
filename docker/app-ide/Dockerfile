FROM node:25-alpine AS openvscode-patches

WORKDIR /patches
COPY docker/app-ide/node-patches/package.json docker/app-ide/node-patches/package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund

FROM python:3.12-slim@sha256:646fb0bca3dd3ea1bcc6feb72c17ed16eed6e10cffc732fcc1478bd3e7f02d7b

ARG TARGETARCH
ARG OPENVSCODE_VERSION=1.109.5
ARG OPENVSCODE_SHA256_AMD64=b433bf4f0227321a7014d8460d10a8f958adc0f45aa79bd889e84e65e8f88363
ARG OPENVSCODE_SHA256_ARM64=36d9c14036489b63de84ebace837fcacf7e60e669a0dc715802c5443684ea4dc
# The release sets this to a fingerprint of Debian's security and updates
# archives, so the upgrade below reruns exactly when Debian publishes fixes.
ARG SECURITY_REFRESH=manual

RUN : "$SECURITY_REFRESH" \
    && apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
         bubblewrap ca-certificates curl git ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && case "$TARGETARCH" in \
         amd64) archive_arch=x64; archive_sha="$OPENVSCODE_SHA256_AMD64" ;; \
         arm64) archive_arch=arm64; archive_sha="$OPENVSCODE_SHA256_ARM64" ;; \
         *) echo "unsupported TARGETARCH: $TARGETARCH" >&2; exit 1 ;; \
       esac \
    && archive="openvscode-server-v${OPENVSCODE_VERSION}-linux-${archive_arch}.tar.gz" \
    && curl --fail --location --proto '=https' --tlsv1.2 \
         "https://github.com/gitpod-io/openvscode-server/releases/download/openvscode-server-v${OPENVSCODE_VERSION}/${archive}" \
         --output "/tmp/${archive}" \
    && echo "${archive_sha}  /tmp/${archive}" | sha256sum --check --strict \
    && mkdir -p /opt/openvscode-server \
    && tar --extract --gzip --file "/tmp/${archive}" --strip-components=1 \
         --directory /opt/openvscode-server \
    && rm "/tmp/${archive}" \
    && groupadd --gid 1000 app-ide \
    && useradd --create-home --uid 1000 --gid 1000 --shell /bin/sh app-ide

RUN rm -rf /opt/openvscode-server/node_modules/ip-address \
           /opt/openvscode-server/node_modules/picomatch \
           /opt/openvscode-server/node_modules/undici

COPY --from=openvscode-patches /patches/node_modules/ip-address /opt/openvscode-server/node_modules/ip-address
COPY --from=openvscode-patches /patches/node_modules/picomatch /opt/openvscode-server/node_modules/picomatch
COPY --from=openvscode-patches /patches/node_modules/undici /opt/openvscode-server/node_modules/undici
COPY --from=openvscode-patches /patches/node_modules/@types/react /opt/openvscode-server/lodge-types/node_modules/@types/react
COPY --from=openvscode-patches /patches/node_modules/csstype /opt/openvscode-server/lodge-types/node_modules/csstype

COPY docker/app-ide/curate-workbench.py /tmp/curate-workbench.py

RUN python /tmp/curate-workbench.py /opt/openvscode-server \
    && rm /tmp/curate-workbench.py \
    && rm -rf /opt/openvscode-server/extensions/mermaid-chat-features \
              /opt/openvscode-server/node_modules/@anthropic-ai/sandbox-runtime \
              /opt/openvscode-server/node_modules/lodash-es \
              /opt/openvscode-server/node_modules/shell-quote \
              /opt/openvscode-server/node_modules/zod \
    && chown -R root:root /opt/openvscode-server \
    && chmod -R a-w /opt/openvscode-server

COPY docker/app-ide/lodge-save-bridge /opt/openvscode-server/extensions/lodge-save-bridge
COPY docker/app-ide/requirements.lock /tmp/app-ide-requirements.lock

USER root
RUN chown -R root:root /opt/openvscode-server/extensions/lodge-save-bridge \
    && chmod -R a-w /opt/openvscode-server/extensions/lodge-save-bridge \
    && pip install --no-cache-dir --no-compile --no-deps --only-binary=:all: \
         --require-hashes -r /tmp/app-ide-requirements.lock \
    && rm /tmp/app-ide-requirements.lock

COPY backend/app_ide_runtime/ /app/backend/app_ide_runtime/

WORKDIR /app

# The public gateway is unprivileged. Compose overrides this user only for the
# separate networkless runtime launcher that creates bubblewrap namespaces.
USER app-ide

HEALTHCHECK --interval=15s --timeout=5s --retries=3 --start-period=10s \
  CMD curl --fail http://127.0.0.1:8091/healthz || exit 1

CMD ["uvicorn", "backend.app_ide_runtime.gateway:create_app", "--factory", \
     "--host", "0.0.0.0", "--port", "8091", "--no-access-log"]
