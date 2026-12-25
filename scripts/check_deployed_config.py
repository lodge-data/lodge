#!/usr/bin/env python3
"""Check that a deployed host's policies point at hosts that actually exist.

Some Lodge invariants span two systems that cannot see each other. The clearest
example is the App IDE origin, which is derived twice and independently:

* nginx builds the app's CSP from the requested host, ``https://ide.$host``
* the backend hands the browser a launch URL built from a fixed environment
  value, ``LODGE_APP_IDE_PUBLIC_ORIGIN``

Those agree on exactly one hostname. Every alias silently produces a policy
naming a host that was never deployed. Browsing ``www.lodgeplatform.com``
yielded ``frame-src https://ide.www.lodgeplatform.com``, which has neither a
DNS record nor a certificate, so the browser refused the editor frame and the
workspace reported only that it never became ready. Chrome hides the ``www.``
prefix in the address bar, so the broken host and the working one look
identical. It reached a user before it reached a test.

No unit test can see this: the disagreement only exists once a real
certificate, real DNS, and a real environment are involved. So ask the
deployment itself.

For every hostname on the serving certificate, this fetches the response, reads
every absolute origin named by ``frame-src`` and ``frame-ancestors``, and
requires that each one resolves in DNS. A policy that names a host which does
not exist is a policy the browser will enforce as "deny".

    scripts/check_deployed_config.py --host lodgeplatform.com

An origin has to both resolve and present a certificate valid for its own
name. DNS alone is not enough: a wildcard record can point an alias at the
right machine while the certificate covers only a fixed list of names, so the
host resolves and the browser still refuses it.

Exit 0 when every named origin is loadable, 1 when one is not, 2 when the host
could not be reached at all (which is never "passed").
"""

from __future__ import annotations

import argparse
import re
import socket
import ssl
import sys
import urllib.error
import urllib.request

ORIGIN = re.compile(r"https?://[^\s;'\"]+")


def certificate_hosts(host: str, port: int = 443) -> list[str]:
    """Every DNS name on the serving certificate.

    These are the hostnames the deployment claims to serve, which makes them
    exactly the set that must each be checked. An alias nobody thought to test
    is still one the certificate invites traffic to.
    """

    context = ssl.create_default_context()
    with socket.create_connection((host, port), timeout=15) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            cert = tls.getpeercert() or {}
    names = [value for key, value in cert.get("subjectAltName", ()) if key == "DNS"]
    return sorted(set(names))


def fetch_headers(host: str) -> dict[str, str]:
    request = urllib.request.Request(
        f"https://{host}/",
        headers={"User-Agent": "lodge-config-check"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return {k.lower(): v for k, v in response.headers.items()}
    except urllib.error.HTTPError as error:
        # A 4xx or 5xx still carries the headers we are inspecting.
        return {k.lower(): v for k, v in error.headers.items()}


def framed_origins(csp: str) -> dict[str, list[str]]:
    """Absolute origins named by the directives that gate framing."""

    found: dict[str, list[str]] = {}
    for directive in csp.split(";"):
        directive = directive.strip()
        for name in ("frame-src", "frame-ancestors"):
            if directive.startswith(name + " "):
                found[name] = ORIGIN.findall(directive)
    return found


def resolves(hostname: str) -> bool:
    try:
        socket.getaddrinfo(hostname, None)
        return True
    except socket.gaierror:
        return False


def usable_over_tls(hostname: str, port: int = 443) -> tuple[bool, str]:
    """Whether a browser could actually load this origin.

    DNS alone is not enough, and assuming it is hides a real failure. A
    wildcard record can point ide.<alias>.example.com at the right machine
    while the certificate covers only a fixed list of names. The host resolves,
    the connection is refused at the TLS layer, and the browser reports a
    generic failure. Verify the certificate the way a browser does.
    """

    context = ssl.create_default_context()
    try:
        with socket.create_connection((hostname, port), timeout=15) as raw:
            with context.wrap_socket(raw, server_hostname=hostname):
                return True, ""
    except ssl.SSLCertVerificationError as error:
        return False, f"certificate is not valid for this name ({error.verify_message or error})"
    except OSError as error:
        return False, str(error)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="a deployed hostname, e.g. lodgeplatform.com")
    parser.add_argument(
        "--ignore-host",
        action="append",
        default=[],
        metavar="HOST",
        help=(
            "a certificate name to skip, for hosts that are not served as a "
            "product surface. Use sparingly and say why: a check that is "
            "permanently red is a check nobody reads."
        ),
    )
    args = parser.parse_args()

    try:
        hosts = certificate_hosts(args.host)
    except OSError as error:
        print(f"could not reach {args.host}: {error}", file=sys.stderr)
        return 2
    if not hosts:
        print(f"{args.host} presented no DNS names on its certificate", file=sys.stderr)
        return 2

    print(f"certificate for {args.host} covers {len(hosts)} host(s)")
    failures: list[str] = []
    ignored = set(args.ignore_host)
    for host in hosts:
        if host in ignored:
            print(f"  skip  {host} (explicitly ignored)")
            continue
        if not resolves(host):
            print(f"  skip  {host} (no DNS record; not serving traffic)")
            continue
        headers = fetch_headers(host)
        csp = headers.get("content-security-policy", "")
        if not csp:
            # A redirect to the canonical host is the expected shape for an
            # alias, and carries no policy of its own to check.
            print(f"  ok    {host} (no CSP of its own)")
            continue
        directives = framed_origins(csp)
        if not directives:
            print(f"  ok    {host} (names no framed origins)")
            continue
        for directive, origins in sorted(directives.items()):
            for origin in origins:
                named = origin.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
                if not resolves(named):
                    print(f"  FAIL  {host}: {directive} names {origin}, which does not resolve")
                    failures.append(f"{host}: {directive} -> {origin} (no DNS)")
                    continue
                usable, reason = usable_over_tls(named)
                if usable:
                    print(f"  ok    {host}: {directive} {origin}")
                else:
                    print(f"  FAIL  {host}: {directive} names {origin}, unreachable: {reason}")
                    failures.append(f"{host}: {directive} -> {origin} ({reason})")

    if failures:
        print(
            f"\n{len(failures)} policy reference(s) name an origin a browser cannot load.",
            file=sys.stderr,
        )
        print(
            "The browser enforces these as a deny, so whatever they gate is broken "
            "on that hostname.",
            file=sys.stderr,
        )
        return 1
    print("\nevery framed origin named by a deployed policy is loadable")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
