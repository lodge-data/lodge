import { useEffect, useMemo, useState } from "react";
import { IconLoader2 } from "@tabler/icons-react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatDateTime } from "@/lib/format";
import {
  defineText,
  defineSourceText,
  getActiveLocale,
  useI18n,
} from "@/lib/i18n";
import {
  isPropertyKind,
  isRelationshipKind,
  kindLabel,
  typeNameFromSurface,
  VOCABULARY_UPDATED_TOAST,
  type RawObservationGroup,
} from "@/modules/admin/ontologyCuration/unboundTypes";
import {
  FieldRow,
  Inspector,
  InspectorSection,
  StatusChip,
  type StatusTone,
} from "./ui";

interface TypeOption {
  id: string;
  name: string;
  display_name: string;
}

export function UnboundInspector({
  projectId,
  group,
  tone,
  busy,
  onClose,
  onPromote,
  onDismiss,
  onBound,
}: {
  projectId: string;
  group: RawObservationGroup;
  tone: StatusTone;
  busy: boolean;
  onClose: () => void;
  onPromote: () => void;
  onDismiss: (group: RawObservationGroup) => void;
  onBound: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const relationship = isRelationshipKind(group.observation_kind);
  const property = isPropertyKind(group.observation_kind);
  // Keyed on the group by the parent, so this remounts (and resets) per group.
  const [bindPanel, setBindPanel] = useState<"type" | "property" | null>(null);

  return (
    <Inspector
      title={group.display_name}
      subtitle={defineSourceText("Seen {value0} time(s)", {
        value0: group.count.toLocaleString(getActiveLocale()),
      })}
      onClose={onClose}
      actions={
        <StatusChip tone={tone}>{kindLabel(group.observation_kind)}</StatusChip>
      }
    >
      <InspectorSection label={defineSourceText("Window")}>
        <FieldRow label={defineSourceText("First seen")}>
          {group.first_seen ? formatDateTime(group.first_seen) : "—"}
        </FieldRow>
        <FieldRow label={defineSourceText("Last seen")}>
          {group.last_seen ? formatDateTime(group.last_seen) : "—"}
        </FieldRow>
      </InspectorSection>

      {group.sample_contexts.length > 0 ? (
        <InspectorSection label={defineSourceText("Sample mentions")}>
          <div className="max-h-48 space-y-1 overflow-y-auto">
            {group.sample_contexts.map((context, index) => (
              <p
                key={index}
                className="rounded border border-border bg-muted/20 px-2 py-1 text-[11px] leading-relaxed"
              >
                {context}
              </p>
            ))}
          </div>
        </InspectorSection>
      ) : null}

      {group.sample_source_asset_ids.length > 0 ? (
        <InspectorSection label={defineSourceText("Sample source documents")}>
          <p className="font-mono text-[11px] text-muted-foreground">
            {group.sample_source_asset_ids
              .map((id) => id.slice(0, 8))
              .join(", ")}
          </p>
        </InspectorSection>
      ) : null}

      <InspectorSection label={defineSourceText("Actions")}>
        {bindPanel === "type" ? (
          <BindTypeForm
            projectId={projectId}
            group={group}
            relationship={relationship}
            onCancel={() => setBindPanel(null)}
            onDone={onBound}
          />
        ) : bindPanel === "property" ? (
          <BindPropertyForm
            projectId={projectId}
            group={group}
            onCancel={() => setBindPanel(null)}
            onDone={onBound}
          />
        ) : (
          <div className="flex flex-col gap-2">
            {property ? (
              <Button
                size="sm"
                disabled={busy}
                onClick={() => setBindPanel("property")}
              >
                {i18nT("Bind detail")}
              </Button>
            ) : (
              <>
                <Button size="sm" disabled={busy} onClick={onPromote}>
                  {i18nRich("Promote to new {value0} type", {
                    value0: relationship
                      ? i18nT("link")
                      : i18nT("item"),
                  })}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy}
                  onClick={() => setBindPanel("type")}
                >
                  {i18nT("Bind to existing kind")}
                </Button>
              </>
            )}
            <Button
              variant="ghost"
              size="sm"
              className="text-destructive hover:text-destructive"
              disabled={busy}
              onClick={() => onDismiss(group)}
            >
              {i18nT("Dismiss group")}
            </Button>
          </div>
        )}
      </InspectorSection>
    </Inspector>
  );
}

// Typeahead over the project's existing vocabulary; picking a type binds the
// whole group to it (learning the surface as an alias, recovering parked edges).
function BindTypeForm({
  projectId,
  group,
  relationship,
  onCancel,
  onDone,
}: {
  projectId: string;
  group: RawObservationGroup;
  relationship: boolean;
  onCancel: () => void;
  onDone: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [options, setOptions] = useState<TypeOption[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [bindingName, setBindingName] = useState<string | null>(null);

  useEffect(() => {
    if (!projectId) return;
    let cancelled = false;
    setLoading(true);
    const endpoint = relationship
      ? `/admin/relationship-types?project_id=${projectId}`
      : `/admin/entity-types?project_id=${projectId}`;
    apiFetch<TypeOption[]>(endpoint)
      .then((rows) => {
        if (!cancelled) setOptions(rows ?? []);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          toast.error(
            err instanceof Error ? err.message : i18nT("Failed to load types"),
          );
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [i18nT, projectId, relationship]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return options;
    return options.filter(
      (option) =>
        option.name.toLowerCase().includes(needle) ||
        option.display_name.toLowerCase().includes(needle),
    );
  }, [options, query]);

  async function bind(option: TypeOption) {
    setBindingName(option.name);
    try {
      const result = await apiFetch<{
        updated: number;
        alias_learned: boolean;
        recovered_edges: number;
      }>("/admin/ontology/raw-observations/bind", {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId,
          observation_kind: group.observation_kind,
          normalized_name: group.normalized_name,
          canonical_name: option.name,
        }),
      });
      const parts = [
        `Bound ${result.updated.toLocaleString(getActiveLocale())} observation(s) to "${option.name}".`,
      ];
      if (result.alias_learned) {
        parts.push("Future extractions bind this surface automatically.");
      }
      if (result.recovered_edges > 0) {
        parts.push(
          `Recovered ${result.recovered_edges.toLocaleString(getActiveLocale())} parked relationship(s) with no LLM spend.`,
        );
      }
      toast.success(VOCABULARY_UPDATED_TOAST, { description: parts.join(" ") });
      onDone();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to bind group"),
      );
    } finally {
      setBindingName(null);
    }
  }

  return (
    <div className="space-y-2">
      <p className="text-[11px] text-muted-foreground">
        {i18nT(
          '"{value0}" becomes another name for the chosen kind; waiting links are recovered immediately.',
          { value0: group.display_name },
        )}
      </p>
      <Input
        autoFocus
        className="h-8 text-sm"
        placeholder={i18nT("Search kinds…")}
        aria-label={i18nT("Search kinds…")}
        value={query}
        onChange={(event) => setQuery(event.target.value)}
      />
      <div className="max-h-56 overflow-y-auto rounded border border-border">
        {loading ? (
          <div className="flex justify-center py-4 text-muted-foreground">
            <IconLoader2 className="h-4 w-4 animate-spin" />
          </div>
        ) : filtered.length === 0 ? (
          <p className="px-2 py-4 text-center text-xs text-muted-foreground">
            {i18nT("No matching kinds.")}
          </p>
        ) : (
          <ul>
            {filtered.map((option) => (
              <li key={option.id}>
                <button
                  type="button"
                  className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-xs hover:bg-muted/40"
                  disabled={bindingName !== null}
                  onClick={() => void bind(option)}
                >
                  <span className="font-medium">{option.display_name}</span>
                  <span className="font-mono text-[11px] text-muted-foreground">
                    {option.name}
                  </span>
                  {bindingName === option.name ? (
                    <IconLoader2 className="ml-auto h-3.5 w-3.5 animate-spin text-muted-foreground" />
                  ) : null}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <Button variant="ghost" size="sm" onClick={onCancel}>
        {i18nT("Cancel")}
      </Button>
    </div>
  );
}

const PROPERTY_VALUE_TYPES = [
  { value: "string", label: defineText("Text") },
  { value: "number", label: defineText("Number") },
  { value: "boolean", label: defineText("True / false") },
  { value: "date", label: defineText("Date") },
] as const;

type PropertyValueType = (typeof PROPERTY_VALUE_TYPES)[number]["value"];

// Binds a raw property key to a canonical definition: the server creates/reuses
// the definition, learns the raw key as an alias, and migrates stored values.
function BindPropertyForm({
  projectId,
  group,
  onCancel,
  onDone,
}: {
  projectId: string;
  group: RawObservationGroup;
  onCancel: () => void;
  onDone: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [canonicalName, setCanonicalName] = useState(() =>
    typeNameFromSurface(group.display_name),
  );
  const [valueType, setValueType] = useState<PropertyValueType>("string");
  const [saving, setSaving] = useState(false);

  async function bind() {
    const name = canonicalName.trim();
    if (!name) return;
    setSaving(true);
    try {
      const result = await apiFetch<{
        observations_resolved: number;
        entities_migrated: number;
        typed_rows_synced: number;
      }>("/admin/ontology/raw-observations/bind-property", {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId,
          observation_kind: group.observation_kind,
          normalized_name: group.normalized_name,
          canonical_name: name,
          value_type: valueType,
          create_definition: true,
        }),
      });
      toast.success(
        i18nT("Items updated: {value0}; values ready to filter: {value1}", {
          value0: result.entities_migrated.toLocaleString(getActiveLocale()),
          value1: result.typed_rows_synced.toLocaleString(getActiveLocale()),
        }),
        {
          description: i18nT(
            'Observations matched: {count} to "{name}". Future files match "{group}" automatically.',
            {
              count: result.observations_resolved,
              name,
              group: group.display_name,
            },
          ),
        },
      );
      onDone();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to bind detail"),
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-2">
      <label className="flex flex-col gap-1">
        <span className="text-[11px] text-muted-foreground">
          {i18nT("Detail name")}
        </span>
        <Input
          className="h-8 font-mono text-sm"
          value={canonicalName}
          onChange={(event) => setCanonicalName(event.target.value)}
        />
      </label>
      <label className="flex flex-col gap-1">
        <span className="text-[11px] text-muted-foreground">
          {i18nT("Value type")}
        </span>
        <select
          className="h-8 rounded border border-border bg-background px-2 text-sm"
          value={valueType}
          onChange={(event) =>
            setValueType(event.target.value as PropertyValueType)
          }
        >
          {PROPERTY_VALUE_TYPES.map((option) => (
            <option key={option.value} value={option.value}>
              {i18nT(option.label)}
            </option>
          ))}
        </select>
      </label>
      <p className="rounded border border-border bg-muted/20 px-2 py-1 text-[11px] text-muted-foreground">
        {i18nT(
          'This creates or reuses the detail and adds "{value0} {value1}" as another name. Existing items are updated so their values can be filtered.',
          { value0: " ", value1: group.display_name },
        )}
      </p>
      <div className="flex gap-2">
        <Button
          size="sm"
          onClick={() => void bind()}
          disabled={saving || !canonicalName.trim()}
        >
          {saving ? <IconLoader2 className="h-3.5 w-3.5 animate-spin" /> : null}{" "}
          {i18nRich("Bind {value0} observation(s)", {
            value0: group.count.toLocaleString(getActiveLocale()),
          })}
        </Button>
        <Button variant="ghost" size="sm" onClick={onCancel} disabled={saving}>
          {i18nT("Cancel")}
        </Button>
      </div>
    </div>
  );
}
