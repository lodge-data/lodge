import type { SpatialEntityPlacement } from "./spatialPlacements";
import { useI18n } from "@/lib/i18n";

export function SpatialDraftInspector({
  placement,
  changedCount,
  onChange,
  onRevert,
  onSave,
  saving,
}: {
  placement: SpatialEntityPlacement;
  changedCount: number;
  onChange: (update: {
    position: [number, number, number];
    orientation_degrees: [number, number, number];
    dimensions_m: [number, number, number];
  }) => void;
  onRevert: () => void;
  onSave: () => void;
  saving: boolean;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (placement.geometry.kind !== "box") return null;
  const placementDimensions = placement.geometry.dimensions_m;

  function update(
    group: "position" | "orientation" | "dimensions",
    axis: number,
    value: number,
  ) {
    if (!Number.isFinite(value)) return;
    const position = [...placement.position] as [number, number, number];
    const orientation = [...placement.orientation_degrees] as [
      number,
      number,
      number,
    ];
    const dimensions = [...placementDimensions] as [number, number, number];
    if (group === "position") position[axis] = value;
    if (group === "orientation") orientation[axis] = value;
    if (group === "dimensions") dimensions[axis] = Math.max(0.001, value);
    onChange({
      position,
      orientation_degrees: orientation,
      dimensions_m: dimensions,
    });
  }

  return (
    <div className="absolute right-12 top-12 z-20 w-72 max-w-[calc(100%-4rem)] border border-white/15 bg-zinc-950/95 p-2 text-xs text-zinc-100 shadow-xl">
      <div className="flex items-center justify-between gap-2 border-b border-white/10 pb-1.5">
        <span className="truncate font-medium">{placement.canonical_name}</span>
        <span className="shrink-0 text-caption text-amber-300">
          {i18nT("Branch draft")}
        </span>
      </div>
      {(
        [
          [i18nT("Position m"), "position", placement.position],
          [i18nT("Rotation °"), "orientation", placement.orientation_degrees],
          [i18nT("Size m"), "dimensions", placementDimensions],
        ] as const
      ).map(([label, group, values]) => (
        <div
          key={group}
          className="mt-2 grid grid-cols-[4.5rem_repeat(3,minmax(0,1fr))] items-center gap-1"
        >
          <span className="text-caption text-zinc-400">{label}</span>
          {values.map((value, axis) => (
            <input
              key={axis}
              type="number"
              step={group === "orientation" ? 1 : 0.01}
              min={group === "dimensions" ? 0.001 : undefined}
              aria-label={i18nT("{value0} {value1}", {
                value0: label,
                value1: ["X", "Y", "Z"][axis],
              })}
              value={Number(value.toFixed(3))}
              onChange={(event) =>
                update(group, axis, event.target.valueAsNumber)
              }
              className="h-7 min-w-0 border border-white/15 bg-black/40 px-1 text-right tabular-nums text-zinc-100"
            />
          ))}
        </div>
      ))}
      <div className="mt-2 flex items-center justify-between gap-2 border-t border-white/10 pt-1.5 text-caption text-zinc-400">
        <span>{i18nRich("{value0} changed", { value0: changedCount })}</span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            className="text-zinc-200 hover:text-white disabled:text-zinc-600"
            disabled={changedCount === 0 || saving}
            onClick={onRevert}
          >
            {i18nT("Revert")}
          </button>
          <button
            type="button"
            className="border border-sky-400/50 bg-sky-500/20 px-2 py-1 text-sky-100 hover:bg-sky-500/30 disabled:opacity-50"
            disabled={changedCount === 0 || saving}
            onClick={onSave}
          >
            {saving ? i18nT("Saving…") : i18nT("Save revision")}
          </button>
        </div>
      </div>
    </div>
  );
}
