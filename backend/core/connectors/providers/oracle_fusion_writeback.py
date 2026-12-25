"""Create a Fusion requisition header through its explicitly granted action."""

from backend.core.connectors.sources.oracle_fusion import requisitions_url
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.connection import write_connection
from backend.core.connectors.writers.http import provider_error
from backend.core.connectors.writers.tenant_http import tenant_request


class OracleFusionWriter:
    connector_type = "oracle_fusion"
    requires_dispatch_fence = True
    record_types = (
        WriteRecordType(
            "RequisitionHeader",
            ("create",),
            ("RequisitionHeaderId", "Requisition"),
            label="Purchase requisition header",
            fields=(
                WriteField(
                    "RequisitioningBUId",
                    "Business unit ID.",
                    required_for=("create",),
                    label="Business unit ID",
                ),
                WriteField(
                    "PreparerId",
                    "Person ID of the requisition preparer.",
                    required_for=("create",),
                    label="Preparer ID",
                ),
                WriteField("Description", "Description of the requested purchase."),
                WriteField("Justification", "Business justification."),
            ),
        ),
    )

    def _body(self, record):
        if set(record) - {"RequisitioningBUId", "PreparerId", "Description", "Justification"}:
            raise ConnectorWriteError("Unsupported purchase requisition header field.")
        body = dict(record)
        for name in ("RequisitioningBUId", "PreparerId"):
            value = str(body.get(name, ""))
            if (
                not value.isascii()
                or not value.isdecimal()
                or len(value) > 19
                or not 0 < int(value) < 2**63
            ):
                raise ConnectorWriteError(f"{name} must be a positive Oracle ID.")
            body[name] = int(value)
        if any(not isinstance(body[k], str) for k in ("Description", "Justification") if k in body):
            raise ConnectorWriteError("Description and justification must be text.")
        return body

    def validate(self, record_type, operation, record):
        self._body(record)

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        return request_key

    def account_identity(self, context):
        connection = write_connection(
            context, self.connector_type, "oracle_fusion.RequisitionHeader.create"
        )
        return requisitions_url(connection.config)

    def write(self, context, *, record_type, operation, record, request_id):
        connection = write_connection(
            context, self.connector_type, "oracle_fusion.RequisitionHeader.create"
        )
        token = connection.secrets.get("access_token")
        if not isinstance(token, str) or not token:
            raise ConnectorWriteError(
                "Replace the Oracle Fusion access token.",
                provider_details={"definitely_not_sent": True},
            )
        response = tenant_request(
            "Oracle Fusion",
            "POST",
            requisitions_url(connection.config),
            token=token,
            json_body=self._body(record),
            before_send=context.before_write,
        )
        if (
            response.status_code != 201
            or not isinstance(response.payload, dict)
            or type(response.payload.get("RequisitionHeaderId")) is not int
        ):
            raise provider_error(
                "Oracle Fusion",
                response,
                "Oracle did not confirm requisition creation.",
                references={
                    "definitely_not_sent": response.status_code in {400, 401, 403, 404, 422, 429}
                },
            )
        return response.payload


register_writer(OracleFusionWriter())
