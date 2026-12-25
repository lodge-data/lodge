import type { GeoSiteModel } from "../geo/useGeoSiteModels";
import { useI18n } from "@/lib/i18n";

export function SpatialModelSelect({
  label,
  ariaLabel,
  compact = false,
  models,
  selected,
  onChange,
}: {
  label?: string;
  ariaLabel?: string;
  compact?: boolean;
  models: readonly GeoSiteModel[];
  selected: GeoSiteModel | null;
  onChange: (modelId: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <label
      className={`flex min-w-0 items-center gap-1 rounded border border-white/15 bg-zinc-950 text-caption font-medium uppercase tracking-wide text-zinc-400 ${label ? "pl-2" : ""}`}
    >
      {label ? <span className="shrink-0">{label}</span> : null}
      <select
        aria-label={
          ariaLabel ??
          (label
            ? i18nT("{value0} spatial model", { value0: label })
            : i18nT("Spatial model"))
        }
        value={selected?.id ?? ""}
        onChange={(event) => onChange(event.target.value)}
        className={`h-[30px] min-w-0 bg-zinc-950 px-1 text-xs font-normal normal-case tracking-normal text-zinc-100 outline-none ${compact ? "max-w-44" : "max-w-56"}`}
        disabled={models.length === 0}
      >
        {models.length === 0 ? (
          <option value="">{i18nT("No spatial model")}</option>
        ) : (
          models.map((model) => (
            <option key={model.id} value={model.id}>
              {i18nRich("{value0} · v {value1}", {
                value0: model.name,
                value1: model.version,
              })}
            </option>
          ))
        )}
      </select>
    </label>
  );
}
