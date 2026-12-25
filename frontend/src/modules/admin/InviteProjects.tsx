import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import { useI18n } from "@/lib/i18n";
import { listMembers, type ProjectRole } from "@/modules/members/api";

interface ProjectOption {
  id: string;
  name: string;
  tenant_id: string | null;
  effective_capabilities: string[];
}

export type ProjectSelections = Record<string, string | null>;

export function InviteProjects({
  tenantId,
  selections,
  onChange,
}: {
  tenantId: string | null;
  selections: ProjectSelections;
  onChange: (selections: ProjectSelections) => void;
}) {
  const { t } = useI18n();
  const [projects, setProjects] = useState<ProjectOption[]>([]);
  const [roles, setRoles] = useState<Record<string, ProjectRole[]>>({});
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    apiFetch<ProjectOption[]>("/projects", { signal: controller.signal })
      .then((result) => setProjects(result))
      .catch((err) => {
        if (!controller.signal.aborted)
          setError(
            err instanceof Error ? err.message : t("Failed to load projects"),
          );
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [t]);

  const available = projects.filter(
    (project) =>
      project.tenant_id === tenantId &&
      project.effective_capabilities.includes("project.member.manage"),
  );

  async function selectProject(projectId: string, checked: boolean) {
    if (!checked) {
      const next = { ...selections };
      delete next[projectId];
      onChange(next);
      return;
    }
    setError(null);
    onChange({ ...selections, [projectId]: null });
    try {
      const options = (await listMembers(projectId)).role_options;
      setRoles((current) => ({ ...current, [projectId]: options }));
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to load project roles"),
      );
    }
  }

  return (
    <fieldset className="flex min-w-0 flex-col gap-1 text-xs font-medium">
      <legend>{t("Projects")}</legend>
      <p className="font-normal text-muted-foreground">
        {t(
          "Choose projects and a role for each. You can also invite without project access.",
        )}
      </p>
      {loading ? <p role="status">{t("Loading projects...")}</p> : null}
      {error ? (
        <p role="alert" className="text-destructive">
          {error}
        </p>
      ) : null}
      {!loading && !error && available.length === 0 ? (
        <p className="font-normal text-muted-foreground">
          {t("No projects available to manage.")}
        </p>
      ) : null}
      <div className="max-h-48 overflow-y-auto">
        {available.map((project) => (
          <div key={project.id} className="flex items-center gap-2 py-1">
            <label className="flex min-w-0 flex-1 items-center gap-2">
              <input
                type="checkbox"
                checked={project.id in selections}
                onChange={(event) =>
                  void selectProject(project.id, event.target.checked)
                }
              />
              <span className="truncate">{project.name}</span>
            </label>
            {project.id in selections ? (
              <select
                aria-label={t("Role for {value0}", { value0: project.name })}
                className="max-w-40 rounded border border-border bg-background px-2 py-1"
                value={selections[project.id] ?? ""}
                onChange={(event) =>
                  onChange({
                    ...selections,
                    [project.id]: event.target.value || null,
                  })
                }
              >
                <option value="">{t("Choose role")}</option>
                {(roles[project.id] ?? []).map((role) => (
                  <option key={role.id} value={role.id}>
                    {role.name}
                  </option>
                ))}
              </select>
            ) : null}
          </div>
        ))}
      </div>
    </fieldset>
  );
}
