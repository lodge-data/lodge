import { useMemo, useState } from "react";

import type { ReactNode } from "react";
import { IconTrash } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { cn } from "@/lib/utils";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";
import type { CapabilitySpec, RoleDefinition } from "./accessControlTypes";
import type { RoleDraft } from "./roleDraft";
import { Field, fieldClass } from "@/components/ui/field";
import { PageHeader } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";
import { Section } from "@/components/ui/section";

const GRADE_TONES: Record<string, "neutral" | "accent" | "warn"> = {
  read: "neutral",
  write: "accent",
  govern: "warn",
};

const DOMAIN_LABELS: Record<string, LocalizedText> = {
  project: defineText("Project access"),
  asset: defineText("Assets and workspaces"),
  app: defineText("Custom apps"),
  publication: defineText("Publishing"),
  ontology_data: defineText("Ontology data"),
  ontology_schema: defineText("Ontology design"),
  agent: defineText("Agent"),
  ontology: defineText("Data and ontology"),
  pipeline: defineText("Pipelines"),
  operation: defineText("Operations"),
  transform: defineText("Transforms"),
  branch: defineText("Branches"),
  connector: defineText("Connectors"),
  tenant: defineText("Tenant administration"),
  security: defineText("Security and audit"),
  marking: defineText("Data classifications"),
};

interface Props {
  draft: RoleDraft;
  onDraftChange: (draft: RoleDraft) => void;
  capabilities: CapabilitySpec[];
  projects: Array<{ id: string; name: string }>;
  /** False for a built-in role or a caller without tenant.user.manage. */
  editable: boolean;
  canManage: boolean;
  saving: boolean;
  onSave: () => void;
  onDelete: (role: RoleDefinition) => void;
  onDuplicate: (role: RoleDefinition) => void;
  onCancel: () => void;
  /** Who holds the role, shown between the details and the permissions. */
  holders?: ReactNode;
}

/**
 * One role's complete definition. Read-only for built-in roles and for
 * callers who may read roles but not manage them; an editor otherwise.
 * Read-only mode lists exactly what the role carries, reserved authority
 * included, so a built-in role is fully inspectable even though it cannot
 * be changed.
 */
export function RoleDefinitionPanel({
  draft,
  onDraftChange,
  capabilities,
  projects,
  editable,
  canManage,
  saving,
  onSave,
  onDelete,
  onDuplicate,
  onCancel,
  holders,
}: Props) {
  const { t: i18nT } = useI18n();
  const { mayConfer } = useAdminCan();
  // A capability is changeable here only when it is not reserved and the
  // caller holds it: the ceiling create_role and update_role enforce.
  const offered = (spec: CapabilitySpec) =>
    !spec.reserved && mayConfer(spec.name);
  const [query, setQuery] = useState("");
  const [onlyIncluded, setOnlyIncluded] = useState(false);
  const { role } = draft;
  const creating = role === null;
  const showOnlyIncluded = !editable || onlyIncluded;
  const set = (patch: Partial<RoleDraft>) =>
    onDraftChange({ ...draft, ...patch });

  const catalogByName = useMemo(
    () => new Map(capabilities.map((spec) => [spec.name, spec])),
    [capabilities],
  );

  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const grouped = new Map<string, CapabilitySpec[]>();
    const listed = capabilities.filter(
      (spec) =>
        (draft.scope === "tenant" || spec.scope === "project") &&
        // A reserved capability is never offered to a custom role; it shows
        // only where a built-in role already carries it.
        (!spec.reserved || draft.capabilities.has(spec.name)) &&
        (!showOnlyIncluded || draft.capabilities.has(spec.name)) &&
        (!needle ||
          `${spec.name} ${spec.domain} ${spec.description}`
            .toLowerCase()
            .includes(needle)),
    );
    for (const spec of listed) {
      const current = grouped.get(spec.domain) ?? [];
      current.push(spec);
      grouped.set(spec.domain, current);
    }
    return [...grouped.entries()];
  }, [capabilities, draft.capabilities, draft.scope, query, showOnlyIncluded]);

  // A capability the role carries that the catalog no longer describes still
  // belongs to its definition; list it rather than hide it.
  const uncatalogued = [...draft.capabilities]
    .filter((name) => !catalogByName.has(name))
    .sort();

  const toggle = (name: string) => {
    const next = new Set(draft.capabilities);
    if (next.has(name)) next.delete(name);
    else next.add(name);
    set({ capabilities: next });
  };

  const toggleSection = (specs: CapabilitySpec[]) => {
    const changeable = specs.filter(offered);
    const next = new Set(draft.capabilities);
    const allSelected = changeable.every((spec) => next.has(spec.name));
    for (const spec of changeable) {
      if (allSelected) next.delete(spec.name);
      else next.add(spec.name);
    }
    set({ capabilities: next });
  };

  const projectName = draft.projectId
    ? (projects.find((project) => project.id === draft.projectId)?.name ??
      draft.projectId)
    : null;
  const valid =
    draft.name.trim() !== "" &&
    draft.key.trim() !== "" &&
    draft.capabilities.size > 0;

  const applies =
    draft.scope === "tenant"
      ? i18nT("Every project in tenant")
      : projectName
        ? i18nT("Only {value0}", { value0: projectName })
        : i18nT("Projects where granted");
  return (
    <>
      <PageHeader
        title={creating ? i18nT("New role") : draft.name}
        meta={
          <>
            <Pill tone="accent">
              {draft.scope === "tenant"
                ? i18nT("Tenant-wide")
                : i18nT("Project")}
            </Pill>
            {role?.builtin && <Pill>{i18nT("Built in")}</Pill>}
            {draft.key && (
              <code className="text-caption text-muted-foreground">
                {draft.key}
              </code>
            )}
          </>
        }
        description={!editable ? draft.description || undefined : undefined}
        actions={
          <>
            {canManage && role && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => onDuplicate(role)}
              >
                {i18nT("Duplicate")}
              </Button>
            )}
            {editable && role && (
              <Button
                size="sm"
                variant="ghost"
                className="text-muted-foreground hover:text-destructive"
                onClick={() => onDelete(role)}
              >
                <IconTrash size={14} />
                {i18nT("Delete")}
              </Button>
            )}
          </>
        }
      />
      {editable ? (
        <Section
          title={i18nT("Details")}
          description={i18nT("What the role is called and where it applies.")}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={i18nT("Role name")}>
              <input
                className={fieldClass}
                value={draft.name}
                onChange={(event) => {
                  const name = event.target.value;
                  set(
                    creating && !draft.key
                      ? {
                          name,
                          key: name.toLowerCase().replace(/[^a-z0-9]+/g, "_"),
                        }
                      : { name },
                  );
                }}
              />
            </Field>
            <Field
              label={i18nT("Stable key")}
              help={
                creating
                  ? i18nT(
                      "Used by integrations. It cannot change after the role is created.",
                    )
                  : undefined
              }
            >
              <input
                className={`${fieldClass} font-mono`}
                value={draft.key}
                disabled={!creating}
                onChange={(event) => set({ key: event.target.value })}
              />
            </Field>
            <Field label={i18nT("Description")} className="sm:col-span-2">
              <input
                className={fieldClass}
                value={draft.description}
                maxLength={512}
                onChange={(event) => set({ description: event.target.value })}
              />
            </Field>
            <Field label={i18nT("Applies to")}>
              <select
                className={fieldClass}
                value={draft.scope}
                disabled={!creating}
                onChange={(event) => {
                  const scope = event.target.value as "project" | "tenant";
                  // Dropping to project scope drops tenant-only capabilities,
                  // which a project role cannot hold.
                  const kept = new Set(
                    [...draft.capabilities].filter(
                      (name) =>
                        scope === "tenant" ||
                        catalogByName.get(name)?.scope === "project",
                    ),
                  );
                  set({ scope, capabilities: kept });
                }}
              >
                <option value="project">
                  {i18nT("Projects where granted")}
                </option>
                <option value="tenant">
                  {i18nT("Every project in tenant")}
                </option>
              </select>
            </Field>
            {draft.scope === "project" && (
              <Field label={i18nT("Engagement")}>
                <select
                  className={fieldClass}
                  value={draft.projectId}
                  disabled={!creating}
                  onChange={(event) => set({ projectId: event.target.value })}
                >
                  <option value="">
                    {i18nT("Available in every project")}
                  </option>
                  {projects.map((project) => (
                    <option key={project.id} value={project.id}>
                      {project.name}
                    </option>
                  ))}
                </select>
              </Field>
            )}
          </div>
        </Section>
      ) : (
        <Section title={i18nT("Details")}>
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-meta">
            <dt className="text-muted-foreground">{i18nT("Applies to")}</dt>
            <dd>{applies}</dd>
            {draft.scope === "project" && (
              <>
                <dt className="text-muted-foreground">
                  {i18nT("Shown to members as")}
                </dt>
                <dd>
                  {role?.public_label === "admin"
                    ? i18nT("Admin")
                    : i18nT("Member")}
                </dd>
              </>
            )}
          </dl>
          {role?.builtin && (
            <p className="mt-3 text-xs text-muted-foreground">
              {i18nT(
                "Built-in roles cannot be changed. Duplicate one to make an editable custom role.",
              )}
            </p>
          )}
        </Section>
      )}
      {holders}
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="mr-auto text-sm font-semibold">
          {i18nT("Permissions")}
        </h3>
        <Pill>
          {i18nT("{count, plural, one {# capability} other {# capabilities}}", {
            count: draft.capabilities.size,
          })}
        </Pill>
        {editable && (
          <label className="flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground">
            <input
              type="checkbox"
              checked={onlyIncluded}
              onChange={(event) => setOnlyIncluded(event.target.checked)}
            />
            {i18nT("Only included")}
          </label>
        )}
        <input
          className={`${fieldClass} w-56`}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={i18nT("Search permissions")}
          aria-label={i18nT("Find capability")}
        />
      </div>
      {groups.length === 0 && uncatalogued.length === 0 && (
        <p className="py-6 text-center text-xs text-muted-foreground">
          {i18nT("No capabilities match.")}
        </p>
      )}
      {groups.map(([domain, specs]) => {
        const changeable = specs.filter(offered);
        return (
          <Section
            key={domain}
            flush
            title={
              DOMAIN_LABELS[domain] ? i18nT(DOMAIN_LABELS[domain]) : domain
            }
            actions={
              editable &&
              changeable.length > 0 && (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => toggleSection(specs)}
                >
                  {changeable.every((spec) => draft.capabilities.has(spec.name))
                    ? i18nT("Clear section")
                    : i18nT("Select section")}
                </Button>
              )
            }
          >
            {specs.map((spec) => {
              const locked = !editable || !offered(spec);
              return (
                <label
                  key={spec.name}
                  className={cn(
                    "grid grid-cols-[18px_1fr_auto] items-start gap-3 border-t px-4 py-2.5 first:border-t-0",
                    locked
                      ? "cursor-default"
                      : "cursor-pointer hover:bg-surface-hover",
                  )}
                >
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={draft.capabilities.has(spec.name)}
                    disabled={locked}
                    onChange={() => toggle(spec.name)}
                  />
                  <span className="min-w-0">
                    <span className="block text-meta leading-5">
                      {spec.description}
                    </span>
                    <code className="block text-caption text-muted-foreground">
                      {spec.name}
                    </code>
                    {spec.reserved ? (
                      <span className="mt-0.5 block text-caption text-muted-foreground">
                        {i18nT(
                          "Reserved for the built-in administrator role; custom roles cannot carry it.",
                        )}
                      </span>
                    ) : (
                      editable &&
                      !mayConfer(spec.name) && (
                        <span className="mt-0.5 block text-caption text-muted-foreground">
                          {i18nT(
                            "You do not hold this, so you cannot add or remove it.",
                          )}
                        </span>
                      )
                    )}
                  </span>
                  <Pill tone={GRADE_TONES[spec.grade] ?? "neutral"}>
                    {spec.grade}
                  </Pill>
                </label>
              );
            })}
          </Section>
        );
      })}
      {uncatalogued.length > 0 && (
        <Section flush title={i18nT("Other")}>
          {uncatalogued.map((name) => (
            <div
              key={name}
              className="border-t px-4 py-2.5 font-mono text-xs first:border-t-0"
            >
              {name}
            </div>
          ))}
        </Section>
      )}
      {editable && (
        <div className="sticky bottom-0 z-[2] -mx-6 -mb-5 flex items-center justify-end gap-2 border-t bg-background/95 px-6 py-3 backdrop-blur">
          <Button size="sm" variant="ghost" onClick={onCancel}>
            {creating ? i18nT("Cancel") : i18nT("Revert")}
          </Button>
          <Button size="sm" disabled={saving || !valid} onClick={onSave}>
            {creating ? i18nT("Create role") : i18nT("Save role")}
          </Button>
        </div>
      )}
    </>
  );
}
