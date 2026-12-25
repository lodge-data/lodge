from pydantic import Field
from pydantic_settings import BaseSettings


class ReadCacheSettings(BaseSettings):
    """Bounds of the encoded-response cache for entity pages and cohort summaries."""

    #: Off switch for the whole cache; reads then always compute.
    read_cache_enabled: bool = True
    #: How long an unused entry survives. Validity never depends on it: an entry
    #: is served only while its data version is the project's current one, so the
    #: TTL only reclaims entries nobody asks for. A hit renews it.
    read_cache_ttl_seconds: int = Field(default=7 * 86_400, ge=1, le=30 * 86_400)
    #: Largest stored entry, measured after compression. A larger response is
    #: computed on every request, never stored.
    read_cache_max_entry_bytes: int = Field(default=4 * 1024**2, ge=1024, le=256 * 1024**2)
    #: Stored bytes the whole cache may hold in Redis, which the job broker shares and
    #: which does not evict. A write that would pass this evicts the least recently
    #: hit entries first, so the cache stays inside it instead of refusing new work.
    read_cache_global_budget_bytes: int = Field(default=96 * 1024**2, ge=1024, le=8 * 1024**3)
    #: Change-log rows one project may hold before they are replaced by one.
    read_cache_log_compact_rows: int = Field(default=512, ge=16, le=100_000)
    #: Seconds between marking an entry as recently hit. A hit inside this window
    #: of the previous mark costs no extra Redis call.
    read_cache_touch_seconds: int = Field(default=60, ge=1, le=3_600)
    #: An entry hit within this many seconds is worth recomputing after its data
    #: changes; an older one is left to be recomputed by the next visitor.
    read_cache_refresh_recent_seconds: int = Field(default=24 * 3_600, ge=60, le=14 * 86_400)
    #: A project must have had no data change for this long before its stale
    #: entries are recomputed, so a bulk load is not chased entry by entry.
    read_cache_refresh_quiet_seconds: int = Field(default=30, ge=1, le=3_600)
    #: Most selected recent entries recomputed per project and minute.
    read_cache_refresh_per_project: int = Field(default=4, ge=1, le=100)
    #: Deployment-wide concurrency for the heavier related-page refreshes.
    read_cache_related_refresh_concurrency: int = Field(default=1, ge=1, le=32)
    #: Most projects one scheduler tick hands to a worker.
    read_cache_refresh_projects_per_tick: int = Field(default=10, ge=1, le=200)
    #: Refreshing yields while the host's one-minute load average per CPU is above this.
    read_cache_refresh_max_load_per_cpu: float = Field(default=0.7, ge=0.05, le=64.0)
    #: Refreshing yields while this many database statements are already running.
    read_cache_refresh_max_active_queries: int = Field(default=12, ge=1, le=1_000)
