import type { TabularOntologyMapping } from "./api";
import type { RelationshipTargetContext } from "./foreignRelationshipTargets";
import { AggregationChoiceCard } from "./AggregationChoiceCard";
import { IdentifierClaimsEditor } from "./IdentifierClaimsEditor";
import { PropertiesEditor, RelationshipsEditor } from "./MappingFieldsEditors";
import { MissingSourceRowChoice } from "./MissingSourceRowChoice";
import { RowFilterEditor } from "./RowFilterEditor";
import { SourceEvidenceChoice } from "./SourceEvidenceChoice";
import {
  claimableColumns,
  type TabularMappingDraft,
} from "./mappingDraft";
import {
  INTERNAL_ROW_ID_COLUMN,
  humanizeName,
  usesRowIdentity,
  isOntologySourceColumn,
  slugifyEntityType,
  templateTokens,
} from "./mappingColumns";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface TabularOntologyMappingEditorProps {
  tableId: string;
  datatableName: string;
  draft: TabularMappingDraft;
  availableColumns: string[];
  candidateTargetMappings: TabularOntologyMapping[];
  relationshipTargets: RelationshipTargetContext;
  disabled?: boolean;
  onChange: (next: TabularMappingDraft) => void;
}

export function TabularOntologyMappingEditor({
  tableId,
  datatableName,
  draft,
  availableColumns,
  candidateTargetMappings,
  relationshipTargets,
  disabled = false,
  onChange,
}: TabularOntologyMappingEditorProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const sourceColumns = availableColumns.filter(isOntologySourceColumn);
  const nonIdentityColumns = availableColumns.filter(
    (column) =>
      isOntologySourceColumn(column) &&
      !draft.identity_columns.includes(column),
  );
  const templateUnknown = templateTokens(draft.name_template).filter(
    (column) => !sourceColumns.includes(column),
  );

  function patch(patchValue: Partial<TabularMappingDraft>) {
    onChange({ ...draft, ...patchValue });
  }

  const rowIdentity = usesRowIdentity(draft.identity_columns);

  function toggleIdentity(column: string, checked: boolean) {
    const base = draft.identity_columns.filter(
      (item) => item !== INTERNAL_ROW_ID_COLUMN,
    );
    const next = checked
      ? [...base, column]
      : base.filter((item) => item !== column);
    patch({
      identity_columns: next,
      name_column: next.includes(draft.name_column ?? "")
        ? null
        : draft.name_column,
    });
  }

  return (
    <div className="space-y-4">
      <section className="space-y-3 rounded border border-border bg-muted/10 p-3">
        <StepHeading
          step="1"
          title={i18nT("Name the entity")}
          description={defineSourceText(
            "Choose the ontology type this table will produce. Approval will create the type if it does not already exist.",
          )}
        />
        <div className="grid gap-3 md:grid-cols-2">
          <label className="space-y-1 text-xs">
            <span className="font-medium text-muted-foreground">
              {i18nT("Entity type key")}
            </span>
            <input
              value={draft.entity_type}
              onChange={(event) =>
                patch({ entity_type: slugOrBlank(event.target.value) })
              }
              disabled={disabled}
              className="h-8 w-full rounded border border-border bg-background px-2 font-mono text-xs"
              placeholder={i18nT("person")}
            />
            <span className="block text-caption text-muted-foreground">
              {i18nRich(
                "Stable key used by the ontology, for example <tag0>{value0}</tag0> or<tag1>{value1}</tag1>.",
                {
                  value0: i18nT("person"),
                  tag0: (chunks) => <code>{chunks}</code>,
                  value1: i18nT("company"),
                  tag1: (chunks) => <code>{chunks}</code>,
                },
              )}
            </span>
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-muted-foreground">
              {i18nT("Display name")}
            </span>
            <input
              value={draft.display_name}
              onChange={(event) => patch({ display_name: event.target.value })}
              onBlur={() =>
                patch({ display_name: humanizeName(draft.display_name) })
              }
              disabled={disabled}
              className="h-8 w-full rounded border border-border bg-background px-2 text-xs"
              placeholder={humanizeName(datatableName)}
            />
            <span className="block text-caption text-muted-foreground">
              {i18nT(
                "Human label shown in profiles, maps, and search results.",
              )}
            </span>
          </label>
          <label className="space-y-1 text-xs md:col-span-2">
            <span className="font-medium text-muted-foreground">
              {i18nT("Stratum")}
            </span>
            <select
              value={draft.stratum}
              onChange={(event) =>
                patch({
                  stratum:
                    event.target.value === "operational"
                      ? "operational"
                      : "world",
                })
              }
              disabled={disabled}
              className="h-8 w-full rounded border border-border bg-background px-2 text-xs"
            >
              <option value="world">
                {i18nT(
                  "World — real things resolution should deduplicate (people, venues, organizations)",
                )}
              </option>
              <option value="operational">
                {i18nT(
                  "Operational — process objects workflows create and operations act on (tasks, orders, campaigns)",
                )}
              </option>
            </select>
            <span className="block text-caption text-muted-foreground">
              {i18nT(
                "Required when the entity type is created by this mapping. Operations only target operational objects; world views hide them.",
              )}
            </span>
          </label>
        </div>
      </section>

      <section className="space-y-3 rounded border border-border bg-muted/10 p-3">
        <StepHeading
          step="2"
          title={i18nT("Pick identity")}
          description={defineSourceText(
            "Identity columns are the stable keys Lodge uses to dedupe and refresh entities across reruns.",
          )}
        />
        {sourceColumns.length === 0 ? (
          <div className="rounded border border-dashed border-border bg-background px-3 py-2 text-xs text-muted-foreground">
            {i18nT("No columns are available for this table yet.")}
          </div>
        ) : (
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {sourceColumns.map((column) => (
              <label
                key={column}
                className="flex items-center gap-2 rounded border border-border bg-background px-2 py-1.5 text-xs"
              >
                <input
                  type="checkbox"
                  checked={draft.identity_columns.includes(column)}
                  onChange={(event) =>
                    toggleIdentity(column, event.target.checked)
                  }
                  disabled={disabled}
                />
                <span className="truncate font-mono">{column}</span>
              </label>
            ))}
          </div>
        )}
        <label className="flex items-start gap-2 rounded border border-border bg-background px-2 py-2 text-xs">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={rowIdentity}
            onChange={(event) =>
              patch({
                identity_columns: event.target.checked
                  ? [INTERNAL_ROW_ID_COLUMN]
                  : [],
                identity_global: false,
              })
            }
            disabled={disabled}
          />
          <span className="space-y-0.5">
            <span className="font-medium">
              {i18nT("This table has no ID column")}
            </span>
            <span className="block text-muted-foreground">
              {i18nT(
                "Key rows by Lodge&apos;s internal row identity. Every row becomes its own entity, and entity resolution can still merge duplicates afterward.",
              )}
            </span>
          </span>
        </label>
        {draft.identity_columns.length === 0 && (
          <div className="rounded border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-xs text-amber-800 dark:text-amber-200">
            {i18nT(
              "Pick at least one identity column, or key by row identity, before activation.",
            )}
          </div>
        )}
        <RowFilterEditor
          sourceColumns={sourceColumns}
          entries={draft.row_filter}
          onChange={(row_filter) => patch({ row_filter })}
          disabled={disabled}
        />
        <IdentifierClaimsEditor
          claims={draft.identifier_claims}
          columns={claimableColumns(draft)}
          resolutionDisabled={draft.identity_resolution?.enabled === false}
          disabled={disabled}
          onChange={(identifier_claims) => patch({ identifier_claims })}
        />
        {draft.identity_columns.length > 0 && !rowIdentity && (
          <label className="flex items-start gap-2 rounded border border-border bg-background px-2 py-2 text-xs">
            <input
              type="checkbox"
              className="mt-0.5"
              checked={draft.identity_global}
              onChange={(event) =>
                patch({ identity_global: event.target.checked })
              }
              disabled={disabled}
            />
            <span className="space-y-0.5">
              <span className="font-medium">
                {i18nT("This identity is unique across all tables")}
              </span>
              <span className="block text-muted-foreground">
                {i18nT(
                  "Merge entities that share this key even when they come from different tables. Leave off if the key is only unique within this table.",
                )}
              </span>
            </span>
          </label>
        )}
      </section>

      <section className="space-y-3 rounded border border-border bg-muted/10 p-3">
        <StepHeading
          step="3"
          title={i18nT("Choose labels and properties")}
          description={defineSourceText(
            "The label makes each entity readable. Properties become fields on the entity profile.",
          )}
        />
        <div className="grid gap-3 md:grid-cols-2">
          <label className="space-y-1 text-xs">
            <span className="font-medium text-muted-foreground">
              {i18nT("Display column")}
            </span>
            <select
              value={draft.name_column ?? ""}
              onChange={(event) =>
                patch({ name_column: event.target.value || null })
              }
              disabled={disabled}
              className="h-8 w-full rounded border border-border bg-background px-2 text-xs"
            >
              <option value="">{i18nT("Use identity values")}</option>
              {nonIdentityColumns.map((column) => (
                <option key={column} value={column}>
                  {column}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-muted-foreground">
              {i18nT("Display template")}
            </span>
            <input
              value={draft.name_template}
              onChange={(event) => patch({ name_template: event.target.value })}
              disabled={disabled}
              className="h-8 w-full rounded border border-border bg-background px-2 font-mono text-xs"
              placeholder={i18nT("'{'first_name'}' '{'last_name'}'")}
            />
            <span className="block text-caption text-muted-foreground">
              {i18nRich(
                "Optional. Use<tag0>{value0}</tag0> tokens to compose a label from multiple columns.",
                {
                  value0: "{column_name}",
                  tag0: (chunks) => <code>{chunks}</code>,
                },
              )}
            </span>
          </label>
        </div>
        {templateUnknown.length > 0 && (
          <div className="rounded border border-destructive/30 bg-destructive/10 px-2 py-1 text-xs text-destructive">
            {i18nRich("Unknown template columns: {value0}", {
              value0: templateUnknown.join(", "),
            })}
          </div>
        )}
        <PropertiesEditor
          value={draft.property_mappings}
          availableColumns={sourceColumns}
          disabled={disabled}
          onChange={(property_mappings) => patch({ property_mappings })}
        />
      </section>

      <section className="space-y-3 rounded border border-border bg-muted/10 p-3">
        <StepHeading
          step="4"
          title={i18nT("Set refresh behavior")}
          description={defineSourceText(
            "Choose whether rows are canonical entities, snapshots that should dedupe by identity, or time-series facts.",
          )}
        />
        <AggregationChoiceCard
          tableId={tableId}
          identityColumns={draft.identity_columns}
          availableColumns={sourceColumns}
          currentMode={draft.aggregation}
          currentRecencyColumn={draft.latest_recency_column}
          currentTimeSeriesProperties={draft.time_series_properties}
          onChange={(choice) =>
            patch({
              aggregation: choice.aggregation,
              latest_recency_column: choice.latest_recency_column,
              time_series_properties: choice.time_series_properties,
            })
          }
        />
        <SourceEvidenceChoice
          value={draft.preserved.property_provenance_mode}
          disabled={disabled}
          onChange={(mode) => {
            const preserved = { ...draft.preserved };
            if (mode) preserved.property_provenance_mode = mode;
            else delete preserved.property_provenance_mode;
            patch({ preserved });
          }}
        />
        <MissingSourceRowChoice
          value={draft.preserved.missing_source_row_policy}
          disabled={disabled}
          onChange={(policy) => {
            const preserved = { ...draft.preserved };
            if (policy) preserved.missing_source_row_policy = policy;
            else delete preserved.missing_source_row_policy;
            patch({ preserved });
          }}
        />
      </section>

      <section className="space-y-3 rounded border border-border bg-muted/10 p-3">
        <StepHeading
          step="5"
          title={i18nT("Connect relationships")}
          description={defineSourceText(
            "Optional. Link each row to entities produced by another active mapping.",
          )}
        />
        <RelationshipsEditor
          value={draft.relationship_mappings}
          availableColumns={sourceColumns}
          candidateTargetMappings={candidateTargetMappings}
          targetContext={relationshipTargets}
          disabled={disabled}
          onChange={(relationship_mappings) => patch({ relationship_mappings })}
        />
      </section>
    </div>
  );
}

function StepHeading({
  step,
  title,
  description,
}: {
  step: string;
  title: string;
  description: string;
}) {
  return (
    <div className="flex gap-2">
      <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-primary text-caption font-semibold text-primary-foreground">
        {step}
      </span>
      <div>
        <div className="text-sm font-medium">{title}</div>
        <p className="text-xs text-muted-foreground">{description}</p>
      </div>
    </div>
  );
}

function slugOrBlank(value: string): string {
  return value.trim() ? slugifyEntityType(value) : "";
}
