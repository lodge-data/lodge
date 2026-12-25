import type { GraphLayer } from "./types";
import { useI18n } from "@/lib/i18n";

// Same segmented-control styling as the pane's view-mode toggle beside it.
export function NetworkLayerSelect({ value = "world", onChange }: {
  value?: GraphLayer;
  onChange: (value: GraphLayer) => void;
}) {
  const { t } = useI18n();
  const layers: { value: GraphLayer; label: string; title: string }[] = [
    { value: "world", label: t("World"), title: t("World objects and their relationships") },
    { value: "operational", label: t("Operational"), title: t("Operational objects and their relationships") },
    { value: "all", label: t("Both"), title: t("World and operational objects, including the links between them") },
  ];
  return (
    <div
      role="radiogroup"
      aria-label={t("Graph view")}
      className="inline-flex shrink-0 items-center gap-0.5 rounded-md border border-input bg-background p-0.5"
    >
      {layers.map((layer) => {
        const selected = value === layer.value;
        return (
          <button
            key={layer.value}
            type="button"
            role="radio"
            aria-checked={selected}
            title={layer.title}
            onClick={() => onChange(layer.value)}
            className={`h-5 rounded px-1.5 text-caption font-medium leading-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
              selected ? "bg-accent text-accent-foreground" : "text-muted-foreground hover:text-foreground"
            }`}
          >
            {layer.label}
          </button>
        );
      })}
    </div>
  );
}
