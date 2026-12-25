"""Create a GitHub issue, Jira issue, or Notion child page under a reviewed parent."""

import re
from urllib.parse import quote
from uuid import UUID

from backend.core.connectors.oauth.flow import access_token_from_credentials
from backend.core.connectors.oauth.providers import ONEDRIVE_OAUTH
from backend.core.connectors.sources.jira import JiraSource
from backend.core.connectors.sources.notion import _NOTION_VERSION
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.connection import write_connection
from backend.core.connectors.writers.http import provider_error
from backend.core.connectors.writers.tenant_http import tenant_request


def required(name, description):
    return WriteField(name, description, required_for=("create",))


class ReviewedCreate:
    requires_dispatch_fence = True

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        return request_key

    def _connection(self, context):
        kind = self.record_types[0]
        action = f"{self.connector_type}.{kind.name}.{kind.operations[0]}"
        return write_connection(context, self.connector_type, action)

    def account_identity(self, context):
        self._connection(context)
        return f"{self.connector_type}:{context.connector_id}"

    def validate(self, record_type, operation, record):
        fields = self.record_types[0].fields
        if set(record) - {f.name for f in fields} or any(
            not isinstance(record.get(f.name), str) or not record[f.name].strip()
            for f in fields
            if f.required_for
        ):
            raise ConnectorWriteError("Supply the required fields for this connected-app action.")

    def write(self, context, *, record_type, operation, record, request_id):
        conn = self._connection(context)
        url, headers, body = self.request(conn, record)
        reply = tenant_request(
            self.connector_type,
            "POST",
            url,
            headers=headers,
            json_body=body,
            before_send=context.before_write,
        )
        if (
            reply.status_code not in (200, 201)
            or not isinstance(reply.payload, dict)
            or not reply.payload.get("id")
        ):
            raise provider_error(
                self.connector_type,
                reply,
                "The provider did not confirm record creation.",
                references={
                    "definitely_not_sent": reply.status_code in {400, 401, 403, 404, 422, 429}
                },
            )
        return {
            k: reply.payload[k] for k in self.record_types[0].output_fields if k in reply.payload
        }


class GitHubWriter(ReviewedCreate):
    connector_type = "github"
    record_types = (
        WriteRecordType(
            "Issue",
            ("create",),
            ("id", "number", "html_url"),
            fields=(
                required("repository", "Selected owner/repository."),
                required("title", "Issue title."),
                WriteField("body", "Issue body."),
            ),
        ),
    )

    def request(self, conn, record):
        repo = record["repository"]
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9._-]+", repo)
            or repo.split("/")[1] in {".", ".."}
            or repo.lower() not in {v.lower() for v in conn.config.get("repos", [])}
        ):
            raise ConnectorWriteError("Choose a repository selected on this GitHub connection.")
        token = conn.secrets.get("personal_access_token")
        if not token:
            raise ConnectorWriteError("Reconnect the GitHub account.")
        return (
            f"https://api.github.com/repos/{repo}/issues",
            {"Authorization": "Bearer " + token},
            {k: record[k] for k in ("title", "body") if k in record},
        )


class JiraWriter(ReviewedCreate):
    connector_type = "jira"
    record_types = (
        WriteRecordType(
            "Issue",
            ("create",),
            ("id", "key", "self"),
            fields=(
                required("project", "Selected Jira project key."),
                required("issue_type", "Issue type ID."),
                required("summary", "Issue summary."),
                WriteField(
                    "fields",
                    "Additional Jira fields, including required custom fields.",
                    kind="mapping",
                ),
            ),
            oauth_scopes=("write:jira-work",),
            reconnect_reason="Sign in again to create Jira issues.",
        ),
    )

    def request(self, conn, record):
        src = JiraSource(conn.secrets, conn.config)
        project = record["project"]
        extra = record.get("fields", {})
        if (
            project not in src.projects
            or not isinstance(extra, dict)
            or set(extra) & {"project", "issuetype", "summary", "parent"}
        ):
            raise ConnectorWriteError(
                "Choose a selected Jira project and editable additional fields."
            )
        fields = {
            **extra,
            "project": {"key": project},
            "issuetype": {"id": record["issue_type"]},
            "summary": record["summary"],
        }
        return src.api.endpoint + "/issue", src.api.headers, {"fields": fields}


class NotionWriter(ReviewedCreate):
    connector_type = "notion"
    record_types = (
        WriteRecordType(
            "Page",
            ("create",),
            ("id", "url"),
            fields=(
                required("parent", "Parent page ID shared with the integration."),
                required("title", "Page title."),
            ),
        ),
    )

    def request(self, conn, record):
        try:
            parent = str(UUID(record["parent"]))
        except ValueError as exc:
            raise ConnectorWriteError("Provide a valid Notion parent page ID.") from exc
        token = conn.secrets.get("access_token")
        if not token:
            raise ConnectorWriteError("Reconnect the Notion account.")
        return (
            "https://api.notion.com/v1/pages",
            {"Authorization": "Bearer " + token, "Notion-Version": _NOTION_VERSION},
            {
                "parent": {"page_id": parent},
                "properties": {
                    "title": {
                        "type": "title",
                        "title": [{"type": "text", "text": {"content": record["title"]}}],
                    }
                },
            },
        )


class DriveFolderWriter(ReviewedCreate):
    connector_type = "onedrive"
    record_types = (
        WriteRecordType(
            "Folder",
            ("create",),
            ("id", "name", "webUrl"),
            fields=(required("name", "Folder name under the selected drive folder."),),
            oauth_scopes=("Files.ReadWrite",),
            reconnect_reason="Sign in again to create OneDrive or SharePoint folders.",
        ),
    )

    def request(self, conn, record):
        name = record["name"]
        if name in {".", ".."} or any(c in '/\\:*?"<>|' or ord(c) < 32 for c in name):
            raise ConnectorWriteError("Provide a single valid folder name.")
        drive = conn.config.get("drive_id")
        base = "/drives/" + quote(drive, safe="") if drive else "/me/drive"
        folder = conn.config.get("folder_id")
        for item in (drive, folder):
            if item in {".", ".."}:
                raise ConnectorWriteError("Invalid drive or folder ID.")
        parent = "/items/" + quote(folder, safe="") if folder else "/root"
        token = conn.secrets.get("access_token")
        if not conn.account_linked:
            token = access_token_from_credentials(ONEDRIVE_OAUTH, conn.secrets)
        if not token:
            raise ConnectorWriteError("Reconnect the Microsoft account.")
        return (
            "https://graph.microsoft.com/v1.0" + base + parent + "/children",
            {"Authorization": "Bearer " + token},
            {"name": name, "folder": {}, "@microsoft.graph.conflictBehavior": "fail"},
        )


for _writer in (GitHubWriter(), JiraWriter(), NotionWriter(), DriveFolderWriter()):
    register_writer(_writer)
