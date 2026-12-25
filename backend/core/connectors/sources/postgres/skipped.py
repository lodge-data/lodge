"""How a skipped Postgres table is named on the connection page and in Run health."""

SKIPPED_KIND = "Postgres table"
SKIPPED_REASON = (
    "It does not exist, or this database user can no longer read it. Restore the "
    "user's access, or remove the table from this connection's tables."
)
