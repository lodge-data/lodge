import type { OrganizationProject } from "@/hooks/useOrganizationProjects";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";
import { useProjectEntityTypes } from "./useProjectEntityTypes";

export interface LinkSide {
  /** Project that owns the kind; null is this project. */
  projectId: string | null;
  typeName: string;
}

const SELECT_CLASS =
  "w-full rounded-md border border-border bg-background px-2 text-sm";

/**
 * One side of a link kind: the project that owns the kind, then the kind.
 * ``projectLocked`` shows the project without letting it change, because a
 * saved link kind keeps the project of each side.
 */
export function LinkEndpointField({
  label,
  side,
  homeTypeNames,
  projects,
  projectNames,
  projectLocked = false,
  onChange,
}: {
  label: string;
  side: LinkSide;
  homeTypeNames: string[];
  projects: OrganizationProject[];
  projectNames: Map<string, string>;
  projectLocked?: boolean;
  onChange: (side: LinkSide) => void;
}) {
  const { t: i18nT } = useI18n();
  const foreign = useProjectEntityTypes(side.projectId);
  const typeNames = side.projectId
    ? foreign.rows
        .filter((type) => type.deprecated_at === null)
        .map((type) => type.name)
        .sort()
    : homeTypeNames;
  const options =
    side.typeName && side.typeName !== "*" && !typeNames.includes(side.typeName)
      ? [side.typeName, ...typeNames]
      : typeNames;
  const projectName = side.projectId
    ? (projectNames.get(side.projectId) ?? i18nT("another project"))
    : i18nT("This project");

  return (
    <div className="space-y-1.5 text-xs font-medium">
      <div>{label}</div>
      {projectLocked ? (
        <div className="text-xs font-normal text-muted-foreground">
          {i18nT("Project: {project}", { project: projectName })}
        </div>
      ) : (
        <select
          aria-label={i18nT("{side} project", { side: label })}
          className={`h-9 ${SELECT_CLASS}`}
          value={side.projectId ?? ""}
          onChange={(event) => {
            const projectId = event.target.value || null;
            onChange({ projectId, typeName: projectId ? "" : "*" });
          }}
        >
          <option value="">{i18nT("This project")}</option>
          {projects.map((project) => (
            <option key={project.id} value={project.id}>
              {project.name}
            </option>
          ))}
        </select>
      )}
      {side.projectId && foreign.loading ? (
        <div role="status" aria-label={i18nT("Loading kinds")}>
          <Skeleton className="h-9" />
        </div>
      ) : (
        <select
          aria-label={i18nT("{side} kind", { side: label })}
          className={`h-9 ${SELECT_CLASS}`}
          value={side.typeName}
          onChange={(event) =>
            onChange({ projectId: side.projectId, typeName: event.target.value })
          }
        >
          {side.projectId ? (
            <option value="" disabled>
              {i18nT("Choose a kind")}
            </option>
          ) : (
            <option value="*">{i18nT("Any kind")}</option>
          )}
          {options.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      )}
      {side.projectId && foreign.error ? (
        <p className="text-xs font-normal text-destructive">{foreign.error}</p>
      ) : null}
      {side.projectId && !foreign.loading && !foreign.error && typeNames.length === 0 ? (
        <p className="text-xs font-normal text-muted-foreground">
          {i18nT("{project} has no kinds yet.", { project: projectName })}
        </p>
      ) : null}
    </div>
  );
}
