# Sibling container that scripts headless LibreOffice over the UNO
# bridge. Lodge's api + worker call into this container's HTTP API to
# perform surgical edits on docx files (find/replace, append-paragraph,
# insert-comment) and to convert between formats (docx <-> pdf/html/txt/odt)
# and extract plaintext for the search-indexing pipeline.
#
# This container holds no Lodge secrets and no database credentials.
# It is reachable only from the internal Docker network. Authn is a
# bearer-token shared secret (LODGE_UNO_TOKEN) verified on every
# non-health request.
#
# Debian bookworm-slim is the smallest base that ships a recent
# LibreOffice with the python3-uno bridge package wired up to the
# system python.
FROM debian:bookworm-slim@sha256:3783cc01769c7b2b1b83a5c5ad96c815348e28ed7da68e2e3687004faa906251

# - libreoffice-core + libreoffice-writer: the Writer engine (docx)
# - libreoffice-impress: the Impress engine (pptx) — required for the agent's
#   pptx deck render/convert path; without it soffice returns None on load
# - libreoffice-script-provider-python + python3-uno: bridge python3 to UNO
# - python3-venv + python3-pip: needed to install fastapi/uvicorn cleanly
#   under PEP 668's externally-managed-environment policy
# - curl + ca-certificates: healthcheck + outbound TLS for pip
# - fonts-liberation: metric-compatible substitutes for Arial/Times/Courier
# - fonts-crosextra-carlito + fonts-crosextra-caladea: metric-compatible
#   substitutes for Calibri and Cambria (the modern Office defaults). Without
#   these, soffice lays out Calibri/Cambria text with a fallback font's wrong
#   metrics, producing garbled mid-word gaps in the rendered preview even
#   though the delivered file is fine. fontconfig aliases Calibri->Carlito and
#   Cambria->Caladea automatically once they are installed.
# - tini: proper PID 1 so backgrounded soffice gets reaped on shutdown
# The release sets this to a fingerprint of Debian's security and updates
# archives, so the upgrade below reruns exactly when Debian publishes fixes.
ARG SECURITY_REFRESH=manual

RUN : "$SECURITY_REFRESH" \
    && apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
    libreoffice-core \
    libreoffice-writer \
    libreoffice-impress \
    libreoffice-script-provider-python \
    python3-uno \
    python3-venv \
    python3-pip \
    fonts-liberation \
    fonts-crosextra-carlito \
    fonts-crosextra-caladea \
    curl \
    ca-certificates \
    tini \
    && rm -rf /var/lib/apt/lists/*

# Venv with --system-site-packages so it inherits python3-uno (which
# lives in /usr/lib/python3/dist-packages and is not pip-installable).
# Without --system-site-packages, `import uno` inside the venv fails.
RUN python3 -m venv --system-site-packages /opt/venv
ENV PATH=/opt/venv/bin:$PATH

# FastAPI + uvicorn + python-multipart (for file upload form fields).
RUN pip install --no-cache-dir \
    'fastapi==0.136.1' \
    'uvicorn[standard]==0.46.0' \
    'python-multipart==0.0.32' \
    && pip uninstall --yes pip setuptools wheel \
    && rm -rf /usr/lib/python3/dist-packages/setuptools \
              /usr/lib/python3/dist-packages/setuptools-*.dist-info

# Non-root user. UID 3000 to stay distinct from the api's 1000 and the
# kernel's 2000 — makes file ownership unambiguous if anyone ever
# bind-mounts a directory in.
RUN useradd --uid 3000 --shell /bin/bash --create-home unouser \
    && mkdir -p /home/unouser/.config/libreoffice \
    && chown -R unouser:unouser /home/unouser

# Pre-create soffice's user profile dir as the runtime user. Without
# this, soffice initializes a fresh profile on first run, which races
# with the healthcheck for ~5-10 seconds.
USER unouser
RUN soffice --headless --norestore --nologo --nodefault --terminate_after_init || true
USER root

# Seed the profile with hardened security defaults: macros disabled,
# external links never auto-updated, update-checker off, telemetry off.
# Defense-in-depth on top of --headless: a malicious docx uploaded to
# the agent's surgical-edit path must not execute embedded macros or
# trigger outbound fetches when LibreOffice opens it. See the .xcu
# header for per-key rationale.
COPY docker/uno/registrymodifications.xcu /home/unouser/.config/libreoffice/4/user/registrymodifications.xcu
RUN chown unouser:unouser /home/unouser/.config/libreoffice/4/user/registrymodifications.xcu \
    && chmod 644 /home/unouser/.config/libreoffice/4/user/registrymodifications.xcu

COPY docker/uno/app /opt/uno/app
COPY docker/uno/entrypoint.sh /opt/uno/entrypoint.sh
RUN chmod +x /opt/uno/entrypoint.sh && chown -R unouser:unouser /opt/uno

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/uno

WORKDIR /opt/uno

USER unouser

EXPOSE 9100

# Healthcheck is defined in docker-compose.yml (not here) so all
# tunables live in one place. /health is intentionally unauthenticated
# so docker can probe without the bearer token, and it returns 200 only
# when both uvicorn AND the UNO socket are reachable.

ENTRYPOINT ["/usr/bin/tini", "--", "/opt/uno/entrypoint.sh"]
