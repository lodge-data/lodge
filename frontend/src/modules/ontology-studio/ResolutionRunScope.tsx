import { CROSS_PROJECT_TEXT } from "./crossProjectResolutionText";
import { useEffect, useMemo, useState } from "react";

import { useOrganizationProjects } from "@/hooks/useOrganizationProjects";
import { useI18n } from "@/lib/i18n";
import {
  PROJECT_SCOPE,
  crossProjectLinkKinds,
  type ResolutionRunScopeChoice,
} from "./crossProjectResolution";
import { listRelationshipTypesDetailed, type RelationshipTypeDetail } from "./schemaApi";

export function ResolutionRunScope({
  mode,
  projectId,
  entityTypeName,
  entityTypeLabel,
  scope,
  onScopeChange,
}: {
  mode: "edit" | "run";
  projectId: string;
  entityTypeName: string;
  entityTypeLabel: string;
  scope: ResolutionRunScopeChoice;
  onScopeChange: (scope: ResolutionRunScopeChoice) => void;
}) {
  const { t } = useI18n();
  const choosing = mode === "run" && scope.other;
  const { projects, error: projectsError } = useOrganizationProjects(
    projectId,
    "ontology.data.read",
    choosing,
  );
  const [types, setTypes] = useState<RelationshipTypeDetail[]>([]);
  const [typesError, setTypesError] = useState<string | null>(null);
  const [typesLoaded, setTypesLoaded] = useState(false);

  useEffect(() => {
    if (!choosing) return;
    const controller = new AbortController();
    setTypesError(null);
    setTypesLoaded(false);
    listRelationshipTypesDetailed(projectId, controller.signal)
      .then((rows) => {
        if (controller.signal.aborted) return;
        setTypes(rows);
        setTypesLoaded(true);
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        setTypes([]);
        setTypesError(cause instanceof Error ? cause.message : String(cause));
      });
    return () => controller.abort();
  }, [choosing, projectId]);

  const linkKinds = useMemo(
    () =>
      scope.targetProjectId
        ? crossProjectLinkKinds(types, entityTypeName, scope.targetProjectId)
        : [],
    [entityTypeName, scope.targetProjectId, types],
  );

  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-base font-semibold">What should this setup resolve?</h3>
        <p className="mt-1 text-sm text-muted-foreground">Choose the boundary before deciding how records are matched.</p>
      </div>
      <ScopeOption
        checked={!choosing}
        onSelect={() => onScopeChange(PROJECT_SCOPE)}
        title={`Every ${entityTypeLabel} in this project`}
        detail={`Project-wide, regardless of source. Only ${entityTypeLabel} records are included.`}
      />
      {mode === "run" ? (
        <ScopeOption
          checked={choosing}
          onSelect={() => onScopeChange({ ...PROJECT_SCOPE, other: true })}
          title={t(CROSS_PROJECT_TEXT.matchOther)}
          detail={t(
            CROSS_PROJECT_TEXT.matchOtherDetail,
            { type: entityTypeLabel },
          )}
        />
      ) : null}
      {choosing ? (
        <div className="grid gap-3 border border-border p-3 sm:grid-cols-2">
          <label className="text-xs font-medium">
            {t(CROSS_PROJECT_TEXT.otherProject)}
            <select
              aria-label={t(CROSS_PROJECT_TEXT.otherProject)}
              className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
              value={scope.targetProjectId}
              onChange={(event) =>
                onScopeChange({
                  ...PROJECT_SCOPE,
                  other: true,
                  targetProjectId: event.target.value,
                  targetProjectName:
                    projects.find((project) => project.id === event.target.value)
                      ?.name ?? "",
                })
              }
            >
              <option value="">{t(CROSS_PROJECT_TEXT.chooseProject)}</option>
              {projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>
          </label>
          <label className="text-xs font-medium">
            {t(CROSS_PROJECT_TEXT.linkKind)}
            <select
              aria-label={t(CROSS_PROJECT_TEXT.linkKind)}
              className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
              disabled={!scope.targetProjectId || linkKinds.length === 0}
              value={scope.linkRelationshipType}
              onChange={(event) => {
                const kind = linkKinds.find(
                  (candidate) => candidate.name === event.target.value,
                );
                onScopeChange({
                  ...scope,
                  linkRelationshipType: event.target.value,
                  linkLabel: kind ? kind.display_name || kind.name : "",
                });
              }}
            >
              <option value="">{t(CROSS_PROJECT_TEXT.chooseLinkKind)}</option>
              {linkKinds.map((kind) => (
                <option key={kind.id} value={kind.name}>
                  {kind.display_name || kind.name}
                </option>
              ))}
            </select>
          </label>
          {projectsError || typesError ? (
            <p role="alert" className="text-xs text-destructive sm:col-span-2">
              {projectsError ?? typesError}
            </p>
          ) : typesLoaded && scope.targetProjectId && linkKinds.length === 0 ? (
            <p className="text-xs text-muted-foreground sm:col-span-2">
              {t(
                CROSS_PROJECT_TEXT.noLinkKind,
                { type: entityTypeLabel },
              )}
            </p>
          ) : null}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">Source-only resolution is not available for this run type, so this setup will not imply a boundary the runtime cannot enforce.</p>
      )}
    </div>
  );
}

function ScopeOption({
  checked,
  onSelect,
  title,
  detail,
}: {
  checked: boolean;
  onSelect: () => void;
  title: string;
  detail: string;
}) {
  return (
    <label
      className={`block cursor-pointer border p-4 ${checked ? "selection-glass" : "border-border"}`}
    >
      <span className="flex items-start gap-3">
        <input
          type="radio"
          name="resolution-scope"
          checked={checked}
          onChange={onSelect}
          className="mt-1"
        />
        <span>
          <span className="block text-sm font-medium">{title}</span>
          <span className="mt-1 block text-xs text-muted-foreground">{detail}</span>
        </span>
      </span>
    </label>
  );
}
