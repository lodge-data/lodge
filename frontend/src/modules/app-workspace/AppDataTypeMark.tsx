import { IconArrowRight, IconLink } from "@tabler/icons-react";
import { RecordTypeMark } from "@/modules/data-browser/RecordTypeMark";
import { useI18n } from "@/lib/i18n";
import type { AppDataLinkEnd, AppDataType } from "./appData";

const TILE =
  "grid shrink-0 place-items-center rounded-md bg-muted ring-1 ring-border";

/** A record type's own icon and color on a tile, as the ontology declares them. */
function RecordTypeIcon({
  icon,
  color,
  size = "md",
}: {
  icon: string | null;
  color: string | null;
  size?: "sm" | "md";
}) {
  return (
    <span className={`${TILE} ${size === "md" ? "size-8" : "size-5"}`}>
      <RecordTypeMark
        icon={icon}
        color={color}
        className={size === "md" ? "size-[18px]" : "size-3.5"}
      />
    </span>
  );
}

/** The icon for a type: its own for a record type, a link mark for a link type. */
export function AppDataTypeMark({ type }: { type: AppDataType }) {
  if (type.kind === "entity_type") {
    return <RecordTypeIcon icon={type.icon} color={type.color} />;
  }
  return (
    <span className={`${TILE} size-8 text-muted-foreground`}>
      <IconLink size={18} aria-hidden />
    </span>
  );
}

function LinkEndChip({ end }: { end: AppDataLinkEnd | null }) {
  const { t: i18nT } = useI18n();
  if (!end) {
    return <span className="text-muted-foreground">{i18nT("any record")}</span>;
  }
  return (
    <span className="inline-flex min-w-0 items-center gap-1">
      <RecordTypeIcon icon={end.icon} color={end.color} size="sm" />
      <span className="break-words">{end.display_name}</span>
    </span>
  );
}

/** "Touchpoint → Person": the two record types a link type connects. */
export function LinkEnds({ type }: { type: AppDataType }) {
  const { t: i18nT } = useI18n();
  return (
    <span
      className="inline-flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground"
      aria-label={i18nT("Connects {value0} to {value1}", {
        value0: type.link_from?.display_name ?? i18nT("any record"),
        value1: type.link_to?.display_name ?? i18nT("any record"),
      })}
    >
      <LinkEndChip end={type.link_from} />
      <IconArrowRight size={12} aria-hidden className="shrink-0" />
      <LinkEndChip end={type.link_to} />
    </span>
  );
}
