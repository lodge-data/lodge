import { useI18n } from "@/lib/i18n";
import type { RelationshipTargetContext } from "./foreignRelationshipTargets";
import {
  readsSourceRecords,
  type RelationshipMappingDraft,
} from "./mappingDraftRelationships";
import { NO_SOURCE_RECORDS, useSourceRecordKinds } from "./sourceRecords";

const SELECT_CLASS = "h-8 rounded border border-border bg-background px-2";
const RECORD_IDS = "records";

/**
 * What the source column of a row matched by identifier holds: the identifier
 * itself, or ids of records (in this project or another readable one) whose
 * claim in the chosen identifier type is matched instead.
 */
export function SourceRecordFields({
  entry,
  context,
  disabled,
  onChange,
}: {
  entry: RelationshipMappingDraft;
  context: RelationshipTargetContext;
  disabled: boolean;
  onChange: (patch: Partial<RelationshipMappingDraft>) => void;
}) {
  const { t: i18nT } = useI18n();
  const byRecord = readsSourceRecords(entry);
  const projectId = entry.source_record_project_id ?? null;
  const kinds = useSourceRecordKinds(
    byRecord ? (projectId ?? context.projectId) : null,
  );
  const kind = entry.source_record_entity_type ?? "";
  const kindListed = kinds.kinds.includes(kind);
  const listedProject = context.readableProjects.find(
    (project) => project.id === projectId,
  );
  const projectName =
    projectId === null
      ? i18nT("This project")
      : (listedProject?.name ?? i18nT("another project"));

  return (
    <div className="space-y-2">
      <div className="grid gap-2 md:grid-cols-3">
        <select
          value={byRecord ? RECORD_IDS : ""}
          onChange={(event) =>
            onChange(
              event.target.value === RECORD_IDS
                ? { source_record_entity_type: "", source_record_project_id: null }
                : NO_SOURCE_RECORDS,
            )
          }
          disabled={disabled}
          aria-label={i18nT("Source column holds")}
          className={SELECT_CLASS}
        >
          <option value="">{i18nT("Column holds the identifier")}</option>
          <option value={RECORD_IDS}>{i18nT("Column holds record ids")}</option>
        </select>
        {byRecord ? (
          <>
            <select
              value={projectId ?? ""}
              onChange={(event) =>
                onChange({
                  source_record_project_id: event.target.value || null,
                  source_record_entity_type: "",
                })
              }
              disabled={disabled}
              aria-label={i18nT("Project of the named records")}
              className={SELECT_CLASS}
            >
              <option value="">{i18nT("This project")}</option>
              {projectId && !listedProject ? (
                <option value={projectId}>{i18nT("another project")}</option>
              ) : null}
              {context.readableProjects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>
            <select
              value={kind}
              onChange={(event) =>
                onChange({ source_record_entity_type: event.target.value })
              }
              disabled={disabled || kinds.loading}
              aria-label={i18nT("Kind of the named records")}
              className={`${SELECT_CLASS} font-mono`}
            >
              <option value="">{i18nT("Kind of the named records")}</option>
              {kind && !kindListed ? <option value={kind}>{kind}</option> : null}
              {kinds.kinds.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </>
        ) : null}
      </div>
      {kinds.error ? (
        <p className="text-caption text-destructive" role="alert">
          {kinds.error}
        </p>
      ) : null}
      {byRecord ? (
        <p className="text-caption text-muted-foreground">
          {i18nT(
            "Each row uses the identifier its {kind} record in {project} holds. Rows naming no readable record, or a record with no identifier or several, are counted as unresolved.",
            {
              kind: kind || i18nT("named"),
              project: projectName,
            },
          )}
        </p>
      ) : null}
    </div>
  );
}
