"""The public edge must come back by itself after any Docker daemon restart.

dockerd skips an ``unless-stopped`` container on restore once it has delivered
any signal to it outside daemon shutdown (moby ``killWithSignal`` sets
``HasBeenManuallyStopped``), and nginx aborts startup on a literal upstream
host that Docker DNS cannot resolve yet.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[4]


def test_edge_restart_policy_survives_manual_signals() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    assert compose["services"]["nginx"]["restart"] == "always"


def test_no_script_signals_nginx_through_the_docker_api() -> None:
    offenders = []
    for path in [*ROOT.joinpath("scripts").rglob("*.sh"), *ROOT.joinpath("scripts").rglob("*.py")]:
        if "tests" in path.parts:
            continue
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            if re.search(r"docker\s+kill\b|['\"]kill['\"]\s*,\s*['\"]--signal", line):
                if "nginx" in line.lower():
                    offenders.append(f"{path.relative_to(ROOT)}:{number}")
    assert offenders == []


def test_nginx_never_resolves_an_upstream_host_at_startup() -> None:
    conf = (ROOT / "nginx" / "nginx.conf").read_text()
    upstreams = set(re.findall(r"^\s*upstream\s+(\S+)\s*\{", conf, re.M)) | {"lodge_api"}
    for target in re.findall(r"^\s*proxy_pass\s+([^;]+);", conf, re.M):
        if target.startswith("$"):
            continue  # variable: resolved per request through `resolver`
        host = re.match(r"https?://([^/:$]+)", target)[1]
        assert host in upstreams, f"proxy_pass {target} resolves {host} at startup"
    for server in re.findall(r"^\s*server\s+([A-Za-z][\w.-]*:\d+)([^;]*);", conf, re.M):
        assert "resolve" in server[1].split(), f"upstream server {server[0]} needs resolve"
