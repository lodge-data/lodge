"""Print every verified tenant custom domain, one per line.

The host TLS reconciler (``scripts/deploy/custom_domain_certs.sh``) runs this inside
the serving API container and issues a certificate for exactly these names.
Only verified domains of live tenants are printed: a pending, failed or
removed domain never reaches certbot or the nginx map.

    python -m backend.scripts.ops.custom_domain_hosts

Exit 0 with the list (possibly empty), 1 when the database cannot be read,
so the reconciler never mistakes an outage for "no domains" and withdraws
every certificate.
"""

from __future__ import annotations

import logging
import sys

from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.core.enterprise_hooks import verified_hostnames
from backend.core.middleware.tenant_context import tenant_scope

logger = logging.getLogger(__name__)


def main() -> int:
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    try:
        # Every tenant's domains: row security would otherwise limit the read
        # to an ambient tenant, and this process has none by design.
        with tenant_scope(None), Session(engine) as session:
            hostnames = verified_hostnames(session)
    except SQLAlchemyError:
        logger.exception("could not read verified custom domains")
        return 1
    finally:
        engine.dispose()
    for hostname in hostnames:
        print(hostname)
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    sys.exit(main())
