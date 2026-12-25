import { PropertiesPanel } from "./SchemaPropertiesPanel";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  IconAlertTriangle,
  IconCircleFilled,
  IconPlus,
  IconX,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { ApiRequestError } from "@/api/client";
import { formatNumber } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { EntityTypeIconPicker } from "@/modules/admin/entityTypes/EntityTypeIconPicker";
import { ColorField } from "@/modules/admin/entityTypes/TextField";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  fetchValidationReport,
  isSectionTab,
  type OntologyValidationIssue,
  type SchemaSubTab,
  type StudioSectionProps,
} from "./api";
import {
  CARDINALITIES,
  undecidedProperties,
  createEntityType,
  createRelationshipType,
  listEntityTypes,
  listRelationshipTypesDetailed,
  setEntityTypeDeprecation,
  setRelationshipTypeDeprecation,
  runGeoPlacement,
  updateEntityType,
  updateRelationshipType,
  validateGeoBinding,
  validateTimeBinding,
  type EntityTypeDetail,
  type RelationshipTypeDetail,
} from "./schemaApi";
import { GeoBindingEditor } from "./GeoBindingEditor";
import { AvatarPropertyEditor } from "./AvatarPropertyEditor";
import { avatarPropertyIsValid, draftFromType, EMPTY_ENTITY_DRAFT, entityWritePayload, type EntityDraft } from "./schemaEntityDraft";
export type { EntityDraft } from "./schemaEntityDraft";
import { draftFromRelationship, EMPTY_RELATIONSHIP_DRAFT, linkSideText, relationshipCreatePayload, relationshipWritePayload, type RelationshipDraft } from "./relationshipDraft";
import { LinkEndpointField } from "./LinkEndpointField";
import { useOrganizationProjects } from "@/hooks/useOrganizationProjects";
import {
  PropertyListEditor,
} from "./PropertyListEditor";
import { geoDatedProperties } from "./propertyKinds";
import { TimeBindingEditor } from "./TimeBindingEditor";
import {
  fetchGeoPlacementReport,
  type GeoPlacementReport,
} from "@/modules/network-analysis/geo/region/regionSelectApi";
import {
  DataTable,
  EditField,
  EmptyState,
  ErrorNote,
  Inspector,
  InspectorSection,
  SectionShell,
  SegmentedTabs,
  SkeletonRows,
  StatusChip,
  ToolbarSearch,
  ToolbarSpacer,
} from "./ui";
import { useDebounced } from "./uiHelpers";
import { useNavSyncedTab } from "./useNavSyncedTab";
import { useSchemaDeepLink } from "./useSchemaDeepLink";
import {
  EntityTypeCreationWalkthrough,
  RelationshipTypeCreationWalkthrough,
} from "./SchemaCreationWalkthrough";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

// The schema is one surface per definition kind: the type spine (the
// parent-DAG rendered directly in the list — no separate graph view),
// relationship types, and the property catalog. Selection edits in the
// right-hand Inspector; there are no editing dialogs.

const SCHEMA_TABS: ReadonlyArray<{ key: SchemaSubTab; label: LocalizedText }> =
  [
    { key: "entity-types", label: defineText("Kinds") },
    { key: "relationships", label: defineText("Links") },
    { key: "properties", label: defineText("Details") },
  ];

function isSchemaSubTab(value: string | undefined): value is SchemaSubTab {
  return isSectionTab("schema", value);
}

// ---------------------------------------------------------------------------
// Entity type spine (list organized by stratum with DAG indentation)

interface SpineRow {
  type: EntityTypeDetail;
  depth: number;
  missingParent: string | null;
}

function buildSpine(types: EntityTypeDetail[]): {
  world: SpineRow[];
  operational: SpineRow[];
  deprecated: EntityTypeDetail[];
} {
  const active = types.filter((t) => t.deprecated_at === null);
  const deprecated = types
    .filter((t) => t.deprecated_at !== null)
    .sort((a, b) => a.display_name.localeCompare(b.display_name));
  const byStratum = (stratum: string) =>
    active
      .filter((t) => t.stratum === stratum)
      .sort((a, b) => a.display_name.localeCompare(b.display_name));

  const treeFor = (rows: EntityTypeDetail[]): SpineRow[] => {
    const names = new Set(rows.map((t) => t.name));
    const children = new Map<string, EntityTypeDetail[]>();
    const roots: Array<{
      type: EntityTypeDetail;
      missingParent: string | null;
    }> = [];
    for (const type of rows) {
      if (type.parent_type && names.has(type.parent_type)) {
        const list = children.get(type.parent_type) ?? [];
        list.push(type);
        children.set(type.parent_type, list);
      } else {
        roots.push({ type, missingParent: type.parent_type ?? null });
      }
    }
    const out: SpineRow[] = [];
    const visited = new Set<string>();
    const walk = (
      type: EntityTypeDetail,
      depth: number,
      missingParent: string | null,
    ) => {
      if (visited.has(type.name)) return;
      visited.add(type.name);
      out.push({ type, depth, missingParent });
      for (const child of children.get(type.name) ?? [])
        walk(child, depth + 1, null);
    };
    for (const root of roots) walk(root.type, 0, root.missingParent);
    return out;
  };

  return {
    world: treeFor(byStratum("world")),
    operational: treeFor(byStratum("operational")),
    deprecated,
  };
}

function SpineGroup({
  label,
  rows,
  selected,
  issueSubjects,
  onSelect,
  query,
}: {
  label: LocalizedText;
  rows: SpineRow[];
  selected: string | null;
  issueSubjects: Set<string>;
  onSelect: (name: string) => void;
  query: string;
}) {
  const { t: i18nT } = useI18n();
  const lowered = query.toLowerCase();
  const visible = query
    ? rows.filter(
        (row) =>
          row.type.name.includes(lowered) ||
          row.type.display_name.toLowerCase().includes(lowered),
      )
    : rows;
  if (!visible.length) return null;
  return (
    <div className="mb-3">
      <div className="px-3 py-1 text-label font-medium text-muted-foreground">
        {i18nT(label)}
        <span className="ml-1.5 text-muted-foreground/60">
          {visible.length}
        </span>
      </div>
      {visible.map((row) => {
        const active = selected === row.type.name;
        const flagged = issueSubjects.has(row.type.name) || row.missingParent;
        return (
          <button
            key={row.type.id}
            type="button"
            onClick={() => onSelect(row.type.name)}
            data-active={active}
            className="group flex w-full items-center gap-1.5 py-1 pr-3 text-left text-xs transition-colors hover:bg-muted/50 data-[active=true]:bg-muted"
            style={{ paddingLeft: `${12 + (query ? 0 : row.depth) * 16}px` }}
          >
            {!query && row.depth > 0 ? (
              <span className="h-4 w-2 shrink-0 rounded-bl border-b border-l border-border" />
            ) : null}
            <IconCircleFilled
              className="h-2 w-2 shrink-0"
              style={{ color: row.type.color ?? "var(--muted-foreground)" }}
            />
            <span className="truncate font-medium">
              {row.type.display_name}
            </span>
            <span className="truncate text-[10px] text-muted-foreground/70">
              {row.type.name}
            </span>
            {row.type.operational_config?.enabled ? (
              <span className="rounded bg-muted px-1 text-caption text-muted-foreground">
                {i18nT("ops")}
              </span>
            ) : null}
            {flagged ? (
              <IconAlertTriangle className="ml-auto h-3 w-3 shrink-0 text-red-500" />
            ) : null}
          </button>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Chip list editor (aliases)

function ChipListEditor({
  values,
  onChange,
  placeholder,
}: {
  values: string[];
  onChange: (values: string[]) => void;
  placeholder: LocalizedText;
}) {
  const { t: i18nT } = useI18n();
  const [draft, setDraft] = useState("");
  const commit = () => {
    const value = draft.trim();
    if (!value) return;
    if (!values.includes(value)) onChange([...values, value]);
    setDraft("");
  };
  return (
    <div className="rounded-md border border-border p-1.5">
      <div className="flex flex-wrap gap-1">
        {values.map((value) => (
          <span
            key={value}
            className="inline-flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-[11px]"
          >
            {value}
            <button
              type="button"
              aria-label={i18nT("Remove {value0}", { value0: value })}
              onClick={() => onChange(values.filter((v) => v !== value))}
              className="text-muted-foreground hover:text-foreground"
            >
              <IconX className="h-3 w-3" />
            </button>
          </span>
        ))}
        <input
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === ",") {
              event.preventDefault();
              commit();
            }
          }}
          onBlur={commit}
          placeholder={i18nT(placeholder)}
          className="min-w-24 flex-1 bg-transparent px-1 text-xs outline-none placeholder:text-muted-foreground/60"
        />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Section

export function SchemaSection(props: StudioSectionProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { projectId, workspaceId, refreshToken, navigatePayload, onNavigate } =
    props;
  const confirm = useConfirm();
  const organization = useOrganizationProjects(projectId, "ontology.schema.read");
  const [tab, setTab] = useNavSyncedTab(
    navigatePayload?.tab,
    isSchemaSubTab,
    "entity-types",
  );
  const [entityTypes, setEntityTypes] = useState<EntityTypeDetail[]>([]);
  const [relationships, setRelationships] = useState<RelationshipTypeDetail[]>(
    [],
  );
  const [issues, setIssues] = useState<OntologyValidationIssue[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const query = useDebounced(search);

  const [selectedType, setSelectedType] = useState<string | null>(
    navigatePayload?.entityType ?? null,
  );
  const [entityDraft, setEntityDraft] = useState<EntityDraft | null>(null);
  const [creatingType, setCreatingType] = useState(false);
  const [selectedRel, setSelectedRel] = useState<string | null>(null);
  const [relDraft, setRelDraft] = useState<RelationshipDraft | null>(null);
  const [creatingRel, setCreatingRel] = useState(false);
  const [saving, setSaving] = useState(false);
  // Entities placed so far by a deferred pass, or null when none is running.
  // A pass over a large type is many round trips, so the button has to say what
  // is happening rather than sitting on an unexplained spinner.
  const [placing, setPlacing] = useState<number | null>(null);
  // The placement report is a project-wide aggregate over every geo-bound
  // type's entities. It trails in on its own rather than gating the schema
  // list, and it is refetched after a save because declaring a binding
  // re-places that type's entities in the same transaction.
  //
  // The resolved value carries the key it was resolved for, so "still loading"
  // is derived rather than tracked: a stale report must never be shown next to
  // a binding that has already changed.
  const [placementToken, setPlacementToken] = useState(0);
  const [placementResult, setPlacementResult] = useState<{
    key: string;
    report: GeoPlacementReport | null;
    error: string | null;
  } | null>(null);
  const placementKey = `${projectId}:${placementToken}:${refreshToken}`;
  const placementLoading = placementResult?.key !== placementKey;
  const placement = placementLoading ? null : (placementResult?.report ?? null);
  const placementError = placementLoading
    ? null
    : (placementResult?.error ?? null);

  useSchemaDeepLink({
    payload: navigatePayload ?? undefined,
    selectEntityType: useCallback((entityType: string) => {
      setSelectedType(entityType);
      setCreatingType(false);
    }, []),
    selectRelationshipType: useCallback(
      (relationshipType: string) => {
        setSelectedRel(relationshipType);
        setCreatingRel(false);
        setTab("relationships");
      },
      [setTab],
    ),
  });

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [types, rels, report] = await Promise.all([
          listEntityTypes(projectId, signal),
          listRelationshipTypesDetailed(projectId, signal),
          fetchValidationReport(workspaceId, signal).catch(() => null),
        ]);
        setEntityTypes(types);
        setRelationships(rels);
        setIssues(report?.issues ?? []);
      } catch (err) {
        if ((err as { name?: string } | null)?.name === "AbortError") return;
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Unable to load the blueprint"),
        );
      } finally {
        setLoading(false);
      }
    },
    [projectId, workspaceId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load, refreshToken]);

  useEffect(() => {
    const controller = new AbortController();
    fetchGeoPlacementReport(projectId, controller.signal)
      .then((report) => {
        if (controller.signal.aborted) return;
        setPlacementResult({ key: placementKey, report, error: null });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        if ((err as { name?: string } | null)?.name === "AbortError") return;
        setPlacementResult({
          key: placementKey,
          report: null,
          error:
            err instanceof Error
              ? err.message
              : defineSourceText("placement report failed"),
        });
      });
    return () => controller.abort();
  }, [placementKey, projectId]);

  const spine = useMemo(() => buildSpine(entityTypes), [entityTypes]);
  const issueSubjects = useMemo(
    () =>
      new Set(
        issues.filter((i) => i.kind === "entity_type").map((i) => i.subject),
      ),
    [issues],
  );
  const activeTypeNames = useMemo(
    () =>
      entityTypes
        .filter((t) => t.deprecated_at === null)
        .map((t) => t.name)
        .sort(),
    [entityTypes],
  );
  const currentType = useMemo(
    () => entityTypes.find((t) => t.name === selectedType) ?? null,
    [entityTypes, selectedType],
  );
  const currentRel = useMemo(
    () => relationships.find((r) => r.name === selectedRel) ?? null,
    [relationships, selectedRel],
  );

  // Keep drafts synced to the selected row (render-phase adjustment).
  const [draftKey, setDraftKey] = useState<string | null>(null);
  const wantedKey = creatingType
    ? "new"
    : currentType
      ? `${currentType.id}:${currentType.updated_at}`
      : null;
  if (tab === "entity-types" && wantedKey !== draftKey) {
    setDraftKey(wantedKey);
    setEntityDraft(
      creatingType
        ? { ...EMPTY_ENTITY_DRAFT }
        : currentType
          ? draftFromType(currentType)
          : null,
    );
  }
  const [relDraftKey, setRelDraftKey] = useState<string | null>(null);
  const wantedRelKey = creatingRel
    ? "new"
    : currentRel
      ? `${currentRel.id}:${currentRel.updated_at}`
      : null;
  if (tab === "relationships" && wantedRelKey !== relDraftKey) {
    setRelDraftKey(wantedRelKey);
    setRelDraft(
      creatingRel
        ? { ...EMPTY_RELATIONSHIP_DRAFT }
        : currentRel
          ? draftFromRelationship(currentRel)
          : null,
    );
  }

  const saveEntity = async () => {
    if (!entityDraft) return;
    // The server re-validates, but a binding that names a property the type
    // does not declare produces no error anywhere else: every entity comes
    // back "missing" and the map is silently empty. Refuse it here so the
    // analyst sees the reason next to the field they got wrong.
    const bindingProblem = validateGeoBinding(
      entityDraft.geoBinding,
      entityDraft.properties,
    );
    if (bindingProblem) {
      toast.error(bindingProblem);
      return;
    }
    if (!avatarPropertyIsValid(entityDraft.avatarProperty, entityDraft.properties)) {
      toast.error(i18nT("Choose a text or URL detail for the picture, or clear the selection."));
      return;
    }
    const windowProblem = validateTimeBinding(
      entityDraft.timeBinding,
      entityDraft.properties,
    );
    if (windowProblem) {
      toast.error(windowProblem);
      return;
    }
    const undecided = undecidedProperties(
      entityDraft.properties,
      new Set(entityDraft.savedPropertyNames),
      geoDatedProperties(entityDraft.geoBinding),
    );
    if (undecided.length > 0) {
      toast.error(
        i18nT(
          "Say whether {value0} can change over time: pick static or time-varying for each new detail.",
          { value0: undecided.join(", ") },
        ),
      );
      return;
    }
    // Returns the saved type's id so a deferred placement pass has something
    // to drive, including on create where the id does not exist until now.
    const writeEntity = async (deferPlacement: boolean): Promise<string> => {
      const payload = {
        ...entityWritePayload(entityDraft),
        ...(deferPlacement ? { defer_geo_placement: true } : {}),
      };
      if (creatingType) {
        const created = await createEntityType(projectId, {
          name: entityDraft.name.trim(),
          stratum: entityDraft.stratum,
          ...payload,
        });
        toast.success(i18nT('Created "{value0}"', { value0: created.name }));
        setCreatingType(false);
        setSelectedType(created.name);
        return created.id;
      }
      if (currentType) {
        await updateEntityType(projectId, currentType.id, {
          ...payload,
          avatar_property: entityDraft.avatarProperty || null,
        });
        toast.success(i18nT('Saved "{value0}"', { value0: currentType.name }));
        return currentType.id;
      }
      // Unreachable: the editor is open for a create or for a selected type,
      // and the save button is disabled otherwise. Throwing rather than
      // returning null keeps the deferred path from silently placing nothing.
      throw new Error(defineSourceText("No kind to save"));
    };

    setSaving(true);
    try {
      try {
        await writeEntity(false);
      } catch (err) {
        // 413 is the server refusing to place this type's entities inside the
        // request, not a bad binding. It is the one save failure with a way
        // forward, so it is offered rather than reported; anything else is a
        // real error and rethrows to the handler below.
        if (!(err instanceof ApiRequestError && err.status === 413)) throw err;
        const proceed = await confirm({
          title: i18nT("Place items of this kind in the background?"),
          description: i18nT(
            "{error}\n\nThe location settings will be saved now and items placed in batches. If you leave before this finishes, some items will not yet appear on the map. The placement summary will show this until placement runs to completion.",
            {
              error: err.detail ?? err.message,
            },
          ),
          confirmLabel: i18nT("Save and place"),
        });
        if (!proceed) return;
        const typeId = await writeEntity(true);
        setPlacing(0);
        await runGeoPlacement(projectId, typeId, setPlacing);
        toast.success(i18nT("Placed items of this kind on the map"));
      }
      await load();
      setPlacementToken((token) => token + 1);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Save failed"));
    } finally {
      setPlacing(null);
      setSaving(false);
    }
  };

  const toggleEntityDeprecation = async () => {
    if (!currentType) return;
    const retired = currentType.deprecated_at !== null;
    const ok = await confirm({
      title: defineText('{value0} "{value1}"?', {
        value0: retired ? i18nT("Restore") : i18nT("Retire"),
        value1: currentType.name,
      }),
      description: retired
        ? defineText(
            "This kind becomes active again for pulling from files and checking duplicates.",
          )
        : defineText(
            "Retired kinds are hidden from pickers; existing data is preserved.",
          ),
      confirmLabel: retired ? defineText("Restore") : defineText("Retire"),
    });
    if (!ok) return;
    try {
      await setEntityTypeDeprecation(
        projectId,
        currentType.id,
        retired ? "undeprecate" : "deprecate",
      );
      toast.success(retired ? i18nT("Restored") : i18nT("Retired"));
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Action failed"));
    }
  };

  const saveRelationship = async () => {
    if (!relDraft) return;
    setSaving(true);
    try {
      if (creatingRel) {
        const created = await createRelationshipType(
          projectId,
          relationshipCreatePayload(relDraft),
        );
        toast.success(i18nT('Created "{value0}"', { value0: created.name }));
        setCreatingRel(false);
        setSelectedRel(created.name);
      } else if (currentRel) {
        await updateRelationshipType(
          projectId,
          currentRel.id,
          relationshipWritePayload(relDraft),
        );
        toast.success(i18nT('Saved "{value0}"', { value0: currentRel.name }));
      }
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Save failed"));
    } finally {
      setSaving(false);
    }
  };

  const toggleRelDeprecation = async () => {
    if (!currentRel) return;
    const retired = currentRel.deprecated_at !== null;
    const ok = await confirm({
      title: defineText('{value0} "{value1}"?', {
        value0: retired ? i18nT("Restore") : i18nT("Retire"),
        value1: currentRel.name,
      }),
      description: retired
        ? defineText("The link kind becomes active again.")
        : defineText(
            "Retired link kinds stop connecting new items; existing links keep their source information.",
          ),
      confirmLabel: retired ? defineText("Restore") : defineText("Retire"),
    });
    if (!ok) return;
    try {
      await setRelationshipTypeDeprecation(
        projectId,
        currentRel.id,
        retired ? "undeprecate" : "deprecate",
      );
      toast.success(retired ? i18nT("Restored") : i18nT("Retired"));
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Action failed"));
    }
  };

  const typeIssues = issues.filter((i) => i.subject === selectedType);

  const toolbar = (
    <>
      <SegmentedTabs
        tabs={SCHEMA_TABS.map((item) => ({
          ...item,
          label: i18nT(item.label),
        }))}
        active={tab}
        onSelect={setTab}
      />
      {tab !== "properties" ? (
        <ToolbarSearch
          value={search}
          onChange={setSearch}
          placeholder={
            tab === "entity-types"
              ? i18nT("Search kinds…")
              : i18nT("Search links…")
          }
        />
      ) : null}
      <ToolbarSpacer />
      {tab === "entity-types" ? (
        <Button
          size="sm"
          className="h-7 px-2.5 text-xs"
          onClick={() => {
            setCreatingType(true);
            setSelectedType(null);
          }}
        >
          <IconPlus className="mr-1 h-3.5 w-3.5" /> {i18nRich("New kind")}
        </Button>
      ) : null}
      {tab === "relationships" ? (
        <Button
          size="sm"
          className="h-7 px-2.5 text-xs"
          onClick={() => {
            setCreatingRel(true);
            setSelectedRel(null);
          }}
        >
          <IconPlus className="mr-1 h-3.5 w-3.5" />{" "}
          {i18nRich("New link")}
        </Button>
      ) : null}
    </>
  );

  const entityInspector =
    tab === "entity-types" && entityDraft && !creatingType ? (
      <Inspector
        title={
          creatingType
            ? i18nT("New kind")
            : (currentType?.display_name ?? "")
        }
        subtitle={
          creatingType
            ? defineSourceText(
                "world types resolve; operational types belong to workflows",
              )
            : defineSourceText("{value0} · {value1}{value2}", {
                value0: entityDraft.name,
                value1: entityDraft.stratum === "operational" ? i18nT("Work kinds") : entityDraft.stratum === "world" ? i18nT("Real-world kinds") : entityDraft.stratum,
                value2: currentType?.deprecated_at
                  ? defineSourceText(" · retired")
                  : "",
              })
        }
        onClose={() => {
          setCreatingType(false);
          setSelectedType(null);
        }}
        actions={
          <>
            {!creatingType && currentType ? (
              <>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 px-2 text-xs"
                  onClick={() =>
                    onNavigate("library", {
                      tab: "migrate",
                      entityType: currentType.name,
                    })
                  }
                >
                  {i18nT("Rename…")}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 px-2 text-xs"
                  onClick={() => void toggleEntityDeprecation()}
                >
                  {currentType.deprecated_at
                    ? i18nT("Restore")
                    : i18nT("Retire")}
                </Button>
              </>
            ) : null}
            <Button
              size="sm"
              className="h-7 px-2.5 text-xs"
              disabled={
                saving ||
                !entityDraft.display_name.trim() ||
                (creatingType && !entityDraft.name.trim())
              }
              onClick={() => void saveEntity()}
            >
              {placing !== null
                ? i18nT("Placing {value0}…", { value0: formatNumber(placing) })
                : saving
                  ? i18nT("Saving…")
                  : creatingType
                    ? i18nT("Create")
                    : i18nT("Save")}
            </Button>
          </>
        }
      >
        {typeIssues.length ? (
          <InspectorSection label={defineSourceText("Problems")}>
            {typeIssues.map((issue, index) => (
              <div key={index} className="mb-1">
                <StatusChip
                  tone={issue.severity === "error" ? "danger" : "warning"}
                >
                  {issue.detail}
                </StatusChip>
              </div>
            ))}
          </InspectorSection>
        ) : null}
        <InspectorSection label={defineSourceText("Identity")}>
          {creatingType ? (
            <>
              <EditField
                label={defineSourceText("Name")}
                hint={defineSourceText("Short ID (can't change later)")}
              >
                <Input
                  value={entityDraft.name}
                  onChange={(e) =>
                    setEntityDraft({ ...entityDraft, name: e.target.value })
                  }
                  placeholder={i18nT("vendor")}
                  className="h-8 text-sm"
                />
              </EditField>
              <EditField label={defineSourceText("Category")}>
                <select
                  value={entityDraft.stratum}
                  onChange={(e) =>
                    setEntityDraft({ ...entityDraft, stratum: e.target.value })
                  }
                  className="h-8 w-full rounded-md border border-border bg-background px-2 text-sm"
                >
                  <option value="world">
                    {i18nT("Real-world thing (people, places, companies)")}
                  </option>
                  <option value="operational">
                    {i18nT("Piece of work (orders, tickets, jobs)")}
                  </option>
                </select>
              </EditField>
            </>
          ) : null}
          <EditField label={defineSourceText("Display name")}>
            <Input
              value={entityDraft.display_name}
              onChange={(e) =>
                setEntityDraft({ ...entityDraft, display_name: e.target.value })
              }
              className="h-8 text-sm"
            />
          </EditField>
          <EditField label={defineSourceText("Description")}>
            <textarea
              value={i18nT(entityDraft.description)}
              onChange={(e) =>
                setEntityDraft({ ...entityDraft, description: e.target.value })
              }
              rows={2}
              className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
            />
          </EditField>
          <EditField
            label={defineSourceText("Belongs under")}
            hint={defineSourceText(
              "Choose a broader kind in the same category.",
            )}
          >
            <select
              value={entityDraft.parent_type}
              onChange={(e) =>
                setEntityDraft({ ...entityDraft, parent_type: e.target.value })
              }
              className="h-8 w-full rounded-md border border-border bg-background px-2 text-sm"
            >
              <option value="">{i18nT("None")}</option>
              {activeTypeNames
                .filter((name) => name !== entityDraft.name)
                .map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
            </select>
          </EditField>
          <div className="grid grid-cols-2 gap-2">
            <EditField label={defineSourceText("Icon")}>
              <EntityTypeIconPicker
                label={null}
                value={entityDraft.icon}
                onChange={(icon) => setEntityDraft({ ...entityDraft, icon })}
              />
            </EditField>
            <ColorField
              label={defineSourceText("Color")}
              value={entityDraft.color}
              onChange={(color) => setEntityDraft({ ...entityDraft, color })}
              placeholder={i18nT("#7c3aed")}
            />
          </div>
        </InspectorSection>
        <InspectorSection label={defineSourceText("Other names")}>
          <ChipListEditor
            values={entityDraft.type_aliases}
            onChange={(type_aliases) =>
              setEntityDraft({ ...entityDraft, type_aliases })
            }
            placeholder={i18nT("add another name…")}
          />
        </InspectorSection>
        <InspectorSection label={defineSourceText("Details")}>
          <PropertyListEditor
            properties={entityDraft.properties}
            forEntityType
            datedByGeo={geoDatedProperties(entityDraft.geoBinding)}
            savedNames={new Set(entityDraft.savedPropertyNames)}
            onChange={(properties) =>
              setEntityDraft({ ...entityDraft, properties })
            }
          />
        </InspectorSection>
        {!creatingType && (
          <InspectorSection label={defineSourceText("Picture")}>
            <AvatarPropertyEditor
              properties={entityDraft.properties}
              value={entityDraft.avatarProperty}
              onChange={(avatarProperty) => setEntityDraft({ ...entityDraft, avatarProperty })}
            />
          </InspectorSection>
        )}
        <InspectorSection label={defineSourceText("Geography")}>
          <GeoBindingEditor
            properties={entityDraft.properties}
            value={entityDraft.geoBinding}
            onChange={(geoBinding) =>
              setEntityDraft({ ...entityDraft, geoBinding })
            }
            report={placement?.by_type[entityDraft.name] ?? null}
            reportLoading={placementLoading}
            reportError={placementError}
            showReport={!creatingType}
            onCreateProperties={(properties, geoBinding) =>
              setEntityDraft({ ...entityDraft, properties, geoBinding })
            }
          />
        </InspectorSection>
        <InspectorSection label={defineSourceText("Valid time")}>
          <TimeBindingEditor
            properties={entityDraft.properties}
            value={entityDraft.timeBinding}
            onChange={(timeBinding) =>
              setEntityDraft({ ...entityDraft, timeBinding })
            }
          />
        </InspectorSection>
        <InspectorSection
          label={defineSourceText("Operational workflow")}
          actions={
            <label className="flex items-center gap-1 text-[11px] text-muted-foreground">
              <input
                type="checkbox"
                checked={entityDraft.operationalEnabled}
                onChange={(e) =>
                  setEntityDraft({
                    ...entityDraft,
                    operationalEnabled: e.target.checked,
                  })
                }
              />
              {i18nRich("enabled")}
            </label>
          }
        >
          {entityDraft.operationalEnabled ? (
            <div className="space-y-1.5">
              {entityDraft.states.map((state, index) => (
                <div key={index} className="flex items-center gap-1.5">
                  <Input
                    value={state.name}
                    onChange={(e) =>
                      setEntityDraft({
                        ...entityDraft,
                        states: entityDraft.states.map((s, i) =>
                          i === index ? { ...s, name: e.target.value } : s,
                        ),
                      })
                    }
                    placeholder={i18nT("state_name")}
                    className="h-7 flex-1 text-xs"
                  />
                  <label className="flex items-center gap-1 text-[11px] text-muted-foreground">
                    <input
                      type="checkbox"
                      checked={state.terminal}
                      onChange={(e) =>
                        setEntityDraft({
                          ...entityDraft,
                          states: entityDraft.states.map((s, i) =>
                            i === index
                              ? { ...s, terminal: e.target.checked }
                              : s,
                          ),
                        })
                      }
                    />
                    {i18nT("terminal")}
                  </label>
                  <button
                    type="button"
                    aria-label={i18nT("Remove state")}
                    onClick={() =>
                      setEntityDraft({
                        ...entityDraft,
                        states: entityDraft.states.filter(
                          (_, i) => i !== index,
                        ),
                      })
                    }
                    className="text-muted-foreground hover:text-foreground"
                  >
                    <IconX className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
              <Button
                variant="outline"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() =>
                  setEntityDraft({
                    ...entityDraft,
                    states: [
                      ...entityDraft.states,
                      { name: "", terminal: false },
                    ],
                  })
                }
              >
                <IconPlus className="mr-1 h-3 w-3" /> {i18nT("State")}
              </Button>
              <EditField label={defineSourceText("Initial state")}>
                <select
                  value={entityDraft.initialState}
                  onChange={(e) =>
                    setEntityDraft({
                      ...entityDraft,
                      initialState: e.target.value,
                    })
                  }
                  className="h-8 w-full rounded-md border border-border bg-background px-2 text-sm"
                >
                  <option value="">{i18nT("first state")}</option>
                  {entityDraft.states
                    .filter((s) => s.name.trim())
                    .map((s) => (
                      <option key={s.name} value={s.name}>
                        {s.name}
                      </option>
                    ))}
                </select>
              </EditField>
            </div>
          ) : (
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Turn this on to track the stages that work items move through.",
              )}
            </p>
          )}
        </InspectorSection>
        {!creatingType && currentType ? (
          <InspectorSection label={defineSourceText("Participates in")}>
            {(() => {
              const related = relationships.filter(
                (rel) =>
                  rel.deprecated_at === null &&
                  // A side in another project names that project's kind.
                  ((!rel.from_type_project_id &&
                    [currentType.name, "*"].includes(rel.from_entity_type)) ||
                    (!rel.to_type_project_id &&
                      [currentType.name, "*"].includes(rel.to_entity_type))),
              );
              if (!related.length) {
                return (
                  <p className="text-xs text-muted-foreground">
                    {i18nT("No link kinds use this kind yet.")}
                  </p>
                );
              }
              return related.map((rel) => (
                <button
                  key={rel.id}
                  type="button"
                  className="block w-full py-0.5 text-left text-xs hover:underline"
                  onClick={() => {
                    setTab("relationships");
                    setSelectedRel(rel.name);
                    setCreatingRel(false);
                  }}
                >
                  <span className="font-medium">
                    {linkSideText(rel.from_entity_type, rel.from_type_project_id, organization.names)}
                  </span>{" "}
                  <span className="text-muted-foreground">{rel.name} →</span>{" "}
                  <span className="font-medium">
                    {linkSideText(rel.to_entity_type, rel.to_type_project_id, organization.names)}
                  </span>
                </button>
              ));
            })()}
          </InspectorSection>
        ) : null}
      </Inspector>
    ) : undefined;

  const relInspector =
    tab === "relationships" && relDraft && !creatingRel ? (
      <Inspector
        title={
          creatingRel
            ? i18nT("New link kind")
            : (currentRel?.display_name ?? "")
        }
        subtitle={
          creatingRel
            ? defineSourceText("A link between kinds (* = any)")
            : defineSourceText("{value0}{value1}", {
                value0: relDraft.name,
                value1: currentRel?.deprecated_at
                  ? defineSourceText(" · retired")
                  : "",
              })
        }
        onClose={() => {
          setCreatingRel(false);
          setSelectedRel(null);
        }}
        actions={
          <>
            {!creatingRel && currentRel ? (
              <Button
                variant="outline"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => void toggleRelDeprecation()}
              >
                {currentRel.deprecated_at
                  ? i18nT("Restore")
                  : i18nT("Retire")}
              </Button>
            ) : null}
            <Button
              size="sm"
              className="h-7 px-2.5 text-xs"
              disabled={
                saving ||
                !relDraft.display_name.trim() ||
                (creatingRel && !relDraft.name.trim())
              }
              onClick={() => void saveRelationship()}
            >
              {saving
                ? i18nT("Saving…")
                : creatingRel
                  ? i18nT("Create")
                  : i18nT("Save")}
            </Button>
          </>
        }
      >
        <InspectorSection label={defineSourceText("Identity")}>
          {creatingRel ? (
            <EditField
              label={defineSourceText("Name")}
              hint={defineSourceText("Short ID (can't change later)")}
            >
              <Input
                value={relDraft.name}
                onChange={(e) =>
                  setRelDraft({ ...relDraft, name: e.target.value })
                }
                placeholder={i18nT("employed_by")}
                className="h-8 text-sm"
              />
            </EditField>
          ) : null}
          <EditField label={defineSourceText("Display name")}>
            <Input
              value={relDraft.display_name}
              onChange={(e) =>
                setRelDraft({ ...relDraft, display_name: e.target.value })
              }
              className="h-8 text-sm"
            />
          </EditField>
          <EditField label={defineSourceText("Description")}>
            <textarea
              value={i18nT(relDraft.description)}
              onChange={(e) =>
                setRelDraft({ ...relDraft, description: e.target.value })
              }
              rows={2}
              className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
            />
          </EditField>
        </InspectorSection>
        <InspectorSection label={defineSourceText("Endpoints")}>
          <div className="mb-3 grid gap-3 sm:grid-cols-2">
            {(["from", "to"] as const).map((end) => (
              <LinkEndpointField
                key={end}
                label={end === "from" ? i18nT("From") : i18nT("To")}
                side={{
                  projectId: relDraft[`${end}_type_project_id`],
                  typeName: relDraft[`${end}_entity_type`],
                }}
                homeTypeNames={activeTypeNames}
                projects={organization.projects}
                projectNames={organization.names}
                projectLocked
                onChange={(side) =>
                  setRelDraft({ ...relDraft, [`${end}_entity_type`]: side.typeName })
                }
              />
            ))}
          </div>
          <EditField label={defineSourceText("Cardinality")}>
            <select
              value={relDraft.cardinality}
              onChange={(e) =>
                setRelDraft({ ...relDraft, cardinality: e.target.value })
              }
              className="h-8 w-full rounded-md border border-border bg-background px-2 text-sm"
            >
              {CARDINALITIES.map((c) => (
                <option key={c} value={c}>
                  {c.replaceAll("_", " ")}
                </option>
              ))}
            </select>
          </EditField>
        </InspectorSection>
        <InspectorSection label={defineSourceText("Other names")}>
          <ChipListEditor
            values={relDraft.predicate_aliases}
            onChange={(predicate_aliases) =>
              setRelDraft({ ...relDraft, predicate_aliases })
            }
            placeholder={i18nT("add another name…")}
          />
        </InspectorSection>
        <InspectorSection label={defineSourceText("Details")}>
          <p
            className="mb-1.5 text-[11px] text-muted-foreground"
            data-testid="relationship-dated-note"
          >
            {i18nT(
              "Each link has start and end dates. These details describe the link itself.",
            )}
          </p>
          <PropertyListEditor
            properties={relDraft.properties}
            onChange={(properties) => setRelDraft({ ...relDraft, properties })}
          />
        </InspectorSection>
        <InspectorSection
          label={defineSourceText("Inference")}
          actions={
            <label className="flex items-center gap-1 text-[11px] text-muted-foreground">
              <input
                type="checkbox"
                checked={relDraft.inference_enabled}
                onChange={(e) =>
                  setRelDraft({
                    ...relDraft,
                    inference_enabled: e.target.checked,
                  })
                }
              />
              {i18nRich("enabled")}
            </label>
          }
        >
          {relDraft.inference_enabled ? (
            <EditField
              label={defineSourceText("Policy (JSON)")}
              hint={defineSourceText(
                "e.g. '{'\"auto_accept\": false, \"auto_accept_threshold\": 0.9'}'",
              )}
            >
              <textarea
                value={relDraft.inference_policy}
                onChange={(e) =>
                  setRelDraft({ ...relDraft, inference_policy: e.target.value })
                }
                rows={5}
                spellCheck={false}
                className="w-full rounded-md border border-border bg-background px-2 py-1.5 font-mono text-xs"
              />
            </EditField>
          ) : (
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Turn this on to find links of this kind from files using a rule.",
              )}
            </p>
          )}
        </InspectorSection>
      </Inspector>
    ) : undefined;

  if (tab === "properties") {
    return (
      <div className="flex h-full min-h-0 flex-col">
        <div className="flex shrink-0 items-center gap-2 border-b border-border px-3 py-1.5">
          <SegmentedTabs
            tabs={SCHEMA_TABS.map((item) => ({
              ...item,
              label: i18nT(item.label),
            }))}
            active={tab}
            onSelect={setTab}
          />
        </div>
        <div className="min-h-0 flex-1">
          <PropertiesPanel
            projectId={projectId}
            onBrowseRecords={() => onNavigate("extraction", { tab: "entities" })}
          />
        </div>
      </div>
    );
  }

  return (
    <>
      <SectionShell
        toolbar={toolbar}
        inspector={tab === "entity-types" ? entityInspector : relInspector}
      >
        {error ? <ErrorNote message={error} /> : null}

        {tab === "entity-types" ? (
          loading && entityTypes.length === 0 ? (
            <SkeletonRows />
          ) : entityTypes.length === 0 ? (
            <EmptyState
              title={i18nT("No kinds yet")}
              hint={defineSourceText(
                "Create your first kind here, or ask the agent to suggest kinds from your documents.",
              )}
              action={
                <Button
                  size="sm"
                  className="h-7 px-2.5 text-xs"
                  onClick={() => {
                    setCreatingType(true);
                    setSelectedType(null);
                  }}
                >
                  <IconPlus className="mr-1 h-3.5 w-3.5" />{" "}
                  {i18nRich("New kind")}
                </Button>
              }
            />
          ) : (
            <div className="py-2">
              <SpineGroup
                label={defineSourceText("Real-world kinds")}
                rows={spine.world}
                selected={selectedType}
                issueSubjects={issueSubjects}
                onSelect={(name) => {
                  setSelectedType(name);
                  setCreatingType(false);
                }}
                query={query}
              />
              <SpineGroup
                label={defineSourceText("Work kinds")}
                rows={spine.operational}
                selected={selectedType}
                issueSubjects={issueSubjects}
                onSelect={(name) => {
                  setSelectedType(name);
                  setCreatingType(false);
                }}
                query={query}
              />
              {spine.deprecated.length ? (
                <div className="mb-3">
                  <div className="px-3 py-1 text-label font-medium text-muted-foreground">
                    {i18nT("Retired")}
                    <span className="ml-1.5 text-muted-foreground/60">
                      {spine.deprecated.length}
                    </span>
                  </div>
                  {spine.deprecated.map((type) => (
                    <button
                      key={type.id}
                      type="button"
                      data-active={selectedType === type.name}
                      onClick={() => {
                        setSelectedType(type.name);
                        setCreatingType(false);
                      }}
                      className="flex w-full items-center gap-1.5 px-3 py-1 text-left text-xs text-muted-foreground/70 line-through transition-colors hover:bg-muted/50 data-[active=true]:bg-muted"
                    >
                      <IconCircleFilled className="h-2 w-2 shrink-0 opacity-40" />
                      {type.display_name}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          )
        ) : null}

        {tab === "relationships" ? (
          <DataTable
            columns={[
              {
                key: "name",
                header: defineSourceText("Link"),
                render: (rel: RelationshipTypeDetail) => (
                  <div
                    className={
                      rel.deprecated_at ? "opacity-60 line-through" : ""
                    }
                  >
                    <div className="font-medium">{rel.display_name}</div>
                    <div className="text-[10px] text-muted-foreground">
                      {rel.name}
                    </div>
                  </div>
                ),
              },
              {
                key: "endpoints",
                header: defineSourceText("From → To"),
                render: (rel) => (
                  <span className="tabular-nums">
                    {linkSideText(rel.from_entity_type, rel.from_type_project_id, organization.names)}{" "}
                    → {linkSideText(rel.to_entity_type, rel.to_type_project_id, organization.names)}
                  </span>
                ),
              },
              {
                key: "cardinality",
                header: defineSourceText("Cardinality"),
                render: (rel) => rel.cardinality.replaceAll("_", " "),
              },
              {
                key: "inference",
                header: defineSourceText("Inference"),
                render: (rel) =>
                  rel.inference_enabled ? (
                    <StatusChip tone="info">{i18nT("on")}</StatusChip>
                  ) : (
                    <span className="text-muted-foreground">
                      {i18nT("off")}
                    </span>
                  ),
              },
            ]}
            rows={relationships.filter(
              (rel) =>
                !query ||
                rel.name.includes(query.toLowerCase()) ||
                rel.display_name.toLowerCase().includes(query.toLowerCase()),
            )}
            rowKey={(rel) => rel.name}
            selectedKey={selectedRel}
            onRowClick={(rel) => {
              setSelectedRel(rel.name);
              setCreatingRel(false);
            }}
            loading={loading}
            empty={
              <EmptyState
                title={i18nT("No link kinds yet")}
                hint={defineSourceText(
                  "Link kinds describe how items connect.",
                )}
                action={
                  <Button
                    size="sm"
                    className="h-7 px-2.5 text-xs"
                    onClick={() => {
                      setCreatingRel(true);
                      setSelectedRel(null);
                    }}
                  >
                    <IconPlus className="mr-1 h-3.5 w-3.5" />{" "}
                    {i18nRich("New link")}
                  </Button>
                }
              />
            }
          />
        ) : null}
      </SectionShell>
      <EntityTypeCreationWalkthrough
        open={creatingType}
        draft={entityDraft}
        typeNames={activeTypeNames}
        busy={saving}
        onOpenChange={(open) => {
          if (!open) setCreatingType(false);
        }}
        onChange={setEntityDraft}
        onCreate={() => void saveEntity()}
      />
      <RelationshipTypeCreationWalkthrough
        open={creatingRel}
        draft={relDraft}
        typeNames={activeTypeNames}
        projects={organization.projects}
        projectNames={organization.names}
        busy={saving}
        onOpenChange={(open) => {
          if (!open) setCreatingRel(false);
        }}
        onChange={setRelDraft}
        onCreate={() => void saveRelationship()}
      />
    </>
  );
}
