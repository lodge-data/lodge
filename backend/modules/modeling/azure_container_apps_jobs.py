"""Start, read, and stop executions of a manually triggered Azure Container Apps Job.

Lodge starts one execution of a configured runner Job for a self-hosted model
run that waits for a GPU runner (``backend/workers/model_run_cloud_runner.py``).
Only the ARM control plane is called; the execution itself talks to Lodge
through the ordinary runner protocol.
"""

from __future__ import annotations

import functools
import re
from urllib.parse import quote

from backend.config.modeling import ACA_JOB_NAME_PATTERN
from backend.modules.modeling.azure_container_apps_arm import (
    AzureArmClient,
    AzureArmScope,
    AzureContainerAppsConfigurationError,
    AzureContainerAppsRequestError,
    json_object,
)

#: Execution names Azure gives a Job's executions: the Job name and a suffix.
_EXECUTION_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def _job_path(job_name: str, suffix: str = "") -> str:
    if not ACA_JOB_NAME_PATTERN.fullmatch(job_name):
        raise AzureContainerAppsConfigurationError("Invalid Azure Container Apps Job name")
    return f"jobs/{job_name}{suffix}"


class AzureContainerAppsJobsClient(AzureArmClient):
    """Synchronous ARM client for runner Job executions, used only by lifecycle workers."""

    def start_execution(self, job_name: str) -> str:
        """Start one execution of the Job's own template and return its name."""

        response = self._send(
            "POST", self.scope.url(_job_path(job_name, "/start")), operation="start job"
        )
        name = json_object(response, "start job").get("name")
        if not isinstance(name, str) or not _EXECUTION_NAME.fullmatch(name):
            raise AzureContainerAppsRequestError(
                "start job",
                response.status_code,
                "response did not name the started execution",
            )
        return name

    def get_execution_status(self, job_name: str, execution_name: str) -> str:
        """The execution's status, such as Running, Succeeded, Failed, or Stopped."""

        path = _job_path(job_name, f"/executions/{quote(execution_name, safe='')}")
        response = self._send("GET", self.scope.url(path), operation="get job execution")
        properties = json_object(response, "get job execution").get("properties")
        status = properties.get("status") if isinstance(properties, dict) else None
        if not isinstance(status, str) or not status:
            raise AzureContainerAppsRequestError(
                "get job execution",
                response.status_code,
                "response carried no execution status",
            )
        return status

    def stop_execution(self, job_name: str, execution_name: str) -> None:
        path = _job_path(job_name, f"/executions/{quote(execution_name, safe='')}/stop")
        self._send("POST", self.scope.url(path), operation="stop job execution")


@functools.cache
def shared_jobs_client(
    subscription_id: str, resource_group: str, api_version: str
) -> AzureContainerAppsJobsClient:
    """One client per process and scope, so the HTTP pool and Azure token cache are reused."""

    return AzureContainerAppsJobsClient(AzureArmScope(subscription_id, resource_group, api_version))


__all__ = ["AzureContainerAppsJobsClient", "shared_jobs_client"]
