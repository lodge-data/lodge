/** True while a scheduled task run is queued, running, or being cancelled on a worker. */
export function isActiveTaskStatus(status: string | null | undefined): boolean {
  return status === "queued" || status === "running" || status === "cancelling";
}
