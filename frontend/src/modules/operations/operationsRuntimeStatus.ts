export type RuntimeStatusTone =
  "muted" | "info" | "success" | "warn" | "danger";

export function statusTone(value: string | null): RuntimeStatusTone {
  const status = value?.toLowerCase() ?? "";
  if (
    ["covered", "succeeded", "completed", "healthy", "available"].includes(
      status,
    )
  ) {
    return "success";
  }
  if (
    ["stopped", "uncovered", "failed", "cancelled", "blocked"].includes(status)
  ) {
    return "danger";
  }
  if (
    [
      "at_risk",
      "pending_approval",
      "pending_output_review",
      "draft",
      "warning",
    ].includes(status)
  ) {
    return "warn";
  }
  if (
    ["in_transit", "approved", "executing", "running", "active"].includes(
      status,
    )
  ) {
    return "info";
  }
  return "muted";
}
