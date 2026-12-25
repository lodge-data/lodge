import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { usePolledGet } from "@/hooks/usePolledGet";
import { defineSourceText, defineText, getActiveLocale } from "@/lib/i18n";
import type { NamedCreateAction } from "@/modules/workspace/namedCreate";
import { ProjectWorkspaceDialogs } from "@/modules/workspace/ProjectWorkspaceDialogs";
import { assetOpenPath } from "@/modules/workspace/useOpenAsset";
import type { ProjectConnection } from "../useProjectConnections";

/** A pipeline whose sync step uses the connection, as the viewer may see it. */
export interface ConnectionPipeline {
  id: string;
  name: string;
  triggers_enabled: boolean;
}

/** Creates an ordinary pipeline for the connection where the person chose. */
function connectionPipelineAction(
  connectorId: string,
  connectionName: string,
): NamedCreateAction {
  return {
    mode: "create-and-navigate",
    naming: {
      title: defineText("New pipeline for this connection"),
      defaultName: defineText("{connection} pipeline", {
        connection: connectionName,
      }),
    },
    createPath: `/connectors/${encodeURIComponent(connectorId)}/pipelines`,
    createBody: (_projectId, name) => ({ name }),
    redirectPath: (projectId, id) =>
      assetOpenPath("workflow_automation", projectId, id),
  };
}

function waitingCount(source: ProjectConnection): string {
  const count = (source.waiting_events ?? 0).toLocaleString(getActiveLocale());
  return source.waiting_events_capped ? `${count}+` : count;
}

/**
 * Received input that waits because nothing reads it: says so plainly and
 * offers the one fix, a pipeline for this connection, or links the paused one.
 */
export function WaitingEvents({
  source,
  projectId,
  onCreate,
}: {
  source: ProjectConnection;
  projectId: string;
  onCreate: () => void;
}) {
  if (!source.waiting_events || !source.waiting_reason) return null;
  return (
    <div
      role="status"
      className="space-y-2 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm dark:border-amber-700 dark:bg-amber-950"
    >
      {source.waiting_reason === "listener_paused" ? (
        <p>
          {defineSourceText(
            "{value0} events waiting because the pipeline that reads them is paused.",
            { value0: waitingCount(source) },
          )}{" "}
          {source.waiting_pipeline_id && (
            <Link
              className="text-primary hover:underline"
              to={assetOpenPath(
                "workflow_automation",
                projectId,
                source.waiting_pipeline_id,
              )}
            >
              {defineSourceText("Open the paused pipeline")}
            </Link>
          )}
        </p>
      ) : (
        <>
          <p>
            {defineSourceText("{value0} events waiting, no pipeline listens.", {
              value0: waitingCount(source),
            })}
          </p>
          <Button size="sm" onClick={onCreate}>
            {defineSourceText("Create a pipeline for this connection")}
          </Button>
        </>
      )}
    </div>
  );
}

/**
 * "Used by": a connection only holds a sign-in, so its data comes in when a
 * pipeline that uses it runs. Lists those pipelines, or says plainly that
 * none does yet and offers to create one.
 */
export function PipelinesUsingConnection({
  pipelines,
  error,
  projectId,
  onRetry,
  onCreate,
}: {
  pipelines: ConnectionPipeline[] | null;
  error: string | null;
  projectId: string;
  onRetry: () => void;
  /** Absent when the waiting-events notice already offers the action. */
  onCreate?: () => void;
}) {
  return (
    <section className="space-y-2" aria-labelledby="connection-used-by">
      <h2 id="connection-used-by" className="text-base font-semibold">
        {defineSourceText("Used by")}
      </h2>
      {error ? (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span role="alert" className="text-destructive">
            {error}
          </span>
          <Button variant="outline" size="sm" onClick={onRetry}>
            {defineSourceText("Try again")}
          </Button>
        </div>
      ) : pipelines === null ? (
        <p className="text-sm text-muted-foreground">
          {defineSourceText("Loading pipelines…")}
        </p>
      ) : pipelines.length === 0 ? (
        <div className="space-y-2 text-sm">
          <p className="text-muted-foreground">
            {defineSourceText("No pipeline uses this connection yet.")}
          </p>
          {onCreate && (
            <Button variant="outline" size="sm" onClick={onCreate}>
              {defineSourceText("Create a pipeline for this connection")}
            </Button>
          )}
        </div>
      ) : (
        <ul className="max-h-60 divide-y overflow-y-auto rounded-md border text-sm">
          {pipelines.map((pipeline) => (
            <li key={pipeline.id} className="flex items-center gap-2 px-3 py-2">
              <Link
                className="min-w-0 flex-1 truncate text-primary hover:underline"
                title={pipeline.name}
                to={assetOpenPath("workflow_automation", projectId, pipeline.id)}
              >
                {pipeline.name}
              </Link>
              {!pipeline.triggers_enabled && (
                <span className="shrink-0 text-xs text-muted-foreground">
                  {defineSourceText("Paused")}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Waiting input, the pipelines that use the connection, and creating one. */
export function ConnectionUsedBy({
  source,
  projectId,
}: {
  source: ProjectConnection;
  projectId: string;
}) {
  const { data, error, reload } = usePolledGet<ConnectionPipeline[]>(
    `/connectors/${encodeURIComponent(source.id)}/pipelines`,
    null,
  );
  const [nameTarget, setNameTarget] = useState<NamedCreateAction | null>(null);
  const action = useMemo(
    () => connectionPipelineAction(source.id, source.display_name),
    [source.id, source.display_name],
  );
  const create = () => setNameTarget(action);
  return (
    <>
      <WaitingEvents source={source} projectId={projectId} onCreate={create} />
      <PipelinesUsingConnection
        pipelines={data}
        error={error}
        projectId={projectId}
        onRetry={reload}
        onCreate={
          source.waiting_events && source.waiting_reason === "no_listener"
            ? undefined
            : create
        }
      />
      <ProjectWorkspaceDialogs
        projectId={projectId}
        renameTarget={null}
        setRenameTarget={() => undefined}
        publishTarget={null}
        setPublishTarget={() => undefined}
        nameTarget={nameTarget}
        setNameTarget={setNameTarget}
        openDialog={null}
        setOpenDialog={() => undefined}
        pickTarget={null}
        setPickTarget={() => undefined}
        reload={reload}
      />
    </>
  );
}
