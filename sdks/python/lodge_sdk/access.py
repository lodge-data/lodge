"""Access change sets, the Python twin of the TypeScript ``access`` module.

Read a project's access setup, draft a change for a person to approve, and
check who would see what before asking. A draft changes nothing. A person
approves, rejects or reverts it in Lodge, so this module has no method for
those: an API key cannot make them. After approval, ``who_sees_what`` with the
change's id confirms that live access matches the preview.
"""

from __future__ import annotations

import re
import time
import uuid as _uuid_module
from typing import Any, Literal, Mapping, Optional
from urllib.parse import quote

from lodge_sdk.client import LodgeClient

_UUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I
)
_FINISHED = frozenset({"succeeded", "failed", "cancelled"})
PrincipalKind = Literal["user", "service_account", "guest"]


class AccessRequestError(ValueError):
    """An argument failed validation before any request was sent."""


def _uuid(value: Any, name: str) -> str:
    text = str(value)
    if not _UUID.match(text):
        raise AccessRequestError(f"{name} must be a UUID.")
    return text


def _draft(draft: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(draft, Mapping) or not isinstance(draft.get("operations"), list):
        raise AccessRequestError("A draft needs a title and a list of operations.")
    return dict(draft)


class Access:
    """Access setup, drafted access changes and who sees what, for one project."""

    def __init__(self, client: LodgeClient, project_id: str | _uuid_module.UUID) -> None:
        self._client = client
        self._base = f"/api/admin/access/projects/{_uuid(project_id, 'project_id')}"

    def get_setup(self) -> dict[str, Any]:
        """Dimensions, keys, rules in plain English, roles, members and person links."""
        return self._client.get(f"{self._base}/setup")

    def validate_change(self, draft: Mapping[str, Any]) -> dict[str, Any]:
        """Check a draft exactly as approval would, saving nothing."""
        return self._client.post(f"{self._base}/change-sets/validate", json_body=_draft(draft))

    def draft_change(self, draft: Mapping[str, Any]) -> dict[str, Any]:
        """Save a checked draft and ask a person to approve it."""
        return self._client.post(f"{self._base}/change-sets", json_body=_draft(draft))

    def list_changes(
        self,
        *,
        status: Optional[Literal["pending", "applied", "rejected", "reverted"]] = None,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> dict[str, Any]:
        params = {"status": status, "limit": limit, "offset": offset}
        return self._client.get(
            f"{self._base}/change-sets",
            params={key: value for key, value in params.items() if value is not None},
        )

    def get_change(self, change_id: str) -> dict[str, Any]:
        """One change with its preview: per person before and after, and warnings."""
        return self._client.get(f"{self._base}/change-sets/{_uuid(change_id, 'change_id')}")

    def explain_change_for_person(
        self,
        change_id: str,
        principal_kind: PrincipalKind,
        principal_id: str,
        *,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> dict[str, Any]:
        """After a drafted change, the records one person sees, with reasons."""
        params = {"limit": limit, "offset": offset}
        return self._client.get(
            f"{self._base}/change-sets/{_uuid(change_id, 'change_id')}/people/"
            f"{principal_kind}/{quote(str(principal_id), safe='')}",
            params={key: value for key, value in params.items() if value is not None},
        )

    def explain_change_for_record(self, change_id: str, record_id: str) -> dict[str, Any]:
        """After a drafted change, who sees one record, with reasons."""
        return self._client.get(
            f"{self._base}/change-sets/{_uuid(change_id, 'change_id')}/records/"
            f"{_uuid(record_id, 'record_id')}"
        )

    def start_who_sees_what(
        self,
        *,
        view: Literal["summary", "person", "record"] = "summary",
        change_set_id: Optional[str] = None,
        principal_kind: Optional[PrincipalKind] = None,
        principal_id: Optional[str] = None,
        record_id: Optional[str] = None,
        group: Optional[str] = None,
    ) -> dict[str, Any]:
        """Queue a live read of who can open what. Read it with ``get_who_sees_what``."""
        body: dict[str, Any] = {"view": view}
        if change_set_id is not None:
            body["change_set_id"] = _uuid(change_set_id, "change_set_id")
        if principal_kind is not None:
            body["principal_kind"] = principal_kind
        if principal_id is not None:
            body["principal_id"] = str(principal_id)
        if record_id is not None:
            body["record_id"] = _uuid(record_id, "record_id")
        if group is not None:
            body["group"] = group
        return self._client.post(f"{self._base}/who-sees-what", json_body=body)

    def get_who_sees_what(self, job_id: str) -> dict[str, Any]:
        return self._client.get(f"{self._base}/who-sees-what/{_uuid(job_id, 'job_id')}")

    def who_sees_what(
        self, *, poll_seconds: float = 1.0, timeout_seconds: float = 120.0, **request: Any
    ) -> dict[str, Any]:
        """Start a live who-sees-what read and wait for its result."""
        job_id = self.start_who_sees_what(**request)["job_id"]
        deadline = time.monotonic() + timeout_seconds
        while True:
            job = self.get_who_sees_what(job_id)
            if job.get("status") in _FINISHED:
                return job
            if time.monotonic() >= deadline:
                raise AccessRequestError(
                    f"Who sees what is still running; read job {job_id} later."
                )
            time.sleep(poll_seconds)
