import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import { connectionActionLabel } from "./helpers";
import { RESOURCE_FIELDS, type ConnectionAccess } from "./types";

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
      const stored = (config.resource_labels as Record<string, string> | undefined) ?? {};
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
          [defineSourceText("Project"), projectName],
          [
            defineSourceText("Who can use it"),
            defineSourceText("Members of this project who can use connections"),
          ],
          [
            defineSourceText("Permissions"),
            projectConnection.actions
              .map((action) => connectionActionLabel(action, spec))
              .join(", "),
          ],
          [
            defineSourceText("Unattended pipelines"),
            defineSourceText("As your organization's connection settings allow"),
          ],
        ]}
      />
    );
  const facts: [string, string | undefined][] = [
    [defineSourceText("Project"), projectName],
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
      access.allowed_actions.map((action) => connectionActionLabel(action, spec)).join(", "),
    ],
    [
      defineSourceText("Unattended pipelines"),
      access.audience === "personal"
        ? defineSourceText("Only my own")
        : access.background_enabled
          ? defineSourceText("Allowed")
          : defineSourceText("Not allowed"),
    ],
    ...(resources.length
      ? [[defineSourceText("Resources"), resources.join("; ")] as [string, string]]
      : []),
  ];
  return <ReviewFacts facts={facts} />;
}

function ReviewFacts({ facts }: { facts: [string, string | undefined][] }) {
  return (
    <dl className="max-h-64 divide-y overflow-y-auto border-y text-sm">
      {facts.map(([label, value]) => (
        <div
          className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3 py-2"
          key={label}
        >
          <dt>{label}</dt>
          <dd className="whitespace-pre-wrap break-words text-right">
            {value}
          </dd>
        </div>
      ))}
    </dl>
  );
}
