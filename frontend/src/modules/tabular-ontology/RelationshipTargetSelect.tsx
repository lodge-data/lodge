import { useI18n } from "@/lib/i18n";
import type { TabularOntologyMapping } from "./api";
import {
  soleLinkTypeFor,
  targetOptionsFor,
  type RelationshipTargetContext,
} from "./foreignRelationshipTargets";
import { identifierTargetPatch } from "./identifierTargets";
import { NO_SOURCE_RECORDS } from "./sourceRecords";
import {
  isIdentifierTarget,
  type RelationshipMappingDraft,
} from "./mappingDraftRelationships";

/** The select value of the "Match by identifier" choice. */
export const IDENTIFIER_TARGET_VALUE = "identifier:";

function mappingLabel(mapping: TabularOntologyMapping): string {
  return String(mapping.mapping_config.display_name || mapping.name);
}

function identityColumns(mapping: TabularOntologyMapping | null): string[] {
  const value = mapping?.mapping_config.identity_columns;
  return Array.isArray(value)
    ? value.filter((column): column is string => typeof column === "string")
    : [];
}

/**
 * Picks the target of one relationship row: a mapping, or matching by
 * identifier. Options from other projects are grouped by project. Choosing a
 * mapping records the project with it and, when exactly one link kind
 * targets it, fills the link kind.
 */
export function RelationshipTargetSelect({
  entry,
  context,
  localCandidates,
  disabled,
  onChange,
}: {
  entry: RelationshipMappingDraft;
  context: RelationshipTargetContext;
  localCandidates: TabularOntologyMapping[];
  disabled: boolean;
  onChange: (patch: Partial<RelationshipMappingDraft>) => void;
}) {
  const { t: i18nT } = useI18n();
  const options = targetOptionsFor(
    entry.relationship_type,
    context,
    localCandidates,
  );
  const byIdentifier = isIdentifierTarget(entry);
  const value = byIdentifier
    ? IDENTIFIER_TARGET_VALUE
    : entry.target_mapping_id
      ? `${entry.target_project_id ?? ""}:${entry.target_mapping_id}`
      : "";
  const listed =
    byIdentifier ||
    options.local.some((mapping) => `:${mapping.id}` === value) ||
    options.foreign.some((group) =>
      group.mappings.some((mapping) => `${group.projectId}:${mapping.id}` === value),
    );

  function choose(raw: string) {
    if (raw === IDENTIFIER_TARGET_VALUE) {
      onChange(identifierTargetPatch(entry, context.linkTypes));
      return;
    }
    const [projectPart, mappingId] = raw.split(":");
    const projectId = projectPart || null;
    const pool = projectId
      ? (options.foreign.find((group) => group.projectId === projectId)
          ?.mappings ?? [])
      : options.local;
    const next = pool.find((mapping) => mapping.id === mappingId) ?? null;
    const linkType =
      projectId && next
        ? soleLinkTypeFor(projectId, next, context.linkTypes)
        : null;
    // Repoint every target field, or the stale table and type from the
    // previous target contradict the new mapping.
    onChange({
      target_identifier_namespace: null,
      ...NO_SOURCE_RECORDS,
      target_mapping_id: next?.id ?? null,
      target_project_id: next ? projectId : null,
      target_identity_columns: identityColumns(next),
      target_datatable_id: next?.datatable_id ?? null,
      target_entity_type:
        entry.target_entity_type && next
          ? String(next.mapping_config.entity_type ?? "")
          : null,
      ...(linkType && linkType !== entry.relationship_type
        ? { relationship_type: linkType }
        : {}),
    });
  }

  return (
    <select
      value={value}
      onChange={(event) => choose(event.target.value)}
      disabled={disabled}
      aria-label={i18nT("Target mapping")}
      className="h-8 rounded border border-border bg-background px-2"
    >
      <option value="">{i18nT("Target mapping")}</option>
      <option value={IDENTIFIER_TARGET_VALUE}>
        {i18nT("Match by identifier")}
      </option>
      {value && !listed ? (
        <option value={value}>
          {entry.target_project_id
            ? i18nT("Saved target in another project")
            : i18nT("Saved target")}
        </option>
      ) : null}
      {options.local.length > 0 && options.foreign.length > 0 ? (
        <optgroup label={i18nT("This project")}>
          {options.local.map((mapping) => (
            <option key={mapping.id} value={`:${mapping.id}`}>
              {mappingLabel(mapping)}
            </option>
          ))}
        </optgroup>
      ) : (
        options.local.map((mapping) => (
          <option key={mapping.id} value={`:${mapping.id}`}>
            {mappingLabel(mapping)}
          </option>
        ))
      )}
      {options.foreign.map((group) => (
        <optgroup key={group.projectId} label={group.projectName}>
          {group.mappings.map((mapping) => (
            <option
              key={mapping.id}
              value={`${group.projectId}:${mapping.id}`}
            >
              {mappingLabel(mapping)}
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  );
}
