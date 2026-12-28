#!/usr/bin/env python3
"""Boot the real nginx.conf and assert how it routes hosts.

``nginx -t`` only says the file parses. It has nothing to say about which
server block actually answers a request, and that is where the damage lives.

One mistake it catches is a canonical-host redirect placed above the main app
block. nginx treats the FIRST server block declared for
a listen port as that port's default server. ``server_name _`` is not special
and never matches a real Host header, so the app block is only the default by
virtue of being first. Putting another block above it silently hands every
unmatched host, including the apex, to the redirect, which then redirects to an
empty host. ``nginx -t`` passes. So does a test of the redirect in a two-block
scratch config.

The lesson is that a harness containing only the code under test can only
confirm what you already believe. So this takes the real file, rewrites the
parts that cannot run off-box (certificates, docker DNS, the static root, the
privileged ports), changes nothing about server_name or location matching, and
asks nginx itself which block answers.

    scripts/nginx/nginx_verify.py            routing only
    scripts/nginx/nginx_verify.py --smoke    routing, then the production smoke

``--smoke`` runs ``scripts/deploy/post_deploy_smoke.sh``, the very script the deploy
runs, against this sandbox with a stub API upstream. That makes the edge tier
checkable before merge in seconds, without Docker.

It deliberately covers the edge only. A faithful copy of production would need
the full twenty-service stack and roughly six gigabytes of images, which is not
a trade worth making for the failures seen so far: every one of them lived in
nginx, and none needed a real application to reproduce.

Exit 0 when every routing assertion holds, 1 when one fails, 2 when the check
could not run (no nginx binary, no openssl), which is never "passed".
"""

from __future__ import annotations

import argparse
import http.client
import http.server
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from nginx_verify_app_preview import PREVIEW_HASHES, check_app_preview_deploy, seed_previous_release
from nginx_verify_ingest import check_ingest_proxy
from nginx_verify_oauth import check_oauth_discovery
from nginx_verify_public_apps import (
    check_public_app_api,
    check_public_app_page_framing,
)
from nginx_verify_uploads import check_upload_streaming
from nginx_verify_upstream import StubUpstream

REPO_ROOT = Path(__file__).resolve().parents[2]
NGINX_CONF = REPO_ROOT / "nginx" / "nginx.conf"
APP_SERVER_CONF = REPO_ROOT / "nginx" / "app-server.conf"
APP_SERVER_INCLUDE = "include /etc/lodge-nginx/app-server.conf;"
RECONCILER = REPO_ROOT / "scripts" / "deploy" / "custom_domain_certs.sh"
# Brackets the inlined app server so the rewritten copy can be cut back out
# for the generated custom-domain server, which includes it as a file.
_APP_BEGIN = "# >>> app-server.conf"
_APP_END = "# <<< app-server.conf"

# Hosts the generated certificate must cover and the checks below exercise.
APEX = "lodge.test"
WWW = f"www.{APEX}"
IDE = f"ide.{APEX}"
UNKNOWN = "some-other-host.test"
# A verified tenant custom domain with its own certificate, as the host
# reconciler (scripts/deploy/custom_domain_certs.sh) lays it out.
CUSTOM = "app.customer.test"
DEPLOYMENT_IDE_ORIGIN = f"https://{IDE}"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def find_mime_types() -> str | None:
    for candidate in (
        "/opt/homebrew/etc/nginx/mime.types",
        "/usr/local/etc/nginx/mime.types",
        "/etc/nginx/mime.types",
    ):
        if Path(candidate).exists():
            return candidate
    return None


def build_config(
    sandbox: Path, https_port: int, http_port: int, stub_port: int | None = None
) -> Path:
    """Rewrite only what cannot run off-box. Routing rules are untouched."""

    # The app server is inlined so every rewrite below reaches it too.
    conf = NGINX_CONF.read_text().replace(
        APP_SERVER_INCLUDE, f"{_APP_BEGIN}\n{APP_SERVER_CONF.read_text()}\n{_APP_END}", 1
    )
    conf = conf.replace(
        "include /etc/lodge-nginx/file-uploads.conf;",
        (NGINX_CONF.parent / "file-uploads.conf").read_text(),
    )
    conf = conf.replace(
        "include /etc/lodge-nginx/model-inference.conf;",
        (NGINX_CONF.parent / "model-inference.conf").read_text(),
    )
    conf = conf.replace(
        "include /etc/lodge-nginx/auth-rate-limit.conf;",
        (NGINX_CONF.parent / "auth-rate-limit.conf").read_text(),
    )
    conf = conf.replace(
        "/etc/lodge-nginx/malware-scan.conf", str(NGINX_CONF.parent / "malware-scan.conf")
    )

    mime = find_mime_types()
    if mime:
        conf = re.sub(r"include\s+\S*mime\.types;", f"include {mime};", conf)
    else:
        conf = re.sub(r"include\s+\S*mime\.types;", "", conf)

    # Certificates: one self-signed cert covering every host under test.
    conf = conf.replace("/etc/nginx/certs/fullchain.pem", str(sandbox / "cert.pem"))
    conf = conf.replace("/etc/nginx/certs/privkey.pem", str(sandbox / "key.pem"))
    # Tenant custom domains, laid out exactly as the reconciler writes them.
    conf = conf.replace(
        "/etc/nginx/runtime/custom-hosts", str(sandbox / "runtime" / "custom-hosts")
    )

    # Docker's embedded DNS does not exist here. Replace the runtime-generated
    # active-slot include with a literal local upstream.
    conf = conf.replace(
        "resolver 127.0.0.11 valid=10s ipv6=off;",
        "resolver 127.0.0.1 valid=10s ipv6=off;",
    )
    # No Docker DNS here: point the realtime upstream at a closed local port.
    conf = re.sub(r"server realtime-edge:\d+ resolve;", "server 127.0.0.1:1;", conf)
    api_port = stub_port or 1
    upstream = sandbox / "api-upstream.conf"
    upstream.write_text(
        f"upstream lodge_api {{\n    zone lodge_api 256k;\n    server 127.0.0.1:{api_port};\n}}\n"
    )
    conf = conf.replace("/etc/nginx/runtime/api-upstream.conf", str(upstream))
    # PostHog is not reachable from the sandbox: send /ingest to the stub so
    # the checks can see exactly what the edge forwards to the vendor.
    conf = conf.replace(
        "set $posthog_ingest https://us.i.posthog.com;",
        f"set $posthog_ingest http://127.0.0.1:{api_port};",
    )
    conf = conf.replace(
        "set $posthog_assets https://us-assets.i.posthog.com;",
        f"set $posthog_assets http://127.0.0.1:{api_port};",
    )
    # The stub is plain HTTP, so the CA bundle only has to load.
    conf = conf.replace("/etc/ssl/certs/ca-certificates.crt", str(sandbox / "cert.pem"))
    conf = conf.replace("listen 8080;", f"listen 127.0.0.1:{free_port()};")

    # Static root and unprivileged ports.
    web_root = sandbox / "html"
    (web_root / "assets").mkdir(parents=True, exist_ok=True)
    (web_root / "index.html").write_text("<!doctype html><title>app</title>app root\n")
    (web_root / "app-network-embed-host.html").write_text("<!doctype html><title>embed</title>\n")
    (web_root / "assets" / "probe.js").write_text("export default 1;\n")
    seed_previous_release(sandbox, web_root)
    conf = conf.replace("root /usr/share/nginx/html;", f"root {web_root};")
    conf = conf.replace("include /usr/share/nginx/html/", f"include {web_root}/")
    # Preserve a default_server marker: dropping it here would hide exactly the
    # regression these checks exist to catch.
    conf = re.sub(
        r"listen\s+443 ssl http2( default_server)?;",
        lambda m: f"listen 127.0.0.1:{https_port} ssl http2{m.group(1) or ''};",
        conf,
    )
    conf = re.sub(r"listen\s+\[::\]:443 ssl http2( default_server)?;", "", conf)
    conf = re.sub(r"listen\s+80;", f"listen 127.0.0.1:{http_port};", conf)
    conf = re.sub(r"listen\s+\[::\]:80;", "", conf)

    # Run in the foreground-capable sandbox rather than system paths.
    conf = conf.replace("worker_processes auto;", "worker_processes 1;")
    conf = re.sub(r"^\s*pid\s+\S+;", f"pid {sandbox / 'nginx.pid'};", conf, flags=re.M)
    conf = re.sub(r"access_log\s+/var/log/nginx/\S+", f"access_log {sandbox / 'access.log'}", conf)
    conf = re.sub(r"error_log\s+/var/log/nginx/\S+", f"error_log {sandbox / 'error.log'}", conf)
    conf = conf.replace("/var/www/certbot", str(sandbox / "certbot"))
    (sandbox / "certbot").mkdir(exist_ok=True)

    begin = conf.index(_APP_BEGIN)
    end = conf.index(_APP_END) + len(_APP_END)
    app_server = sandbox / "app-server.conf"
    app_server.write_text(conf[begin:end])
    write_custom_domain_server(sandbox, https_port, app_server)

    target = sandbox / "nginx.conf"
    target.write_text(conf)
    return target


def write_custom_domain_server(sandbox: Path, https_port: int, app_server: Path) -> None:
    """The reconciler's own server block for ``CUSTOM``, rewritten to run here."""

    rendered = subprocess.run(
        ["bash", str(RECONCILER), "--render-server", CUSTOM, DEPLOYMENT_IDE_ORIGIN],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    rendered = rendered.replace("/etc/nginx/certs", str(sandbox / "certs"))
    rendered = rendered.replace(APP_SERVER_INCLUDE, f"include {app_server};")
    rendered = re.sub(
        r"listen\s+443 ssl http2;", f"listen 127.0.0.1:{https_port} ssl http2;", rendered
    )
    rendered = re.sub(r"listen\s+\[::\]:443 ssl http2;", "", rendered)
    servers = sandbox / "runtime" / "custom-hosts"
    servers.mkdir(parents=True, exist_ok=True)
    (servers / f"{CUSTOM}.conf").write_text(rendered)


def _self_signed(directory: Path, cert: str, key: str, names: list[str]) -> bool:
    directory.mkdir(parents=True, exist_ok=True)
    config = directory / "openssl.cnf"
    alt = "".join(f"DNS.{index}={name}\n" for index, name in enumerate(names, start=1))
    config.write_text(
        "[req]\ndistinguished_name=dn\nx509_extensions=v3\nprompt=no\n"
        f"[dn]\nCN={names[0]}\n"
        "[v3]\nsubjectAltName=@alt\n"
        f"[alt]\n{alt}"
    )
    completed = subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(directory / key),
            "-out",
            str(directory / cert),
            "-days",
            "1",
            "-config",
            str(config),
        ],
        capture_output=True,
        text=True,
    )
    return completed.returncode == 0


def make_cert(sandbox: Path) -> bool:
    if not shutil.which("openssl"):
        return False
    deployment = [APEX, WWW, IDE, UNKNOWN]
    if not _self_signed(sandbox, "cert.pem", "key.pem", deployment):
        return False
    # The custom domain's own pair, where the reconciler copies it.
    return _self_signed(
        sandbox / "certs" / "hosts" / CUSTOM, "fullchain.pem", "privkey.pem", [CUSTOM]
    )


def served_certificate_name(host: str, port: int) -> str:
    """The subject CN of the certificate nginx presents for SNI ``host``."""

    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection(("127.0.0.1", port), timeout=10) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            der = tls.getpeercert(binary_form=True) or b""
    completed = subprocess.run(
        ["openssl", "x509", "-inform", "DER", "-noout", "-subject", "-nameopt", "multiline"],
        input=der,
        capture_output=True,
    )
    for line in completed.stdout.decode().splitlines():
        name, _, value = line.strip().partition("=")
        if name.strip() == "commonName":
            return value.strip()
    return ""


def check_custom_domain(checks: Checks, port: int) -> None:
    """A tenant domain gets its own certificate and the deployment IDE origin."""

    for host, expected, description in (
        (
            CUSTOM,
            CUSTOM,
            "a custom domain's generated server presents the domain's own certificate",
        ),
        (APEX, APEX, "Lodge hosts keep the deployment certificate"),
        (UNKNOWN, APEX, "an unmapped host gets the deployment certificate, never a tenant's"),
    ):
        served = served_certificate_name(host, port)
        checks.check(served == expected, description, f"served CN={served!r}")
    status, headers = request(CUSTOM, port, "/login")
    csp = headers.get("content-security-policy", "")
    checks.check(
        status == 200 and f"frame-src 'self' {DEPLOYMENT_IDE_ORIGIN};" in csp,
        "a custom domain frames the deployment IDE origin, not ide.<custom domain>",
        f"status={status} csp={csp[:160]}",
    )
    status, headers = request(CUSTOM, port, "/login")
    checks.check(
        headers.get("strict-transport-security") == "max-age=63072000",
        "a custom domain's HSTS leaves the customer's other subdomains alone",
        f"hsts={headers.get('strict-transport-security')}",
    )
    status, headers = request(APEX, port, "/login")
    checks.check(
        headers.get("strict-transport-security") == "max-age=63072000; includeSubDomains; preload",
        "Lodge hosts keep HSTS with subdomains and preload",
        f"hsts={headers.get('strict-transport-security')}",
    )
    csp = headers.get("content-security-policy", "")
    checks.check(
        f"frame-src 'self' https://ide.{APEX};" in csp,
        "a Lodge host keeps frame-src ide.$host",
        f"csp={csp[:160]}",
    )


def request(
    host: str,
    port: int,
    path: str = "/",
    headers: dict[str, str] | None = None,
    method: str = "GET",
) -> tuple[int, dict[str, str]]:
    """One HTTPS request with SNI and Host pinned to 127.0.0.1."""

    extra = [arg for name, value in (headers or {}).items() for arg in ("-H", f"{name}: {value}")]
    completed = subprocess.run(
        [
            "curl",
            "-sS",
            "-k",
            "-X",
            method,
            *extra,
            "-o",
            "/dev/null",
            "-D",
            "-",
            "--max-time",
            "10",
            "--resolve",
            f"{host}:{port}:127.0.0.1",
            f"https://{host}:{port}{path}",
        ],
        capture_output=True,
        text=True,
    )
    headers: dict[str, str] = {}
    status = 0
    for line in completed.stdout.splitlines():
        line = line.strip()
        if line.upper().startswith("HTTP/"):
            parts = line.split()
            if len(parts) > 1 and parts[1].isdigit():
                status = int(parts[1])
        elif ":" in line:
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
    return status, headers


class Checks:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def check(self, ok: bool, description: str, detail: str = "") -> None:
        if ok:
            print(f"  ok    {description}")
        else:
            print(f"  FAIL  {description}" + (f"\n          {detail}" if detail else ""))
            self.failures.append(description)


def burst(
    host: str, port: int, path: str, count: int, token: str | None
) -> list[tuple[int, dict[str, str], str]]:
    """``count`` back-to-back requests over one keep-alive connection."""

    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    connection = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=10)
    headers = {"Host": host}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    answers = []
    try:
        for _ in range(count):
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            body = response.read().decode(errors="replace")
            answers.append(
                (response.status, {k.lower(): v for k, v in response.getheaders()}, body)
            )
    finally:
        connection.close()
    return answers


def wait_for_log(access_log: Path, ready: Callable[[str], bool]) -> str:
    """nginx writes the access log after the response; poll briefly for the line."""

    contents = ""
    for _ in range(20):
        contents = access_log.read_text() if access_log.exists() else ""
        if ready(contents):
            break
        time.sleep(0.05)
    return contents


def check_capability_pages(checks: Checks, host: str, port: int, access_log: Path) -> None:
    """Capability-token pages keep their own location's headers and log format.

    A fallback URI in ``try_files`` is an internal redirect, so a page answered
    by it is finished by ``location /``: the server-level headers and the
    ``main`` log format apply instead of the capability location's. An embed
    then carries ``frame-ancestors 'self'`` and SAMEORIGIN, so Lodge-owned
    sites cannot frame it, and both pages write their token into the log.
    """

    embed_token = "emb_" + "1" * 40
    status, headers = request(host, port, f"/embed/{embed_token}")
    csp = headers.get("content-security-policy", "")
    checks.check(
        status == 200
        and "frame-ancestors 'self' https://joinlodge.com https://*.joinlodge.com" in csp
        and "x-frame-options" not in headers
        and headers.get("referrer-policy") == "no-referrer"
        and headers.get("x-robots-tag") == "noindex, nofollow, noarchive",
        "an embed page carries the embed frame policy, no referrer, and noindex",
        f"status={status} referrer-policy={headers.get('referrer-policy')} "
        f"x-frame-options={headers.get('x-frame-options')} "
        f"x-robots-tag={headers.get('x-robots-tag')} csp={csp[-90:]}",
    )

    share_token = "shr_" + "2" * 40
    status, headers = request(host, port, f"/share/{share_token}")
    checks.check(
        status == 200
        and headers.get("referrer-policy") == "no-referrer"
        and headers.get("x-robots-tag") == "noindex, nofollow, noarchive"
        and headers.get("x-frame-options") == "SAMEORIGIN"
        and "frame-ancestors 'self';" in headers.get("content-security-policy", ""),
        "a share page keeps the app frame policy and adds no referrer and noindex",
        f"status={status} referrer-policy={headers.get('referrer-policy')} "
        f"x-frame-options={headers.get('x-frame-options')} "
        f"x-robots-tag={headers.get('x-robots-tag')}",
    )

    contents = wait_for_log(access_log, lambda text: text.count("/<capability-redacted>") >= 2)
    leaked = [token for token in (embed_token, share_token) if token in contents]
    redacted = contents.count("/<capability-redacted>")
    checks.check(
        not leaked and redacted >= 2,
        "embed and share page requests are logged without their token",
        f"leaked={leaked} redacted_lines={redacted}",
    )


def check_server_timing(checks: Checks, host: str, port: int) -> None:
    """The browser can only split server time from transfer time if the header arrives.

    The app workspace host reads ``Server-Timing`` from the API response to
    report how long the server spent. nginx forwards upstream headers
    unchanged unless a location hides them, so this fails if one ever does.
    """

    status, headers = request(host, port, "/api/ontology/entities/page")
    checks.check(
        status == 200 and headers.get("server-timing") == "total;dur=1.5",
        "an app data route's Server-Timing reaches the browser through /api/",
        f"status={status} server-timing={headers.get('server-timing')}",
    )


def check_rate_limits(checks: Checks, host: str, port: int) -> None:
    """The API limit is per credential, an address is only a backstop, a refusal says why.

    Three behaviours, each of which was wrong before: every user behind one
    address shared one 30 r/s bucket; a refused request was a bare 503 that
    looked like an outage; and the refusal carried no ``Retry-After``.
    """

    heavy = burst(
        host,
        port,
        "/api/ontology/entities/page",
        400,
        "a" * 20 + "heavy-user-credential-0123456789",
    )
    refused = [answer for answer in heavy if answer[0] == 429]
    served = [answer for answer in heavy if answer[0] == 200]
    checks.check(
        bool(served) and bool(refused),
        "one credential is served up to its burst and then refused",
        f"served={len(served)} refused={len(refused)} other="
        f"{sorted({a[0] for a in heavy if a[0] not in (200, 429)})}",
    )
    if refused:
        status, headers, body = refused[0]
        checks.check(
            headers.get("retry-after") == "1"
            and "application/json" in headers.get("content-type", "")
            and "Retry shortly" in body,
            "a refusal is a 429 JSON body carrying Retry-After, not a bare 503",
            f"headers={headers} body={body[:80]}",
        )

    # Same address, a different credential: must not inherit the first one's debt.
    other = burst(
        host, port, "/api/ontology/entities/page", 20, "b" * 20 + "light-user-credential-0123456789"
    )
    checks.check(
        all(answer[0] == 200 for answer in other),
        "a second credential on the same address has its own budget",
        f"statuses={sorted({a[0] for a in other})}",
    )
    anonymous = burst(host, port, "/api/ontology/entities/page", 20, None)
    checks.check(
        all(answer[0] == 200 for answer in anonymous),
        "an unauthenticated client is counted by the address backstop, which is not exhausted",
        f"statuses={sorted({a[0] for a in anonymous})}",
    )


def run_smoke_against(repo: Path, port: int) -> int:
    """Run the real post-deploy smoke against the sandboxed edge.

    Deliberately the same script production runs. A preview that checks
    something adjacent to what the deploy checks proves the wrong thing.
    """

    smoke = repo / "scripts" / "deploy" / "post_deploy_smoke.sh"
    if not smoke.exists():
        print("post_deploy_smoke.sh not found", file=sys.stderr)
        return 2
    completed = subprocess.run(
        [str(smoke), "lodge.test"],
        cwd=repo,
        env={**os.environ, "LODGE_PUBLIC_PORT": str(port)},
        capture_output=True,
        text=True,
    )
    print(completed.stdout.strip())
    if completed.stderr.strip():
        print(completed.stderr.strip(), file=sys.stderr)
    return completed.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="also run scripts/deploy/post_deploy_smoke.sh against the sandboxed edge",
    )
    args = parser.parse_args()

    if not shutil.which("nginx"):
        print("nginx is not installed; cannot verify routing", file=sys.stderr)
        return 2

    sandbox = Path(tempfile.mkdtemp(prefix="lodge-nginx-verify-"))
    process = None
    try:
        if not make_cert(sandbox):
            print("openssl is unavailable; cannot verify routing", file=sys.stderr)
            return 2
        https_port = free_port()
        http_port = free_port()
        # The stub answers the rate-limit checks as well as the smoke, so it
        # always runs: a limit can only be seen refusing requests it would
        # otherwise have forwarded.
        stub_port = free_port()
        conf = build_config(sandbox, https_port, http_port, stub_port)
        if stub_port is not None:
            stub = StubUpstream(stub_port)
            stub.start()

        validate = subprocess.run(["nginx", "-t", "-c", str(conf)], capture_output=True, text=True)
        if validate.returncode != 0:
            print("the rewritten config does not parse:", file=sys.stderr)
            print(validate.stderr, file=sys.stderr)
            return 2

        # A deployment whose reconciler or frontend sync has not run yet has no
        # generated files at all; the include globs must then match nothing and
        # parse.
        generated = sorted((sandbox / "runtime" / "custom-hosts").glob("*.conf"))
        generated.append(sandbox / "html" / PREVIEW_HASHES)
        held = [(path, path.read_text()) for path in generated]
        for path in generated:
            path.unlink()
        bare = subprocess.run(["nginx", "-t", "-c", str(conf)], capture_output=True, text=True)
        for path, text in held:
            path.write_text(text)
        if bare.returncode != 0:
            print("the config does not parse without generated files:", file=sys.stderr)
            print(bare.stderr, file=sys.stderr)
            return 1

        process = subprocess.Popen(
            ["nginx", "-c", str(conf), "-g", "daemon off;"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(50):
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", https_port)) == 0:
                    break
            time.sleep(0.1)
        else:
            print("nginx did not start listening", file=sys.stderr)
            return 2

        print(f"routing checks against the real nginx.conf (port {https_port})")
        checks = Checks()

        # The regression that took production down: any host that matches no
        # regex server_name must land in the app block, never in a redirect.
        status, headers = request(APEX, https_port, "/login")
        checks.check(
            status == 200,
            "apex host is served by the app block, not redirected",
            f"got HTTP {status}"
            + (f" -> {headers.get('location')}" if headers.get("location") else ""),
        )
        checks.check(
            "frame-src" in headers.get("content-security-policy", ""),
            "apex host carries the app CSP",
            f"csp={headers.get('content-security-policy', '(none)')[:80]}",
        )

        status, headers = request(UNKNOWN, https_port, "/login")
        checks.check(
            status == 200 and "location" not in headers,
            "an unknown host falls through to the app block (default_server)",
            f"got HTTP {status}"
            + (f" -> {headers.get('location')}" if headers.get("location") else ""),
        )

        status, _headers = request(APEX, https_port, "/metrics")
        checks.check(
            status == 404,
            "public metrics endpoint is refused at the edge",
            f"got HTTP {status}",
        )

        # The IDE vhost is identified by its own header set: it deliberately
        # omits X-Frame-Options so the editor can be framed by the app.
        #
        # Ask for /healthz, which that block answers itself with a 404. Every
        # other path proxies to an upstream that does not resolve off-box, and
        # a resolver timeout would return no headers at all, which reads as a
        # routing failure when it is only a missing container. The app block
        # serves /healthz from its SPA catchall with a 200, so the status alone
        # already separates the two blocks.
        status, headers = request(IDE, https_port, "/healthz")
        checks.check(
            status == 404
            and headers.get("referrer-policy") == "no-referrer"
            and "x-frame-options" not in headers,
            "ide host is served by the IDE vhost",
            f"status={status} referrer-policy={headers.get('referrer-policy')} "
            f"x-frame-options={headers.get('x-frame-options')}",
        )

        # www is only asserted once a canonical redirect exists, so this file
        # is honest on a tree that does not have one yet.
        status, headers = request(WWW, https_port, "/projects/a?b=c")
        if status == 301:
            checks.check(
                headers.get("location") == f"https://{APEX}/projects/a?b=c",
                "www redirects to the canonical host preserving path and query",
                f"location={headers.get('location')}",
            )
        else:
            print(f"  note  no canonical www redirect configured (www -> HTTP {status})")

        access_log = sandbox / "access.log"
        contents = wait_for_log(access_log, lambda text: "rt=" in text)
        checks.check(
            all(field in contents for field in ("rt=", "uct=", "uht=", "urt=")),
            "access log records edge and upstream request timing",
            f"last line={contents.splitlines()[-1] if contents else '(empty)'}",
        )

        check_capability_pages(checks, APEX, https_port, access_log)

        print("custom domain checks against the same config")
        check_custom_domain(checks, https_port)

        print("app preview checks across a deploy of this config")
        check_app_preview_deploy(checks, sandbox, APEX, https_port)

        if stub_port is not None:
            print("public app checks against the same config")
            check_public_app_page_framing(checks, request, APEX, https_port)
            check_public_app_api(checks, request, APEX, https_port)
            print("oauth discovery checks against the same config")
            check_oauth_discovery(checks, request, APEX, https_port)
            print("analytics ingest checks against the same config")
            check_ingest_proxy(checks, request, APEX, https_port)
            print("rate limit checks against the same config")
            check_server_timing(checks, APEX, https_port)
            check_upload_streaming(checks, APEX, https_port, stub.upload_started)
            check_rate_limits(checks, APEX, https_port)

        if checks.failures:
            print(f"\n{len(checks.failures)} routing check(s) failed", file=sys.stderr)
            return 1
        print("\nall routing checks passed")

        if args.smoke:
            print("\nrunning the production smoke against this config")
            return run_smoke_against(REPO_ROOT, https_port)
        return 0
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
        shutil.rmtree(sandbox, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
