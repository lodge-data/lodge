import { useEffect, useMemo, useState } from "react";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { useI18n } from "@/lib/i18n";
import {
  LazyDetails,
  TrailNode,
} from "@/modules/lineage/valueSource/SourceTrailSteps";
import { assetInfoPath } from "@/modules/workspace/useOpenAsset";
import { feedNames, levelHeading, stepLevels, stepWords } from "./appDataSteps";
import { tableHiddenReason, useSourceTableName } from "./useSourceTableName";
import {
  fetchAppSourceHistory,
  type AppDataSource,
  type AppDataType,
  type AppDataOrigin,
} from "./appData";

export function AppDataSourceHistory({
  type,
  source,
  projectId,
  workspaceId,
}: {
  type: AppDataType;
  source: AppDataSource;
  projectId: string;
  workspaceId: string;
}) {
  const { t: i18nT, formatRelativeTime } = useI18n();
  const tableName = useSourceTableName(source);
  const [loaded, setLoaded] = useState<AppDataType | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fetchAppSourceHistory(
      workspaceId,
      type.name,
      source.mapping_id,
      controller.signal,
    )
      .then((report) => {
        if (controller.signal.aborted) return;
        const found = report.projects
          .find((project) => project.project_id === projectId)
          ?.types.find(
            (item) => item.kind === type.kind && item.name === type.name,
          );
        if (
          found?.sources.some((item) => item.mapping_id === source.mapping_id)
        )
          setLoaded(found);
        else
          setError(
            new Error(i18nT("This source is no longer available to inspect.")),
          );
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setError(reason ?? new Error());
      });
    return () => controller.abort();
  }, [
    workspaceId,
    projectId,
    type.kind,
    type.name,
    source.mapping_id,
    attempt,
    i18nT,
  ]);
  const history = loaded?.sources.find(
    (item) => item.mapping_id === source.mapping_id,
  );
  return (
    <div className="mt-3 space-y-3 text-xs">
      {error ? (
        <div role="alert" className="space-y-2 text-destructive">
          <p>
            {extractErrorMessage(
              error,
              i18nT("Earlier sources could not be loaded."),
            )}
          </p>
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              setError(null);
              setAttempt((value) => value + 1);
            }}
          >
            {i18nT("Retry")}
          </Button>
        </div>
      ) : !history ? (
        <p role="status" className="text-muted-foreground">
          {i18nT("Tracing earlier sources…")}
        </p>
      ) : (
        <>
          {loaded?.alerts.map((alert, index) => (
            <div key={`${alert.kind}:${index}`} className="space-y-1">
              <Pill tone={alert.kind === "failure" ? "danger" : "warn"}>
                {alert.kind === "failure"
                  ? i18nT("Source needs attention")
                  : alert.kind === "layout"
                    ? i18nT("Source columns changed")
                    : i18nT("Newer source data is available")}
              </Pill>
              <span className="ml-2 font-medium">{alert.label}</span>
              {alert.reason ? (
                <LazyDetails summary={i18nT("Details")}>
                  {() => (
                    <p className="mt-1 whitespace-pre-wrap break-words">
                      {alert.reason}
                    </p>
                  )}
                </LazyDetails>
              ) : null}
            </div>
          ))}
          <ol aria-label={i18nT("Steps from the original source to the app")}>
            <OriginSteps
              origins={history.origins}
              tableId={source.table?.id ?? null}
              projectId={projectId}
            />
            <TrailNode
              kind="datatable"
              eyebrow={i18nT("Loaded into this table")}
              title={tableName}
              href={
                source.table
                  ? assetInfoPath("datatable", projectId, source.table.id)
                  : null
              }
              detail={
                source.refreshed_at
                  ? i18nT("Rows last changed {value0}", {
                      value0: formatRelativeTime(source.refreshed_at),
                    })
                  : null
              }
            />
            <TrailNode
              kind="tabular_ontology_mapping"
              eyebrow={
                type.kind === "entity_type"
                  ? i18nT("Each row becomes a {value0} record", {
                      value0: type.display_name,
                    })
                  : i18nT("Rows are turned into {value0} links", {
                      value0: type.display_name,
                    })
              }
              title={source.mapping_name}
              detail={i18nT(
                "This mapping decides which columns fill which fields.",
              )}
            />
            <TrailNode
              kind="app_workspace"
              eyebrow={i18nT("Shown in this app")}
              title={type.display_name}
              last
            />
          </ol>
          <EarlierStepsNotes source={source} history={history} />
        </>
      )}
    </div>
  );
}

/**
 * Every step above the table, farthest first. Steps at one distance that
 * share a name are one counted group; each keeps its own link.
 */
function OriginSteps({
  origins,
  tableId,
  projectId,
}: {
  origins: AppDataOrigin[];
  tableId: string | null;
  projectId: string;
}) {
  const { t: i18nT, formatNumber, formatRelativeTime } = useI18n();
  const byId = useMemo(
    () => new Map(origins.map((origin) => [origin.id, origin])),
    [origins],
  );
  const levels = useMemo(() => stepLevels(origins), [origins]);
  const node = (origin: AppDataOrigin, duplicate = false) => {
    const feeds = feedNames(origin, byId, tableId);
    return (
      <TrailNode
        key={`${origin.kind}:${origin.id}`}
        kind={origin.kind}
        connectorType={origin.connector_type}
        eyebrow={i18nT(stepWords(origin.kind))}
        title={origin.name}
        href={assetInfoPath(origin.kind, projectId, origin.id)}
        detail={
          [
            origin.detail,
            origin.refreshed_at
              ? i18nT("updated {value0}", {
                  value0: formatRelativeTime(origin.refreshed_at),
                })
              : null,
          ]
            .filter(Boolean)
            .join(" · ") || null
        }
      >
        {feeds.length ? (
          <span className="block break-words text-xs text-muted-foreground">
            {i18nT("Feeds {value0}", { value0: feeds.join(", ") })}
          </span>
        ) : null}
        {duplicate ? (
          <code className="block break-all text-caption text-muted-foreground">
            {origin.id}
          </code>
        ) : null}
      </TrailNode>
    );
  };
  return (
    <>
      {levels.map((level, index) => (
        <li key={level.depth} className="list-none">
          <p className="mb-1 font-medium text-foreground">
            {i18nT(levelHeading(index, level.depth))}
          </p>
          <ol>
            {level.groups.map((group) =>
              group.length === 1 ? (
                node(group[0])
              ) : (
                <li
                  key={`${group[0].kind}:${group[0].id}`}
                  className="list-none pb-2 pl-10"
                >
                  <LazyDetails
                    summary={i18nT("{value0} · {value1} items", {
                      value0: group[0].name,
                      value1: formatNumber(group.length),
                    })}
                  >
                    {() => (
                      <ol className="mt-2 max-h-72 overflow-y-auto">
                        {group.map((origin) => node(origin, true))}
                      </ol>
                    )}
                  </LazyDetails>
                </li>
              ),
            )}
          </ol>
        </li>
      ))}
    </>
  );
}

/** What the chain can't show above the table, and why. */
function EarlierStepsNotes({
  source,
  history,
}: {
  source: AppDataSource;
  history: AppDataSource;
}) {
  const { t: i18nT } = useI18n();
  const hidden = tableHiddenReason(source);
  const notes: string[] = [];
  if (hidden === "updating") {
    notes.push(
      i18nT(
        "Earlier steps show once Lodge finishes re-checking who can see this table.",
      ),
    );
  } else if (hidden === "restricted") {
    notes.push(
      i18nT("Earlier steps are not shown because you can't open this table."),
    );
  } else if (
    history.origins.length === 0 &&
    history.withheld_origins === 0 &&
    history.updating_origins === 0
  ) {
    notes.push(
      i18nT(
        "Nothing earlier is recorded: rows were added to this table directly.",
      ),
    );
  }
  if (history.updating_origins > 0) {
    notes.push(
      i18nT(
        "{value0} more sources are hidden while Lodge re-checks who can see them after their data changed.",
        { value0: history.updating_origins },
      ),
    );
  }
  if (history.withheld_origins > 0) {
    notes.push(
      i18nT("{value0} more sources are restricted.", {
        value0: history.withheld_origins,
      }),
    );
  }
  return (
    <>
      {notes.map((note) => (
        <p key={note} className="text-muted-foreground">
          {note}
        </p>
      ))}
    </>
  );
}
