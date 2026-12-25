import type { ModelAsset } from "./api";
import { isManagedModel } from "./modelRole";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type ModelStudioTab =
  | "cards"
  | "overview"
  | "develop"
  | "code"
  | "runs"
  | "tracking"
  | "datasets"
  | "evaluate"
  | "registry"
  | "runtimes"
  | "deploy"
  | "observability";

/** The tab a model opens on: its card is what a reader needs first. */
export const DEFAULT_MODEL_STUDIO_TAB: ModelStudioTab = "cards";

export const MODEL_STUDIO_TABS: Array<{ id: ModelStudioTab; label: LocalizedText }> = [
  { id: "cards", label: defineText("Model card") },
  { id: "overview", label: defineText("Overview") },
  { id: "develop", label: defineText("Build") },
  { id: "code", label: defineText("Code") },
  { id: "runs", label: defineText("Runs") },
  { id: "tracking", label: defineText("Tracking") },
  { id: "datasets", label: defineText("Datasets") },
  { id: "evaluate", label: defineText("Evaluate") },
  { id: "registry", label: defineText("Versions") },
  { id: "runtimes", label: defineText("Runtimes") },
  { id: "deploy", label: defineText("Deployments") },
  { id: "observability", label: defineText("Monitor") },
];

/** A saved or linked tab id, or null when the value names no tab. */
export function parseModelStudioTab(value: unknown): ModelStudioTab | null {
  return MODEL_STUDIO_TABS.find((item) => item.id === value)?.id ?? null;
}

export type ModelStudioResource =
  | "card" | "cardHistory" | "runs" | "versions" | "releases" | "deployments" | "runtimes" | "compute" | "serving";

/** Only the resources needed to render this pane block its initial display. */
export const MODEL_STUDIO_TAB_RESOURCES: Record<ModelStudioTab, ModelStudioResource[]> = {
  cards: ["card"],
  overview: ["runs", "versions", "deployments", "releases", "card"],
  develop: ["compute"],
  code: ["versions", "compute"],
  runs: ["runs", "compute"],
  tracking: ["runs", "versions"],
  datasets: ["runs", "versions"],
  evaluate: ["runs", "versions", "compute"],
  registry: ["runs", "versions", "releases"],
  runtimes: ["runtimes"],
  deploy: ["deployments", "releases", "runtimes", "serving"],
  observability: ["runs", "deployments", "compute", "serving"],
};

export function visibleModelStudioTabs(model: ModelAsset | null) {
  return model?.task_type === "video_events"
    ? MODEL_STUDIO_TABS.filter((item) =>
        [
          "overview",
          "code",
          "runs",
          "tracking",
          "datasets",
          "evaluate",
          "registry",
          "cards",
          "observability",
        ].includes(item.id),
      )
    : model && isManagedModel(model)
      ? MODEL_STUDIO_TABS.filter(
          (item) =>
            ![
              "develop",
              "code",
              "runs",
              "tracking",
              "datasets",
              "evaluate",
            ].includes(item.id),
        )
      : MODEL_STUDIO_TABS.filter((item) => item.id !== "code");
}

/** Some controls can wait for capacity while the tab's main content is already usable. */
export function blockingModelStudioResources(tab: ModelStudioTab, videoModel: boolean): ModelStudioResource[] {
  if (tab === "code") return [];
  return MODEL_STUDIO_TAB_RESOURCES[tab].filter((resource) => {
    if (resource === "compute" && (tab === "runs" || tab === "evaluate")) return false;
    if (videoModel && tab === "overview" && ["deployments", "releases", "card"].includes(resource)) return false;
    if (videoModel && tab === "registry" && resource === "releases") return false;
    return true;
  });
}
