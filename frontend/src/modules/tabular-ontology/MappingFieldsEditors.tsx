import { useId } from "react";
import { IconCirclePlus, IconTrash } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { RelationshipDateFields } from "./RelationshipDateFields";
import type { TabularOntologyMapping } from "./api";
import { PROPERTY_TYPES, type PropertyMappingDraft } from "./mappingDraft";
import { isLodgeMetadataColumn, slugifyEntityType } from "./mappingColumns";
import {
  isIdentifierTarget,
  type RelationshipMappingDraft,
} from "./mappingDraftRelationships";
import {
  foreignTargetMatchesLinkType,
  selectedTarget,
  type RelationshipTargetContext,
} from "./foreignRelationshipTargets";
import { IdentifierTargetFields } from "./IdentifierTargetFields";
import { RelationshipTargetSelect } from "./RelationshipTargetSelect";

export function PropertiesEditor({
  value,
  availableColumns,
  disabled,
  onChange,
}: {
  value: PropertyMappingDraft[];
  availableColumns: string[];
  disabled: boolean;
  onChange: (next: PropertyMappingDraft[]) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const usableColumns = availableColumns.filter(
    (column) => !isLodgeMetadataColumn(column),
  );
  const metadataColumnCount = availableColumns.filter(
    isLodgeMetadataColumn,
  ).length;
  const usedColumns = new Set(value.map((entry) => entry.column));

  function update(index: number, patch: Partial<PropertyMappingDraft>) {
    onChange(
      value.map((entry, i) => (i === index ? { ...entry, ...patch } : entry)),
    );
  }

  function addColumn(column = "") {
    const nextColumn =
      column ||
      usableColumns.find((candidate) => !usedColumns.has(candidate)) ||
      "";
    onChange([
      ...value,
      {
        property: nextColumn,
        column: nextColumn,
        type: "string",
      },
    ]);
  }

  function addRemainingColumns() {
    const existing = new Set(value.map((entry) => entry.column));
    const additions = usableColumns
      .filter((column) => !existing.has(column))
      .map((column): PropertyMappingDraft => ({
        property: slugifyEntityType(column),
        column,
        type: "string",
      }));
    onChange([...value, ...additions]);
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-medium">{i18nT("Properties")}</span>
        <span className="text-xs text-muted-foreground">
          {i18nRich("{value0} selected", { value0: value.length })}
        </span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="ml-auto h-7 text-xs"
          onClick={() => addColumn()}
          disabled={
            disabled || usableColumns.every((column) => usedColumns.has(column))
          }
        >
          <IconCirclePlus className="h-3 w-3" />
          {i18nRich("Add property")}
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 text-xs"
          onClick={addRemainingColumns}
          disabled={
            disabled || usableColumns.every((column) => usedColumns.has(column))
          }
        >
          {i18nT("Add remaining")}
        </Button>
      </div>
      {value.length === 0 ? (
        <div className="rounded border border-dashed border-border bg-background px-3 py-2 text-xs text-muted-foreground">
          {i18nT(
            "No properties yet. Add the source columns users should see on each ontology profile.",
          )}
        </div>
      ) : (
        <div className="space-y-1">
          {value.map((entry, index) => (
            <div
              key={`${entry.column}-${index}`}
              className="grid gap-2 rounded border border-border bg-background p-2 text-xs md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto_auto]"
            >
              <select
                value={entry.column}
                onChange={(event) => {
                  const column = event.target.value;
                  update(index, {
                    column,
                    property:
                      entry.property === entry.column ? column : entry.property,
                  });
                }}
                disabled={disabled}
                className="h-8 rounded border border-border bg-background px-2 font-mono"
              >
                <option value="">{i18nT("Source column")}</option>
                {usableColumns.map((column) => (
                  <option key={column} value={column}>
                    {column}
                  </option>
                ))}
              </select>
              <input
                value={entry.property}
                onChange={(event) =>
                  update(index, {
                    property: slugOrBlank(event.target.value),
                  })
                }
                disabled={disabled}
                className="h-8 rounded border border-border bg-background px-2 font-mono"
                placeholder={i18nT("property_name")}
              />
              <select
                value={entry.type}
                onChange={(event) =>
                  update(index, {
                    type: event.target.value as PropertyMappingDraft["type"],
                  })
                }
                disabled={disabled}
                className="h-8 rounded border border-border bg-background px-2"
              >
                {PROPERTY_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </select>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-8 w-8 p-0 text-muted-foreground"
                onClick={() => onChange(value.filter((_, i) => i !== index))}
                disabled={disabled}
                title={i18nT("Remove property")}
              >
                <IconTrash className="h-3.5 w-3.5" />
              </Button>
            </div>
          ))}
        </div>
      )}
      {metadataColumnCount > 0 && (
        <div className="rounded border border-border bg-background px-2 py-1 text-caption text-muted-foreground">
          {i18nRich(
            "Add remaining skips {value0} Lodge metadata {value1} such as document title/text fields. Those columns stay available on the source table but are not ontology profile properties.",
            {
              value0: metadataColumnCount,
              value1:
                metadataColumnCount === 1 ? i18nT("column") : i18nT("columns"),
            },
          )}
        </div>
      )}
    </div>
  );
}

export function RelationshipsEditor({
  value,
  availableColumns,
  candidateTargetMappings,
  targetContext,
  disabled,
  onChange,
}: {
  value: RelationshipMappingDraft[];
  availableColumns: string[];
  candidateTargetMappings: TabularOntologyMapping[];
  /** Link kinds and the mappings of other projects they can target. */
  targetContext: RelationshipTargetContext;
  disabled: boolean;
  onChange: (next: RelationshipMappingDraft[]) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const linkKindsId = useId();
  function update(index: number, patch: Partial<RelationshipMappingDraft>) {
    onChange(
      value.map((entry, i) => (i === index ? { ...entry, ...patch } : entry)),
    );
  }

  function addRelationship() {
    onChange([
      ...value,
      {
        relationship_type: "",
        source_columns: [availableColumns[0] ?? ""],
        target_identity_columns: [],
        target_mapping_id: null,
        valid_from_column: null,
        valid_to_column: null,
        valid_from_date: null,
        valid_to_date: null,
      },
    ]);
  }

  return (
    <div className="space-y-2">
      {targetContext.error ? (
        <div className="text-xs text-destructive" role="alert">
          {targetContext.error}
        </div>
      ) : null}
      {targetContext.loading ? (
        <div
          className="h-8 animate-pulse rounded bg-muted"
          aria-label={i18nT("Loading other projects' mappings")}
        />
      ) : null}
      <datalist id={linkKindsId}>
        {targetContext.linkTypes.map((type) => (
          <option key={type.id} value={type.name}>
            {type.display_name}
          </option>
        ))}
      </datalist>
      {candidateTargetMappings.length === 0 &&
        targetContext.foreign.length === 0 &&
        !targetContext.loading && (
        <div className="rounded border border-dashed border-border bg-background px-3 py-2 text-xs text-muted-foreground">
          {i18nT(
            "No other active mappings are available yet. Create the target entity mapping first, then add relationship edges here.",
          )}
        </div>
      )}
      {value.map((entry, index) => {
        const target = selectedTarget(
          entry,
          targetContext,
          candidateTargetMappings,
        );
        const targetProjectName = entry.target_project_id
          ? (targetContext.projects.find(
              (project) => project.id === entry.target_project_id,
            )?.name ?? i18nT("another project"))
          : null;
        return (
          <div
            key={index}
            className="space-y-2 rounded border border-border bg-background p-2 text-xs"
          >
            <div className="grid gap-2 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]">
              <select
                value={entry.source_columns[0] ?? ""}
                onChange={(event) =>
                  update(index, { source_columns: [event.target.value] })
                }
                disabled={disabled}
                className="h-8 rounded border border-border bg-background px-2 font-mono"
              >
                <option value="">{i18nT("Source column")}</option>
                {availableColumns.map((column) => (
                  <option key={column} value={column}>
                    {column}
                  </option>
                ))}
              </select>
              <RelationshipTargetSelect
                entry={entry}
                context={targetContext}
                localCandidates={candidateTargetMappings}
                disabled={disabled}
                onChange={(patch) => update(index, patch)}
              />
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-8 w-8 p-0 text-muted-foreground"
                onClick={() => onChange(value.filter((_, i) => i !== index))}
                disabled={disabled}
                title={i18nT("Remove relationship")}
              >
                <IconTrash className="h-3.5 w-3.5" />
              </Button>
            </div>
            <input
              value={entry.relationship_type}
              onChange={(event) =>
                update(index, {
                  relationship_type: slugOrBlank(event.target.value),
                })
              }
              disabled={disabled}
              className="h-8 w-full rounded border border-border bg-background px-2 font-mono"
              placeholder={i18nT("relationship_type")}
              list={linkKindsId}
              aria-label={i18nT("Link kind")}
            />
            {isIdentifierTarget(entry) ? (
              <IdentifierTargetFields
                entry={entry}
                context={targetContext}
                localCandidates={candidateTargetMappings}
                disabled={disabled}
                onChange={(patch) => update(index, patch)}
              />
            ) : null}
            {targetProjectName ? (
              <p className="text-caption text-muted-foreground">
                {i18nT(
                  "These links point to records in {project}. A run links a row only to {project} records that both the person who activated this mapping and the person who starts the run can read. Rows without a readable match are counted as unresolved.",
                  { project: targetProjectName },
                )}
              </p>
            ) : null}
            {!foreignTargetMatchesLinkType(
              entry,
              targetContext.linkTypes,
              target,
            ) ? (
              <p className="text-caption text-destructive" role="alert">
                {i18nT(
                  "Choose a link kind whose target side is in {project}. Create one in Blueprint under Links.",
                  { project: targetProjectName ?? i18nT("another project") },
                )}
              </p>
            ) : null}
            {target && entry.target_identity_columns.length > 0 && (
              <div className="text-caption text-muted-foreground">
                {i18nRich("Joins {value0} to {value1} on the target.", {
                  value0: entry.source_columns.join(", "),
                  value1: entry.target_identity_columns.join(", "),
                })}
              </div>
            )}
            <RelationshipDateFields
              entry={entry}
              columns={availableColumns}
              disabled={disabled}
              onChange={(patch) => update(index, patch)}
            />
          </div>
        );
      })}
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="h-7 text-xs"
        onClick={addRelationship}
        disabled={disabled || availableColumns.length === 0}
      >
        <IconCirclePlus className="h-3 w-3" />
        {i18nT("Add relationship")}
      </Button>
    </div>
  );
}

function slugOrBlank(value: string): string {
  return value.trim() ? slugifyEntityType(value) : "";
}
