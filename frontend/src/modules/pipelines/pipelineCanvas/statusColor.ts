export function statusColor(status: string | null) {
  switch (status) {
    case "succeeded":
      return "#10b981";
    case "failed":
      return "#ef4444";
    case "running":
      return "#f59e0b";
    case "skipped":
    case "cancelled":
      return "#94a3b8";
    default:
      return "#64748b";
  }
}
