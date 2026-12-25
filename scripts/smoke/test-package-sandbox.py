#!/usr/bin/env python3
"""Exercise source-package builds through a networkless sandbox runner."""

from __future__ import annotations

import subprocess
import tempfile
import textwrap
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def run(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(args, check=check)


def main() -> None:
    name = f"lodge-package-test-{uuid.uuid4().hex[:12]}"
    image, volume, runner = f"{name}:local", f"{name}-jobs", f"{name}-runner"
    with tempfile.TemporaryDirectory(prefix="lodge-package-test-") as tmp:
        context = Path(tmp)
        (context / "Dockerfile").write_text(
            "FROM ghcr.io/astral-sh/uv:0.10.2@sha256:"
            "94a23af2d50e97b87b522d3cea24aaf8a1faedec1344c952767434f69585cbf9 AS uv\n"
            "FROM python:3.12-slim\n"
            "RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install "
            "-y -qq bubblewrap util-linux build-essential >/dev/null "
            "&& rm -rf /var/lib/apt/lists/*\n"
            "COPY --from=uv /uv /usr/local/bin/uv\n"
            "RUN python -m pip install --quiet --no-cache-dir packaging "
            "&& useradd --uid 1000 --create-home appuser\n",
            encoding="utf-8",
        )
        try:
            run("docker", "build", "-q", "-t", image, str(context))
            run("docker", "volume", "create", volume)
            common = [
                "-v",
                f"{volume}:/sandbox-jobs",
                "-v",
                f"{ROOT}:/repo:ro",
                "-w",
                "/repo",
                "-e",
                "LODGE_SANDBOX_RUNNER_SOCKET=/sandbox-jobs/runner.sock",
                "-e",
                "LODGE_SANDBOX_RUNNER_JOBS_DIR=/sandbox-jobs",
            ]
            run(
                "docker",
                "run",
                "-d",
                "--name",
                runner,
                "--network",
                "none",
                "--cap-add",
                "SYS_ADMIN",
                "--cap-add",
                "NET_ADMIN",
                "--security-opt",
                "seccomp=unconfined",
                "--security-opt",
                "apparmor=unconfined",
                "--security-opt",
                "no-new-privileges:true",
                *common,
                "-e",
                "LODGE_SANDBOX_SHARE_CONTAINER_NET=1",
                image,
                "python",
                "-m",
                "backend.core.sandbox.runner_service",
            )
            for _ in range(100):
                ready = subprocess.run(
                    [
                        "docker",
                        "exec",
                        runner,
                        "python",
                        "-c",
                        "import os; assert os.path.exists('/sandbox-jobs/runner.sock')",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
                if ready.returncode == 0:
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError("sandbox runner did not start")
            run(
                "docker",
                "exec",
                "-d",
                runner,
                "python",
                "-c",
                "import socket,time; s=socket.socket(); s.bind(('127.0.0.1',0)); "
                "s.listen(); p=s.getsockname()[1]; "
                "open('/sandbox-jobs/loopback-port','w').write(str(p)); "
                "time.sleep(300)",
            )
            code = textwrap.dedent("""
                import sys, types, uuid
                from pathlib import Path
                import shutil, subprocess, tempfile
                stub = types.ModuleType("backend.core.sandbox.egress_broker")
                stub.default_socket_path = lambda: Path(
                    "/sandbox-jobs/lge-" + uuid.uuid4().hex[:12] + ".sock"
                )
                sys.modules[stub.__name__] = stub
                from backend.core.sandbox.package_resolver import prepare_environment
                from backend.core.sandbox.os_launch import run_sandboxed_subprocess
                with tempfile.TemporaryDirectory() as tmp:
                    target = Path(tmp) / "site-packages"
                    lock = prepare_environment(
                        ["sgmllib3k==1.0.0", "scipy", "pulp<4", "ortools"], target=target
                    )
                    assert "sgmllib3k==1.0.0" in lock
                    job = Path(tmp) / "job"
                    job.mkdir()
                    shutil.copytree(target, job / "site-packages")
                    script = job / "check.py"
                    script.write_text(
                        "import socket,sys\\nsys.path.insert(0,sys.argv[1])\\n"
                        "import sgmllib,scipy,pulp\\n"
                        "from scipy.optimize import linprog\\n"
                        "assert linprog([1],bounds=[(2,None)]).x[0] == 2\\n"
                        "problem=pulp.LpProblem('test',pulp.LpMinimize)\\n"
                        "x=pulp.LpVariable('x',lowBound=2);problem += x\\n"
                        "assert problem.solve(pulp.PULP_CBC_CMD(msg=False)) == 1\\n"
                        "assert pulp.value(x) == 2\\n"
                        "s=socket.socket();s.settimeout(1)\\n"
                        "assert s.connect_ex(('127.0.0.1',int(sys.argv[2]))) != 0\\n"
                        "assert any(line.strip() == 'CapEff:\\t0000000000000000' "
                        "for line in open('/proc/self/status'))\\n"
                        "print('packages worked; loopback and capabilities isolated')\\n"
                    )
                    port = Path('/sandbox-jobs/loopback-port').read_text()
                    result = run_sandboxed_subprocess(
                        [sys.executable, str(script), str(job / 'site-packages'), port],
                        writable_root=job, workdir=job,
                        env={'PATH': '/usr/local/bin:/usr/bin:/bin'},
                        timeout=20, require_bwrap=True,
                    )
                    assert result.returncode == 0, result.stderr
                    print(result.stdout)
                    import json
                    runner = job / 'function_runner.py'
                    shutil.copyfile('/repo/backend/core/functions/_function_runner.py', runner)
                    source = job / 'source.py'
                    source.write_text(
                        "from scipy.optimize import linprog\\nimport pulp\\n"
                        "from ortools.sat.python import cp_model\\n"
                        "def run(context):\\n"
                        "    model = cp_model.CpModel()\\n"
                        "    v = model.NewIntVar(2, 5, 'v'); model.Minimize(v)\\n"
                        "    solver = cp_model.CpSolver()\\n"
                        "    solver.parameters.num_search_workers = 2\\n"
                        "    solver.parameters.cp_model_presolve = False\\n"
                        "    solver.parameters.log_search_progress = True\\n"
                        "    solver.parameters.log_to_stdout = False\\n"
                        "    messages = []; solver.log_callback = messages.append\\n"
                        "    assert solver.Solve(model) == cp_model.OPTIMAL\\n"
                        "    assert solver.Value(v) == 2\\n"
                        "    assert any('2 workers' in line for line in messages)\\n"
                        "    p = pulp.LpProblem('test', pulp.LpMinimize)\\n"
                        "    x = pulp.LpVariable('x', lowBound=2)\\n"
                        "    p += x\\n"
                        "    status = p.solve(pulp.PULP_CBC_CMD(msg=False))\\n"
                        "    return {'outputs': [], 'scipy': float(linprog([1], "
                        "bounds=[(2,None)]).x[0]), 'pulp': float(pulp.value(x)), "
                        "'status': status}\\n"
                    )
                    (job / 'context.json').write_text('{}')
                    (job / 'allowed.json').write_text(json.dumps(['scipy', 'pulp', 'ortools']))
                    result = run_sandboxed_subprocess(
                        [sys.executable, str(runner), '--source', str(source),
                         '--context', str(job / 'context.json'),
                         '--output', str(job / 'output.json'),
                         '--allowed-imports', str(job / 'allowed.json'),
                         '--error', str(job / 'error.json'),
                         '--package-dir', str(job / 'site-packages'), '--memory-mb', '2048'],
                        writable_root=job, workdir=job,
                        env={'PATH': '/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8'},
                        timeout=45, require_bwrap=True,
                    )
                    assert result.returncode == 0, result.stderr + (job / 'error.json').read_text()
                    manifest = json.loads((job / 'output.json').read_text())
                    assert (manifest['scipy'], manifest['pulp'], manifest['status']) == (2, 2, 1)
                    print('function runner solved SciPy, PuLP, and OR-Tools problems')
            """)
            # Submit as the non-root app user, as the prod api and worker do:
            # the runner is root, so a root submitter would hide every
            # ownership gap between the submitter's job tree and the jail.
            run(
                "docker",
                "run",
                "--rm",
                "--network",
                "bridge",
                "--user",
                "appuser",
                *common,
                image,
                "python",
                "-c",
                code,
            )
        finally:
            for command in (
                ("docker", "rm", "-f", runner),
                ("docker", "volume", "rm", volume),
                ("docker", "image", "rm", image),
            ):
                subprocess.run(
                    command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
                )


if __name__ == "__main__":
    main()
