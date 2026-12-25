import { dataTable } from "@/components/ui/data-list";
import { useState } from "react";
import { IconChevronRight } from "@tabler/icons-react";
import {
  SourceLoaded,
  SourceTableName,
  SourceWarnings,
} from "./AppDataSourceFacts";
import { useI18n } from "@/lib/i18n";
import { AppDataTypeDialog } from "./AppDataTypeDialog";
import { AppDataTypeMark, LinkEnds } from "./AppDataTypeMark";
import type { AppDataType } from "./appData";

/** Fields named on the row before the rest are counted and left to the dialog. */
const FIELDS_ON_ROW = 4;

/**
 * The type as the direct-source read returned it: `undefined` while that read
 * loads, `null` when it failed or did not include the type.
 */
export type DirectSources = AppDataType | null | undefined;

export function AppDataTypeRow({
  type,
  direct,
  projectId,
  workspaceId,
}: {
  type: AppDataType;
  direct: DirectSources;
  projectId: string;
  workspaceId: string;
}) {
  const { t: i18nT, formatNumber } = useI18n();
  const [open, setOpen] = useState(false);
  const shownFields = type.properties.slice(0, FIELDS_ON_ROW);
  const moreFields = type.properties.length - shownFields.length;
  return (
    <tr className={`${dataTable.row} align-top`}>
      <td className="px-4 py-3">
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-haspopup="dialog"
          className="flex w-full min-w-0 items-start gap-3 rounded-sm text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <AppDataTypeMark type={type} />
          <span className="min-w-0 flex-1 space-y-0.5">
            <span className="flex items-center gap-1 font-medium text-foreground">
              <span className="break-words">{type.display_name}</span>
              <IconChevronRight
                size={14}
                className="shrink-0 text-muted-foreground"
                aria-hidden
              />
            </span>
            {type.kind === "relationship_type" ? (
              <LinkEnds type={type} />
            ) : null}
            {type.description ? (
              <span className="block break-words text-xs text-muted-foreground">
                {type.description}
              </span>
            ) : null}
            {shownFields.length ? (
              <span className="block break-words text-xs text-muted-foreground">
                {i18nT("Shows {value0}", {
                  value0: shownFields
                    .map((field) => field.display_name)
                    .join(", "),
                })}
                {moreFields > 0
                  ? ` ${i18nT("+{value0} more", { value0: formatNumber(moreFields) })}`
                  : null}
              </span>
            ) : null}
            <CompactFacts type={type} direct={direct} />
          </span>
        </button>
        {open ? (
          <AppDataTypeDialog
            type={type}
            projectId={projectId}
            workspaceId={workspaceId}
            onClose={() => setOpen(false)}
          />
        ) : null}
      </td>
      <td className="hidden px-4 py-3 text-sm tabular-nums sm:table-cell">
        {type.record_count === null ? (
          <span className="text-xs text-muted-foreground">
            {i18nT("Links")}
          </span>
        ) : (
          formatNumber(type.record_count)
        )}
      </td>
      <td className="hidden px-4 py-3 text-xs sm:table-cell">
        <RowSourceCell direct={direct} />
      </td>
      <td className="hidden px-4 py-3 text-xs text-muted-foreground sm:table-cell">
        <VisitorFacts type={type} />
      </td>
    </tr>
  );
}

function VisitorFacts({ type }: { type: AppDataType }) {
  const { t: i18nT, formatRelativeTime } = useI18n();
  return (
    <>
      {type.last_read_at
        ? i18nT("Viewed {value0}", {
            value0: formatRelativeTime(type.last_read_at),
          })
        : i18nT("Not viewed yet")}
      {type.in_code ? (
        <span className="block">{i18nT("Named in the app's code")}</span>
      ) : null}
    </>
  );
}

/** On a phone the side columns fold into the type's own cell. */
function CompactFacts({
  type,
  direct,
}: {
  type: AppDataType;
  direct: DirectSources;
}) {
  const { t: i18nT, formatNumber } = useI18n();
  return (
    <span className="mt-1 block space-y-1 text-xs sm:hidden">
      {type.record_count !== null ? (
        <span className="block text-foreground">
          {i18nT("{value0} records", {
            value0: formatNumber(type.record_count),
          })}
        </span>
      ) : null}
      <span className="block">
        <RowSourceCell direct={direct} />
      </span>
      <span className="block text-muted-foreground">
        <VisitorFacts type={type} />
      </span>
    </span>
  );
}

function RowSourceCell({ direct }: { direct: DirectSources }) {
  const { t: i18nT } = useI18n();
  if (direct === undefined) {
    return <span className="text-muted-foreground">{i18nT("Checking…")}</span>;
  }
  if (direct === null) {
    return (
      <span className="text-muted-foreground">
        {i18nT("Open to see sources")}
      </span>
    );
  }
  if (direct.sources.length === 0 && direct.withheld_sources === 0) {
    return (
      <span className="text-muted-foreground">{i18nT("Created in Lodge")}</span>
    );
  }
  return (
    <ul className="space-y-1">
      {direct.sources.map((source) => (
        <li key={source.mapping_id} className="space-y-0.5">
          <span className="block break-words text-foreground">
            <SourceTableName source={source} />
          </span>
          <span className="block text-muted-foreground">
            <SourceLoaded source={source} />
          </span>
          <SourceWarnings source={source} />
        </li>
      ))}
      {direct.withheld_sources > 0 ? (
        <li className="text-muted-foreground">
          {i18nT("{value0} more you can't open", {
            value0: direct.withheld_sources,
          })}
        </li>
      ) : null}
    </ul>
  );
}
