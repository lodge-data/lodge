"""Worker concurrency and database-capacity settings."""

from pydantic import BaseModel, Field, field_validator, model_validator


class WorkerSettings(BaseModel):
    """Bounds that apply to one Dramatiq worker service.

    Dramatiq forks ``worker_processes`` processes and runs ``worker_threads``
    actor threads in each process. SQLAlchemy engines are process-local while
    vector stores are runtime-thread-local, including the dedicated durable
    goal loop thread, so both dimensions must be part of the connection budget.
    """

    worker_processes: int = Field(default=2, ge=1, le=64)
    worker_threads: int = Field(default=4, ge=1, le=64)
    # vCPUs per execution slot: the replica's vCPUs divided by its actor
    # threads. Settled compute is wall time times this, so a 4-vCPU
    # single-thread job hour meters four vCPU-hours. Set per Azure lane by the
    # production-capacity Bicep; VM workers count one.
    worker_vcpus: float = Field(default=1.0, gt=0, le=64)
    worker_queues: str = ""
    # Exact Azure worker Jobs whose execution state the scheduler may inspect.
    worker_recovery_azure_subscription_id: str = ""
    worker_recovery_azure_resource_group: str = ""
    worker_recovery_azure_jobs: str = ""
    general_workers_job: str = ""
    materialization_workers_job: str = ""
    worker_recovery_lock_dir: str = ""
    # The release the deployer wrote onto the general Job's template
    # (scripts/deploy/containerapp_job_release.py), taken from the image tag rather
    # than the baked LODGE_GIT_SHA: a release that retags an unchanged image
    # keeps the older commit baked in. Empty disables the release check.
    worker_release: str = Field(default="", pattern=r"^$|^[0-9a-f]{40}$")
    worker_rollout_fence: str = Field(
        default="",
        max_length=128,
        pattern=r"^$|^[A-Za-z0-9._-]+$",
    )
    materialization_dispatch_rollout_fence: str = Field(
        default="",
        max_length=128,
        pattern=r"^$|^[A-Za-z0-9._-]+$",
    )
    worker_broker_namespace: str = Field(
        default="dramatiq",
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9._-]+$",
    )
    # Leave ample room inside the platform's 300-second termination window
    # for a stuck Dramatiq child tree to be killed and its container removed.
    worker_shutdown_grace_seconds: int = Field(default=60, ge=5, le=280)

    #: Worker-backed operation executions (agent tasks, model inference,
    #: resource tasks) one project may run at once. A project that queues a
    #: batch of hundreds otherwise takes every worker slot, and every other
    #: project's operations wait behind it.
    operation_project_worker_slots: int = Field(default=2, ge=1, le=64)

    worker_database_pool_size: int = Field(default=4, ge=1, le=64)
    worker_database_max_overflow: int = Field(default=2, ge=0, le=64)
    # System jobs can use a different bounded pool without widening the
    # request-principal pool. None preserves the shared default.
    worker_system_database_pool_size: int | None = Field(default=None, ge=1, le=64)

    worker_vector_pool_min_size: int = Field(default=1, ge=0, le=16)
    worker_vector_pool_max_size: int = Field(default=1, ge=1, le=16)

    worker_heartbeat_pool_size: int = Field(default=1, ge=1, le=8)
    worker_heartbeat_max_overflow: int = Field(default=1, ge=0, le=8)

    worker_progress_pool_size: int = Field(default=1, ge=1, le=8)
    worker_progress_max_overflow: int = Field(default=1, ge=0, le=8)

    # Admission and metering (``get_control_session``). They run while an
    # actor holds a work connection, so they must not draw from its pool.
    worker_control_pool_size: int = Field(default=1, ge=1, le=8)
    worker_control_max_overflow: int = Field(default=1, ge=0, le=8)

    worker_database_connection_budget: int = Field(default=50, ge=1, le=10_000)

    # A projection may page beyond the foreground cohort limit, but the worker
    # must retain an explicit memory/CPU admission bound while it combines
    # sources that share canonical owners across pages and time windows.
    ontology_summary_projection_max_sources: int = Field(
        default=100_000,
        ge=25_000,
        le=1_000_000,
    )

    # Cohort summary projections are served from a durable Postgres snapshot
    # with a Redis hot copy (see summary_projection.py). A shape no read has
    # named for this long is collected with its snapshot.
    # Byte budget for summary entries in Redis, which is small, shared with the
    # job broker and runs noeviction. A cache miss falls back to Postgres.
    ontology_summary_redis_budget_bytes: int = Field(
        default=128 * 1024 * 1024, ge=0, le=64 * 1024**3
    )
    # Enable only after old non-atomic writers have drained and the budget was measured again.
    ontology_summary_page_reclaim_enabled: bool = False
    ontology_summary_idle_shape_days: int = Field(default=30, ge=1, le=3650)
    # Keep recently used views warm; older snapshots remain available on demand.
    ontology_summary_warm_idle_days: int = Field(default=1, ge=1, le=3650)
    # A stale projection is rebuilt only after its source revision has stopped
    # changing for this long, so a long data build does not rebuild per commit.
    ontology_summary_refresh_debounce_seconds: int = Field(default=30, ge=0, le=3600)
    # Refreshes that may run at once across every worker process and job
    # execution. Each runs memory-heavy cohort aggregation in Postgres; extra
    # refreshes stay due for the next sweep instead of piling onto the database.
    ontology_summary_refresh_slots: int = Field(default=2, ge=1, le=16)
    # How long a read of a never-built shape waits for the worker's first
    # build before answering with a retryable 503. Must stay under the
    # gateway's 60 s proxy_read_timeout.
    ontology_summary_cold_wait_seconds: int = Field(default=25, ge=0, le=50)

    materialization_worker_memory_mib: int = Field(default=4096, ge=1024, le=1_048_576)
    materialization_worker_memory_reserve_mib: int = Field(default=768, ge=256, le=1_048_575)
    materialization_identity_index_max_bytes: int = Field(default=2 * 1024**3, ge=0)
    materialization_native_memory_mib: int = Field(default=448, ge=128, le=4096)

    # Main compaction (docs/architecture/project-branch-layered-main.md): folds a merged
    # member's rows into base in the background. A share of the database's
    # provisioned IOPS is its ceiling; under that it slows, shrinks its batches
    # and pauses as measured database pressure rises (compaction_pacing.py).
    main_compaction_enabled: bool = True
    main_compaction_provisioned_iops: int = Field(default=2_300, ge=100, le=1_000_000)
    #: Ceiling outside the quiet hours (or always, with no quiet hours).
    main_compaction_iops_share: float = Field(default=0.1, gt=0.0, le=1.0)
    #: Ceiling inside the quiet hours.
    main_compaction_quiet_iops_share: float = Field(default=0.5, gt=0.0, le=1.0)
    #: UTC hours "HH-HH" (e.g. "05-12"; "22-06" wraps midnight); empty for none.
    main_compaction_quiet_hours: str = ""
    #: Largest batch, in rows relabelled per short transaction; pacing shrinks it.
    main_compaction_batch_rows: int = Field(default=5_000, ge=1, le=5_000)
    #: Pressure that slows compaction; three times any of them pauses it.
    #: Other client backends waiting on I/O, and running a statement.
    main_compaction_pressure_io_waiting: int = Field(default=1, ge=1, le=1_000)
    main_compaction_pressure_active_queries: int = Field(default=4, ge=1, le=10_000)
    #: Server-wide blocks read from outside shared buffers, per second.
    main_compaction_pressure_blks_read_per_second: float = Field(default=1_500.0, gt=0.0)
    #: Round trip of the pressure query itself.
    main_compaction_pressure_probe_ms: float = Field(default=250.0, gt=0.0)
    #: Estimated random I/Os per index entry a relabel rewrites. Raise
    #: it if compaction uses more I/O than its share.
    main_compaction_io_per_index_entry: float = Field(default=0.4, gt=0.0, le=4.0)

    @field_validator("main_compaction_quiet_hours")
    @classmethod
    def _validate_quiet_hours(cls, value: str) -> str:
        from backend.modules.project_branches.compaction_pacing import parse_quiet_hours

        parse_quiet_hours(value)
        return value.strip()

    @model_validator(mode="after")
    def _validate_vector_pool_bounds(self) -> "WorkerSettings":
        if self.worker_vector_pool_min_size > self.worker_vector_pool_max_size:
            raise ValueError(
                "worker_vector_pool_min_size cannot exceed worker_vector_pool_max_size"
            )
        if self.materialization_worker_memory_reserve_mib >= self.materialization_worker_memory_mib:
            raise ValueError(
                "materialization_worker_memory_reserve_mib must be smaller than "
                "materialization_worker_memory_mib"
            )
        per_job_mib = (
            self.materialization_worker_memory_mib - self.materialization_worker_memory_reserve_mib
        ) // (self.worker_processes * self.worker_threads)
        if per_job_mib < 128:
            raise ValueError(
                "materialization worker memory leaves less than 128 MiB per concurrent job"
            )
        return self

    @property
    def worker_queue_names(self) -> tuple[str, ...]:
        """Return the explicitly assigned queues for this worker service."""

        names = tuple(name.strip() for name in self.worker_queues.split(",") if name.strip())
        if len(names) != len(set(names)):
            raise ValueError("worker_queues cannot contain duplicate queue names")
        return names
