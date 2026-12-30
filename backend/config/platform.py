import os

from pydantic import Field, field_validator

from backend.config.basemap import (
    BASEMAP_ENCODING_ENV_PREFIX,
    BASEMAP_MAX_ZOOM_ENV_PREFIX,
    BASEMAP_TEMPLATE_ENV_PREFIX,
    BASEMAP_TILE_SIZE_ENV_PREFIX,
    basemap_tile_encodings_from_environ,
    basemap_tile_max_zooms_from_environ,
    basemap_tile_sizes_from_environ,
    basemap_tile_templates_from_environ,
    validate_basemap_tile_encoding,
    validate_basemap_tile_max_zoom,
    validate_basemap_tile_size,
    validate_basemap_tile_template,
)
from backend.config.basemap import (
    MAX_BASEMAP_ZOOM as MAX_BASEMAP_ZOOM,
)
from backend.config.basemap import (
    basemap_style_env_suffix as basemap_style_env_suffix,
)
from backend.config.basemap_style import (
    BASEMAP_STYLE_URL_ENV_PREFIX,
    basemap_style_urls_from_environ,
    validate_basemap_style_url,
)
from backend.config.geo_overlays import geo_overlays_from_environ
from backend.config.modeling import ModelingSettings
from backend.config.tiles3d import (
    TILES3D_ENTITY_KEY_ENV_PREFIX,
    TILES3D_ROOT_ENV_PREFIX,
    parse_tiles3d_entity_key,
    tiles3d_entity_keys_from_environ,
    tiles3d_root_urls_from_environ,
    validate_tiles3d_root_url,
)
from backend.config.tiles3d import (
    tiles3d_env_suffix as tiles3d_env_suffix,
)


class PlatformSettings(ModelingSettings):
    # pgvector
    pgvector_connection_string: str = "postgresql://lodge:lodge@localhost:5432/lodge"

    #: Keep one process with the application loaded, and copy it for each
    #: supervised SQL or workbook read. It uses about 600 MB while agents read
    #: and leaves after ten idle minutes. Off, every read loads the application.
    agent_reader_host: bool = True

    # Entity-resolution terminal decisions are durable, but a single ANN shard can
    # contain hundreds of thousands of wide evidence rows. Persist them in bounded
    # transactions so PostgreSQL temp space and retry scope stay predictable.
    resolution_decision_write_batch_size: int = 10_000

    #: Connections fanned out by the set-based new-entity typed-value inserts
    #: during tabular materialization. Each worker opens its own connection;
    #: budget it alongside LODGE_WORKER_DATABASE_CONNECTION_BUDGET.
    materialization_value_insert_workers: int = 4
    #: Concurrent tabular materializations per project when they target
    #: distinct, dependency-unrelated datatables. 1 restores strict
    #: serialization.
    materialization_project_admission_concurrency: int = 3
    #: A materialization of at most this many source rows is small: besides
    #: the slots above, each project keeps ``materialization_small_run_lanes``
    #: slots only small runs may take, so a short load never waits behind a
    #: long one. 0 turns the small lane off.
    materialization_small_run_rows: int = 5000
    materialization_small_run_lanes: int = 1
    #: A materialization of at most this many source rows first compares the
    #: rows its mapping reads with what the mapping's last load read, and
    #: keeps that load's results when they match. Larger runs always run:
    #: the comparison reads every row once more. 0 turns the comparison off.
    materialization_unchanged_input_max_rows: int = 250_000
    #: Concurrent tabular materializations per tenant, across all its
    #: projects. Kept below the materialization Job's execution ceiling so a
    #: tenant with long runs never holds every slot and another tenant's run
    #: starts at once. 0 disables the cap.
    materialization_tenant_admission_concurrency: int = 0

    @field_validator("resolution_decision_write_batch_size")
    @classmethod
    def _validate_resolution_decision_write_batch_size(cls, value: int) -> int:
        if not 1 <= value <= 50_000:
            raise ValueError("resolution_decision_write_batch_size must be in [1, 50000]")
        return value

    # OpenSearch. Disabled by default so the api + worker containers
    # start cleanly without a running OpenSearch node; operators flip
    # ``opensearch_enabled`` once the cluster is up. When disabled the
    # search client helper returns None and callers short-circuit —
    # there is no runtime dependency on OpenSearch.
    opensearch_enabled: bool = False
    opensearch_url: str = "http://localhost:9200"
    opensearch_user: str = ""
    opensearch_password: str = ""
    opensearch_verify_certs: bool = True
    # CDC indexer that sweeps recent domain_events and upserts
    # OpenSearch docs for every distinct asset touched. No-op when
    # opensearch_enabled is False, so leaving this enabled is
    # harmless — the scheduler invokes the task but the task
    # short-circuits on a None client.
    scheduled_search_index_enabled: bool = True
    scheduled_search_index_cron: str = "*/2 * * * *"

    # Dedicated authored-code sandbox runner. When ``sandbox_runner_socket``
    # is set, run_python, Python transforms, and generated function nodes
    # stage their runner bundle into ``sandbox_runner_jobs_dir`` and submit
    # execution to the socket instead of trying to create namespaces inside
    # the api/worker container. The runner service has no app secrets and no
    # Docker network, so kernel permissions needed by bubblewrap stay out of
    # the main Lodge processes.
    sandbox_runner_socket: str = ""
    sandbox_runner_jobs_dir: str = "/sandbox-jobs"

    # Shared handoff directory for governed React-app IDE sessions. The API
    # materializes the saved workspace beneath this root and writes a narrow
    # manifest consumed by the credential-free IDE runtime. Deployments mount
    # the same path into both processes; host-native development may point it
    # at any private local directory.
    app_ide_shared_root: str = "./data/app-ide-sessions"
    # Browser-visible origin of the separate IDE runtime. Session paths and
    # one-time fragment credentials are appended by the app-workspace service.
    app_ide_public_origin: str = "http://127.0.0.1:8091"
    app_ide_session_ttl_seconds: int = 8 * 60 * 60
    app_ide_authorization_lease_seconds: int = 60
    app_ide_save_ack_timeout_seconds: float = 5.0

    # Document workspace re-embedding. Off by default since deployments
    # without an embedding provider configured would otherwise emit a
    # no-op log line every cron tick. Operator flips it from Admin →
    # Config once embeddings are set up. Re-uses the same 2-minute
    # cadence as the OpenSearch CDC indexer; the hash-skip path inside
    # the worker keeps re-runs free when text is unchanged.
    scheduled_workspace_index_enabled: bool = False
    scheduled_workspace_index_cron: str = "*/2 * * * *"

    # Storage
    storage_root: str = "./data"

    # Object storage. Default ``local`` uses ``object_storage_local_root``
    # (or ``storage_root`` when that's empty) as a file-per-key tree on
    # disk. Operators flip to ``s3`` or ``azure`` once cloud storage is
    # provisioned. Cloud SDKs are lazy-imported so local-only deployments
    # do not pay their import cost at process startup.
    # ``object_storage_s3_endpoint_url`` supports S3-compatible stores
    # like MinIO / Ceph / DO Spaces without a code change.
    object_storage_backend: str = "local"
    object_storage_local_root: str = ""
    object_storage_s3_bucket: str = ""
    object_storage_s3_region: str = ""
    object_storage_s3_endpoint_url: str = ""
    object_storage_s3_access_key_id: str = ""
    object_storage_s3_secret_access_key: str = ""
    # Azure Blob authenticates with DefaultAzureCredential. Locally this
    # consumes ``az login``; deployed workloads should use managed identity.
    # A connection string remains available for constrained legacy deployments,
    # but identity-based authentication is the preferred production path.
    object_storage_azure_account_url: str = ""
    object_storage_azure_container: str = ""
    object_storage_azure_connection_string: str = ""

    # HMAC secret used by the local backend to sign download-URL
    # tokens that the GET /api/objects/{token} endpoint verifies.
    # Empty → factory falls back to ``secret_key`` so out-of-the-
    # box deployments get signed URLs without extra env wiring.
    # S3 ignores this; its presigned URLs are signed with the
    # AWS creds above.
    object_storage_signing_key: str = ""
    # 32-byte base64url key for chunked AES-256-GCM object encryption.
    # Existing Fernet-format keys are the same encoded size and continue
    # to decrypt legacy blobs. Empty disables encryption. Generate with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # Losing this key without rotating it through the stored
    # objects renders every encrypted object unreadable — back
    # it up alongside any KMS / secret-manager entry. Operators
    # who want to disable encryption later must decrypt the
    # store first; the factory leaves existing ciphertext in
    # place and will return an error on get() if the key is
    # cleared while encrypted objects remain.
    object_storage_encryption_key: str = ""

    # Tenant-scoped object storage. When true, every
    # put/get/delete/list goes through TenantScopedBackend, which
    # prefixes keys with ``tenants/{tenant_id}/`` based on the
    # per-request contextvar. Operations without a
    # tenant context fail closed with UnscopedAccessError. Default
    # off so pre-Phase-15 deployments stay flat — operators flip
    # this on alongside a per-tenant key-migration of legacy
    # blobs (separate tooling concern).
    object_storage_tenant_scoped: bool = False

    # Where the geographic pane's basemap tile cache keeps its bytes. This is
    # deliberately NOT ``object_storage_backend``: a basemap tile is small,
    # high-volume, refetchable from its source for the price of one HTTP GET,
    # and worthless to preserve, so paying a wide-area round trip to read one
    # is slower than not caching it at all. Against a remote blob store a
    # cold tile pays a blob get and a blob put around its upstream fetch, for
    # every tile of a zoom gesture; on-box it is many times faster.
    #   ``disk``           per-replica file-per-slot tree under
    #                      ``basemap_tile_cache_root``. The default, and the
    #                      right answer for every deployment shape.
    #   ``object_storage`` route tiles back through the general object store.
    #                      Only for a deployment whose replicas genuinely have
    #                      no writable local disk and which accepts the latency.
    #   ``none``           in-process tier only; nothing is written to disk.
    #                      For a read-only container filesystem.
    # Per-replica is correct here: a replica that misses pays one upstream
    # fetch, and tiles are immutable for a (source, z, x, y), so there is no
    # cross-replica consistency to protect.
    basemap_tile_cache_tier: str = "disk"
    # Root of the ``disk`` tier. Empty means a ``basemap-tile-cache``
    # directory BESIDE ``storage_root``, never inside it: the whole point of a
    # scratch cache is that an operator can delete the tree to reclaim disk,
    # and a tree nested under the object-storage root is one ``rm -rf`` away
    # from durable blobs, as well as being walked by anything that inventories
    # that root. Point this at a genuinely local path when ``storage_root`` is
    # a network mount: a shared filesystem re-introduces the per-tile round
    # trip the tier exists to avoid.
    basemap_tile_cache_root: str = ""

    # Tile-URL templates for the geographic pane, read from the environment at
    # config load and keyed by variable suffix (see
    # ``basemap_tile_templates_from_environ``). A field rather than a bare
    # ``os.environ`` read in the route so that a mistyped template -- http
    # instead of https, a missing ``{y}``, a placeholder in the host -- fails
    # the same config load every other setting is checked by, instead of
    # passing validation and leaving the deployment with no basemap and no
    # signal until an analyst opens the pane.
    basemap_tile_templates: dict[str, str] = Field(
        default_factory=lambda: basemap_tile_templates_from_environ(os.environ)
    )

    # Raster overlays drawn on the ground under the marks (radar, later
    # satellite), keyed to the replay clock. See ``config_geo_overlays``.
    geo_overlays: dict[str, str] = Field(
        default_factory=lambda: geo_overlays_from_environ(os.environ)
    )

    # MapLibre style documents for the geographic pane, keyed by variable
    # suffix exactly as the tile templates are. A style configured this way is
    # the document that NAMES the tiles, the glyphs and the sprite, all of
    # which the proxy rewrites onto itself; a style configured with a template
    # instead is the plain pyramid the route has always served. A style may be
    # one or the other, and a deployment that sets neither has no basemap,
    # which is the default.
    basemap_style_urls: dict[str, str] = Field(
        default_factory=lambda: basemap_style_urls_from_environ(os.environ)
    )

    @field_validator("basemap_style_urls")
    @classmethod
    def _validate_basemap_style_urls(cls, v: dict[str, str]) -> dict[str, str]:
        """Reject a style URL no document could ever be fetched through.

        Named by the VARIABLE for the same reason the template validator is:
        the operator's next action is to edit that variable, and a style name
        would send them looking for a setting that does not exist under that
        spelling.
        """

        for suffix, url in v.items():
            name = f"{BASEMAP_STYLE_URL_ENV_PREFIX}_{suffix}"
            try:
                validate_basemap_style_url(url)
            except ValueError as exc:
                raise ValueError(f"{name}: {exc}") from exc
        return v

    @field_validator("basemap_tile_templates")
    @classmethod
    def _validate_basemap_tile_templates(cls, v: dict[str, str]) -> dict[str, str]:
        """Reject a template no tile could ever be fetched through.

        Named by the VARIABLE, not by the style: the operator's next action is
        to edit that variable, and a style name would send them looking for a
        setting that does not exist under that spelling.
        """

        for suffix, template in v.items():
            name = BASEMAP_TEMPLATE_ENV_PREFIX + (f"_{suffix}" if suffix else "")
            try:
                validate_basemap_tile_template(template)
            except ValueError as exc:
                raise ValueError(f"{name}: {exc}") from exc
        return v

    # How a style's elevation bytes are packed, keyed by the same variable
    # suffix as the templates. Only elevation sources have one, and for them it
    # is mandatory rather than defaulted: Terrain-RGB and Terrarium are both
    # 8-bit RGB PNGs, so a wrong guess does not fail, it renders a different
    # continent's relief under the operator's facilities. Declared by the
    # operator who chose the source, never sniffed from a tile.
    basemap_tile_encodings: dict[str, str] = Field(
        default_factory=lambda: basemap_tile_encodings_from_environ(os.environ)
    )

    # The deepest level a style's source actually has, keyed the same way.
    # Elevation sets commonly stop well short of the proxy's ceiling (Terrarium
    # ends at 15), and asking for a level a source does not have costs a fetch
    # slot and a rate-limit token to be told 404. Absent means the source is
    # assumed to go as deep as the proxy will serve.
    basemap_tile_max_zooms: dict[str, int] = Field(
        default_factory=lambda: basemap_tile_max_zooms_from_environ(os.environ)
    )

    # Edge length in pixels of one of a style's tiles, keyed the same way.
    # Absent means 256, which is what a slippy scheme means by default. Stated
    # rather than measured because a 512px source drawn as 256px is a map at
    # twice the scale it claims and nothing about it looks wrong.
    basemap_tile_sizes: dict[str, int] = Field(
        default_factory=lambda: basemap_tile_sizes_from_environ(os.environ)
    )

    @field_validator("basemap_tile_encodings")
    @classmethod
    def _validate_basemap_tile_encodings(cls, v: dict[str, str]) -> dict[str, str]:
        """Normalise and constrain each declared encoding, named by variable."""

        normalised: dict[str, str] = {}
        for suffix, encoding in v.items():
            name = BASEMAP_ENCODING_ENV_PREFIX + (f"_{suffix}" if suffix else "")
            try:
                normalised[suffix] = validate_basemap_tile_encoding(encoding)
            except ValueError as exc:
                raise ValueError(f"{name}: {exc}") from exc
        return normalised

    @field_validator("basemap_tile_max_zooms")
    @classmethod
    def _validate_basemap_tile_max_zooms(cls, v: dict[str, int]) -> dict[str, int]:
        for suffix, max_zoom in v.items():
            name = BASEMAP_MAX_ZOOM_ENV_PREFIX + (f"_{suffix}" if suffix else "")
            try:
                validate_basemap_tile_max_zoom(max_zoom)
            except ValueError as exc:
                raise ValueError(f"{name}: {exc}") from exc
        return v

    @field_validator("basemap_tile_sizes")
    @classmethod
    def _validate_basemap_tile_sizes(cls, v: dict[str, int]) -> dict[str, int]:
        for suffix, tile_size in v.items():
            name = BASEMAP_TILE_SIZE_ENV_PREFIX + (f"_{suffix}" if suffix else "")
            try:
                validate_basemap_tile_size(tile_size)
            except ValueError as exc:
                raise ValueError(f"{name}: {exc}") from exc
        return v

    # Root tileset URLs for the geographic pane's 3D buildings, keyed by
    # variable suffix exactly as the basemap templates are (see
    # ``tiles3d_root_urls_from_environ``). Validated at config load for the
    # same reason: a root URL with a placeholder in it, or one that is not
    # https, or one that does not name a .json tileset, can never serve a tile,
    # and the operator should learn that from a failed boot rather than from an
    # analyst reporting that the buildings never appeared.
    tiles3d_root_urls: dict[str, str] = Field(
        default_factory=lambda: tiles3d_root_urls_from_environ(os.environ)
    )

    # Which batch-table property carries the Lodge entity key for a set, and
    # how it resolves. Empty for a set means its buildings are drawn but not
    # clickable, which is a legitimate deployment: a city-scale context mesh
    # with no ontology behind it is still worth looking at.
    tiles3d_entity_keys: dict[str, str] = Field(
        default_factory=lambda: tiles3d_entity_keys_from_environ(os.environ)
    )

    # Root of the 3D Tiles disk cache. Empty means a ``tiles3d-cache``
    # directory BESIDE ``storage_root``, on the same reasoning as
    # ``basemap_tile_cache_root``: scratch an operator can delete, never nested
    # under the object-storage root.
    #
    # There is deliberately no ``tiles3d_cache_tier`` beside this. The tier
    # question -- does this replica have a writable local disk, and if not is
    # object storage acceptable -- is a fact about the deployment's filesystem,
    # not about which route is asking, so 3D Tiles reads
    # ``basemap_tile_cache_tier``. A second knob whose only correct value is
    # the first one's is a knob that will eventually be set wrong.
    tiles3d_cache_root: str = ""

    @field_validator("tiles3d_root_urls")
    @classmethod
    def _validate_tiles3d_root_urls(cls, v: dict[str, str]) -> dict[str, str]:
        """Reject a root URL no tileset could ever be fetched through.

        Named by the VARIABLE for the same reason the basemap validator is:
        the operator's next action is to edit that variable.
        """

        for suffix, url in v.items():
            name = f"{TILES3D_ROOT_ENV_PREFIX}_{suffix}"
            try:
                validate_tiles3d_root_url(url)
            except ValueError as exc:
                raise ValueError(f"{name}: {exc}") from exc
        return v

    @field_validator("tiles3d_entity_keys")
    @classmethod
    def _validate_tiles3d_entity_keys(cls, v: dict[str, str]) -> dict[str, str]:
        """Reject an entity-key declaration that could never select anything.

        A malformed declaration is the failure mode with no symptom: the
        buildings draw, the clicks land, and nothing is ever selected. Failing
        the boot is the only place it is visible.
        """

        for suffix, declaration in v.items():
            name = f"{TILES3D_ENTITY_KEY_ENV_PREFIX}_{suffix}"
            try:
                parse_tiles3d_entity_key(declaration)
            except ValueError as exc:
                raise ValueError(f"{name}: {exc}") from exc
        return v

    @field_validator("basemap_tile_cache_tier")
    @classmethod
    def _validate_basemap_tile_cache_tier(cls, v: str) -> str:
        """Constrain to the known tiers so a typo surfaces at config-load time
        rather than per tile, in a path whose failures are deliberately
        swallowed into a refetch."""
        # An empty value is the unset default, not a fourth tier: a deployment
        # that exports the variable blank still gets the fast map.
        v = (v or "").strip().lower() or "disk"
        if v not in {"disk", "object_storage", "none"}:
            raise ValueError(
                f"basemap_tile_cache_tier must be 'disk', 'object_storage' or 'none', got {v!r}"
            )
        return v

    # Apache Iceberg DataTable storage engine. Off by default — the
    # foundation (catalog + FileIO + schema mapping) is dormant until an
    # operator flips this on per environment. When enabled, the Iceberg
    # write/read path is selected for tables whose ``storage_format`` is
    # ``"iceberg"`` (wired in by the writer/reader phases). Zero effect
    # while off: nothing constructs the catalog or touches the warehouse.
    iceberg_enabled: bool = False
    # Storage engine for NEWLY created DataTables. ``native`` keeps the
    # hand-rolled Parquet-snapshot format; ``iceberg`` stamps new tables to
    # use the Iceberg engine. Only takes effect when ``iceberg_enabled`` is
    # also true (otherwise new tables fall back to ``native``), so a stray
    # ``iceberg`` here can't try to use a disabled catalog. Existing tables
    # keep whatever engine they were created with. Per-environment rollout
    # lever: flip the demo to ``iceberg`` first.
    new_table_storage_format: str = "native"
    # Row cap applied when parsing an uploaded CSV/TSV/Excel file into a
    # DataFrame at ingest. Defaults to 500k so the native path is unchanged;
    # raise it (alongside the Iceberg engine) so a large upload isn't silently
    # truncated. This is the INGEST cap only — query-response / agent-prompt
    # caps (sql_exec, network graph payloads) are deliberately separate and
    # stay bounded. 0 falls back to the 500k default.
    max_ingest_rows: int = 500_000
    # PyIceberg catalog handle name. Cosmetic identifier on the catalog
    # object; does not affect storage layout or table identity.
    iceberg_catalog_name: str = "lodge"
    # Dedicated Postgres schema that holds PyIceberg's SqlCatalog
    # bookkeeping tables (``iceberg_tables``, ``iceberg_namespace_properties``).
    # Kept out of the SQLModel-managed ``public`` schema so Alembic
    # autogenerate — which only reflects the default schema — never emits a
    # spurious ``drop_table`` for them. A ``CREATE SCHEMA`` migration
    # provisions it; PyIceberg creates its tables inside it on first use via
    # the connection ``search_path``.
    iceberg_catalog_schema: str = "iceberg_catalog"
    # SQLAlchemy URL for the catalog metadata store. Empty → derive a sync
    # URL from ``database_url`` (drop the ``+asyncpg`` driver) so the catalog
    # rides on the same Postgres the app already uses with no extra wiring.
    # Set only to point the catalog at a separate metadata database.
    iceberg_catalog_uri: str = ""
    # Object-storage key prefix (S3) / subdirectory (local FS) rooting the
    # Iceberg warehouse. Iceberg data + metadata files live under this
    # prefix, separate from the legacy ``datatables/`` Parquet-snapshot keys.
    iceberg_warehouse_prefix: str = "iceberg"
    # Health thresholds for Iceberg-backed live tables. These do not rewrite
    # files by themselves; they define when Lodge surfaces maintenance pressure
    # so workers/operators know the stream is producing too many files or
    # snapshots for the current engine/version.
    iceberg_data_file_count_attention_threshold: int = 128
    iceberg_snapshot_count_attention_threshold: int = 512
    # At-rest encryption for the Iceberg warehouse is handled at the STORAGE
    # layer, not by Lodge's ``EncryptingBackend``: PyIceberg / DuckDB
    # read + write the data + metadata files DIRECTLY (encrypted envelope bytes
    # are not valid Parquet to those readers, and direct external-engine
    # reads are a stated future goal). On S3, configure bucket-level default
    # encryption (SSE-S3 or SSE-KMS). Azure Storage Service Encryption applies
    # automatically to Blob data. On local FS, rely on disk/volume encryption.
    # PyIceberg uses ambient cloud identity when static credentials are empty.

    @field_validator("new_table_storage_format")
    @classmethod
    def _validate_new_table_storage_format(cls, v: str) -> str:
        """Constrain to the known engines so a typo surfaces at config-load
        time rather than as an opaque failure when the first table is created."""
        v = (v or "").strip().lower()
        if v not in {"native", "iceberg"}:
            raise ValueError(f"new_table_storage_format must be 'native' or 'iceberg', got {v!r}")
        return v

    @field_validator("max_ingest_rows")
    @classmethod
    def _validate_max_ingest_rows(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"max_ingest_rows must be >= 0, got {v}")
        return v

    # Local web-corpus crawl disk guard. Raw crawls can write many GB of
    # response blobs before sync/materialization. For local filesystem object
    # storage, require enough free disk for the planned worst-case payload plus
    # this reserve. S3-backed object storage skips the local-disk guard.
    web_corpus_min_free_disk_mib: float = 20_480.0
    web_corpus_disk_safety_multiplier: float = 1.25

    @field_validator("web_corpus_min_free_disk_mib")
    @classmethod
    def _validate_web_corpus_min_free_disk_mib(cls, v: float) -> float:
        if v < 0:
            raise ValueError("web_corpus_min_free_disk_mib must be >= 0")
        return v

    @field_validator("web_corpus_disk_safety_multiplier")
    @classmethod
    def _validate_web_corpus_disk_safety_multiplier(cls, v: float) -> float:
        if v < 0:
            raise ValueError("web_corpus_disk_safety_multiplier must be >= 0")
        return v

    # Backup
    backup_store: str = "local"
    backup_dir: str = "/backups"
    backup_s3_bucket: str = ""
    backup_s3_prefix: str = "snapshots"
    backup_s3_region: str = ""
    backup_s3_endpoint_url: str = ""
    backup_s3_access_key_id: str = ""
    backup_s3_secret_access_key: str = ""
    backup_s3_server_side_encryption: str = ""
    backup_s3_kms_key_id: str = ""
    # ``backup_store = "azure"``: dumps stream to block blobs in one dedicated
    # container, authenticated with the workload identity
    # (DefaultAzureCredential). The account URL must be a bare https endpoint;
    # no key or SAS is ever configured. Validated when the store is built.
    backup_azure_account_url: str = ""
    backup_azure_container: str = "db-backups"
    # Role pg_dump connects as. It needs BYPASSRLS and read access to every
    # table; empty falls back to the schema owner, which row-level security
    # still binds on FORCE ROW LEVEL SECURITY tables.
    backup_database_url: str = ""
    backup_timeout_seconds: int = 3600  # 1 hour ceiling on pg_dump
    max_backup_upload_bytes: int = 1024 * 1024 * 1024  # 1 GiB
    # Ceiling for the address-space limit a Python transform's runner
    # subprocess is given. The limit itself is derived per run from the staged
    # inputs' decoded size (see ``runner_memory_mb_for_inputs``); this bounds
    # how much one transform can claim on a shared host. Raise it on a box with
    # headroom via LODGE_TRANSFORM_RUNNER_MAX_MEMORY_MB.
    transform_runner_max_memory_mb: int = 4096
    backup_pg_dump_bin: str = "pg_dump"
    backup_pg_restore_bin: str = "pg_restore"

    # WAL-G / PITR
    # Path passed to ``wal-g backup-push``. Docker deployments use the
    # pgvector container data directory; host-native dev can override
    # this to the local Postgres data directory.
    walg_pgdata_path: str = "/var/lib/postgresql/data"
    # Optional host/operator command the admin DR page may trigger for
    # PITR restore drills. Keep empty unless the API host can safely run
    # the command in the right Docker/network context. The command should
    # invoke scripts/dr/dr-pitr-drill.sh.template or an equivalent wrapper
    # that records results through backend.scripts.ops.pitr_restore_drill.
    pitr_drill_command: str = ""
    pitr_drill_command_timeout_seconds: int = 3600

    # Data retention (soft delete -> hard delete window, in days)
    retention_days: int = 30

    # Ontology history retention (age-based hard-delete windows, in days;
    # 0 disables that table's purge). Enforced by the scheduled
    # ontology_history_purge_daily task — see
    # backend/core/ops/tasks/retention/ontology_history.py for the
    # per-table guards (newest run per asset, unresolved observations,
    # succeeded executions for live documents).
    ontology_projection_run_retention_days: int = 30
    domain_event_retention_days: int = 90
    ontology_raw_observation_retention_days: int = 90
    asset_graph_execution_retention_days: int = 30
    ontology_extraction_batch_retention_days: int = 90

    # LLM cost cap per user per calendar month, in USD.
    # 0.0 disables enforcement; cost is still tracked for reporting.
    max_monthly_cost_usd_per_user: float = 0.0

    # Deployment default LLM cost cap per TENANT per calendar month, in USD.
    # Used when a tenant leaves ``max_monthly_cost_usd`` unset in its
    # settings_json. 0.0 disables the tenant cap; a tenant's own value always
    # overrides this default.
    max_monthly_cost_usd_per_tenant: float = 0.0

    # Observability
    log_format: str = "text"  # "text" or "json"
    metrics_enabled: bool = True
    # Per-LLM-call usage observation log. Off by default — flip
    # ``llm_usage_debug=true`` (env ``LODGE_LLM_USAGE_DEBUG``) to emit
    # one structured INFO line per LLM call with the provider-reported
    # token breakdown: prompt/completion totals, the cached-token split,
    # and the count of streamed chunks that carried a usage object. This
    # is a diagnostic for cost discrepancies (cache hits billed at the
    # fresh rate vs. per-chunk usage inflating the count) and writes
    # nothing to the cost path. Zero overhead when disabled.
    llm_usage_debug: bool = False
    # Metering. Off by default — flip
    # ``metering_enabled=true`` to record one ``api_calls``
    # usage event per HTTP request into the ``usage_events``
    # stream. Zero overhead when disabled: the
    # middleware short-circuits before any work. Other hooks (storage,
    # compute, LLM tokens, active users) share this gate.
    metering_enabled: bool = False
    # Storage-bytes gauge sampler. Reads the active
    # object-storage backend's aggregate usage and writes one
    # ``storage_bytes`` event per tick. Default ON cadence-wise
    # but the sampler itself short-circuits when
    # ``metering_enabled=false``, so leaving this at its default
    # has zero effect until metering is opted into globally.
    scheduled_storage_metering_enabled: bool = True
    scheduled_storage_metering_cron: str = "0 */6 * * *"
    # Text-mention linking: every enabled ``text_mention`` relationship type
    # gets one pass over the sources that claim an instant inside the
    # lookback. Idempotent, so the lookback overlaps the cadence on purpose.
    scheduled_text_mention_linking_enabled: bool = True
    scheduled_text_mention_linking_cron: str = "*/5 * * * *"
    scheduled_text_mention_lookback_hours: int = 48
    scheduled_text_mention_pass_limit: int = 5000
    # Spatial-proximity linking: every enabled ``spatial_proximity`` relationship
    # type gets one pass over the sources that claim an instant inside the
    # lookback, linking each to the targets within its radius. Idempotent.
    scheduled_spatial_proximity_linking_enabled: bool = True
    scheduled_spatial_proximity_linking_cron: str = "*/5 * * * *"
    scheduled_spatial_proximity_lookback_hours: int = 48
    scheduled_spatial_proximity_pass_limit: int = 5000
    # Brief scoring: every entity of a type whose summary card declares a brief
    # gets its named-parts score appended as a brief_score observation, one per
    # hour bucket, so the card can show a trend and a model can be trained.
    scheduled_brief_scoring_enabled: bool = True
    scheduled_brief_scoring_cron: str = "20 * * * *"
    scheduled_brief_scoring_pass_limit: int = 1000
    # Stale tabular materialization refresh: every project's active mappings
    # whose DataTable has a newer transaction than their last run get queued,
    # in dependency order, a bounded slice per tick.
    scheduled_materialization_freshness_enabled: bool = True
    scheduled_materialization_freshness_cron: str = "7,22,37,52 * * * *"
    scheduled_materialization_freshness_max_mappings: int = 12
    # PostgreSQL physical-size sampler. The deployment gauge is exact; tenant
    # gauges allocate heap, indexes and TOAST using ANALYZE tenant frequencies.
    # It shares the global metering gate and does not scan tenant data rows.
    scheduled_database_metering_enabled: bool = True
    scheduled_database_metering_cron: str = "15,45 * * * *"
    # Active-users gauge sampler. Counts distinct
    # actor_ids on domain_events within the trailing window per
    # tenant. Default 24h window = DAU; tune ``active_users_window_hours``
    # to 168 for WAU or 720 for MAU. Same ``metering_enabled``
    # gate; the schedule itself defaults ON so flipping
    # ``metering_enabled`` is the single switch.
    scheduled_active_users_metering_enabled: bool = True
    scheduled_active_users_metering_cron: str = "0 * * * *"
    active_users_window_hours: int = 24
    # A failing source whose newest run is older than this stops counting
    # toward the Library tasks badge and is listed under "Older" instead. Weekly
    # is the longest common schedule, so a weekly job that failed still counts
    # until its next run is due. A failure from a source that is still running
    # is normally days old at most; older ones belong to sources nobody runs.
    run_attention_stale_after_days: int = Field(default=7, ge=1, le=365)
    sentry_dsn: str = ""  # Empty disables Sentry entirely
    sentry_environment: str = "production"
    sentry_traces_sample_rate: float = 0.0  # 0.0 disables performance tracing

    # OpenTelemetry. Off by default — flip
    # ``otel_enabled=true`` + set ``otel_endpoint`` to an OTLP
    # HTTP receiver (e.g. ``http://otel-collector:4318``) to
    # ship traces. Zero overhead when disabled: the SDK is not
    # initialized and no instrumentation wrappers attach.
    otel_enabled: bool = False
    otel_endpoint: str = ""  # OTLP/HTTP base URL; appends /v1/traces
    otel_service_name: str = "lodge-api"
    # Sampling ratio — 1.0 samples every trace, 0.0 samples
    # none (but the SDK is still initialized, useful for
    # debugging without shipping volume).
    otel_sample_ratio: float = 1.0
    # Comma-separated extra resource attributes
    # ``key=value,key2=value2``. The service name is always
    # included separately; this slot is for
    # deployment-specific attrs (cluster, region, tenant).
    otel_resource_attributes: str = ""
    # Whether to include the full SQL statement on SQLAlchemy
    # query spans. Defaults FALSE (secure-by-default): SQL
    # literals can contain PII (email addresses, api keys,
    # user input filter values) that would ship to whatever
    # OTLP backend the operator pointed ``otel_endpoint`` at.
    # Flip to ``true`` only when the receiving collector is
    # trusted AND the query surface has been audited for
    # secrets-in-literals. Operation name (span name) is
    # always captured regardless.
    otel_capture_sql_statement: bool = False
    # Operator-provided URL for the external trace viewer
    # (Jaeger UI, Grafana Tempo, Honeycomb, etc.) that the
    # configured OTLP receiver forwards to. Surfaced in the
    # admin observability page so operators can jump directly
    # to their trace backend from the UI; the app never
    # renders spans itself. Empty string = no viewer configured
    # (the admin page shows a "configure LODGE_OTEL_TRACE_VIEWER_URL"
    # hint). Distinct from ``otel_endpoint`` which is the
    # machine-to-machine OTLP ingress. Scheme-validated below
    # because the admin UI renders this as an ``<a href>``;
    # a ``javascript:...`` value would be an XSS sink.
    otel_trace_viewer_url: str = ""

    @field_validator("otel_trace_viewer_url")
    @classmethod
    def _validate_trace_viewer_url(cls, v: str) -> str:
        """Reject non-http(s) schemes at config-load time. Same
        pattern applied to every other operator URL in the
        codebase (webhook subscriptions, alert channels, audit
        destinations). ``javascript:`` / ``data:`` / ``vbscript:``
        would reach an admin UI ``<a href>`` unsanitized otherwise."""
        v = (v or "").strip()
        if not v:
            return v
        from urllib.parse import urlparse

        parsed = urlparse(v)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(
                f"otel_trace_viewer_url must be an http(s) URL, got scheme {parsed.scheme!r}"
            )
        if not parsed.hostname:
            raise ValueError("otel_trace_viewer_url must include a host")
        return v
