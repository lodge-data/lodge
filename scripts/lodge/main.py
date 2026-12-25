#!/usr/bin/env python3
"""One entry point for the agent working environment.

Several agents work this repository at once, across many worktrees, and until
now nothing coordinated them. Ports were fixed constants, so two stacks fought
over 5176. Dependencies were installed per worktree, so a new one cost minutes
before it could run a test. Nothing recorded which worktree was under load, so
a `git checkout` could reload a running server onto another branch. Each of
those is the same missing thing: state that has to be shared BETWEEN worktrees
had nowhere to live.

Two layers, deliberately:

* Code and documentation are git-tracked here, so every worktree gets this file
  automatically and at the revision it has checked out.
* Runtime coordination lives in one machine-global directory, ``~/.lodge``,
  because that is exactly the state two worktrees must agree on. A remote store
  would add failure modes without solving anything; these agents share a
  machine.

Discovery is a ``lodge`` shim on PATH (``make agent-env-install``), so an agent
in any directory can run ``lodge doctor`` and find everything from there.

    lodge doctor                     what is installed, what is live
    lodge workspace create NAME      warm isolated worktree in seconds
    lodge workspace list|destroy     what exists, and clean removal
    lodge ports list                 who owns which ports
    lodge stacks                     which worktree is serving a live stack
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

# Run as a script rather than a package, so make the sibling module importable.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import discover  # noqa: E402
from workspace_config import workspace_test_database, write_workspace_env  # noqa: E402
from workspace_database import (  # noqa: E402
    PSQL_HOST,
    PSQL_PORT,
    clone_database,
    postgres_is_up,
    psql,
)
from workspace_dependencies import lockfile_hash, warm_node_modules  # noqa: E402

HOME = Path(os.environ.get("LODGE_STATE_HOME", Path.home() / ".lodge"))
STATE = HOME / "state"
CACHE = HOME / "cache"
PORTS_FILE = STATE / "ports.json"
LOCK_FILE = STATE / ".lock"
WORKSPACES = STATE / "workspaces"

# Well clear of the fixed dev ports (8000, 5176, 1234, 3002) and of anything
# the OS hands out ephemerally.
PORT_RANGE_START = 20000
PORT_RANGE_END = 29990
BLOCK_SIZE = 10

# Named offsets inside a workspace's block, so a script can ask for "the api
# port" without knowing the block's base.
PORT_ROLES = ("api", "frontend", "realtime", "prometheus", "spare1", "spare2")


# A workspace name reaches a filesystem path, a git branch name, and a database
# name that is interpolated into SQL. Unvalidated, `../../thing` escapes the
# workspace root and a quote breaks out of the SQL string. Constrain it once,
# here, rather than escaping it correctly in three different places.
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")


def valid_name(name: str) -> bool:
    return bool(NAME_PATTERN.match(name))


def repo_root() -> Path:
    """The checkout this command is acting on."""

    found = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    if found.returncode == 0 and found.stdout.strip():
        return Path(found.stdout.strip())
    fallback = os.environ.get("LODGE_REPO", str(Path.home() / "lodge"))
    return Path(fallback)


@contextmanager
def state_lock():
    """Serialise every mutation of shared state across agents and worktrees.

    Port allocation is read-modify-write. Two agents creating a workspace at the
    same moment would otherwise both see the same free block and both take it,
    which is the collision this whole file exists to prevent.
    """

    STATE.mkdir(parents=True, exist_ok=True)
    LOCK_FILE.touch(exist_ok=True)
    with LOCK_FILE.open("r+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def load_ports() -> dict:
    if not PORTS_FILE.exists():
        return {}
    try:
        return json.loads(PORTS_FILE.read_text())
    except json.JSONDecodeError:
        return {}


def save_ports(data: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    PORTS_FILE.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return probe.connect_ex(("127.0.0.1", port)) != 0


def allocate_block(name: str) -> dict:
    """Reserve a contiguous port block for one workspace.

    Recorded blocks are honoured even when nothing is listening, because a
    stopped stack still owns its ports; taking them would break it on restart.
    Blocks are also probed live, so a port grabbed by something outside this
    registry is skipped rather than double-assigned.
    """

    with state_lock():
        blocks = load_ports()
        if name in blocks:
            return blocks[name]
        taken = {entry["base"] for entry in blocks.values()}
        for base in range(PORT_RANGE_START, PORT_RANGE_END, BLOCK_SIZE):
            if base in taken:
                continue
            if not all(port_is_free(base + offset) for offset in range(len(PORT_ROLES))):
                continue
            entry = {
                "base": base,
                "size": BLOCK_SIZE,
                "roles": {role: base + index for index, role in enumerate(PORT_ROLES)},
            }
            blocks[name] = entry
            save_ports(blocks)
            return entry
        raise RuntimeError("no free port block available")


def release_block(name: str) -> None:
    with state_lock():
        blocks = load_ports()
        if blocks.pop(name, None) is not None:
            save_ports(blocks)


def record_workspace(name: str, workspace: Path, branch: str, ports: dict, database: str) -> None:
    WORKSPACES.mkdir(parents=True, exist_ok=True)
    (WORKSPACES / f"{name}.json").write_text(
        json.dumps(
            {
                "name": name,
                "path": str(workspace),
                "branch": branch,
                "ports": ports["roles"],
                "database": database,
                "test_database": f"{database}_test",
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def cmd_workspace_create(args) -> int:
    repo = repo_root()
    name = args.name
    if not valid_name(name):
        print(
            f"invalid workspace name {name!r}: use lowercase letters, digits, "
            "hyphen or underscore, starting with a letter or digit",
            file=sys.stderr,
        )
        return 2
    root = Path(os.environ.get("LODGE_WORKSPACE_ROOT", Path.home() / "lodge-workspaces"))
    workspace = root / name
    if workspace.exists():
        print(f"{workspace} already exists", file=sys.stderr)
        return 1
    base = args.base or "origin/main"
    branch = args.branch or f"work/{name}"

    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "fetch", "origin", "--quiet"], check=False)
    created = subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", "-b", branch, str(workspace), base],
        capture_output=True,
        text=True,
    )
    if created.returncode != 0:
        print(created.stderr.strip(), file=sys.stderr)
        return 1

    ports = allocate_block(name)
    node = warm_node_modules(repo, workspace, CACHE)
    database = f"lodge_ws_{name}".replace("-", "_")
    db_status = clone_database(name)
    write_workspace_env(workspace, name, ports, database)
    record_workspace(name, workspace, branch, ports, database)

    print(f"workspace {name}")
    print(f"  path      {workspace}")
    print(f"  branch    {branch} (from {base})")
    print(f"  ports     {ports['roles']['api']}-{ports['base'] + BLOCK_SIZE - 1}"
          f" (api {ports['roles']['api']}, frontend {ports['roles']['frontend']})")
    print(f"  deps      {node}")
    print(f"  database  {db_status}")
    print(f"\n  cd {workspace} && source .lodge-workspace.env")
    return 0


def cmd_workspace_db_template(args) -> int:
    """Build the migrated database that every workspace is cloned from.

    Paid once, in minutes. Every workspace afterwards is a Postgres template
    copy, which takes about a second. Running the alembic chain per workspace
    instead is what makes people reuse and pollute one shared database rather
    than taking a clean one.
    """

    repo = repo_root()
    template = os.environ.get("LODGE_DB_TEMPLATE", "lodge_workspace_template")
    if not postgres_is_up():
        print(f"postgres is not reachable at {PSQL_HOST}:{PSQL_PORT}", file=sys.stderr)
        return 2

    exists = psql(f"select 1 from pg_database where datname='{template}'").stdout.strip() == "1"
    if exists and not args.rebuild:
        print(f"template {template} already exists (use --rebuild to recreate)")
        return 0
    if exists:
        # A template with live connections cannot be dropped or copied, and the
        # usual cause is a workspace stack still holding it open.
        psql(
            "select pg_terminate_backend(pid) from pg_stat_activity "
            f"where datname='{template}' and pid <> pg_backend_pid()"
        )
        subprocess.run(["dropdb", "--if-exists", "-h", PSQL_HOST, "-p", PSQL_PORT, template],
                       capture_output=True, text=True)

    if args.from_database:
        source = args.from_database
        busy = psql(
            f"select count(*) from pg_stat_activity where datname='{source}'"
        ).stdout.strip()
        if busy not in ("", "0"):
            print(
                f"{source} has {busy} active connection(s); Postgres cannot copy a "
                "database in use. Stop what is connected, or use the migrate path.",
                file=sys.stderr,
            )
            return 1
        created = subprocess.run(
            ["createdb", "-h", PSQL_HOST, "-p", PSQL_PORT, "-T", source, template],
            capture_output=True, text=True,
        )
        if created.returncode != 0:
            print(created.stderr.strip(), file=sys.stderr)
            return 1
        print(f"template {template} created from {source}")
        return 0

    created = subprocess.run(["createdb", "-h", PSQL_HOST, "-p", PSQL_PORT, template],
                             capture_output=True, text=True)
    if created.returncode != 0:
        print(created.stderr.strip(), file=sys.stderr)
        return 1
    url = f"postgresql+psycopg2://{os.environ.get('USER', '')}@{PSQL_HOST}:{PSQL_PORT}/{template}"
    print(f"running migrations into {template} (once; workspaces clone it after)")
    migrated = subprocess.run(
        [str(repo / "scripts" / "dev-local-env.sh"), "--",
         str(repo / "scripts" / "dev-local-backend-runtime.sh"), "exec",
         "alembic", "-c", str(repo / "backend" / "alembic.ini"), "upgrade", "head"],
        cwd=repo,
        env={**os.environ, "DATABASE_URL": url, "LODGE_DATABASE_URL": url},
        capture_output=True,
        text=True,
    )
    if migrated.returncode != 0:
        print((migrated.stderr or migrated.stdout).strip()[-800:], file=sys.stderr)
        print(f"\nmigration failed; {template} left in place for inspection", file=sys.stderr)
        return 1
    print(f"template {template} is migrated and ready")
    return 0


def cmd_workspace_db(args) -> int:
    """(Re)create just the database for an existing workspace.

    Referenced by `workspace create` when postgres was down or the template was
    missing, so the workspace is still usable once those are fixed rather than
    having to be destroyed and rebuilt.
    """

    record = WORKSPACES / f"{args.name}.json"
    if not record.exists():
        print(f"no such workspace: {args.name}", file=sys.stderr)
        return 1
    data = json.loads(record.read_text())
    status = clone_database(args.name)
    print(f"{data['database']}: {status}")
    return 0 if "cloned" in status else 1


def cmd_workspace_list(_args) -> int:
    if not WORKSPACES.exists() or not any(WORKSPACES.glob("*.json")):
        print("no workspaces")
        return 0
    for record in sorted(WORKSPACES.glob("*.json")):
        data = json.loads(record.read_text())
        alive = Path(data["path"]).exists()
        print(f"{data['name']:<24} {data['branch']:<34} api={data['ports']['api']} "
              f"{'' if alive else '(path missing)'}")
    return 0


def cmd_workspace_destroy(args) -> int:
    repo = repo_root()
    record = WORKSPACES / f"{args.name}.json"
    if not record.exists():
        print(f"no such workspace: {args.name}", file=sys.stderr)
        return 1
    data = json.loads(record.read_text())
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "remove", "--force", data["path"]],
        capture_output=True,
        text=True,
    )
    shutil.rmtree(data["path"], ignore_errors=True)
    subprocess.run(["dropdb", "--if-exists", "-h", PSQL_HOST, "-p", PSQL_PORT, data["database"]],
                   capture_output=True, text=True)
    subprocess.run(
        [
            "dropdb",
            "--if-exists",
            "-h",
            PSQL_HOST,
            "-p",
            PSQL_PORT,
            data.get("test_database", f"{data['database']}_test"),
        ],
        capture_output=True,
        text=True,
    )
    release_block(args.name)
    record.unlink()

    # Delete the branch too, or the name cannot be reused. Use the safe form:
    # git refuses when the branch holds commits that are not merged anywhere,
    # and a disposable workspace is not worth losing work over. --force opts in.
    flag = "-D" if args.force else "-d"
    removed = subprocess.run(
        ["git", "-C", str(repo), "branch", flag, data["branch"]],
        capture_output=True,
        text=True,
    )
    if removed.returncode == 0:
        branch_note = f"branch {data['branch']} deleted"
    else:
        branch_note = (
            f"branch {data['branch']} KEPT (unmerged commits; "
            f"re-run with --force to delete)"
        )
    print(f"removed workspace {args.name}: worktree, database, port block; {branch_note}")
    return 0


VENVS = CACHE / "venvs"


def requirements_hash(repo: Path) -> str | None:
    """Identity of a Python environment: the requirement files that build it."""

    files = [
        repo / "backend" / "requirements.txt",
        repo / "backend" / "requirements-dev.txt",
    ]
    present = [path for path in files if path.exists()]
    if not present:
        return None
    digest = hashlib.sha256()
    for path in present:
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def ensure_python_env(repo: Path, rebuild: bool = False) -> tuple[Path | None, str]:
    """A prebuilt virtualenv shared by every worktree on the same requirements.

    Opt-in, and off by default. Measured honestly: `uv run --with-requirements`
    costs about 16 seconds only on a cold uv cache. In steady state it is 0.28s
    against 0.04s for a prebuilt venv, and the venv costs a gigabyte of disk.
    On a laptop that runs out of space, 0.24 seconds per invocation is not
    worth a gigabyte, so `lodge test` uses uv unless a venv already exists.
    Build one with `lodge env --build` if you are running backend tests in a
    tight loop and have the space.

    Keying on the requirement files means a branch that changes dependencies
    gets its own environment instead of silently reusing the wrong one, and no
    staleness is possible because nothing here caches project code. Only
    third-party packages live in the venv; the repository is always read fresh
    from disk.
    """

    digest = requirements_hash(repo)
    if digest is None:
        return None, "no backend requirement files found"
    venv = VENVS / digest
    python = venv / "bin" / "python"
    if python.exists() and not rebuild:
        return python, f"ready ({digest})"
    if not shutil.which("uv"):
        return None, "uv is not installed"
    if rebuild and venv.exists():
        shutil.rmtree(venv, ignore_errors=True)
    VENVS.mkdir(parents=True, exist_ok=True)
    created = subprocess.run(["uv", "venv", str(venv)], capture_output=True, text=True)
    if created.returncode != 0:
        return None, created.stderr.strip()[:200]
    install = ["uv", "pip", "install", "--python", str(python)]
    for name in ("requirements.txt", "requirements-dev.txt"):
        path = repo / "backend" / name
        if path.exists():
            install += ["-r", str(path)]
    installed = subprocess.run(install, capture_output=True, text=True)
    if installed.returncode != 0:
        return None, installed.stderr.strip()[-300:]
    return python, f"built ({digest})"


def cmd_env(args) -> int:
    repo = repo_root()
    if not (args.build or args.rebuild):
        digest = requirements_hash(repo)
        existing = (VENVS / digest / "bin" / "python") if digest else None
        if existing and existing.exists():
            print(f"prebuilt python env present ({digest})\n  {existing}")
        else:
            print(
                "no prebuilt python env (this is the default; `lodge test backend` "
                "uses uv).\n  build one with `lodge env --build` if you run backend "
                "tests in a tight loop; it costs about 1 GB."
            )
        return 0
    python, status = ensure_python_env(repo, rebuild=args.rebuild)
    print(f"python env: {status}")
    if python:
        print(f"  {python}")
        return 0
    return 1


def cmd_test(args) -> int:
    """Run a suite through the warm environment."""

    repo = repo_root()
    if args.suite == "frontend":
        return subprocess.run(
            ["npx", "vitest", "run", *args.rest], cwd=repo / "frontend"
        ).returncode

    # Use a prebuilt environment only when one already exists; never build one
    # implicitly. See ensure_python_env for why the trade does not pay.
    digest = requirements_hash(repo)
    prebuilt = (VENVS / digest / "bin" / "python") if digest else None
    env = dict(os.environ)
    # Without a database URL pytest reaches for a Docker testcontainer and every
    # test errors at collection, which reads as a catastrophic failure rather
    # than a missing setting.
    if "TEST_DATABASE_URL" not in env:
        database = workspace_test_database(Path.cwd() / ".lodge-workspace.env")
        if database:
            user = os.environ.get("USER", "")
            env["TEST_DATABASE_URL"] = (
                f"postgresql+psycopg2://{user}@{PSQL_HOST}:{PSQL_PORT}/{database}"
            )
    selection = args.rest or ["backend/tests"]
    if prebuilt and prebuilt.exists():
        command = [str(prebuilt), "-m", "pytest", *selection]
    else:
        command = [
            "uv", "run", "--no-project",
            "--with-requirements", str(repo / "backend" / "requirements.txt"),
            "--with-requirements", str(repo / "backend" / "requirements-dev.txt"),
            "python", "-m", "pytest", *selection,
        ]
    return subprocess.run(command, cwd=repo, env=env).returncode


def cmd_who(args) -> int:
    return discover.who(args.term, repo_root())


def cmd_impact(args) -> int:
    return discover.impact(args.base, repo_root())


def cmd_ports_list(_args) -> int:
    blocks = load_ports()
    if not blocks:
        print("no port blocks allocated")
        return 0
    for name, entry in sorted(blocks.items()):
        roles = " ".join(f"{role}={port}" for role, port in sorted(entry["roles"].items()))
        print(f"{name:<24} {roles}")
    return 0


def cmd_stacks(_args) -> int:
    repo = repo_root()
    registry = repo / "scripts" / "dev-stack-registry.sh"
    if not registry.exists():
        print("dev-stack-registry.sh not found in this checkout", file=sys.stderr)
        return 1
    return subprocess.run([str(registry), "list"]).returncode


def cmd_doctor(_args) -> int:
    repo = repo_root()
    print(f"repo            {repo}")
    print(f"state           {HOME}")
    root = os.environ.get("LODGE_WORKSPACE_ROOT", Path.home() / "lodge-workspaces")
    print(f"workspace root  {root}")
    for tool in ("git", "psql", "createdb", "node", "npx", "nginx", "openssl"):
        found = shutil.which(tool)
        print(f"  {'ok  ' if found else 'MISS'} {tool}")
    digest = lockfile_hash(repo)
    store = CACHE / "node_modules" / digest if digest else None
    print(f"  {'ok  ' if store and store.exists() else 'cold'} node_modules store"
          f"{f' ({digest})' if digest else ''}")
    print(f"  {'ok  ' if postgres_is_up() else 'down'} postgres {PSQL_HOST}:{PSQL_PORT}")
    blocks = load_ports()
    print(f"  {len(blocks)} port block(s) allocated, "
          f"{len(list(WORKSPACES.glob('*.json'))) if WORKSPACES.exists() else 0} workspace(s)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="lodge", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor").set_defaults(func=cmd_doctor)
    sub.add_parser("stacks").set_defaults(func=cmd_stacks)

    who = sub.add_parser("who", help="where a concept lives, in every spelling")
    who.add_argument("term")
    who.set_defaults(func=cmd_who)

    impact = sub.add_parser("impact", help="what this change puts at risk")
    impact.add_argument("--base", default="origin/main")
    impact.set_defaults(func=cmd_impact)

    env = sub.add_parser("env")
    env.add_argument("--build", action="store_true", help="build the optional prebuilt venv")
    env.add_argument("--rebuild", action="store_true")
    env.set_defaults(func=cmd_env)

    test = sub.add_parser("test")
    test.add_argument("suite", choices=("backend", "frontend"))
    test.add_argument("rest", nargs=argparse.REMAINDER)
    test.set_defaults(func=cmd_test)

    workspace = sub.add_parser("workspace").add_subparsers(dest="action", required=True)
    create = workspace.add_parser("create")
    create.add_argument("name")
    create.add_argument("--base", help="git ref to branch from (default origin/main)")
    create.add_argument("--branch", help="branch name (default work/NAME)")
    create.set_defaults(func=cmd_workspace_create)
    template = workspace.add_parser("db-template")
    template.add_argument("--rebuild", action="store_true", help="recreate an existing template")
    template.add_argument(
        "--from-database",
        help="clone an already-migrated database instead of migrating",
    )
    template.set_defaults(func=cmd_workspace_db_template)
    database = workspace.add_parser("db")
    database.add_argument("name")
    database.set_defaults(func=cmd_workspace_db)
    workspace.add_parser("list").set_defaults(func=cmd_workspace_list)
    destroy = workspace.add_parser("destroy")
    destroy.add_argument("name")
    destroy.add_argument(
        "--force",
        action="store_true",
        help="delete the branch even when it holds unmerged commits",
    )
    destroy.set_defaults(func=cmd_workspace_destroy)

    ports = sub.add_parser("ports").add_subparsers(dest="action", required=True)
    ports.add_parser("list").set_defaults(func=cmd_ports_list)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
