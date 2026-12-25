import { IconInfoCircle } from "@tabler/icons-react";
import { useI18n } from "@/lib/i18n";
import { LazyDetails } from "@/modules/lineage/valueSource/SourceTrailSteps";
import {
  SourceLoaded,
  SourceTableName,
  SourceWarnings,
} from "./AppDataSourceFacts";
import { AppDataSourceHistory } from "./AppDataSourceHistory";
import type { AppDataType } from "./appData";

/** Where a type's data comes from, then what of it the app shows. */
export function AppDataTypeDetails({
  type,
  projectId,
  workspaceId,
}: {
  type: AppDataType;
  projectId: string;
  workspaceId: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="space-y-6 text-sm">
      <section className="space-y-3" aria-labelledby="app-data-origin">
        <div className="space-y-1">
          <h3 id="app-data-origin" className="font-semibold">
            {i18nT("Where the data comes from")}
          </h3>
          {type.sources.length || type.withheld_sources ? (
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Lodge loads these from the tables below. Each one shows the steps its data took, starting from the system it was first synced or uploaded from.",
              )}
            </p>
          ) : null}
        </div>
        {type.sources.length === 0 && type.withheld_sources === 0 ? (
          <CreatedInLodge type={type} />
        ) : null}
        <div className="space-y-3">
          {type.sources.map((source) => (
            <div
              key={source.mapping_id}
              className="rounded-lg border border-border px-4 py-3"
            >
              <LazyDetails
                defaultOpen={type.sources.length === 1}
                summary={<SourceSummary source={source} />}
              >
                {() => (
                  <AppDataSourceHistory
                    type={type}
                    source={source}
                    projectId={projectId}
                    workspaceId={workspaceId}
                  />
                )}
              </LazyDetails>
              <SourceWarnings source={source} explain />
            </div>
          ))}
        </div>
        {type.withheld_sources > 0 ? (
          <p className="text-xs text-muted-foreground">
            {i18nT(
              "{value0} more sources are restricted. Ask a project admin with access to see them.",
              { value0: type.withheld_sources },
            )}
          </p>
        ) : null}
      </section>
      <FieldsSection type={type} />
    </div>
  );
}

function SourceSummary({ source }: { source: AppDataType["sources"][number] }) {
  const { t: i18nT, formatNumber } = useI18n();
  return (
    <span className="inline-flex max-w-full flex-col gap-0.5 align-top text-left">
      <span className="text-caption uppercase tracking-wide text-muted-foreground">
        {i18nT("Loaded from table")}
      </span>
      <span className="break-words text-sm font-medium text-foreground">
        <SourceTableName source={source} />
      </span>
      <span className="text-xs text-muted-foreground">
        {source.table
          ? i18nT("{value0} rows", {
              value0: formatNumber(source.table.row_count),
            })
          : null}
        {source.table ? " · " : null}
        <SourceLoaded source={source} />
      </span>
    </span>
  );
}

/** A type no table loads: say plainly how its records come to exist. */
function CreatedInLodge({ type }: { type: AppDataType }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex gap-3 rounded-lg border border-border bg-muted/40 px-4 py-3">
      <IconInfoCircle
        size={18}
        aria-hidden
        className="mt-0.5 shrink-0 text-muted-foreground"
      />
      <div className="space-y-1">
        <p className="font-medium">{i18nT("Created in Lodge")}</p>
        <p className="text-xs text-muted-foreground">
          {type.kind === "entity_type"
            ? i18nT(
                "No connection or table loads these records. They are made directly in Lodge: by people editing records, by agents, by apps that save data, or by reading documents.",
              )
            : i18nT(
                "No connection or table loads these links. They are made directly in Lodge: by people, by agents, by apps that save data, or by reading documents.",
              )}
        </p>
      </div>
    </div>
  );
}

function FieldsSection({ type }: { type: AppDataType }) {
  const { t: i18nT, formatRelativeTime } = useI18n();
  return (
    <section className="space-y-2" aria-labelledby="app-data-fields">
      <div className="space-y-1">
        <h3 id="app-data-fields" className="font-semibold">
          {i18nT("What the app shows")}
        </h3>
        <p className="text-xs text-muted-foreground">
          {type.properties.length
            ? i18nT(
                "The fields the app reads from each one. Changing or removing these fields changes what visitors see.",
              )
            : i18nT(
                "The app lists these but reads none of their fields, only their names and links.",
              )}
        </p>
      </div>
      {type.properties.length ? (
        <ul className="divide-y divide-border rounded-lg border border-border">
          {type.properties.map((property) => (
            <li
              key={property.name}
              className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5 px-3 py-2"
            >
              <span className="break-words font-medium">
                {property.display_name}
              </span>
              <span className="text-xs text-muted-foreground">
                {property.last_read_at
                  ? i18nT("Viewed {value0}", {
                      value0: formatRelativeTime(property.last_read_at),
                    })
                  : property.in_code
                    ? i18nT("Named in the app's code, not viewed yet")
                    : i18nT("Not viewed yet")}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
