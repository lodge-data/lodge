import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { IconArrowLeft, IconDatabase } from "@tabler/icons-react";
import { extractErrorMessage } from "@/api/response";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { dataTable } from "@/components/ui/data-list";
import { Section } from "@/components/ui/section";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  AppDataTypeRow,
  type DirectSources,
} from "@/modules/app-workspace/AppDataTypeRow";
import {
  fetchAppDataUsage,
  fetchAppDirectSources,
  type AppData,
  type AppDataProject,
  type AppDataType,
} from "@/modules/app-workspace/appData";

/** The direct-source read by project and type; `null` when it failed. */
type DirectIndex = Map<string, AppDataType> | null;

function typeKey(projectId: string, kind: string, name: string): string {
  return `${projectId}:${kind}:${name}`;
}

function indexTypes(report: AppData): Map<string, AppDataType> {
  const index = new Map<string, AppDataType>();
  for (const project of report.projects) {
    for (const type of project.types) {
      index.set(typeKey(project.project_id, type.kind, type.name), type);
    }
  }
  return index;
}

/** One row's direct sources: still loading, failed, or the type as read. */
function directFor(index: DirectIndex | undefined, key: string): DirectSources {
  return index && (index.get(key) ?? null);
}

/**
 * Everything from the ontology one app reads: the record and link types its
 * code names and its visitors read, in its own project and its approved
 * source projects, and for each one the tables, connections, sheets and
 * transforms its records come from, when they last refreshed and any open
 * alert. Project admins only; the server names nothing the viewer cannot read.
 */
export function AppDataPage() {
  const { t: i18nT, formatDateTime } = useI18n();
  const { projectId, workspaceId } = useParams<{
    projectId: string;
    workspaceId: string;
  }>();
  const [data, setData] = useState<AppData | null>(null);
  const [failure, setFailure] = useState<unknown>(null);
  const [sources, setSources] = useState<DirectIndex | undefined>(undefined);

  useEffect(() => {
    if (!workspaceId) return;
    const controller = new AbortController();
    setData(null);
    setFailure(null);
    fetchAppDataUsage(workspaceId, controller.signal)
      .then((next) => {
        if (!controller.signal.aborted) setData(next);
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setFailure(reason ?? new Error());
      });
    return () => controller.abort();
  }, [workspaceId]);

  // Direct source tables load after the list so the list never waits on them.
  useEffect(() => {
    if (!workspaceId) return;
    const controller = new AbortController();
    setSources(undefined);
    fetchAppDirectSources(workspaceId, controller.signal)
      .then((report) => {
        if (!controller.signal.aborted) setSources(indexTypes(report));
      })
      .catch(() => {
        // Each row then says to open it; the dialog loads and reports its own error.
        if (!controller.signal.aborted) setSources(null);
      });
    return () => controller.abort();
  }, [workspaceId]);

  if (!projectId || !workspaceId) return null;
  const appHref = `/projects/${encodeURIComponent(projectId)}/apps/${encodeURIComponent(workspaceId)}`;

  return (
    <div className="flex h-full min-w-0 flex-col overflow-hidden bg-surface-sunken">
      <header className="flex min-w-0 items-center gap-2 border-b border-border bg-background px-4 py-2">
        <ShellTooltip label={defineSourceText("Back to the app")}>
          <Button
            asChild
            variant="ghost"
            size="icon-xs"
            aria-label={i18nT("Back to the app")}
          >
            <Link to={appHref}>
              <IconArrowLeft />
            </Link>
          </Button>
        </ShellTooltip>
        <IconDatabase size={18} className="shrink-0 text-muted-foreground" />
        <h1 className="truncate text-sm font-semibold">
          {data
            ? i18nT("Data {value0} reads", { value0: data.app_name })
            : i18nT("App data")}
        </h1>
        {data ? (
          <span className="ml-auto hidden min-w-0 truncate text-xs text-muted-foreground md:block">
            {data.revision !== null && data.published_at
              ? i18nT("Published revision {value0}, {value1}", {
                  value0: data.revision,
                  value1: formatDateTime(data.published_at),
                })
              : i18nT("Not published")}
            {" · "}
            {data.first_recorded_at
              ? i18nT("visitor reads recorded since {value0}", {
                  value0: formatDateTime(data.first_recorded_at),
                })
              : i18nT("no visitor reads recorded yet")}
          </span>
        ) : null}
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-3 sm:p-5">
        {failure ? (
          <p role="alert" className="text-sm text-destructive">
            {extractErrorMessage(
              failure,
              i18nT(
                "The app's data could not be loaded. Only project admins can see it.",
              ),
            )}
          </p>
        ) : data === null ? (
          <p
            role="status"
            className="px-4 py-3 text-sm text-muted-foreground"
            aria-busy="true"
          >
            {i18nT("Loading app data…")}
          </p>
        ) : (
          <AppDataBody
            data={data}
            sources={sources}
            workspaceId={workspaceId}
          />
        )}
      </div>
    </div>
  );
}

function AppDataIntro() {
  const { t: i18nT } = useI18n();
  return (
    <section className="space-y-2 rounded-lg border border-border bg-background px-4 py-3 text-sm">
      <h2 className="font-semibold">{i18nT("What this app shows")}</h2>
      <p className="text-muted-foreground">
        {i18nT(
          "Every kind of record and link this app displays to its visitors. Open one to see where its data comes from, step by step, from the original system to the app.",
        )}
      </p>
      <dl className="grid gap-x-6 gap-y-1 text-xs sm:grid-cols-2">
        <div>
          <dt className="inline font-medium">{i18nT("Records")}: </dt>
          <dd className="inline text-muted-foreground">
            {i18nT("How many exist in this project today.")}
          </dd>
        </div>
        <div>
          <dt className="inline font-medium">{i18nT("Comes from")}: </dt>
          <dd className="inline text-muted-foreground">
            {i18nT(
              "The table that loads them, or Created in Lodge when people, agents or apps make them directly.",
            )}
          </dd>
        </div>
        <div>
          <dt className="inline font-medium">{i18nT("Visitors")}: </dt>
          <dd className="inline text-muted-foreground">
            {i18nT("When someone using the published app last saw this data.")}
          </dd>
        </div>
        <div>
          <dt className="inline font-medium">{i18nT("Shows")}: </dt>
          <dd className="inline text-muted-foreground">
            {i18nT("The fields of each record the app reads.")}
          </dd>
        </div>
      </dl>
    </section>
  );
}

function AppDataBody({
  data,
  sources,
  workspaceId,
}: {
  data: AppData;
  sources: DirectIndex | undefined;
  workspaceId: string;
}) {
  const { t: i18nT } = useI18n();
  const anyTypes = data.projects.some((project) => project.types.length > 0);
  return (
    <div className="mx-auto flex max-w-6xl min-w-0 flex-col gap-3">
      {anyTypes ? <AppDataIntro /> : null}
      {!anyTypes ? (
        <EmptyState
          title={i18nT("No ontology reads found yet")}
          description={i18nT(
            "The app's code names no record or link types, and no visitor reads are recorded. Reads appear here once the published app is used.",
          )}
        />
      ) : null}
      {data.revision !== null && !data.bundle_scanned ? (
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "The published app's bundle could not be scanned, so this list comes from its source files and recorded visitor reads.",
          )}
        </p>
      ) : null}
      {data.projects.map((project) => (
        <ProjectSection
          key={project.project_id}
          project={project}
          sources={sources}
          workspaceId={workspaceId}
        />
      ))}
      {data.unmatched.length ? (
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "Named in the code but not found in any project you can open: {value0}",
            {
              value0: data.unmatched.map((item) => item.name).join(", "),
            },
          )}
        </p>
      ) : null}
    </div>
  );
}

function ProjectSection({
  project,
  sources,
  workspaceId,
}: {
  project: AppDataProject;
  sources: DirectIndex | undefined;
  workspaceId: string;
}) {
  const { t: i18nT } = useI18n();
  const title =
    project.role === "app"
      ? i18nT("This project")
      : project.name
        ? i18nT("Source project {value0}", { value0: project.name })
        : i18nT("A source project you can't open");
  if (!project.readable) {
    return (
      <Section title={title}>
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "The app reads this project with its owners' approval. Ask its admins for access to see what the app uses there.",
          )}
        </p>
      </Section>
    );
  }
  if (project.types.length === 0) {
    if (project.role === "app") return null;
    return (
      <Section title={title}>
        <p className="text-xs text-muted-foreground">
          {i18nT("No reads of this project found yet.")}
        </p>
      </Section>
    );
  }
  return (
    <Section title={title} flush>
      <table className={`${dataTable.root} table-fixed`}>
        <thead className={dataTable.head}>
          <tr className="border-b border-border">
            <th className="px-4 py-2 font-medium sm:w-[44%]">
              {i18nT("Data")}
            </th>
            <th className="hidden w-[12%] px-4 py-2 font-medium sm:table-cell">
              {i18nT("Records")}
            </th>
            <th className="hidden w-1/4 px-4 py-2 font-medium sm:table-cell">
              {i18nT("Comes from")}
            </th>
            <th className="hidden px-4 py-2 font-medium sm:table-cell">
              {i18nT("Visitors")}
            </th>
          </tr>
        </thead>
        <tbody className="break-words">
          {project.types.map((type) => (
            <AppDataTypeRow
              key={`${type.kind}:${type.name}`}
              type={type}
              direct={directFor(
                sources,
                typeKey(project.project_id, type.kind, type.name),
              )}
              projectId={project.project_id}
              workspaceId={workspaceId}
            />
          ))}
        </tbody>
      </table>
    </Section>
  );
}
