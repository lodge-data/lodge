"""Read Jira Cloud issues and complete comment threads into a governed table."""

import base64
import re
from urllib.parse import quote, urlencode

from backend.core.connectors.oauth.providers import PROVIDER_SIGN_IN_CREDENTIAL_KEY
from backend.core.connectors.sources.collaboration_api import (
    CollaborationSource,
    bind_refreshing_bearer,
    collaboration_spec,
    continuation,
    identifiers,
    object_rows,
    required_text,
    with_context,
)
from backend.core.connectors.sources.manufacturing_api import ManufacturingApiError, ReadOnlyApi
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER


def cloud_id_for(credentials: dict, site: str) -> str:
    """The cloud ID of the chosen site, from the sites the sign-in can reach."""
    from backend.core.connectors.oauth.jira_callback import CLOUD_ID_RE, SITES_CREDENTIAL_KEY

    for item in credentials.get(SITES_CREDENTIAL_KEY) or []:
        if isinstance(item, dict) and item.get("url") == site:
            cloud_id = str(item.get("cloud_id") or "")
            if CLOUD_ID_RE.fullmatch(cloud_id):
                return cloud_id
    raise ValueError(
        "This Atlassian login can't reach the chosen Jira site. Reconnect or pick another site."
    )


_PROJECT_KIND = "Jira project"
#: Jira answers 404 for a project that is gone and 403 for one this account
#: can no longer browse; both refuse that project only.
_UNREADABLE_PROJECT = frozenset({403, 404})
_PROJECT_GONE = (
    "Jira says it does not exist or this account cannot browse it. It may have been "
    "deleted or archived, or the account lost access. Give the account access again, "
    "or remove the project from this connection."
)


def _renamed(project: str, payload: object) -> str | None:
    """Why Jira's answer for ``project`` is not that project, or None when it is."""
    key = payload.get("key") if isinstance(payload, dict) else None
    if key == project:
        return None
    if isinstance(key, str) and key:
        return (
            f"Jira now calls this project {key}. Replace {project} with {key} in this "
            "connection's project keys."
        )
    return "Jira did not return this project."


@SourceRegistry.register
class JiraSource(CollaborationSource):
    connector_type = "jira"
    STREAM_NAME = "issues"
    SCOPE_FIELDS = ["site_url", "project_keys"]

    def __init__(self, credentials: dict, config: dict):
        super().__init__(credentials, config)
        site = required_text(config, "site_url").rstrip("/")
        if not re.fullmatch(r"https://[a-zA-Z0-9][a-zA-Z0-9-]*\.atlassian\.net", site):
            raise ValueError("site_url must be an HTTPS Jira Cloud *.atlassian.net origin")
        self.projects = identifiers(config, "project_keys", r"[A-Z][A-Z0-9_]*")
        if credentials.get(PROVIDER_SIGN_IN_CREDENTIAL_KEY) is True:
            # An Atlassian sign-in reaches the site through api.atlassian.com
            # by its cloud ID, with a bearer token renewed while syncing.
            cloud_id = cloud_id_for(credentials, site)
            self.api = ReadOnlyApi(
                f"https://api.atlassian.com/ex/jira/{cloud_id}/rest/api/3",
                {"Authorization": "Bearer " + required_text(credentials, "access_token")},
                subtree=True,
            )
        else:
            email = required_text(credentials, "email")
            if ":" in email:
                raise ValueError("email cannot contain a colon")
            token = required_text(credentials, "api_token")
            auth = base64.b64encode(f"{email}:{token}".encode()).decode()
            self.api = ReadOnlyApi(
                site + "/rest/api/3", {"Authorization": "Basic " + auth}, subtree=True
            )
        self.stream_names = [self.STREAM_NAME]

    def bind_runtime(self, *, session_factory, connector) -> None:
        super().bind_runtime(session_factory=session_factory, connector=connector)
        if self.credentials.get(PROVIDER_SIGN_IN_CREDENTIAL_KEY) is True:
            bind_refreshing_bearer(self, self.api, session_factory, connector)

    def source_path(self, name: str) -> str:
        return self.api.endpoint + "/search/jql"

    def search_url(self, projects: list[str], token: str | None = None) -> str:
        project_keys = ",".join(f'"{key}"' for key in projects)
        params = {
            "jql": f"project IN ({project_keys}) ORDER BY id ASC",
            "fields": "*all",
            "maxResults": "100",
        }
        if token:
            params["nextPageToken"] = token
        return self.source_path(self.connector_type) + "?" + urlencode(params)

    def check_access(self) -> None:
        self.api.get(self.api.endpoint + "/myself")
        # A valid token alone does not prove access to every selected project.
        for project in self.projects:
            try:
                payload = self.api.get(self.api.endpoint + "/project/" + quote(project, safe=""))
            except ManufacturingApiError as exc:
                if exc.status not in _UNREADABLE_PROJECT:
                    raise
                raise ManufacturingApiError(
                    f"Jira project {project}: {_PROJECT_GONE}", status=exc.status
                ) from exc
            problem = _renamed(project, payload)
            if problem:
                raise ManufacturingApiError(f"Jira project {project}: {problem}")

    async def comments(self, issue_id: str) -> list[dict]:
        rows, start = [], 0
        for _ in range(100_000):
            payload = await self.get(
                self.api.endpoint
                + "/issue/"
                + issue_id
                + "/comment?"
                + urlencode({"startAt": start, "maxResults": 100})
            )
            page = object_rows(payload, "comments")
            total = payload.get("total")
            if type(total) is not int or total < 0 or payload.get("startAt") != start:
                raise ManufacturingApiError("Jira returned invalid comment pagination")
            rows.extend(page)
            start += len(page)
            if start >= total:
                return rows
            if not page:
                raise ManufacturingApiError("Jira comments ended before the reported total")
        raise ManufacturingApiError("Jira exceeded the comment page limit; sync is incomplete")

    async def readable_projects(self) -> list[str]:
        """The selected project keys Jira still opens, in config order.

        A project that was deleted, archived, renamed or unshared is skipped and
        recorded, so the others keep syncing. Every one missing still fails.
        """
        readable: list[str] = []
        refusal_status = 404
        for project in self.projects:
            try:
                detail = await self.get(self.api.endpoint + "/project/" + quote(project, safe=""))
            except ManufacturingApiError as exc:
                if exc.status not in _UNREADABLE_PROJECT:
                    raise
                self.skipped_items.add(_PROJECT_KIND, project, _PROJECT_GONE)
                refusal_status = exc.status
                continue
            problem = _renamed(project, detail)
            if problem:
                self.skipped_items.add(_PROJECT_KIND, project, problem)
                continue
            readable.append(project)
        if not readable:
            raise ManufacturingApiError(self.skipped_items.summary(), status=refusal_status)
        return readable

    async def records(self, name: str):
        projects = await self.readable_projects()
        token = None
        seen_tokens: set[str] = set()
        seen_ids: set[str] = set()
        for _ in range(100_000):
            payload = await self.get(self.search_url(projects, token))
            for issue in object_rows(payload, "issues"):
                issue_id = issue.get("id")
                if (
                    not isinstance(issue_id, str)
                    or not issue_id.isdecimal()
                    or issue_id in seen_ids
                ):
                    raise ManufacturingApiError("Jira returned an invalid or repeated issue ID")
                seen_ids.add(issue_id)
                fields = issue.get("fields")
                issue_project = fields.get("project") if isinstance(fields, dict) else None
                if not isinstance(issue_project, dict) or issue_project.get("key") not in projects:
                    raise ManufacturingApiError(
                        "Jira returned an issue outside the selected projects"
                    )
                yield with_context(issue, _lodge_comments=await self.comments(issue_id))
            if payload.get("isLast") is True:
                return
            token = continuation(payload.get("nextPageToken"), seen_tokens)
        raise ManufacturingApiError("Jira exceeded the page limit; sync is incomplete")

    @classmethod
    def spec(cls):
        return collaboration_spec(
            cls.connector_type,
            "Jira Cloud",
            "https://developer.atlassian.com/cloud/jira/platform/basic-auth-for-rest-apis/",
            {
                "site_url": {"type": "string", "format": "uri", "title": "Jira Cloud site"},
                "project_keys": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Project keys",
                },
            },
            ["site_url", "project_keys"],
            {
                "type": "object",
                "required": ["email", "api_token"],
                "properties": {
                    "email": {
                        "type": "string",
                        "format": "email",
                        "title": "Atlassian account email",
                    },
                    "api_token": {
                        "type": "string",
                        "format": "password",
                        SECRET_MARKER: True,
                        "title": "Unscoped Atlassian API token",
                    },
                },
            },
            oauth=True,
        )
