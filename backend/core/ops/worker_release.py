"""The worker release a deployment has rolled out, published through Redis.

Job template updates apply only to future executions. A multi-thread Job
execution keeps admitting deliveries while it has work, so the deployer records
the commit it released after every worker Job template carries it, and an
execution whose template names any other release stops admitting
(``backend.core.ops.worker_job``). Executions then hand new work to executions
started from the current template while finishing what they hold.

An absent or unreadable marker never closes admission: the execution's own
admission window still bounds how long an old release keeps taking work. An
execution whose template names no release does not check the marker.
"""

from __future__ import annotations

import argparse
import logging
import re
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

_SHA = re.compile(r"^[0-9a-f]{40}$")


def marker_key(namespace: str) -> str:
    return f"{namespace}:worker-release"


def publish(client: Any, namespace: str, sha: str) -> None:
    if not _SHA.fullmatch(sha):
        raise ValueError("A worker release is a full 40-character commit SHA")
    client.set(marker_key(namespace), sha)


def superseded_check(client: Any, namespace: str, own_sha: str) -> Callable[[], bool]:
    """Return whether a release other than ``own_sha`` has been published."""

    if not _SHA.fullmatch(own_sha):
        raise ValueError("A worker release is a full 40-character commit SHA")

    def superseded() -> bool:
        try:
            value = client.get(marker_key(namespace))
        except Exception:
            logger.warning("Could not read the published worker release", exc_info=True)
            return False
        if value is None:
            return False
        published = value.decode() if isinstance(value, bytes) else str(value)
        return published != own_sha

    return superseded


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sha")
    args = parser.parse_args()
    from backend.config import settings
    from backend.core.clients.redis import get_redis

    publish(get_redis(), settings.worker_broker_namespace, args.sha)
    print(f"published worker release {args.sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
