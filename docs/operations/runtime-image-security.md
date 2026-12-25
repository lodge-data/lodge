# Runtime image security updates

Pin every runtime image, including monitoring images, to an immutable digest. If
you run Prometheus and Grafana beside Lodge, keep them in a separate Compose
project so an application upgrade does not restart them, and preserve their
volumes and credentials when you update them.

Before a Grafana update, take a consistent SQLite backup using the SQLite
backup API, check `PRAGMA integrity_check`, and test the candidate against an
isolated copy with the actual read-only dashboard and datasource provisioning.
Disable alerting and outbound analytics in the staged instance. Verify login,
rejection of an invalid password, and dashboard rendering. Retain the original
backup for rollback; a container rollback alone cannot undo database migration.

`docker/collabora/Dockerfile` preserves the deployed CODE package versions while
updating Debian bookworm packages. It pins the Debian suite before upgrading;
following the vendor image's floating `stable` suite would change the operating
system major version. Build with the `docker/collabora` context and verify an
isolated WOPI open, render, edit and save. Preserve the production sandbox,
network isolation and disabled administration console.

The screenshot worker runs as `pwuser` with a version-matched Playwright package
and base image, using the explicitly pinned Google Chrome stable package through
Playwright’s supported `chrome` channel. Remove superseded bundled browser
binaries. Build with the `docker/snapshotter` context and pass the explicit
`docker/snapshotter/Dockerfile` path to ACR from the repository root. Verify the actual
capture entrypoint, service authentication, map rendering, feature picking,
zoom, drag and raster tiles. Build/seed caches and installer packages are
removed from the runtime image. Browser verification must use the candidate
image and close its owned browser processes and fixture containers afterwards.

UNO uses the repository root build context because its COPY paths include
`docker/uno`. Run `docker/uno/test_smoke.py` against the candidate to check
conversion, extraction, editing, comments and authentication failures. Nginx
also uses the repository root context. Run `make nginx-verify` against the
shipped configuration and exercise that configuration using the candidate
nginx runtime before a controlled `scripts/nginx/nginx-replace.sh` replacement.

Scan complete candidate images and preserve the unfiltered results. A finding
with a published fix requires updating or proving that the affected code is
absent from the runtime; package names alone do not establish applicability.
For example, Grafana's imported Tempo client/protobuf and TraceQL packages do
not make it a Tempo server. CVE-2026-21728 concerns the Tempo server query-limit
allocation path, and CVE-2026-28377 concerns its `/status/config` storage-key
response. Check the exact linked source and exposed server routes before
recording those specific server findings as not applicable. Do not suppress
all Tempo findings or treat unpatched vendor advisories as a clean scan.

After rollout, verify the running image digests, service readiness, actual
monitoring targets, office discovery, screenshot authentication and public app
routing. Remove only owned candidate/fixture containers and networks. Linux
activation requires the workstation to be reachable; an image pin in source is
not evidence that its offline runtime was updated.
