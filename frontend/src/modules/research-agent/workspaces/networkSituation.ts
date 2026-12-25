export type NetworkSituationStatus = "active" | "monitoring" | "resolved";
export type NetworkSituationSeverity = "routine" | "elevated" | "critical";

export interface NetworkSituation {
  title: string;
  question: string;
  summary: string;
  next_action: string;
  status: NetworkSituationStatus;
  severity: NetworkSituationSeverity;
}

const TITLE_MAX = 512;

export function normaliseNetworkSituation(value: unknown): NetworkSituation | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const raw = value as Record<string, unknown>;
  const title = typeof raw.title === "string" ? raw.title.slice(0, TITLE_MAX).trim() : "";
  if (!title) return null;
  const status: NetworkSituationStatus =
    raw.status === "monitoring" || raw.status === "resolved" ? raw.status : "active";
  const severity: NetworkSituationSeverity =
    raw.severity === "elevated" || raw.severity === "critical" ? raw.severity : "routine";
  const text = (key: string, max: number) =>
    typeof raw[key] === "string" ? raw[key].slice(0, max) : "";
  return {
    title,
    question: text("question", 2_000),
    summary: text("summary", 8_000),
    next_action: text("next_action", 2_000),
    status,
    severity,
  };
}
