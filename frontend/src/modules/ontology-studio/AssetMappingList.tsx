import { IconPencil, IconPlus } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { safeErrorMessage } from "@/lib/errorDisplay";
import { useI18n } from "@/lib/i18n";
import { statusLabel } from "@/modules/admin/ontologyCompleteness/helpers";
import type {
  CompletenessAsset,
  CompletenessMapping,
} from "@/modules/admin/ontologyCompleteness/types";
import { StatusChip } from "./ui";
import { coverageTone } from "./uiHelpers";

function MappingTitle({ mapping }: { mapping: CompletenessMapping }) {
  const { t: i18nT } = useI18n();
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <span className="font-medium">{mapping.name}</span>
      <span className="text-muted-foreground">
        {i18nT("v{value0}", { value0: mapping.version })}
      </span>
      <StatusChip tone={coverageTone(mapping.status)}>
        {statusLabel(mapping.status)}
      </StatusChip>
    </span>
  );
}

/** The run's error: its first line inline, the complete text one click away. */
function MappingError({ error }: { error: string }) {
  const { t: i18nT } = useI18n();
  const text = safeErrorMessage(error).trim();
  const [first, ...rest] = text.split("\n");
  return (
    <div className="space-y-1">
      <p className="break-words text-red-700 dark:text-red-400">{first}</p>
      {rest.length > 0 ? (
        <details>
          <summary className="cursor-pointer text-muted-foreground">
            {i18nT("Full error")}
          </summary>
          <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded bg-muted/40 p-2 text-[11px]">
            {text}
          </pre>
        </details>
      ) : null}
    </div>
  );
}

/** The table's active mappings, i.e. what "use the active table mapping"
 * runs. ``compact`` is the one-line reference the contract dialog shows; the
 * full form adds each mapping's reason and error, and opens the mapping
 * editor in place. */
export function AssetMappingList({
  asset,
  compact = false,
  onEdit,
  onNew,
}: {
  asset: CompletenessAsset;
  compact?: boolean;
  onEdit?: () => void;
  onNew?: () => void;
}) {
  const { t: i18nT } = useI18n();
  if (compact) {
    return (
      <div className="space-y-1 text-xs" data-testid="asset-mapping-list">
        {asset.mappings.length === 0 ? (
          <p className="text-muted-foreground">
            {i18nT(
              "No active mapping. Rows from this table do not become items until a mapping is created.",
            )}
          </p>
        ) : (
          asset.mappings.map((mapping) => (
            <MappingTitle key={mapping.mapping_id} mapping={mapping} />
          ))
        )}
      </div>
    );
  }
  return (
    <div className="space-y-3 text-xs" data-testid="asset-mapping-list">
      {asset.mappings.length === 0 ? (
        <p className="text-muted-foreground">
          {i18nT(
            "No active mapping. Rows from this table do not become items until a mapping is created.",
          )}
        </p>
      ) : (
        <ul className="space-y-2.5">
          {asset.mappings.map((mapping) => (
            <li key={mapping.mapping_id} className="space-y-1">
              <MappingTitle mapping={mapping} />
              {mapping.latest_error ? (
                <MappingError error={mapping.latest_error} />
              ) : mapping.reason ? (
                <p className="text-muted-foreground">{mapping.reason}</p>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {onEdit || onNew ? (
        <div className="flex flex-wrap gap-1.5">
          {onEdit && asset.mappings.length > 0 ? (
            <Button size="xs" variant="outline" onClick={onEdit}>
              <IconPencil className="h-3.5 w-3.5" />
              {i18nT("Edit mappings")}
            </Button>
          ) : null}
          {onNew ? (
            <Button size="xs" variant="outline" onClick={onNew}>
              <IconPlus className="h-3.5 w-3.5" />
              {i18nT("New mapping")}
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
