"""Read Asana project tasks, subtasks, stories, workspace users and teams into governed tables.

Each user row carries the teams the person belongs to, with their role on each
team, and the selected boards (projects) they are a member of. Memberships live
on the user row rather than in membership tables because later syncs upsert
rows by key and keep rows missing from the latest read: a removed membership
must disappear when the user row is rewritten.
"""

import asyncio
from collections import deque
from urllib.parse import urlencode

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
from backend.core.connectors.sources.spec import SECRET_MARKER, SetupGuide

TEAM_ACCESS_WARNING = {
    "code": "asana_reconnect_for_teams",
    "message": (
        "Reconnect Asana to see teams and team roles. This login was approved "
        "before Lodge asked to read teams."
    ),
}


def _deleted_tasks_warning(gids: list[str]) -> dict[str, str]:
    count = len(gids)
    tasks = "task was" if count == 1 else "tasks were"
    return {
        "code": "asana_tasks_deleted_during_sync",
        "message": (
            f"{count} Asana {tasks} deleted while Lodge read the board, so Lodge skipped "
            f"{'it' if count == 1 else 'them'}. Task IDs: {', '.join(gids)}."
        ),
    }


def _ref_gid(value: object, what: str) -> str:
    """The numeric gid of an Asana object, or a sync-failing error."""
    gid = value.get("gid") if isinstance(value, dict) else None
    if not isinstance(gid, str) or not gid.isdecimal():
        raise ManufacturingApiError(f"Asana returned an invalid {what} ID")
    return gid


def _team_role(membership: dict) -> str:
    """Asana's team membership flags as one role. Admin outranks guest, guest
    outranks limited access, and anyone else is an ordinary member."""
    if membership.get("is_admin") is True:
        return "admin"
    if membership.get("is_guest") is True:
        return "guest"
    if membership.get("is_limited_access") is True:
        return "limited"
    return "member"


class _TeamAccessDenied(Exception):
    """Asana refused a team read: the login predates the team scopes."""


_UNREADABLE_PROJECT = frozenset({403, 404})


def _access_fix(exc: ManufacturingApiError, project: str) -> str:
    if exc.status == 401:
        return (
            "Asana rejected this token. Create a new one at app.asana.com/0/my-apps "
            "(Create new token), then paste it here."
        )
    if exc.status in _UNREADABLE_PROJECT:
        return (
            f"This token cannot open Asana project {project}. Check the number in the "
            "project's link (the number after /project/) and that the token's owner "
            "is a member of the project."
        )
    return str(exc)


_PROJECT_KIND = "Asana project"
_PROJECT_GONE = (
    "Asana says it does not exist or this account cannot open it. It may have been "
    "deleted or archived, or the account that connected Asana is no longer a member. "
    "Add that account back to the project, or remove the project from this connection."
)


@SourceRegistry.register
class AsanaSource(CollaborationSource):
    connector_type = "asana"
    STREAM_NAME = "tasks"
    USERS_STREAM = "users"
    TEAMS_STREAM = "teams"
    SCOPE_FIELDS = ["project_ids"]
    # Users are read with their email so a task's assignee can be matched to the
    # person's Lodge account; Asana's default user shape carries only a name.
    USER_FIELDS = "gid,name,email"
    TEAM_FIELDS = "name,description,permalink_url"
    TEAM_MEMBERSHIP_FIELDS = "user,is_admin,is_guest,is_limited_access"
    # A project's members come with the project read (projects:read); the
    # nested gid is always returned with each member.
    PROJECT_FIELDS = "name,workspace,members.name"
    # Tasks read at once. Asana allows 1,500 reads a minute and 50 concurrent
    # reads per token; five keeps a full board well inside both, and a 429
    # still waits out its Retry-After.
    TASK_CONCURRENCY = 5
    # How many times one list may start over after Asana refuses an expired
    # page token. A fresh token that is refused again this often is not expiry.
    PAGE_TOKEN_RESTARTS = 3

    def __init__(self, credentials: dict, config: dict):
        super().__init__(credentials, config)
        self.projects = identifiers(config, "project_ids", r"[0-9]+")
        self.api = ReadOnlyApi(
            "https://app.asana.com/api/1.0",
            {"Authorization": "Bearer " + required_text(credentials, "access_token")},
            subtree=True,
        )
        self.stream_names = [self.STREAM_NAME, self.USERS_STREAM, self.TEAMS_STREAM]
        self._users_by_workspace: dict[str, dict[str, dict]] = {}
        self._projects: dict[str, dict] = {}
        self._teams_by_workspace: dict[str, list[dict]] = {}
        self._team_roles_by_workspace: dict[str, dict[str, list[dict]]] = {}
        self._team_access_denied = False
        self._deleted_task_gids: list[str] = []
        self._project_refusal_status = 404
        # Concurrent task reads share the caches above; each fills once.
        self._cache_lock_held: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None

    def bind_runtime(self, *, session_factory, connector) -> None:
        super().bind_runtime(session_factory=session_factory, connector=connector)
        bind_refreshing_bearer(self, self.api, session_factory, connector)

    @classmethod
    def predict_table_names(cls, config: dict) -> list[str]:
        name = cls.spec().display_name
        return [
            f"{name} {cls.STREAM_NAME}",
            f"{name} {cls.USERS_STREAM}",
            f"{name} {cls.TEAMS_STREAM}",
        ]

    def keys(self, name: str) -> list[str]:
        return ["gid"]

    def source_path(self, name: str) -> str:
        paths = {self.USERS_STREAM: "/users", self.TEAMS_STREAM: "/teams"}
        return self.api.endpoint + paths.get(name, "/tasks")

    def check_access(self) -> None:
        for project in self.projects:
            try:
                payload = self.api.get(self.api.endpoint + "/projects/" + project)
            except ManufacturingApiError as exc:
                raise ManufacturingApiError(_access_fix(exc, project), status=exc.status) from exc
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, dict) or data.get("gid") != project:
                raise ManufacturingApiError("Asana did not return the selected project")

    async def pages(self, path: str, *, unpaginated_ok: bool = False, **params):
        """Every row of an Asana list. ``unpaginated_ok`` is for lists Asana
        returns whole, without ``next_page`` (workspace users); every other
        list must carry pagination metadata so a cut-off response fails.

        Asana page tokens expire. A long sync that holds one while it reads the
        tasks already listed gets HTTP 400 "Your pagination token is invalid"
        for the next page. The same list without a token has already answered,
        so the token is the only thing wrong: the list starts over and rows
        already returned are skipped by ``gid``.
        """
        seen: set[str] = set()
        returned: set[str] = set()
        restarts = 0
        for _ in range(100_000):
            try:
                payload = await self.get(
                    self.api.endpoint + path + "?" + urlencode({"limit": 100, **params})
                )
            except ManufacturingApiError as exc:
                if exc.status != 400 or "offset" not in params:
                    raise
                if restarts >= self.PAGE_TOKEN_RESTARTS:
                    raise ManufacturingApiError(
                        "Asana kept refusing this list's page token; sync is incomplete",
                        status=400,
                    ) from exc
                restarts += 1
                params.pop("offset")
                seen.clear()
                continue
            for row in object_rows(payload, "data"):
                gid = row.get("gid")
                if isinstance(gid, str):
                    if gid in returned:
                        continue
                    returned.add(gid)
                yield row
            if "next_page" not in payload:
                if unpaginated_ok:
                    return
                raise ManufacturingApiError("Asana response omitted pagination metadata")
            page = payload["next_page"]
            if page is None:
                return
            if not isinstance(page, dict):
                raise ManufacturingApiError("Asana returned invalid pagination metadata")
            params["offset"] = continuation(page.get("offset"), seen)
        raise ManufacturingApiError("Asana exceeded the page limit; sync is incomplete")

    def _cache_lock(self) -> asyncio.Lock:
        """A lock on the running loop; a source may read streams on separate loops."""
        loop = asyncio.get_running_loop()
        if self._cache_lock_held is None or self._cache_lock_held[0] is not loop:
            self._cache_lock_held = (loop, asyncio.Lock())
        return self._cache_lock_held[1]

    async def _project(self, project: str) -> dict:
        if project in self._projects:
            return self._projects[project]
        async with self._cache_lock():
            return await self._fill_project(project)

    async def _fill_project(self, project: str) -> dict:
        if project not in self._projects:
            payload = await self.get(
                self.api.endpoint
                + "/projects/"
                + project
                + "?"
                + urlencode({"opt_fields": self.PROJECT_FIELDS})
            )
            data = payload.get("data")
            if not isinstance(data, dict):
                raise ManufacturingApiError("Asana did not return the project")
            self._projects[project] = data
        return self._projects[project]

    async def _workspace(self, project: str) -> str:
        return _ref_gid((await self._project(project)).get("workspace"), "workspace")

    async def _readable_projects(self) -> list[str]:
        """The selected projects Asana still opens, in config order.

        A project that was deleted, archived or unshared is skipped and
        recorded, so the others keep syncing. Every one missing still fails.
        """
        readable: list[str] = []
        for project in self.projects:
            if project in self.skipped_items:
                continue
            try:
                await self._project(project)
            except ManufacturingApiError as exc:
                if exc.status not in _UNREADABLE_PROJECT:
                    raise
                self._skip_project(project, exc.status)
                continue
            readable.append(project)
        self._fail_if_no_project_read()
        return readable

    def _skip_project(self, project: str, status: int) -> None:
        self.skipped_items.add(_PROJECT_KIND, project, _PROJECT_GONE)
        self._project_refusal_status = status

    def _fail_if_no_project_read(self) -> None:
        """Fail as Asana's refusal would when no selected project could be read."""
        self.skipped_items.fail_if_all_skipped(
            self.projects,
            lambda summary: ManufacturingApiError(summary, status=self._project_refusal_status),
        )

    async def _boards_by_user(self) -> dict[str, list[dict]]:
        """The selected projects each person is a member of, in config order."""
        boards: dict[str, list[dict]] = {}
        for project in await self._readable_projects():
            data = await self._project(project)
            members = data.get("members")
            if not isinstance(members, list):
                raise ManufacturingApiError("Asana did not return the project's members")
            board = {"gid": project, "name": data.get("name")}
            for member in members:
                boards.setdefault(_ref_gid(member, "user"), []).append(board)
        return boards

    async def _get_team_data(self, path: str, **params) -> list[dict]:
        try:
            return [row async for row in self.pages(path, **params)]
        except ManufacturingApiError as exc:
            if exc.status in {401, 403}:
                raise _TeamAccessDenied from exc
            raise

    async def _load_teams(self, workspace: str) -> None:
        """Every team in the workspace and each member's role on it, read
        once per workspace: the team list, then each team's memberships."""
        payload = await self.get(
            self.api.endpoint + "/workspaces/" + workspace + "?opt_fields=is_organization"
        )
        data = payload.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("is_organization"), bool):
            raise ManufacturingApiError("Asana did not say whether the workspace has teams")
        teams: list[dict] = []
        roles: dict[str, list[dict]] = {}
        # Only organizations have teams; a plain workspace has none to read.
        if data["is_organization"]:
            for team in await self._get_team_data(
                "/workspaces/" + workspace + "/teams", opt_fields=self.TEAM_FIELDS
            ):
                team_gid = _ref_gid(team, "team")
                teams.append(team)
                for membership in await self._get_team_data(
                    "/teams/" + team_gid + "/team_memberships",
                    opt_fields=self.TEAM_MEMBERSHIP_FIELDS,
                ):
                    roles.setdefault(_ref_gid(membership.get("user"), "user"), []).append(
                        {"gid": team_gid, "name": team.get("name"), "role": _team_role(membership)}
                    )
        self._teams_by_workspace[workspace] = teams
        self._team_roles_by_workspace[workspace] = roles

    async def _team_roles(self, workspace: str) -> dict[str, list[dict]]:
        """Each person's teams and roles; empty for every person when this
        login cannot read teams, so the sync goes on and asks for a reconnect."""
        if self._team_access_denied:
            return {}
        if workspace not in self._team_roles_by_workspace:
            try:
                await self._load_teams(workspace)
            except _TeamAccessDenied:
                self._team_access_denied = True
                self.sync_warnings.append(dict(TEAM_ACCESS_WARNING))
                return {}
        return self._team_roles_by_workspace[workspace]

    async def _workspaces(self) -> list[str]:
        workspaces: list[str] = []
        for project in await self._readable_projects():
            workspace = await self._workspace(project)
            if workspace not in workspaces:
                workspaces.append(workspace)
        return workspaces

    async def _workspace_users(self, workspace: str) -> dict[str, dict]:
        if workspace in self._users_by_workspace:
            return self._users_by_workspace[workspace]
        async with self._cache_lock():
            return await self._fill_workspace_users(workspace)

    async def _fill_workspace_users(self, workspace: str) -> dict[str, dict]:
        if workspace not in self._users_by_workspace:
            users: dict[str, dict] = {}
            # Asana returns a workspace's whole user list at once, with no
            # next_page, even when a limit is passed.
            async for user in self.pages(
                "/workspaces/" + workspace + "/users",
                unpaginated_ok=True,
                opt_fields=self.USER_FIELDS,
            ):
                users[_ref_gid(user, "user")] = user
            self._users_by_workspace[workspace] = users
        return self._users_by_workspace[workspace]

    async def _assignee_email(self, project: str, task: dict) -> str | None:
        assignee = task.get("assignee")
        gid = assignee.get("gid") if isinstance(assignee, dict) else None
        if not gid:
            return None
        user = (await self._workspace_users(await self._workspace(project))).get(gid)
        email = user.get("email") if user else None
        return email if isinstance(email, str) and email else None

    async def records(self, name: str):
        if name == self.USERS_STREAM:
            async for user in self._user_records():
                yield user
            return
        if name == self.TEAMS_STREAM:
            async for team in self._team_records():
                yield team
            return
        seen: set[str] = set()
        for project in self.projects:
            if project in self.skipped_items:
                continue
            async for record in self._project_tasks(project, seen):
                yield record
        self._fail_if_no_project_read()
        if self._deleted_task_gids:
            self.sync_warnings.append(_deleted_tasks_warning(self._deleted_task_gids))

    async def _project_tasks(self, project: str, seen: set[str]):
        """Every task and subtask of one board, TASK_CONCURRENCY reads in flight.

        Each task costs three sequential requests (detail, stories, subtasks),
        so reading them one at a time made a 6,000 task board take hours. A new
        read starts as soon as any finishes, and subtasks join the queue.
        """
        # Including completed tasks is essential when rereading prior records.
        listing = aiter(
            self.pages("/projects/" + project + "/tasks", completed_since="1970-01-01T00:00:00Z")
        )
        listed = False
        pending: deque[dict] = deque()
        in_flight: set[asyncio.Task] = set()
        try:
            while True:
                while len(in_flight) < self.TASK_CONCURRENCY:
                    if not pending and not listed:
                        try:
                            pending.append(await anext(listing))
                        except StopAsyncIteration:
                            listed = True
                        except ManufacturingApiError as exc:
                            if exc.status not in _UNREADABLE_PROJECT:
                                raise
                            # Unshared between the project read and its task
                            # list: skip the rest of this board.
                            self._skip_project(project, exc.status)
                            return
                        continue
                    if not pending:
                        break
                    gid = pending.popleft().get("gid")
                    if not isinstance(gid, str) or not gid.isdecimal():
                        raise ManufacturingApiError("Asana returned an invalid task ID")
                    if gid not in seen:
                        seen.add(gid)
                        in_flight.add(asyncio.create_task(self._task(project, gid)))
                if not in_flight:
                    return
                done, in_flight = await asyncio.wait(in_flight, return_when=asyncio.FIRST_COMPLETED)
                for read in done:
                    result = read.result()
                    if result is None:
                        continue
                    record, subtasks = result
                    yield record
                    pending.extend(subtasks)
        finally:
            # Stop the other reads; the first error is raised as it is, so a
            # rate limit or cancellation keeps its own handling.
            for read in in_flight:
                read.cancel()
            await asyncio.gather(*in_flight, return_exceptions=True)
            await listing.aclose()

    async def _task(self, project: str, gid: str) -> tuple[dict, list[dict]] | None:
        """One listed task with its stories and subtasks, or None when it is gone.

        On a large board a task's reads follow its listing by minutes. Asana
        answers 404 for a task deleted in between. That task no longer exists,
        so it is skipped and reported in the sync's warnings instead of failing
        the sync for every other task. A 404 from a later read (stories,
        subtasks) counts only once the task itself also answers 404.
        """
        try:
            return await self._task_reads(project, gid)
        except ManufacturingApiError as exc:
            if exc.status != 404 or not await self._task_is_gone(gid):
                raise
            self._deleted_task_gids.append(gid)
            return None

    async def _task_is_gone(self, gid: str) -> bool:
        try:
            await self.get(self.api.endpoint + "/tasks/" + gid)
        except ManufacturingApiError as exc:
            if exc.status == 404:
                return True
            raise
        return False

    async def _task_reads(self, project: str, gid: str) -> tuple[dict, list[dict]]:
        payload = await self.get(self.api.endpoint + "/tasks/" + gid)
        detail = payload.get("data")
        if not isinstance(detail, dict) or detail.get("gid") != gid:
            raise ManufacturingApiError("Asana task detail did not match the requested ID")
        stories = [
            row
            async for row in self.pages(
                "/tasks/" + gid + "/stories",
                opt_fields="gid,text,html_text,created_at,created_by,resource_subtype,type",
            )
        ]
        record = with_context(
            detail,
            _lodge_stories=stories,
            _lodge_assignee_email=await self._assignee_email(project, detail),
        )
        return record, [row async for row in self.pages("/tasks/" + gid + "/subtasks")]

    async def _user_records(self):
        seen: set[str] = set()
        workspaces = await self._workspaces()
        boards = await self._boards_by_user()
        for workspace in workspaces:
            roles = await self._team_roles(workspace)
            for gid, user in (await self._workspace_users(workspace)).items():
                if gid not in seen:
                    seen.add(gid)
                    teams = roles.get(gid, [])
                    user_boards = boards.get(gid, [])
                    yield with_context(
                        user,
                        _lodge_workspace_gid=workspace,
                        teams=teams,
                        team_gids=[team["gid"] for team in teams],
                        boards=[board["name"] for board in user_boards],
                        board_gids=[board["gid"] for board in user_boards],
                    )

    async def _team_records(self):
        for workspace in await self._workspaces():
            await self._team_roles(workspace)
            if self._team_access_denied:
                return
            for team in self._teams_by_workspace[workspace]:
                yield with_context(team, _lodge_workspace_gid=workspace)

    @classmethod
    def spec(cls):
        return collaboration_spec(
            cls.connector_type,
            "Asana",
            "https://developers.asana.com/docs/personal-access-token",
            {
                "project_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Project IDs",
                    "description": (
                        "The number after /project/ in each project's link, such as "
                        "1204567890123456 in app.asana.com/1/1199887766554433/project/"
                        "1204567890123456/list. In older links it is the number after /0/. "
                        "Press Enter after each one."
                    ),
                }
            },
            ["project_ids"],
            credentials={
                "type": "object",
                "required": ["access_token"],
                "properties": {
                    "access_token": {
                        "type": "string",
                        "format": "password",
                        SECRET_MARKER: True,
                        "title": "Personal access token",
                        "description": (
                            "Create one at app.asana.com/0/my-apps with Create new token. "
                            "It looks like 2/1204567890123456/1209876543210987:abc123... "
                            "Lodge reads and writes tasks as the person who created it."
                        ),
                    }
                },
            },
            setup_guide=SetupGuide(
                console_url="https://app.asana.com/0/my-apps",
                console_label="Open the Asana developer console",
                steps=[
                    "Select Create new token. Name it (for example Lodge), accept the terms, "
                    "and select Create token.",
                    "Copy the token into Personal access token. Lodge reads and writes tasks "
                    "as you, so use an account that is a member of every project Lodge "
                    "should use.",
                    "Open each Asana project. Copy the number after /project/ in the address "
                    "(app.asana.com/1/<workspace>/project/<project ID>/...), or after /0/ in "
                    "an older link, into Project IDs, pressing Enter after each one.",
                    "Select Test connection. Lodge says which project the token cannot open "
                    "and how to fix it.",
                ],
            ),
            oauth=True,
        )
