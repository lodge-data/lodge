# Lodge's database image -- Postgres 16 with both pgvector and PostGIS.
#
# Built from the official multi-arch (linux/amd64 + linux/arm64) pgvector
# Postgres 16 image with PostGIS layered from Debian apt. Keeping Postgres 16
# preserves full on-disk pgdata compatibility while avoiding EOL bullseye apt
# repositories and supporting native Apple Silicon builds.
FROM pgvector/pgvector:pg16@sha256:e6d8e5e37ceb25639628e11ca011b90ff6f2b7beb9c2698b2575f3b0038a4c30

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        postgresql-16-postgis-3 \
        postgresql-16-postgis-3-scripts \
    && rm -rf /var/lib/apt/lists/*

COPY LICENSE /licenses/LICENSE
