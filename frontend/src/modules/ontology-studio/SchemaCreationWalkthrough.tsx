import { useEffect, useState } from "react";
import { defineSourceText, defineText, useI18n } from "@/lib/i18n";
import { Input } from "@/components/ui/input";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { EntityTypeIconPicker } from "@/modules/admin/entityTypes/EntityTypeIconPicker";
import { ColorField } from "@/modules/admin/entityTypes/TextField";
import type { OrganizationProject } from "@/hooks/useOrganizationProjects";
import type { EntityDraft } from "./SchemaSection";
import { linkSideText, relationshipSidesReady, type RelationshipDraft } from "./relationshipDraft";
import { LinkEndpointField } from "./LinkEndpointField";
import { PropertyEditor, WorkflowEditor } from "./EntityTypeCreationFields";
import { GeoBindingEditor } from "./GeoBindingEditor";
import { geoDatedProperties } from "./propertyKinds";
import { undecidedProperties, validateGeoBinding } from "./schemaApi";

const ENTITY_STEPS = [
  defineText("Name the kind"),
  defineText("Choose its details and category"),
  defineText("Configure its workflow"),
  defineText("Choose appearance and other names"),
  defineText("Configure geographic placement"),
  defineText("Review before creating"),
] as const;

export function EntityTypeCreationWalkthrough({
  open,
  draft,
  typeNames,
  busy,
  onOpenChange,
  onChange,
  onCreate,
}: {
  open: boolean;
  draft: EntityDraft | null;
  typeNames: string[];
  busy: boolean;
  onOpenChange: (open: boolean) => void;
  onChange: (draft: EntityDraft) => void;
  onCreate: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState(0);
  useEffect(() => {
    if (open) setStep(0);
  }, [open]);
  if (!draft) return null;
  const namedStates = draft.states.filter((state) => state.name.trim());
  const canContinue =
    step === 0
      ? Boolean(draft.name.trim() && draft.display_name.trim())
      : step === 1
        ? draft.properties.every((property) => property.name.trim()) &&
          undecidedProperties(draft.properties).length === 0
      : step === 2 && draft.stratum === "operational"
          ? draft.operationalEnabled &&
            namedStates.length > 0 &&
            (!draft.initialState ||
              namedStates.some((state) => state.name === draft.initialState))
          : step === 4
            ? !validateGeoBinding(draft.geoBinding, draft.properties) &&
              undecidedProperties(
                draft.properties,
                undefined,
                geoDatedProperties(draft.geoBinding),
              ).length === 0
            : true;

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={defineSourceText("New kind")}
      steps={ENTITY_STEPS.map((label) => i18nT(label))}
      step={step}
      busy={busy}
      canContinue={canContinue}
      onBack={() => setStep((current) => current - 1)}
      onContinue={() => setStep((current) => current + 1)}
      onSubmit={onCreate}
      submitLabel={defineSourceText("Create kind")}
    >
      {step === 0 ? (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">
              What kind of thing is this?
            </h3>
            <p className="mt-1 text-sm text-muted-foreground">
              Give it a stable key for contracts and a clear name for people.
            </p>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="text-xs font-medium">
              {defineSourceText("Short ID (can't change later)")}
              <Input
                className="mt-1 h-9 font-mono text-sm"
                value={draft.name}
                placeholder="basketball_team"
                onChange={(event) =>
                  onChange({ ...draft, name: event.target.value })
                }
              />
            </label>
            <label className="text-xs font-medium">
              Display name
              <Input
                className="mt-1 h-9 text-sm"
                value={draft.display_name}
                placeholder="Basketball Team"
                onChange={(event) =>
                  onChange({ ...draft, display_name: event.target.value })
                }
              />
            </label>
          </div>
          <label className="block text-xs font-medium">
            Description
            <textarea
              className="mt-1 min-h-20 w-full border border-border bg-background px-2 py-1.5 text-sm"
              value={draft.description}
              onChange={(event) =>
                onChange({ ...draft, description: event.target.value })
              }
            />
          </label>
        </div>
      ) : null}
      {step === 1 ? (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">
              {defineSourceText("What details does this kind have?")}
            </h3>
            <p className="mt-1 text-sm text-muted-foreground">
              {defineSourceText("Choose its category and the details its items may have.")}
            </p>
          </div>
          <label className="block text-xs font-medium">
            {defineSourceText("Category")}
            <select
              className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
              value={draft.stratum}
              onChange={(event) => {
                const operational = event.target.value === "operational";
                onChange({
                  ...draft,
                  stratum: event.target.value,
                  operationalEnabled: operational,
                  states:
                    operational && draft.states.length === 0
                      ? [{ name: "new", terminal: false }]
                      : draft.states,
                  initialState:
                    operational && !draft.initialState
                      ? "new"
                      : draft.initialState,
                });
              }}
            >
              <option value="world">{defineSourceText("Real-world thing (people, places, companies)")}</option>
              <option value="operational">
                {defineSourceText("Piece of work (orders, tickets, jobs)")}
              </option>
            </select>
          </label>
          <label className="block text-xs font-medium">
            {defineSourceText("Belongs under")}
            <select
              className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
              value={draft.parent_type}
              onChange={(event) =>
                onChange({ ...draft, parent_type: event.target.value })
              }
            >
              <option value="">{defineSourceText("No parent kind")}</option>
              {typeNames.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <PropertyEditor
            properties={draft.properties}
            onChange={(properties) => onChange({ ...draft, properties })}
          />
        </div>
      ) : null}
      {step === 2 ? <WorkflowEditor draft={draft} onChange={onChange} /> : null}
      {step === 3 ? (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">How should it appear?</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              {defineSourceText("Choose an appearance and any other names for this kind.")}
            </p>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <EntityTypeIconPicker
              value={draft.icon}
              onChange={(icon) => onChange({ ...draft, icon })}
            />
            <ColorField
              label="Color"
              value={draft.color}
              onChange={(color) => onChange({ ...draft, color })}
            />
          </div>
          <label className="block text-xs font-medium">
            {defineSourceText("Other names")}
            <Input
              className="mt-1 h-9"
              value={draft.type_aliases.join(", ")}
              placeholder="case, service_case"
              onChange={(event) =>
                onChange({
                  ...draft,
                  type_aliases: event.target.value
                    .split(",")
                    .map((value) => value.trim())
                    .filter(Boolean),
                })
              }
            />
          </label>
        </div>
      ) : null}
      {step === 4 ? (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">
              {defineSourceText("Does this kind have a location?")}
            </h3>
            <p className="mt-1 text-sm text-muted-foreground">
              {defineSourceText("Choose number or shape details for the location. Leave this blank when it does not apply.")}
            </p>
          </div>
          <GeoBindingEditor
            properties={draft.properties}
            value={draft.geoBinding}
            onChange={(geoBinding) => onChange({ ...draft, geoBinding })}
            report={null}
            reportLoading={false}
            reportError={null}
            showReport={false}
            onCreateProperties={(properties, geoBinding) =>
              onChange({ ...draft, properties, geoBinding })
            }
          />
        </div>
      ) : null}
      {step === 5 ? (
        <Review
          title={defineSourceText("Review the kind")}
          rows={[
            ["Display name", draft.display_name],
            [defineSourceText("Short ID (can't change later)"), draft.name],
            [
              defineSourceText("Category"),
              draft.stratum === "operational"
                ? defineSourceText("Piece of work (orders, tickets, jobs)")
                : defineSourceText("Real-world thing (people, places, companies)"),
            ],
            [defineSourceText("Belongs under"), draft.parent_type || "None"],
            [defineSourceText("Details"), `${draft.properties.length} configured`],
            [
              "Workflow",
              draft.stratum === "operational"
                ? `${namedStates.length} states · starts in ${draft.initialState || namedStates[0]?.name}`
                : "Not applicable",
            ],
            [defineSourceText("Other names"), draft.type_aliases.join(", ") || "None"],
            [
              "Location",
              draft.geoBinding.kind ? "Configured" : "Not configured",
            ],
          ]}
        />
      ) : null}
    </ConfigurationWalkthrough>
  );
}

export function RelationshipTypeCreationWalkthrough({
  open,
  draft,
  typeNames,
  projects,
  projectNames,
  busy,
  onOpenChange,
  onChange,
  onCreate,
}: {
  open: boolean;
  draft: RelationshipDraft | null;
  typeNames: string[];
  /** Other projects of the organization whose kinds a side may name. */
  projects: OrganizationProject[];
  projectNames: Map<string, string>;
  busy: boolean;
  onOpenChange: (open: boolean) => void;
  onChange: (draft: RelationshipDraft) => void;
  onCreate: () => void;
}) {
  const [step, setStep] = useState(0);
  useEffect(() => {
    if (open) setStep(0);
  }, [open]);
  if (!draft) return null;

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={defineSourceText("New link kind")}
      steps={[
        defineSourceText("Name the link"),
        "Choose endpoints",
        "Review before creating",
      ]}
      step={step}
      busy={busy}
      canContinue={
        step === 0
          ? Boolean(draft.name.trim() && draft.display_name.trim())
          : step !== 1 || relationshipSidesReady(draft)
      }
      onBack={() => setStep((current) => current - 1)}
      onContinue={() => setStep((current) => current + 1)}
      onSubmit={onCreate}
      submitLabel={defineSourceText("Create link kind")}
    >
      {step === 0 ? (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">
              {defineSourceText("What link does this represent?")}
            </h3>
            <p className="mt-1 text-sm text-muted-foreground">
              Use a verb-like stable key that reads clearly from source to
              target.
            </p>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="text-xs font-medium">
              {defineSourceText("Short ID (can't change later)")}
              <Input
                className="mt-1 h-9 font-mono text-sm"
                value={draft.name}
                placeholder="plays_for"
                onChange={(event) =>
                  onChange({ ...draft, name: event.target.value })
                }
              />
            </label>
            <label className="text-xs font-medium">
              Display name
              <Input
                className="mt-1 h-9 text-sm"
                value={draft.display_name}
                placeholder="Plays for"
                onChange={(event) =>
                  onChange({ ...draft, display_name: event.target.value })
                }
              />
            </label>
          </div>
          <label className="block text-xs font-medium">
            Description
            <textarea
              className="mt-1 min-h-20 w-full border border-border bg-background px-2 py-1.5 text-sm"
              value={draft.description}
              onChange={(event) =>
                onChange({ ...draft, description: event.target.value })
              }
            />
          </label>
        </div>
      ) : null}
      {step === 1 ? (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">What can it connect?</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              Choose the allowed source, target, and cardinality.
            </p>
            {projects.length > 0 ? (
              <p className="mt-1 text-sm text-muted-foreground">
                {defineSourceText(
                  "A side can use a kind from another project in your organization. People see a link only when they can read both projects.",
                )}
              </p>
            ) : null}
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            {(["from", "to"] as const).map((end) => (
              <LinkEndpointField
                key={end}
                label={
                  end === "from" ? defineSourceText("From") : defineSourceText("To")
                }
                side={{
                  projectId: draft[`${end}_type_project_id`],
                  typeName: draft[`${end}_entity_type`],
                }}
                homeTypeNames={typeNames}
                projects={projects}
                projectNames={projectNames}
                onChange={(side) =>
                  onChange({
                    ...draft,
                    [`${end}_type_project_id`]: side.projectId,
                    [`${end}_entity_type`]: side.typeName,
                  })
                }
              />
            ))}
          </div>
          <label className="block text-xs font-medium">
            Cardinality
            <select
              className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
              value={draft.cardinality}
              onChange={(event) =>
                onChange({ ...draft, cardinality: event.target.value })
              }
            >
              <option value="many_to_many">Many to many</option>
              <option value="one_to_many">One to many</option>
              <option value="many_to_one">Many to one</option>
              <option value="one_to_one">One to one</option>
            </select>
          </label>
          <p className="text-xs text-muted-foreground">
            {defineSourceText("Other names, details, and matching rules can be edited in the link workbench.")}
          </p>
        </div>
      ) : null}
      {step === 2 ? (
        <Review
          title={defineSourceText("Review the link kind")}
          rows={[
            ["Display name", draft.display_name],
            [defineSourceText("Short ID (can't change later)"), draft.name],
            [
              "Endpoints",
              `${linkSideText(draft.from_entity_type, draft.from_type_project_id, projectNames)} → ${linkSideText(draft.to_entity_type, draft.to_type_project_id, projectNames)}`,
            ],
            ["Cardinality", draft.cardinality.replaceAll("_", " ")],
          ]}
        />
      ) : null}
    </ConfigurationWalkthrough>
  );
}

function Review({
  title,
  rows,
}: {
  title: string;
  rows: Array<[string, string]>;
}) {
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-base font-semibold">{title}</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          {defineSourceText("The saved kind opens in Blueprint for further editing.")}
        </p>
      </div>
      <dl className="divide-y divide-border border border-border text-sm">
        {rows.map(([label, value]) => (
          <div
            key={label}
            className="grid grid-cols-[8rem_minmax(0,1fr)] gap-3 px-3 py-2.5"
          >
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="min-w-0 break-words font-medium">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
