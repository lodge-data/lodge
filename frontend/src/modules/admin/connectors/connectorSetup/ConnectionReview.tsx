import type { ReactNode } from "react";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import { connectionActionLabel } from "./helpers";
import { listsTables } from "./databaseTables";
import { RESOURCE_FIELDS, type ConnectionAccess } from "./types";

const INLINE_PERMISSION_LIMIT = 3;

export function ConnectionReview({
  spec,
  config,
  access,
  projects,
  projectId,
  projectConnection,
}: {
  spec: ConnectorTypeSpec;
  config: SchemaFormValue;
  access: ConnectionAccess;
  projects: { id: string; name: string }[];
  projectId: string;
  /** Set when no personal account is created: the connection belongs to the
   *  project, so per-account sharing and grants do not apply. Lists what it
   *  may do. */
  projectConnection?: { actions: string[] };
}) {
  const fields = RESOURCE_FIELDS[spec.connector_type] ?? [];
  const resources = fields
    .filter((field) => field !== "drive_id")
    .map((field) => {
      const value = config[field];
      if (!value || (Array.isArray(value) && value.length === 0))
        return defineSourceText("Everything authorized during sign-in");
      const values = Array.isArray(value) ? value : [value];
      // Names travel with the config as the picker chose them.
      const stored =
        (config.resource_labels as Record<string, string> | undefined) ?? {};
      const names = values.map((item) => stored[String(item)]);
      return names.every(Boolean)
        ? names.join(", ")
        : defineSourceText("{count} selected", { count: values.length });
    });
  const projectName = projects.find((project) => project.id === projectId)?.name;
  if (projectConnection)
    return (
      <ReviewFacts
        facts={[
          ...(projectName
            ? ([[defineSourceText("Project"), projectName]] as [
                string,
                ReactNode,
              ][])
            : []),
          [
            defineSourceText("Who can use it"),
            defineSourceText("Members of this project who can use connections"),
          ],
          [
            defineSourceText("Permissions"),
            <PermissionsSummary
              actions={projectConnection.actions}
              spec={spec}
            />,
          ],
          [
            defineSourceText("Unattended pipelines"),
            defineSourceText("As your organization's connection settings allow"),
          ],
        ]}
      />
    );
  const facts: [string, ReactNode][] = [
    ...(projectName
      ? ([[defineSourceText("Project"), projectName]] as [string, ReactNode][])
      : []),
    [
      defineSourceText("Who can use it"),
      access.audience === "personal"
        ? defineSourceText("Only me")
        : access.audience === "tenant"
          ? defineSourceText("This organization")
          : projects
              .filter((project) => access.project_ids.includes(project.id))
              .map((project) => project.name)
              .join(", "),
    ],
    [
      defineSourceText("Permissions"),
      <PermissionsSummary actions={access.allowed_actions} spec={spec} />,
    ],
    [
      defineSourceText("Unattended pipelines"),
      access.audience === "personal"
        ? defineSourceText("Only my own")
        : access.background_enabled
          ? defineSourceText("Allowed")
          : defineSourceText("Not allowed"),
    ],
    ...(listsTables(spec) && Array.isArray(config.tables)
      ? ([[defineSourceText("Tables"), config.tables.join(", ")]] as [
          string,
          ReactNode,
        ][])
      : []),
    ...(resources.length
      ? ([[defineSourceText("Resources"), resources.join("; ")]] as [
          string,
          ReactNode,
        ][])
      : []),
  ];
  return <ReviewFacts facts={facts} />;
}

function PermissionsSummary({
  actions,
  spec,
}: {
  actions: string[];
  spec: ConnectorTypeSpec;
}) {
  const labels = actions.map((action) => connectionActionLabel(action, spec));
  if (labels.length <= INLINE_PERMISSION_LIMIT) {
    return <>{labels.join(", ")}</>;
  }
  const hasRead = actions.includes("read");
  const writeCount = actions.filter((action) => action !== "read").length;
  const summary =
    hasRead && writeCount > 0
      ? defineSourceText("Read + {count} write actions", { count: writeCount })
      : defineSourceText("{count} permissions", { count: labels.length });
  return (
    <details className="group text-right">
      <summary className="inline-flex cursor-pointer list-none items-center justify-end gap-2">
        <span>{summary}</span>
        <span className="text-xs text-muted-foreground underline underline-offset-2 group-hover:text-foreground">
          {defineSourceText("View all")}
        </span>
      </summary>
      <ul className="mt-2 grid max-h-36 grid-cols-2 gap-x-4 gap-y-1 overflow-y-auto rounded-md border bg-muted/30 px-2.5 py-2 text-left text-xs text-muted-foreground">
        {labels.map((label) => (
          <li className="truncate" key={label} title={label}>
            {label}
          </li>
        ))}
      </ul>
    </details>
  );
}

function ReviewFacts({ facts }: { facts: [string, ReactNode][] }) {
  return (
    <dl className="divide-y border-y text-sm">
      {facts.map(([label, value]) => (
        <div
          className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] items-start gap-3 py-2.5"
          key={label}
        >
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="min-w-0 break-words text-right">{value}</dd>
        </div>
      ))}
    </dl>
  );
}
