"""ZoomInfo contact enrichment as a registered connector writer.

Enrichment is the one ZoomInfo call that spends credits (one per contact
redeemed), so it is never part of a sync. It exists only as this write record
type, which means it reaches ZoomInfo only through the same approval,
per-action grant, and receipt path as every other write.

A record is ``{"person_ids": ["1260398587", ...]}``, the ZoomInfo contact ids
found by a saved search. The connection's ``max_enrich_per_run`` caps how many
ids one write may name, and a larger batch is refused whole. Each id is redeemed
under its own receipt, keyed by the ZoomInfo account and the id, so a retried
run, an overlapping batch, or a second connection to the same ZoomInfo account
never spends a credit on an id already redeemed. ZoomInfo also charges nothing
to re-enrich a contact the account redeemed within 12 months.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from backend.core.connectors.providers.rest_api import ProviderApiError, refuse
from backend.core.connectors.providers.zoominfo.auth import ZoomInfoTokens
from backend.core.connectors.providers.zoominfo.client import (
    DEFAULT_OUTPUT_FIELDS,
    ZOOMINFO,
    ZoomInfoClient,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteField,
    WriteRecordType,
    project_connection,
    register_writer,
    write_action,
    write_record,
)

CONTACT = "Contact"
ENRICH = "enrich"
DEFAULT_LIMIT = 25
MAX_LIMIT = 1000
_ID = re.compile(r"[0-9]{1,20}")
_FIELD = re.compile(r"[A-Za-z][A-Za-z0-9]{0,63}")


def _person_id(value: Any, field: str) -> str:
    if (
        isinstance(value, bool)
        or not isinstance(value, (str, int))
        or not _ID.fullmatch(str(value))
    ):
        raise refuse(f"{field} must be a ZoomInfo contact id (digits).")
    return str(value)


def _person_ids(record: dict[str, Any]) -> list[str]:
    if "person_id" in record:
        if set(record) != {"person_id"}:
            raise refuse("A single enrichment takes only person_id.")
        if not isinstance(record["person_id"], str):
            raise refuse("person_id must be text, the ZoomInfo contact id in quotes.")
        return [_person_id(record["person_id"], "person_id")]
    unknown = sorted(set(record) - {"person_ids"})
    if unknown:
        raise refuse(f"Enrichment takes only person_ids. Remove {', '.join(unknown)}.")
    raw = record.get("person_ids")
    if not isinstance(raw, list) or not raw:
        raise refuse("person_ids must list at least one ZoomInfo contact id.")
    ids = [_person_id(value, "person_ids") for value in raw]
    repeated = sorted({value for value in ids if ids.count(value) > 1})
    if repeated:
        raise refuse(
            f"person_ids names {', '.join(repeated)} more than once. List each contact once."
        )
    return ids


def _settings(connector: Any) -> tuple[int, list[str]]:
    """The batch limit and requested output fields of one connection."""
    config = connector.config_json or {}
    limit = config.get("max_enrich_per_run", DEFAULT_LIMIT)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise refuse(
            f"This connection's enrichment limit must be a whole number from 1 to {MAX_LIMIT}."
        )
    fields = config.get("enrich_output_fields") or list(DEFAULT_OUTPUT_FIELDS)
    if not isinstance(fields, list) or any(
        not isinstance(field, str) or not _FIELD.fullmatch(field) for field in fields
    ):
        raise refuse("The connection's enrichment output fields must be ZoomInfo field names.")
    return limit, list(dict.fromkeys(fields))


def refuse_oversized(count: int, limit: int) -> None:
    if count > limit:
        raise refuse(
            f"This enrichment names {count} contacts, over this connection's limit of {limit} "
            f"per run. Nothing was enriched and no credits were spent. Enrich fewer contacts "
            "at a time, or raise Most contacts to enrich per run in the connection settings."
        )


def tokens_for(context: WriteContext) -> ZoomInfoTokens:
    """Sign-in for one write, with the connection's credentials released per request."""

    def credentials(requested: str) -> dict[str, Any]:
        from backend.core.connectors.writers.connection import write_connection

        return write_connection(context, ZOOMINFO.connector_type, requested).secrets

    return ZoomInfoTokens(ZOOMINFO, credentials)


class ZoomInfoWriter:
    connector_type = "zoominfo"
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name=CONTACT,
            operations=(ENRICH,),
            output_fields=(
                "account",
                "requested_count",
                "matched_count",
                "unmatched_person_ids",
                "contacts",
            ),
            action_labels=((ENRICH, "Spend ZoomInfo credits to enrich contacts"),),
            label="Contact",
            fields=(
                WriteField(
                    "person_ids",
                    "ZoomInfo person IDs from a saved search, such as 1234567890. Each one "
                    "spends one ZoomInfo credit.",
                    required_for=(ENRICH,),
                    kind="list",
                    label="Person IDs",
                ),
            ),
        ),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        _person_ids(record)

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str = "",
    ) -> str:
        ids = _person_ids(record)
        # One contact is one receipt whoever asks, so no route can redeem it twice.
        # A batch is keyed by its ids in order, because the receipt compares the exact record.
        if "person_id" in record:
            return f"person:{ids[0]}"
        digest = hashlib.sha256(",".join(ids).encode()).hexdigest()[:16]
        return f"{target_key}:{digest}"

    def account_identity(self, context: WriteContext) -> str:
        credentials = tokens_for(context).credentials(
            write_action(self.connector_type, CONTACT, ENRICH)
        )
        return f"zoominfo:{str(credentials.get('username') or '').strip().lower()}"

    def preview(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        """What approving this write would spend; refuses a batch over the limit."""
        ids = _person_ids(record)
        with context.session_factory() as session:
            connector = project_connection(
                session,
                connector_id=context.connector_id,
                project_id=context.project_id,
                tenant_id=context.tenant_id,
                connector_type=self.connector_type,
            )
            limit, fields = _settings(connector)
        refuse_oversized(len(ids), limit)
        noun = "contact" if len(ids) == 1 else "contacts"
        return {
            "summary": (
                f"Enrich {len(ids)} {noun} in ZoomInfo. This spends up to {len(ids)} ZoomInfo "
                f"credits (one per contact). A contact ZoomInfo cannot match costs nothing, "
                "and neither does one this ZoomInfo account already redeemed in the last 12 "
                "months."
            ),
            "records_to_enrich": len(ids),
            "credits_at_most": len(ids),
            "per_run_limit": limit,
            "fields_returned": fields,
        }

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        # The receipt id is not sent: ZoomInfo takes no idempotency key.
        del request_id
        ids = _person_ids(record)
        with context.session_factory() as session:
            connector = project_connection(
                session,
                connector_id=context.connector_id,
                project_id=context.project_id,
                tenant_id=context.tenant_id,
                connector_type=self.connector_type,
            )
            limit, fields = _settings(connector)
        refuse_oversized(len(ids), limit)
        account = self.account_identity(context)
        if "person_id" in record:
            return self._redeem(context, ids[0], fields, account)
        results = []
        for person_id in ids:
            single = {"person_id": person_id}
            results.append(
                write_record(
                    self,
                    context,
                    record_type=record_type,
                    operation=operation,
                    record=single,
                    key=self.receipt_key(
                        record_type=record_type,
                        operation=operation,
                        record=single,
                        target_key="",
                    ),
                )
            )
        matched = [result for result in results if result["matched"]]
        return {
            "account": account,
            "requested_count": len(ids),
            "matched_count": len(matched),
            "unmatched_person_ids": [r["person_id"] for r in results if not r["matched"]],
            "contacts": [result["contact"] for result in matched],
        }

    def _redeem(
        self, context: WriteContext, person_id: str, fields: list[str], account: str
    ) -> dict[str, Any]:
        action = write_action(self.connector_type, CONTACT, ENRICH)
        client = ZoomInfoClient(
            ZOOMINFO,
            tokens_for(context),
            connector_id=context.connector_id,
            project_id=context.project_id,
            tenant_id=context.tenant_id,
            session_factory=context.session_factory,
        )
        try:
            contact = client.enrich_contact(
                person_id, fields, action=action, before_write=context.before_write
            )
        except ProviderApiError as exc:
            raise exc.write_error() from exc
        finally:
            client.close()
        if contact is not None and str(contact.get("id") or person_id) != person_id:
            raise ConnectorWriteError(
                f"ZoomInfo returned contact {contact.get('id')} for {person_id}.",
                response=contact,
            )
        return {
            "account": account,
            "person_id": person_id,
            "matched": contact is not None,
            "contact": contact,
        }


register_writer(ZoomInfoWriter())
