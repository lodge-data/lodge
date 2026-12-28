# Deploying Lodge

This guide is for running Lodge on your own machine or server with the core
stack, [`docker-compose.core.yml`](../../docker-compose.core.yml). For day-2
operations (migrations, backups, upgrades) see [operating.md](operating.md). If
you do not want to run it yourself, [Lodge Cloud](https://lodgelabs.ai/signup.html)
is the hosted version.

## What the core stack runs

| Service | What it does |
| --- | --- |
| `db` | Postgres 16 with pgvector and PostGIS |
| `redis` | Job queue and cache |
| `migrate` | Runs once per `up`: applies database migrations, creates the restricted `lodge_app` database role, and creates the first admin when you configured one |
| `api` | HTTP API, MCP server, and the web UI, on port 8000 |
| `worker` | Ingestion, transforms, pipelines, and agent jobs |
| `scheduler` | Cron-style tasks and recovery of interrupted work |
| `sandbox-runner` | Runs authored Python in isolation |
| `realtime` | Live editing of tables, spreadsheets, documents, and transform source. Browsers reach it through the `api` port, at `/realtime-collab` |

It does not include Office document editing, the browser code editor for apps,
OpenSearch, or the bundled nginx. Those are in the
[full Compose file](#the-full-compose-file).

## Prerequisites

- **Host**: Linux, or macOS or Windows with Docker Desktop, on amd64 or arm64.
- **Memory**: at least 8 GB allocated to Docker. Heavy ingestion benefits from
  more memory and faster SSDs.
- **Disk**: 20 GB for images and baseline data, then roughly 3x your source
  files. Large installations should use the
  [external data plane](external-data-plane.md).
- **Docker**: Docker Engine with Compose 2.24 or newer (`docker compose`, not
  the older `docker-compose`).
- **For access from other machines**: a domain name, and a reverse proxy that
  terminates TLS.
- **Model providers**: a chat model for agents and an embedding model for
  semantic search. You add the keys in the admin panel after the first boot.

## Step 1: Get the code and configure it

```bash
git clone https://github.com/lodge-data/lodge.git
cd lodge
```

For a trial on your own machine you can skip to step 2. For anything other
people will use, create `.env` first:

```bash
umask 077
cat > .env <<EOF
LODGE_SECRET_KEY=$(openssl rand -hex 32)
POSTGRES_PASSWORD=$(openssl rand -hex 24)
LODGE_APP_DB_PASSWORD=$(openssl rand -hex 24)
EOF
```

Keep a copy of this file somewhere safe. `LODGE_SECRET_KEY` also encrypts the
connector credentials Lodge stores, so a restored database is only fully
usable with the same key.

**Set the two database passwords before the first boot.** Postgres applies
them when it creates its data volume. Changing them in `.env` afterwards leaves
the database on the old password and the stack stops connecting. To change
them later, change the role's password inside Postgres first.

Use only letters and digits in the database passwords: they are placed inside
connection URLs.

`.env.example` lists every setting. It is written for the full Compose file, so
copy over the settings you need instead of the whole file.

## Step 2: Start it

```bash
docker compose -f docker-compose.core.yml up -d
```

The first boot takes about 2 minutes after the images have downloaded, most of
it database migrations. To build the images from source instead, add `--build`;
that takes several minutes more. Wait until this returns
`{"status":"ready"}`:

```bash
curl -fsS http://127.0.0.1:8000/healthz/ready
```

If port 8000 is taken, set `LODGE_PORT` in `.env` or in front of the command
(`LODGE_PORT=8080 docker compose ...`) and use that port in every URL below.

If it does not become ready, look at the migration and API logs:

```bash
docker compose -f docker-compose.core.yml logs migrate api
```

## Step 3: Create the first admin

Print the one-time setup link and open it to create the admin account:

```bash
docker compose -f docker-compose.core.yml logs api | grep "First-run setup"
```

Setup needs the code in that link, so only someone who can read the server log
can claim the install. `/setup` locks once the first account exists.

For unattended installs, set `LODGE_INITIAL_ADMIN_EMAIL` and
`LODGE_INITIAL_ADMIN_PASSWORD` (at least 8 characters) before starting the
stack. The `migrate` service creates that account. It does nothing once any
user exists.

Then connect a chat model in **Admin -> AI**: pick a provider, paste its API key,
and choose a model. Create API keys for agents and integrations in
**Admin -> API Keys**.

## Step 4: Put TLS in front

The core stack listens on `127.0.0.1` only. To reach it from other machines, run
a reverse proxy on the same host. Create the admin account first, so nobody
else can reach the setup screen.

Add your public address to `.env`, then run `up -d` again:

```bash
LODGE_FRONTEND_URL=https://lodge.your-domain.example.org
LODGE_CORS_ORIGINS=["https://lodge.your-domain.example.org"]
LODGE_COOKIE_SECURE=true
# Trust the proxy's X-Forwarded-For and X-Forwarded-Proto headers. Safe while
# the port is published on 127.0.0.1 only.
FORWARDED_ALLOW_IPS=*
```

With [Caddy](https://caddyserver.com), which obtains the certificate itself, the
whole configuration is:

```text
lodge.your-domain.example.org {
    header Strict-Transport-Security "max-age=31536000"
    reverse_proxy 127.0.0.1:8000
}
```

With nginx, inside the `server` block that holds your certificate:

```nginx
client_max_body_size 50m;

location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;       # agent answers stream
    proxy_read_timeout 300s;
}

location /realtime-collab {       # live editing uses a WebSocket
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 3600s;
}
```

## Step 5: Check the installation

- [ ] `https://<your-domain>/healthz/ready` returns `{"status":"ready"}`
- [ ] You can sign in, and `/admin` opens for your user
- [ ] `docker compose -f docker-compose.core.yml ps` shows `api`, `db`, `redis`,
      `realtime` and `sandbox-runner` as healthy
- [ ] A test document finishes ingesting
- [ ] A Python transform runs, which proves the sandbox runner works on your
      kernel
- [ ] A backup exists off the host, and you have restored one
      ([Backup and restore](operating.md#backup-and-restore))

## Upgrades

The `latest` images follow `main`; release tags such as `v0.1.1` are also
published. Take a [backup](operating.md#backup), then:

```bash
git pull
docker compose -f docker-compose.core.yml pull --policy always
docker compose -f docker-compose.core.yml up -d
```

`--policy always` is needed because the Compose file otherwise keeps an image
that is already on the machine. If you build from source, use
`docker compose -f docker-compose.core.yml up -d --build` instead of the last
two commands.

To hold a version, check out a commit and set `LODGE_BACKEND_IMAGE`,
`LODGE_SANDBOX_RUNNER_IMAGE` and `LODGE_DB_IMAGE` in `.env` to image digests.

## Secret files and secret managers

Every backend `LODGE_*` setting defined by Lodge's settings model can be supplied
directly, from a mounted secret file, or from a runtime secret-manager reference:

```bash
# Direct value, simplest for local/dev deployments.
LODGE_SECRET_KEY=<random-value>

# Docker/Kubernetes secret file. The path must be absolute.
LODGE_SECRET_KEY_FILE=/run/secrets/lodge_secret_key

# AWS Secrets Manager. Uses the container's normal AWS credential chain.
LODGE_SECRET_KEY_REF=aws-sm:/lodge/acme/prod/secret-key

# JSON secrets can select a top-level or dotted key with #key.path.
LODGE_OPENAI_API_KEY_REF=aws-sm:/lodge/acme/prod/llm#openai_api_key
```

Use only one of `LODGE_FOO`, `LODGE_FOO_FILE`, or `LODGE_FOO_REF` for a setting.
The app refuses to boot when more than one source is configured, which keeps a
stale `.env` value from silently overriding a secret-manager value. Secret
resolution happens before normal settings validation, so `LODGE_SECRET_KEY_FILE`
and `LODGE_SECRET_KEY_REF` are checked by the same strong-key validator as a
direct `LODGE_SECRET_KEY`.

The core Compose file already passes some settings directly, including
`LODGE_SECRET_KEY`, the database URLs, `LODGE_REDIS_URL`, `LODGE_OPENAI_API_KEY`
and the `LODGE_AGENT_*` settings. To supply one of those from a file or a secret
manager, remove the direct value in a Compose override file with `!reset null`.

Supported reference backends:

- `env:NAME` — reads another environment variable. Useful for bootstrap systems
  that inject secrets directly into the process environment.
- `file:/absolute/path` — same as `_FILE`, with optional `#json_key` selection.
- `aws-sm:secret-id` — reads AWS Secrets Manager via `boto3`. Configure region
  and credentials with the standard AWS environment/metadata mechanisms.
- `gcp-sm:projects/<project>/secrets/<name>/versions/latest` — reads Google
  Secret Manager when `google-cloud-secret-manager` is installed. If the version
  is omitted, Lodge uses `latest`; if the project is omitted, set
  `GOOGLE_CLOUD_PROJECT`.
- `vault:path#key` — reads HashiCorp Vault when `hvac` is installed. Set
  `VAULT_ADDR` and `VAULT_TOKEN` in the deployment environment.

## Sign-in methods

The community edition has local accounts,
[Sign in with Google](../auth/google-sign-in.md) and
[Sign in with Microsoft](../auth/microsoft-sign-in.md). OIDC with your own
identity provider, SAML and SCIM are part of Enterprise; see
[Google Workspace OIDC](../auth/oidc-google.md), [Okta OIDC](../auth/oidc-okta.md),
[SAML](../auth/saml.md) and [SCIM](../auth/scim.md).

### Invite emails

Admin-created users receive their password-setup link by email when a sender is configured, in this order: the tenant's Resend integration (Admin, Integrations, Email delivery), then the platform sender:

```bash
LODGE_PLATFORM_EMAIL_API_KEY=re_...
LODGE_PLATFORM_EMAIL_FROM_ADDRESS=noreply@your-platform-domain.example.org
# optional
LODGE_PLATFORM_EMAIL_REPLY_TO=support@your-platform-domain.example.org
```

With neither configured (typical for dev/demo stacks) no email is sent and the admin copies the link from the UI instead. A password set through an emailed link also stamps the user's `email_verified_at`, since clicking it proves mailbox ownership. Email failures never block user creation; the UI reports the error and falls back to the copyable link. `LODGE_FRONTEND_URL` must be set for emailed links (they need an absolute URL).

## Connector sign-in for Google and Microsoft

Deployment-wide connector clients are optional. Without them, each tenant's
administrator can register the organisation's own Google, Microsoft or Notion
app from **Admin → Integrations → Connector sign-in**; see
[Connect Google, Microsoft and Notion with your own OAuth app](../connectors/oauth-apps.md).

### Google Drive and Gmail

1. In the [Google Cloud Console](https://console.cloud.google.com/apis/credentials),
   create an OAuth 2.0 client of type **Web application**.
2. Add the redirect URI for each connector you use:
   - Google Drive: `https://<your-domain>/api/connectors/oauth/google_drive/callback`
   - Gmail: `https://<your-domain>/api/connectors/oauth/gmail/callback`
3. Enable the **Google Drive API** and the **Gmail API** in the same project.
4. Set `LODGE_GOOGLE_DRIVE_CLIENT_ID` and `LODGE_GOOGLE_DRIVE_CLIENT_SECRET`.

Behind a reverse proxy, the callback address comes from
`LODGE_CONNECTOR_OAUTH_BASE_URL`, then `LODGE_FRONTEND_URL`, then the incoming
request host.

### OneDrive / Microsoft Graph connector

The OneDrive connector uses the same OAuth2 + PKCE flow as Google Drive but against Microsoft Entra ID.

1. Go to [Microsoft Entra admin center → App registrations](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade).
2. **New registration**. Name it e.g. "Lodge OneDrive connector".
3. **Supported account types**: pick "Accounts in any organizational directory and personal Microsoft accounts" for the default `common` tenant, or single-tenant if your lab uses a specific Entra tenant.
4. **Redirect URI**: Web → `https://<your-domain>/api/connectors/oauth/onedrive/callback`.
5. After creation, go to **Certificates & secrets** → **New client secret**. Copy the value immediately — Entra only shows it once.
6. Go to **API permissions** → **Add a permission** → **Microsoft Graph** → **Delegated permissions**. Add:
   - `offline_access` (required for a refresh token)
   - `Files.Read`
   - `User.Read`
7. Click **Grant admin consent** if your tenant requires it.
8. Copy the Application (client) ID and the client secret value into `.env`:

   ```bash
   LODGE_MICROSOFT_CLIENT_ID=<application_id>
   LODGE_MICROSOFT_CLIENT_SECRET=<client_secret_value>
   # Defaults to "common" (personal + work/school). Use your tenant GUID for
   # single-tenant setups if you want to enforce that.
   LODGE_MICROSOFT_TENANT_ID=common
   ```

9. Restart the api container so the new settings load. The new "OneDrive" option will appear in the admin-panel connectors dialog and operators can authorize a connector through the standard Add Connector flow.

## Authored Python sandbox runner

Lodge executes operator- and agent-authored Python for `run_python`, Python
transforms, transform tests, and generated function nodes. Both Compose files
run that code through the dedicated `sandbox-runner` service instead
of trying to grant namespace privileges to the main `api` or `worker`
containers.

The runner container itself runs as root with elevated Docker permissions.
[SECURITY.md](../../SECURITY.md#sandbox-runner) describes that exception and what it
protects against. It is isolated in these ways:

- It has no `.env`, database URL, Redis URL, LLM keys, OAuth secrets, or object
  storage credentials.
- It has `network_mode: "none"`; authored Python has no outbound network at the
  container boundary.
- It communicates with `api` and `worker` only through the Unix socket mounted
  at `/run/lodge-sandbox/sandbox.sock` plus a scratch job volume mounted at
  `/sandbox-jobs`.
- It is the only service with the Docker permissions needed by `bubblewrap`
  (`SYS_ADMIN`, `NET_ADMIN`, unconfined seccomp/AppArmor). Package executions
  use a separate network namespace and drop all capabilities before running.
  Those Docker permissions are not granted to `api` or `worker`.

`run_python` may read public HTTP(S) resources through a narrow brokered path.
Authored code remains in a networkless namespace and calls the staged
`lodge_net.fetch` helper over a per-execution Unix socket. The API/worker process
authorizes every hostname and redirect, verifies the connected peer is public,
and returns a bounded response. Only `GET` and `HEAD` are accepted; remote
mutations remain governed Lodge tools.

The research agent uses the same isolated runner for its persistent shell
workbench. Each conversation receives a durable project directory containing a
generated `lodge` CLI and Python SDK. Those clients do not contain credentials
or direct API access: they call a short-lived Unix socket broker whose
capabilities are already bound to the authenticated user, tenant, project, and
selected project branch. The broker invokes the existing governed agent tools,
so permission checks, approvals, lineage, and audit behavior remain identical
to direct tool calls. Command stdout and stderr are retained in the conversation
workbench; large results are stored completely under `.lodge/results/` and only
previewed in the transcript. The model sees up to 20,000 characters of stdout,
cut at a line boundary with the `tail` command that continues it, and the last
4,000 characters of stderr. The API process reads only that bounded preview,
never the whole output file. Files the command wrote are read without following
links and only when they are regular files, so a command cannot point the host
at another file or block it on a pipe.

The full Compose file mounts the `agent_sessions` volume at `/agent-sessions` in
every API replica and backend worker and sets `LODGE_AGENT_SESSION_ROOT` to that
path, because a workbench in a container-local `/tmp` disappears when the next
call lands on another replica. The sandbox runner does not mount this volume. It
receives only a copied, conversation-scoped job root; the shell's `/tmp` is a
private directory inside that root, so it persists between calls without
exposing the host or another conversation's temp files.

The shell process itself remains networkless and receives no Lodge secrets.
Public-web access and project mutations must go through generated Lodge
capabilities. A later shell command gets a new broker socket, while the
conversation directory persists scripts, source maps, checkpoints, and prior
results across model turns and context compaction.

Agents may request Python packages for their conversation, subject to the
normal tool approval policy. Function packages require project approval.
Requirements resolve from the public Python Package Index; direct URLs and
private indexes are not supported. Binary distributions are hash-locked, and
source builds run in a separate sandbox with registry-only network access.
Function runs retain the resolved environment and its hashes for audit and
reproducibility. Package executions fail closed if the isolated runner is not
available.

Attended runs prompt on a new hostname and can remember approval for that
conversation. Unattended and scheduled runs never prompt: the hostname must be
present in the project egress allowlist, which only a project admin can replace
through `PUT /api/research/projects/{project_id}/egress-allowlist`. The broker
socket uses the shared `/sandbox-jobs` volume when the dedicated runner is
enabled so the runner can bind that one socket into the job without exposing
the runner container's filesystem or network. Linux jobs require working
bubblewrap filesystem isolation by default; if only the network-only fallback is
available, they are refused until bubblewrap is restored.

Do not work around sandbox errors by setting
`LODGE_RUN_PYTHON_ALLOW_UNSANDBOXED=1` on `api` or `worker`. That bypass is only
for environments that provide an external isolation boundary such as gVisor or
Kata. The override permits unbrokered jobs without bubblewrap only outside the
shared sandbox runner; brokered jobs and all shared-runner jobs still require
it. Normal Docker deployments should keep the sandbox runner healthy instead.

## Separate runtime database role

Production API and principal-worker connections require a non-owner login without
`BYPASSRLS`, superuser privileges, or permission to assume a privileged role.
The core stack does this for you: `migrate` creates `lodge_app` and the other
services connect as it. The steps below are for an external Postgres or the full
Compose file. Provision the role after migrations and split the two URLs:

```bash
# As the schema owner (the role migrations run as):
LODGE_APP_DB_PASSWORD='<strong password>' \
  docker compose run --rm --no-deps -e LODGE_APP_DB_PASSWORD api \
    python -m backend.scripts.ops.provision_app_role
```

Then set, in `.env`:

```bash
LODGE_DATABASE_MIGRATION_URL=postgresql://<owner>:<owner-password>@<host>:5432/<db>
LODGE_DATABASE_URL=postgresql://lodge_app:<app-password>@<host>:5432/<db>
LODGE_PGVECTOR_CONNECTION_STRING=postgresql://lodge_app:<app-password>@<host>:5432/<db>
```

On managed Postgres the schema owner usually cannot create roles (Azure Flexible Server keeps `CREATEROLE` on the
server admin). Then let the admin create the role while the owner still grants:

```bash
LODGE_DATABASE_ROLE_ADMIN_URL='postgresql://<admin>:<admin-password>@<host>:5432/<db>' \
LODGE_APP_DB_PASSWORD='<strong password>' \
  docker compose run --rm --no-deps -e LODGE_DATABASE_ROLE_ADMIN_URL \
    -e LODGE_APP_DB_PASSWORD api python -m backend.scripts.ops.provision_app_role \
    --role-admin-url-env LODGE_DATABASE_ROLE_ADMIN_URL
```

The provisioning script is idempotent and re-running it rotates the password. It grants row privileges on every
application schema the owner owns and sets default privileges, so tables created by later migrations are granted automatically.
The private access-matching schema is excluded; re-provisioning removes inherited
grants to that schema. Do not grant the runtime login membership in an owner or
bypass role. Connecting as the owner and selecting the runtime role with a URL
option is refused because the underlying login can still regain owner privileges.
Migrations and database maintenance continue to use the owner URL. Backups use
`LODGE_BACKUP_DATABASE_URL` when it is set, a `BYPASSRLS` role described in
[operating.md](operating.md#backup), and the owner URL otherwise. Operator scripts that change the
schema also use the owner URL (for example `backend.scripts.repairs.relabel_unbranched_rows_to_main`, which validates constraints).
Reviewed system worker jobs use a separate, bounded owner pool through
`LODGE_DATABASE_MIGRATION_URL`. Request handling and jobs running for a person
cannot borrow that pool. Both credentials must therefore be available to workers;
the runtime credential must also be configured for their principal pool.

## The full Compose file

[`docker-compose.yml`](../../docker-compose.yml) is the file Lodge's hosted
deployments are built from. It adds the app editor, Collabora, OpenSearch, page snapshots, telemetry intake, nginx, and separate
worker pools. [`docker-compose.community.yml`](../../docker-compose.community.yml)
switches its Lodge images to the community build.

It is not a one-command install today. On a clean machine it does not start by
itself: it has no default `LODGE_SECRET_KEY`, the API refuses to start until the
[runtime database role](#separate-runtime-database-role) exists and both database
URLs are set, database migrations have to be run as the schema owner first,
nginx needs certificate files, and the frontend volume has to be filled. Use the
core stack unless you are prepared to work through that. The rest of this
section is reference for people who do.

Fill the frontend volume once before the first `up`, and again after changing
the backend image:

```bash
docker compose run --rm frontend-sync
```

### TLS certificates

Lodge's bundled `nginx` expects `fullchain.pem` and `privkey.pem` in the
directory pointed to by `TLS_CERT_DIR` (default: `./nginx/certs`). The
certificate must cover both the Lodge hostname and the sibling hostname
configured by `LODGE_APP_IDE_PUBLIC_ORIGIN`.

#### Option A — Let's Encrypt (certbot, simplest)

The included nginx config exposes `/.well-known/acme-challenge/` over HTTP for ACME verification.

```bash
export LODGE_HOSTNAME=lodge.your-domain.example.org
export LODGE_IDE_HOSTNAME=ide.lodge.your-domain.example.org

sudo apt update
sudo apt install -y certbot
sudo mkdir -p /var/www/certbot

sudo certbot certonly --webroot \
  -w /var/www/certbot \
  -d "$LODGE_HOSTNAME" \
  -d "$LODGE_IDE_HOSTNAME"

# Symlink the issued certs into the expected location
mkdir -p nginx/certs
sudo ln -sf "/etc/letsencrypt/live/$LODGE_HOSTNAME/fullchain.pem" nginx/certs/fullchain.pem
sudo ln -sf "/etc/letsencrypt/live/$LODGE_HOSTNAME/privkey.pem"  nginx/certs/privkey.pem
```

Set `LODGE_HOSTNAME` to the exact hostname serving Lodge. If the app is at
`https://ops.example.com`, use `ops.example.com`; do not add a `lodge.` prefix
unless DNS and `.env` use that same hostname.

Ubuntu's certbot package usually installs a systemd timer for renewal. Confirm
it exists:

```bash
systemctl list-timers | grep certbot
```

Then add a certbot deploy hook so Lodge's bundled nginx reloads the renewed
certificate after successful renewals:

```bash
sudo mkdir -p /etc/letsencrypt/renewal-hooks/deploy
sudo tee /etc/letsencrypt/renewal-hooks/deploy/restart-lodge-nginx.sh >/dev/null <<'SH'
#!/bin/sh
# Copy the files (nginx cannot follow links out of its mount), then reload.
# A restart would cut off every request in flight.
cp -L /etc/letsencrypt/live/<your-domain>/fullchain.pem /opt/lodge/nginx/certs/fullchain.pem
cp -L /etc/letsencrypt/live/<your-domain>/privkey.pem /opt/lodge/nginx/certs/privkey.pem
chmod 600 /opt/lodge/nginx/certs/privkey.pem
docker exec lodge-nginx nginx -t -c /etc/lodge-nginx/nginx.conf &&
  docker exec lodge-nginx nginx -c /etc/lodge-nginx/nginx.conf -s reload
SH
sudo chmod +x /etc/letsencrypt/renewal-hooks/deploy/restart-lodge-nginx.sh

sudo certbot renew --dry-run
```

#### Option B — Bring your own certs

Place `fullchain.pem` and `privkey.pem` in `./nginx/certs/` (or set `TLS_CERT_DIR` in `.env` to your cert directory). The files must be readable by the nginx container (uid 101 by default — world-readable is simplest).

#### Option C — Terminate TLS upstream

If you already run Cloudflare, a corporate load balancer, or your own nginx/Caddy/Traefik in front of Lodge, skip the bundled nginx entirely:

```bash
docker compose up -d app-ide-runtime app-ide api worker scheduler db redis
```

Route the configured sibling IDE hostname to `app-ide:8091` with WebSocket
upgrade support, preserve the original host and scheme headers, and do not
expose port 8091 directly to the public network.

Keep `app-ide-runtime` networkless. It owns the privileged bubblewrap launcher
and communicates with the unprivileged `app-ide` gateway only through the
`app_ide_sessions` Unix control socket. Do not collapse these services or add
the runtime launcher to an application network.

Proxy to `http://lodge-host:8000` and make sure `X-Forwarded-Proto: https` is set so cookie security works correctly.

### Realtime collaboration and CSP

Document workspaces, transform source editing, and spreadsheets use a browser WebSocket to the Hocuspocus realtime sidecar. In production, set the browser-facing URL to the TLS endpoint exposed by the bundled nginx proxy:

```bash
LODGE_REALTIME_HOCUSPOCUS_WS_URL=same-origin
```

`same-origin` makes each session use `wss://<current-request-host>/realtime-collab`.
Use it with the bundled nginx proxy so aliases and tenant custom domains do not
inherit a hostname from another deployment or customer. An explicit `wss://`
URL remains supported when collaboration is intentionally hosted on a separate
public origin.

The API also probes the sidecar from inside the deployment for the admin realtime health endpoint. With the bundled Docker Compose stack this is already wired to the internal service URL:

```bash
LODGE_REALTIME_HOCUSPOCUS_HEALTH_URL=http://realtime:1234/health
```

Do not use `ws://` for a deployed HTTPS site. Browsers block plain WebSockets from HTTPS pages as mixed content, and Lodge's bundled nginx CSP allows WebSockets through `connect-src 'self' https: wss:`. A production console error like this means the realtime URL or CSP is wrong:

```text
Connecting to 'ws:<URL>/' violates the following Content Security Policy directive: "connect-src 'self' https:".
```

With the bundled nginx, keep the committed CSP shape:

```nginx
img-src 'self' data: blob: https:;
connect-src 'self' https: wss:;
```

If you terminate TLS in your own reverse proxy instead, forward `/realtime-collab` to the realtime container with WebSocket upgrade headers and enforce an equivalent CSP. If the realtime WebSocket is on a different hostname, add that exact `wss://host` to `connect-src`; do not add `ws:` to a production HTTPS CSP.

### Running behind your own reverse proxy

If you already run nginx, Caddy, or Traefik, skip the bundled nginx:

```bash
# docker-compose.override.yml
services:
  nginx:
    deploy:
      replicas: 0  # disable the bundled nginx
  api:
    ports:
      - "127.0.0.1:8000:8000"  # bind loopback only
```

Your upstream proxy should:

- Terminate TLS
- Forward `/api/` and `/healthz/` to `127.0.0.1:8000`
- Forward `/realtime-collab` to the Hocuspocus realtime service with `Upgrade` and `Connection` WebSocket headers
- Serve the static SPA from `/opt/lodge/frontend/dist/` (or proxy `/` to the API which also serves it via the `StaticFiles` mount)
- Set `X-Forwarded-For`, `X-Forwarded-Proto`, and `Host` headers
- Enforce the same CSP/HSTS headers the bundled nginx config sets (copy them from `nginx/nginx.conf`)

## Configuration reference

All settings live in `.env` with the `LODGE_` prefix. See `.env.example` for the complete annotated list. Key categories:

- **Core**: secret key, debug mode, cookie policy
- **Database**: Postgres URL, pool size
- **Redis**: queue + cache URL
- **OIDC**: provider URL, client credentials, scopes
- **LLM providers**: per-provider API keys and base URLs
- **Geocoding**: provider selection, Azure Maps account client ID, and durable-cache retention
- **Ingestion**: chunk size, batch size, upload limits. Files larger than
  `LODGE_UPLOAD_CHUNK_BYTES` are uploaded as a sequence of ordinary
  sub-limit requests and joined server-side, so raising the ceiling on
  large media (`LODGE_MAX_CHUNKED_UPLOAD_BYTES`) does not require raising
  nginx `client_max_body_size`. When `LODGE_OBJECT_STORAGE_ENCRYPTION_KEY`
  is set, the API host needs free scratch disk equal to that ceiling for
  one concurrent upload completion.
- **Google Drive**: connector credentials
- **TLS**: cert directory for bundled nginx
- **Custom domains**: `LODGE_CUSTOM_DOMAIN_ROUTING_TARGET` (the hostname
  tenants CNAME their domains to; default the host of `LODGE_FRONTEND_URL`),
  `LODGE_TRUST_PROXY_HEADERS` (leave off behind the bundled nginx, which
  passes the browser's `Host` through; turn on only behind a proxy that
  rewrites `Host` and sets `X-Forwarded-Host`), and
  `LODGE_CUSTOM_DOMAINS_ALLOW_LOCAL_TLDS`
  (admits `.localhost` and `.test` domains for local end-to-end runs; such
  names can never pass the public DNS verification)

## Next steps

- Read [operating.md](operating.md) for migrations, backups, upgrades, and
  troubleshooting.
- Follow [Set up Lodge](../getting-started/set-up-lodge.md) to connect data and
  build a first app.
- Set up a scheduled backup and copy it off the host.
