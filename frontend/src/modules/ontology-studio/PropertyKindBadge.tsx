import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

import { propertyKind, type PropertyKind } from "./propertyKinds";
import { isUndatedType, type OntologyProperty } from "./schemaApi";

const KIND_CLASSES: Record<PropertyKind, string> = {
  static: "border-border bg-muted text-muted-foreground",
  "time-varying":
    "border-blue-500/40 bg-blue-500/10 text-blue-700 dark:text-blue-300",
  geometry:
    "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  json: "border-violet-500/40 bg-violet-500/10 text-violet-700 dark:text-violet-300",
};

// What kind of value a property holds, at a glance, and the switch between
// static and time-varying. Mirrors ``validate_properties`` on the backend: a
// geometry or json property cannot change over time, so its badge is not a
// switch.
// A new property starts undecided and asks, because the type cannot be saved
// until every new property says whether it changes over time.
export function PropertyKindBadge({
  property,
  datedByGeo = false,
  undecided = false,
  onChange,
}: {
  property: OntologyProperty;
  /** A coordinate the type's temporal geo binding keeps as dated positions. */
  datedByGeo?: boolean;
  /** A new property that has not said whether it changes over time. */
  undecided?: boolean;
  onChange: (temporal: boolean) => void;
}) {
  const { t: i18nT } = useI18n();
  if (undecided && !datedByGeo && !isUndatedType(property.type)) {
    const question = i18nT(
      "Can this value differ for the same item on two different dates? Choose time-varying if it can, static if it cannot.",
    );
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <select
            aria-label={question}
            data-testid="property-kind-badge"
            data-kind="undecided"
            value=""
            onChange={(event) => onChange(event.target.value === "time-varying")}
            className="h-5 w-[5.25rem] shrink-0 rounded-full border border-amber-500/60 bg-amber-500/10 px-1 text-[10px] leading-4 text-amber-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring dark:text-amber-300"
          >
            <option value="" disabled>
              {i18nT("decide…")}
            </option>
            <option value="static">{i18nT("static")}</option>
            <option value="time-varying">{i18nT("time-varying")}</option>
          </select>
        </TooltipTrigger>
        <TooltipContent className="max-w-xs">{question}</TooltipContent>
      </Tooltip>
    );
  }
  const kind = datedByGeo ? "time-varying" : propertyKind(property);
  const copy: Record<PropertyKind, { text: string; label: string; action: string | null }> = {
    static: {
      text: i18nT("static"),
      label: i18nT("Static: one current value"),
      action: i18nT("Click if it changes over time"),
    },
    "time-varying": {
      text: i18nT("time-varying"),
      label: i18nT("Changes over time: each value has a date range"),
      action: i18nT("Click to make it static"),
    },
    geometry: {
      text: i18nT("geometry"),
      label: i18nT("Geometry: a point, line or shape on the map"),
      action: null,
    },
    json: {
      text: i18nT("structured"),
      label: i18nT("Structured: one JSON value, such as a route plan, stored as given"),
      action: null,
    },
  };
  const { text } = copy[kind];
  // A coordinate dated by the geo binding is switched there, not here.
  const label = datedByGeo
    ? i18nT("Changes over time: dated positions from the geographic binding")
    : copy[kind].label;
  const action = datedByGeo ? null : copy[kind].action;
  const className = cn(
    "inline-flex h-5 w-[5.25rem] shrink-0 items-center justify-center whitespace-nowrap rounded-full border px-1.5 text-[10px] leading-4",
    KIND_CLASSES[kind],
  );
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        {action ? (
          <button
            type="button"
            aria-label={`${label}. ${action}`}
            aria-pressed={kind === "time-varying"}
            data-testid="property-kind-badge"
            data-kind={kind}
            onClick={() => onChange(kind !== "time-varying")}
            className={cn(
              className,
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring hover:opacity-80",
            )}
          >
            {text}
          </button>
        ) : (
          <span
            tabIndex={0}
            aria-label={label}
            data-testid="property-kind-badge"
            data-kind={kind}
            className={className}
          >
            {text}
          </span>
        )}
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">
        {label}
        {action ? <span className="block opacity-80">{action}</span> : null}
      </TooltipContent>
    </Tooltip>
  );
}
