# Host network and malware controls

## Immutable application runtimes

The backend copies a pinned Node 24 LTS executable for graph layout, alongside
the exact d3 modules from the frontend lock. It does not install Debian's
JavaScript toolchain. Backend, sandbox and model-runner images remove pip after
installing their immutable dependencies; package changes require a rebuilt image.

Verify the built image by exercising `node_force_batch` on a small graph and
checking finite coordinates, the actual Node version, and absence of the
removed package installer and Debian `node-undici` package. A Dockerfile text
check alone does not establish that the executable and modules work together.
When running Python probes through ACR Tasks, supply a structured JSON/YAML
task definition through `az acr run --file -`, and set `--workdir /app` in the
container command. ACR's default workspace differs from the image's normal
application directory; inline quoted Python can also break task YAML parsing.

Retain complete image scans, including unfixed findings. A release gate that
blocks fixable high/critical issues does not prove that an image has no other
known vulnerabilities.

## Public proxy separation

The `edge` bridge contains the proxy, API, realtime and document-facing
services. Backend workers and database services remain on `internal`; nginx
does not join that network. API and document services join both only where
their backend calls require it. The separate IDE gateway and monitoring
connections remain explicit. Proxy-side realtime and document names use
edge-only aliases so reloads cannot cache their backend addresses. This is network separation, not a claim that
compromise of a dual-connected application cannot reach its dependencies.

Blue/green routes use API addresses on `edge`. The deployment helper migrates
existing proxy memberships and both active/rollback upstream files before
using the new addresses. It restores the old route and backend attachment
if verification fails. Old nginx workers must drain before disconnection;
a long-lived connection can defer migration until a maintenance window.

The Docker proof
`scripts/smoke/test-api-blue-green-docker.sh` tests migration failure rollback,
separation from a backend-only worker, healthy releases, rejected unready
candidates and release rollback. It uses disposable networks without host
ports. Do not remove production networks to run the test.

## Ubuntu host malware protection

Install `clamav`, `clamav-daemon`, and `clamdscan` from the Ubuntu package
repository. Allow FreshClam to download and verify initial signatures, then
run `sudo scripts/security/configure-host-malware-protection.sh`.

The installer preserves the original clamd configuration, enables automatic
signature updates, and creates real-time prevention on `/home`, `/var/tmp`,
the isolated test directory, and the existing local document volume when
present. These paths are recorded in `/var/lib/lodge-security/scan-paths`.
It enables a weekly systemd scan timer with missed-run catchup and retains
rotated scan logs. The periodic runner enumerates regular files without following
symlinks, excludes sockets and other special files, and reports exclusion counts.
Missing roots, enumeration errors, filenames containing line breaks, and scanner
errors produce a nonzero result. Private temporary file lists are removed after
the run. Review failed units and detection logs; no customer file
is automatically deleted. Scan errors deny access in watched paths.

Verify using a harmless EICAR fixture in the test directory: clean-file reads
must work and reads of the test signature must be denied. For independent
on-demand verification, place the temporary fixture outside watched paths,
run `clamdscan --fdpass`, expect exit 1 and detection, then remove the test
fixture. An on-demand scanner trying to open an already blocked file can
return an access error; that is not a clean scan. Do not use real malware.

Check:

```sh
systemctl is-active clamav-daemon clamav-freshclam lodge-malware-onaccess
systemctl list-timers lodge-malware-scan.timer
systemctl show lodge-malware-scan.service -p Result -p ExecMainStatus
```

Logs live under `/var/log/lodge-security` and `/var/log/clamav`. Limits are
explicit: files/scan content beyond the configured 1 GiB limit are flagged,
not evidence of complete inspection. Daemon CPU and memory limits bound host
impact; any resource-induced scan failure is a protection fault requiring
operator action. Verify coverage after changing watched paths.

This host deployment does **not** cover Azure Container Apps Jobs, encrypted
Azure Blob objects, or container writable layers. Application-layer encrypted
objects must be inspected while plaintext at an appropriate ingestion boundary;
scanning ciphertext does not close that gap. Do not equate this host setup
with full deployment malware coverage.
