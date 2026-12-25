import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec } from "@/api/types";
import type { Project } from "@/hooks/useActiveProject";
import { defineSourceText } from "@/lib/i18n";
import { AddConnectorDialog } from "@/modules/admin/connectors/AddConnectorDialog";
import { ConnectionManager } from "@/modules/admin/connectors/connectorSetup/ConnectionManager";

export function ConnectionEntryPage({
  action,
}: {
  action: "connect" | "disconnect";
}) {
  const { connectorType, projectId } = useParams();
  const navigate = useNavigate();
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [open, setOpen] = useState(true);
  const [saved, setSaved] = useState(false);
  const [provider, setProvider] = useState<ConnectorTypeSpec | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    setProjects(null);
    setProvider(null);
    Promise.all([
      apiFetch<Project[]>("/projects", { signal: controller.signal }),
      apiFetch<ConnectorTypeSpec[]>("/connectors/types", {
        signal: controller.signal,
      }),
    ])
      .then(([availableProjects, types]) => {
        if (controller.signal.aborted) return;
        const spec = types.find(
          (item) => item.connector_type === connectorType,
        );
        if (!spec)
          throw new Error(
            defineSourceText("This connection is unavailable."),
          );
        setProvider(spec);
        setProjects(availableProjects);
      })
      .catch((err) => {
        if (!controller.signal.aborted)
          setError(
            err instanceof Error
              ? err.message
              : defineSourceText("Could not load projects."),
          );
      });
    return () => controller.abort();
  }, [retry, connectorType]);
  const project = projects?.find((item) => item.id === projectId);
  const base = `/connections/${encodeURIComponent(connectorType ?? "")}`;
  const returnTo = project ? `/projects/${project.id}/home` : "/";
  return (
    <main className="mx-auto flex w-full max-w-xl flex-col gap-4 p-6">
      <h1 className="text-lg font-semibold">
        {provider?.display_name ?? defineSourceText("Connected accounts")}
      </h1>
      {error ? (
        <div role="alert">
          <p>{error}</p>
          <button
            className="underline"
            onClick={() => setRetry((value) => value + 1)}
          >
            {defineSourceText("Try again")}
          </button>
        </div>
      ) : !projects ? (
        <p role="status">{defineSourceText("Loading…")}</p>
      ) : projects.length === 0 ? (
        <p>
          {defineSourceText(
            "Create a project in Lodge before connecting an account.",
          )}
        </p>
      ) : projectId && !project ? (
        <p role="alert">
          {defineSourceText(
            "This project is unavailable. Choose a project you can access.",
          )}
        </p>
      ) : saved ? (
        <p role="status">{defineSourceText("Connection saved.")}</p>
      ) : null}
      {projects && projects.length > 0 && (
        <label className="flex flex-col gap-1 text-sm">
          {defineSourceText("Project")}
          <select
            className="rounded border bg-background p-2"
            value={project?.id ?? ""}
            onChange={(event) => {
              setOpen(true);
              setSaved(false);
              navigate(`${base}/${action}/${event.target.value}`);
            }}
          >
            <option value="" disabled>
              {defineSourceText("Choose a project")}
            </option>
            {projects.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {project && !open && (
        <button
          className="self-start rounded border px-3 py-1 text-sm"
          onClick={() => setOpen(true)}
        >
          {action === "connect"
            ? defineSourceText("Connect account")
            : defineSourceText("Manage connections")}
        </button>
      )}
      <Link className="text-sm underline" to={returnTo}>
        {defineSourceText("Return to Lodge")}
      </Link>
      {project &&
        open &&
        connectorType &&
        (action === "connect" ? (
          <AddConnectorDialog
            key={project.id}
            projects={projects!}
            initialProjectId={project.id}
            initialConnectorType={connectorType}
            lockProjectId
            oauthNext={`${base}/connect/${project.id}`}
            onClose={() => setOpen(false)}
            onCreated={() => setSaved(true)}
          />
        ) : (
          <ConnectionManager
            key={project.id}
            projectId={project.id}
            projects={projects!}
            connectorType={connectorType}
            onClose={() => setOpen(false)}
            onConnect={() => navigate(`${base}/connect/${project.id}`)}
          />
        ))}
    </main>
  );
}
