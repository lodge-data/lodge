# Security Policy

## Supported Versions

There are no tagged releases yet; v0.1.0 is planned. Until then, only the
latest `main` branch and the images built from it receive security fixes. After
that, the current tagged release will too.

## Self-Hosted Security Patches & Advisories

When a security vulnerability is confirmed in Lodge:

1. **Private advisory & CVE assignment:** Critical and high-severity issues are
   tracked via **GitHub Private Security Advisories** so maintainers can develop
   and verify a fix before public disclosure.
2. **Fix and advisory together:** The fix lands on `main` and new Community
   images are published alongside a GitHub Security Advisory that gives the
   affected commits, impact, and upgrade steps. Once tagged releases exist, the
   fix also ships as one, with a `SECURITY:` entry in the release notes.
3. **Recommended self-host upgrade practice:**
   - Pin deployments to immutable container image digests, and move the pin when
     an advisory is published.
   - Watch **Security Advisories** on GitHub to be notified.
   - Set your own `POSTGRES_PASSWORD` and `LODGE_APP_DB_PASSWORD` before the
     first boot. Postgres applies its password only when it creates the data
     volume. Lodge generates a unique `LODGE_SECRET_KEY` on first boot, and
     first-run setup requires the code printed in the api log.
   - Before exposing `docker-compose.core.yml` beyond `127.0.0.1`, create the
     admin account with a strong password (at `/setup`, or with
     `LODGE_INITIAL_ADMIN_PASSWORD`), and set `LODGE_COOKIE_SECURE=true` behind a
     TLS-terminating reverse proxy.

## Reporting a Vulnerability

**Do not open a public GitHub issue for security problems.** Instead, report
vulnerabilities privately by emailing `mark@lodgelabs.ai` (or via GitHub
private vulnerability reporting when enabled on the repository).

Please include:

- A description of the vulnerability and the affected component
- Steps to reproduce (or a proof of concept)
- The commit SHA or image digest you tested against
- Any suggested remediation, if you have one

### What to expect

- **Acknowledgement** within 3 business days
- **Initial assessment** (severity, affected versions, planned fix timeline)
  within 10 business days
- **Coordinated disclosure**: we will work with you on a disclosure date
  that balances user protection with your right to publish findings

We do not currently operate a bug bounty program but will credit
reporters in the advisory unless you ask otherwise.

## Scope

**In scope**

- The Lodge backend (`backend/`), frontend (`frontend/`), and their
  default Docker deployment topology
- Authentication, authorization, and session management
- SQL injection, XSS, SSRF, CSRF, RCE, path traversal, privilege escalation
- Credential handling (OAuth tokens, API keys, signing keys)
- OIDC and distributed connector integrations

**Out of scope**

- Third-party dependency CVEs without a demonstrated impact on Lodge — open a
  regular issue if a pinned dependency needs a bump
- Denial-of-service via resource exhaustion in a self-hosted deployment the
  operator controls (e.g. "send 1M documents and run out of disk")
- Social engineering of contributors or operators
- Physical attacks on infrastructure the operator controls

## Automated checks

Every pull request in this repository runs automated CI checks in
`.github/workflows/ci.yml`:

- **Open-core boundary & setup tests** — blocks imports of
  `backend/enterprise/` and checks that the application still loads with its core
  routes (it does not start the full stack), checks architecture boundaries, first-run `/setup` auth
  flows, Community Compose config, and public docs hygiene
- **Frontend typecheck & auth unit tests** — TypeScript typecheck plus login
  and first-run setup test suites
- **Community Compose validation** — validates `docker-compose.core.yml` and
  the `docker-compose.community.yml` override

Release workflows (`.github/workflows/publish-community-images.yml`) build
`amd64` and `arm64` Community images and scan every OCI layer tarball on both
architectures before tagging `:latest` or release tags to verify zero
`backend/enterprise/` files exist in any layer.

## Hardening practices

- The API, worker, scheduler and migration containers run as a non-root user.
  The sandbox runner does not; see [Sandbox runner](#sandbox-runner)
- Images exclude test code and development dependencies via `.dockerignore`
- GitHub Actions workflows request minimal token permissions (`contents: read`,
  plus `packages: write` only in the container publish workflow)
- Outbound HTTP from connectors, webhooks, and agents routes through
  connect-time SSRF validation (`lodge-egress`)
- Secrets are never logged; test fixtures use clearly labelled placeholder
  credentials

## Sandbox runner

The `sandbox-runner` container executes Python that users and agents write. It
is an exception to the non-root rule, and it is the most privileged container in
the stack.

**What it is granted.** It runs as root with the `SYS_ADMIN` and `NET_ADMIN`
capabilities and with Docker's default seccomp and AppArmor profiles turned off.
[bubblewrap](https://github.com/containers/bubblewrap) needs these to create the
namespaces each job runs in.

**What limits it:**

- `network_mode: none`: the container has no network.
- It does not mount the Docker socket, and receives no `.env`, database, Redis,
  model-provider or storage credentials.
- `no-new-privileges` is set, and memory is capped.
- It shares two volumes with the API and worker: the Unix socket that accepts
  jobs, and the job directories.
- Every job runs inside bubblewrap with all capabilities dropped, its own
  process, IPC, hostname and cgroup namespaces, a read-only system tree, and one
  writable job directory. The runner refuses jobs when bubblewrap is not
  available.
- No other container in the core stack has these permissions.

**What that does and does not protect against.** The design keeps ordinary
authored code away from the network, credentials, the database, and other jobs'
files. It is not a virtual machine: jobs share the host's kernel. Someone who can
run code in Lodge and who also has a working kernel exploit or bubblewrap escape
would become root in a container that holds `SYS_ADMIN` without a seccomp
filter. Treat that as access to the host.

**If you do not trust everyone who can write code in Lodge,** run it on a
dedicated virtual machine that holds nothing else, or put the containers under a
stronger boundary such as gVisor or Kata Containers. Keep the host kernel
patched. Do not set `LODGE_RUN_PYTHON_ALLOW_UNSANDBOXED=1`.

The full `docker-compose.yml` has a second exception, `app-ide-runtime`, which
runs app code-editor sessions. It also runs as root to launch bubblewrap, with a
reduced capability set, a read-only root filesystem and no network. Short-lived
setup containers that fix volume ownership also run as root.

A way out of the sandbox is in scope for this policy. Please report it.
