"""Salesloft people and cadence memberships as a registered connector writer.

A Person record uses Salesloft's person fields; an update names the person's
``id`` and the ``updated_at`` it was reviewed at. A CadenceMembership create
adds ``person_id`` to ``cadence_id`` (optionally as ``user_id``); ``remove``
takes the membership ``id`` and its reviewed ``added_at`` and stops that
person's outreach on the cadence. Salesloft keeps the membership history.
"""

from __future__ import annotations

from typing import Any

from backend.core.connectors.providers.rest_api import (
    ProviderApiError,
    refuse,
    require_version,
    writer_client,
)
from backend.core.connectors.providers.salesloft.client import SALESLOFT, SalesloftClient
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteRecordType,
    register_writer,
    write_action,
)

PERSON_IDENTITY = ("id", "updated_at")
MEMBERSHIP_CREATE_FIELDS = {"person_id", "cadence_id", "user_id"}
MEMBERSHIP_REMOVE_FIELDS = {"id", "added_at"}


def _record_id(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise refuse(f"{field} must be a Salesloft id (a positive whole number).")
    text = str(value)
    if not text.isdigit() or int(text) < 1:
        raise refuse(f"{field} must be a Salesloft id (a positive whole number).")
    return int(text)


def _person_fields(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if key not in PERSON_IDENTITY}


def _confirmed(data: Any, what: str) -> dict[str, Any]:
    record = data.get("data") if isinstance(data, dict) else None
    if not isinstance(record, dict) or record.get("id") in (None, ""):
        raise ConnectorWriteError(f"Salesloft did not confirm the {what} id.", response=data)
    return {**record, "id": str(record["id"])}


class SalesloftWriter:
    connector_type = "salesloft"
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name="CadenceMembership",
            operations=("create", "remove"),
            output_fields=("id",),
            # Salesloft's public API has no per-membership pause, so removal is the
            # way to stop outreach on a cadence. The membership history is kept.
            action_labels=(
                ("create", "Add to cadence"),
                ("remove", "Remove from cadence (history kept)"),
            ),
        ),
        WriteRecordType(
            name="Person", operations=("create", "update"), output_fields=PERSON_IDENTITY
        ),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        if record_type == "Person":
            self._validate_person(operation, record)
            return
        allowed = MEMBERSHIP_CREATE_FIELDS if operation == "create" else MEMBERSHIP_REMOVE_FIELDS
        unknown = sorted(set(record) - allowed)
        if unknown:
            raise refuse(
                f"A cadence membership {operation} accepts only {', '.join(sorted(allowed))}; "
                f"remove {', '.join(unknown)}."
            )
        if operation == "create":
            _record_id(record.get("person_id"), "person_id")
            _record_id(record.get("cadence_id"), "cadence_id")
            if record.get("user_id") is not None:
                _record_id(record["user_id"], "user_id")
        else:
            _record_id(record.get("id"), "id")
            if not isinstance(record.get("added_at"), str) or not record["added_at"]:
                raise refuse("Remove requires the membership id and its reviewed added_at.")

    @staticmethod
    def _validate_person(operation: str, record: dict[str, Any]) -> None:
        fields = _person_fields(record)
        if not fields:
            raise refuse("A Salesloft person write needs at least one field value.")
        if operation == "create":
            if any(field in record for field in PERSON_IDENTITY):
                raise refuse("Create must not include an existing person id or updated_at.")
            if not fields.get("email_address") and not (
                fields.get("phone") and fields.get("last_name")
            ):
                raise refuse("A Salesloft person needs email_address, or phone and last_name.")
        else:
            _record_id(record.get("id"), "id")
            if not isinstance(record.get("updated_at"), str) or not record["updated_at"]:
                raise refuse("Update requires the person id and the updated_at it was reviewed at.")

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str = "",
    ) -> str:
        # One object can collect many CadenceMembership records, one per run, so a create
        # is keyed by the run that requested it rather than the object.
        if record_type == "CadenceMembership" and operation == "create" and request_key:
            return f"{target_key}:{request_key}"
        # Versioned keys: re-adding a person reuses the membership id with a new
        # added_at, and the next reviewed person update carries a new updated_at.
        if operation == "update":
            return f"{target_key}:{record.get('updated_at', '')}"
        if operation == "remove":
            return f"{target_key}:{record.get('added_at', '')}"
        return target_key

    def account_identity(self, context: WriteContext) -> str:
        client = writer_client(SalesloftClient, SALESLOFT, context)
        try:
            return f"salesloft:team:{client.me()['team']['id']}"
        except ProviderApiError as exc:
            raise exc.write_error() from exc
        finally:
            client.close()

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        # Salesloft accepts no idempotency key; the receipt carries replay.
        del request_id
        action = write_action(self.connector_type, record_type, operation)
        client = writer_client(SalesloftClient, SALESLOFT, context)
        try:
            if record_type == "Person":
                return self._write_person(client, context, action, operation, record)
            return self._write_membership(client, context, action, operation, record)
        except ProviderApiError as exc:
            raise exc.write_error() from exc
        finally:
            client.close()

    @staticmethod
    def _write_person(
        client: SalesloftClient,
        context: WriteContext,
        action: str,
        operation: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        if operation == "create":
            data = client.write(
                "POST",
                "/v2/people",
                action=action,
                before_write=context.before_write,
                body=_person_fields(record),
            )
            return _confirmed(data, "person")
        person_id = _record_id(record["id"], "id")
        current = client.get(f"/v2/people/{person_id}")
        require_version(
            SALESLOFT,
            current,
            record["updated_at"],
            "updated_at",
            current_values={name: current.get(name) for name in _person_fields(record)},
        )
        data = client.write(
            "PUT",
            f"/v2/people/{person_id}",
            action=action,
            before_write=context.before_write,
            body=_person_fields(record),
        )
        return _confirmed(data, "person")

    @staticmethod
    def _write_membership(
        client: SalesloftClient,
        context: WriteContext,
        action: str,
        operation: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        if operation == "create":
            params = {
                field: _record_id(record[field], field)
                for field in sorted(MEMBERSHIP_CREATE_FIELDS)
                if record.get(field) is not None
            }
            data = client.write(
                "POST",
                "/v2/cadence_memberships",
                action=action,
                before_write=context.before_write,
                params=params,
            )
            return _confirmed(data, "cadence membership")
        membership_id = _record_id(record["id"], "id")
        current = client.get(f"/v2/cadence_memberships/{membership_id}")
        require_version(SALESLOFT, current, record["added_at"], "added_at")
        if not current.get("currently_on_cadence"):
            # Already off the cadence: nothing to stop, and nothing is sent.
            return {
                "id": str(membership_id),
                "removed": False,
                "current_state": current.get("current_state"),
            }
        client.write(
            "DELETE",
            f"/v2/cadence_memberships/{membership_id}",
            action=action,
            before_write=context.before_write,
        )
        return {"id": str(membership_id), "removed": True}


register_writer(SalesloftWriter())
