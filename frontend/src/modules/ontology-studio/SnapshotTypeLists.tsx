import { useI18n } from "@/lib/i18n";
import type {
  SnapshotEntityType,
  SnapshotRelationshipType,
} from "@/modules/admin/ontologySnapshotTypes";
import { StatusChip } from "./ui";

export function SnapshotEntityList({ items }: { items: SnapshotEntityType[] }) {
  const { t: i18nT } = useI18n();
  if (items.length === 0)
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT("This snapshot did not capture any entity types.")}
      </p>
    );
  return (
    <div className="space-y-1.5">
      {items.map((item) => (
        <div
          key={item.id ?? item.name}
          className="rounded border border-border/60 px-2.5 py-1.5"
        >
          <div className="flex items-center gap-2">
            <span className="truncate text-xs font-medium">
              {item.display_name || item.name || i18nT("Unnamed entity type")}
            </span>
            {item.deprecated_at ? (
              <StatusChip tone="neutral">{i18nT("deprecated")}</StatusChip>
            ) : null}
          </div>
          <div className="mt-0.5 text-[11px] text-muted-foreground">
            {i18nT("{value0} · {value1} {value2} properties", {
              value0: item.name ?? i18nT("no technical name"),
              value1: item.properties?.length ?? 0,
              value2: " ",
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

export function SnapshotRelationshipList({
  items,
}: {
  items: SnapshotRelationshipType[];
}) {
  const { t: i18nT } = useI18n();
  if (items.length === 0)
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT("This snapshot did not capture any relationship types.")}
      </p>
    );
  return (
    <div className="space-y-1.5">
      {items.map((item) => (
        <div
          key={item.id ?? item.name}
          className="rounded border border-border/60 px-2.5 py-1.5"
        >
          <div className="flex items-center gap-2">
            <span className="truncate text-xs font-medium">
              {item.display_name ||
                item.name ||
                i18nT("Unnamed relationship type")}
            </span>
            {item.deprecated_at ? (
              <StatusChip tone="neutral">{i18nT("deprecated")}</StatusChip>
            ) : null}
          </div>
          <div className="mt-0.5 text-[11px] text-muted-foreground">
            {i18nT(
              "{value0} → {value1} {value2} · {value3} {value4} · {value5} {value6} properties",
              {
                value0: item.from_entity_type ?? i18nT("source"),
                value1: " ",
                value2: item.to_entity_type ?? i18nT("target"),
                value3: " ",
                value4: item.cardinality ?? i18nT("cardinality unknown"),
                value5: " ",
                value6: item.properties?.length ?? 0,
              },
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Import / Export — OWL/RDF round-trip
