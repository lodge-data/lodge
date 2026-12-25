"""Create a contact in an iCloud address book."""

import re
from urllib.parse import urlsplit
from uuid import UUID

from backend.core.connectors.providers.collaboration_writeback import ReviewedCreate, required
from backend.core.connectors.sources.icloud_contacts.source import ICloudContactsSource
from backend.core.connectors.writers import ConnectorWriteError, WriteRecordType, register_writer


class CardWriter(ReviewedCreate):
    connector_type = "icloud_contacts"
    record_types = (
        WriteRecordType(
            "Contact",
            ("create",),
            ("uid", "etag"),
            fields=(
                required("uid", "Unique contact UUID."),
                required("name", "Contact name."),
                required("email", "Email address."),
            ),
        ),
    )

    def validate(self, record_type, operation, record):
        super().validate(record_type, operation, record)
        try:
            UUID(record["uid"])
        except ValueError as exc:
            raise ConnectorWriteError("Provide a contact UUID.") from exc
        if any(
            ord(c) < 32 or ord(c) == 127 for v in record.values() for c in v
        ) or not re.fullmatch(r"[^\s@]+@[^\s@]+", record["email"]):
            raise ConnectorWriteError(
                "Provide single-line contact fields and a valid email address."
            )

    def write(self, context, *, record_type, operation, record, request_id):
        conn = self._connection(context)
        source = ICloudContactsSource(conn.secrets, conn.config)
        book = source._resolve_addressbook().url
        if urlsplit(book).query or urlsplit(book).fragment:
            raise ConnectorWriteError("Choose an address book URL without a query or fragment.")
        uid = str(UUID(record["uid"]))

        def escape(value):
            return value.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;")

        name = escape(record["name"])
        lines = [
            "BEGIN:VCARD",
            "VERSION:3.0",
            "UID:" + uid,
            "FN:" + name,
            "N:" + name + ";;;;",
            "EMAIL:" + escape(record["email"]),
            "END:VCARD",
            "",
        ]
        with source._client() as client:
            if context.before_write:
                context.before_write()
            response = client.put(
                book.rstrip("/") + "/" + uid + ".vcf",
                headers={"If-None-Match": "*", "Content-Type": "text/vcard; charset=utf-8"},
                content="\r\n".join(lines).encode(),
                follow_redirects=False,
            )
        if response.status_code != 201:
            raise ConnectorWriteError(
                f"CardDAV returned HTTP {response.status_code}.",
                provider_details={
                    "definitely_not_sent": response.status_code in {400, 401, 403, 404, 412}
                },
            )
        return {"uid": uid, "etag": response.headers.get("etag")}


register_writer(CardWriter())
