import { useEditorSession } from "@/hooks/useEditorSession";
import { useEffect, useMemo, useState } from "react";
import { IconPlus, IconSearch, IconTrash } from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  fetchProjectWorkspace,
  type AssetDescriptor,
  type AssetKind,
} from "@/modules/workspace/api";

import {
  updateManagedPipelineDefinition,
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeRead,
} from "../api";
import {
  setPipelineNodeStaticInputAssets,
  type PipelineStaticInputAsset,
} from "../pipelineDefinitionMutations";
import { InspectorSection } from "./Inspector";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

const INPUT_KINDS: AssetKind[] = [
  "datatable",
  "document",
  "file",
  "document_workspace",
];

interface Props {
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
}

export function StaticInputAssetsSection({
  definition,
  node,
  onDefinitionUpdated,
}: Props) {
  const { t: i18nT } = useI18n();
  const currentInputs = useMemo(
    () => staticInputsFromConfig(node.config ?? {}),
    [node.config],
  );
  const upstreamWired = Boolean(
    (node.config as Record<string, unknown> | null | undefined)?.[
      "upstream_node_key"
    ] || (node.dependencies ?? []).length > 0,
  );
  const [draft, setDraft] = useState<PipelineStaticInputAsset[]>(currentInputs);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<AssetDescriptor[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  useEditorSession(true, JSON.stringify([definition.id, node.node_key]), () => {
    setDraft(currentInputs);
  });

  useEffect(() => {
    const controller = new AbortController();
    const handle = window.setTimeout(() => {
      setLoading(true);
      fetchProjectWorkspace(definition.project_id, {
        q: query.trim() || null,
        kind: INPUT_KINDS,
        limit: 12,
        include_total: false,
        include_facets: false,
        include_tag_facets: false,
        include_asset_details: false,
        include_thumbnails: false,
        include_live: false,
        signal: controller.signal,
      })
        .then((response) => setResults(response.assets))
        .catch((err) => {
          if (controller.signal.aborted) return;
          toast.error(
            err instanceof Error
              ? err.message
              : i18nT("Failed to search inputs"),
          );
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, 180);
    return () => {
      window.clearTimeout(handle);
      controller.abort();
    };
  }, [definition.project_id, i18nT, query]);

  const attachedKeys = useMemo(
    () =>
      new Set(draft.map((asset) => assetKey(asset.asset_kind, asset.asset_id))),
    [draft],
  );
  const dirty = !sameInputs(draft, currentInputs);

  const addAsset = (asset: AssetDescriptor) => {
    const key = assetKey(asset.kind, asset.id);
    if (attachedKeys.has(key)) return;
    setDraft((current) => [
      ...current,
      {
        asset_kind: asset.kind,
        asset_id: asset.id,
        display_name: asset.name,
      },
    ]);
  };

  const save = async () => {
    setSaving(true);
    try {
      const nodes = setPipelineNodeStaticInputAssets(
        definition,
        node.node_key,
        draft,
      );
      const updated = await updateManagedPipelineDefinition(definition.id, {
        nodes,
      });
      onDefinitionUpdated(updated);
      toast.success(i18nT("Input assets saved"));
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to save input assets"),
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <InspectorSection label={defineSourceText("Extra inputs (optional)")}>
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Hand this step specific tables, documents, or files on top of what flows in from connected steps.",
        )}
      </p>
      <div className="relative">
        <IconSearch
          className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground"
          aria-hidden
        />
        <Input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={i18nT("Search project inputs...")}
          className="pl-8"
          aria-label={i18nT("Search input assets")}
        />
      </div>
      <div className="max-h-44 space-y-1 overflow-y-auto rounded-md border border-border bg-background p-1">
        {loading ? (
          <div className="px-2 py-2 text-xs text-muted-foreground">
            {i18nT("Searching...")}
          </div>
        ) : results.length === 0 ? (
          <div className="px-2 py-2 text-xs text-muted-foreground">
            {i18nT(
              "No matching tables, documents, files, or document workspaces.",
            )}
          </div>
        ) : (
          results.map((asset) => {
            const attached = attachedKeys.has(assetKey(asset.kind, asset.id));
            return (
              <button
                key={`${asset.kind}:${asset.id}`}
                type="button"
                onClick={() => addAsset(asset)}
                disabled={attached}
                className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-xs hover:bg-muted disabled:opacity-60"
              >
                <IconPlus className="h-3.5 w-3.5 shrink-0" aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">
                    {asset.name}
                  </span>
                  <span className="block truncate text-muted-foreground">
                    {inputKindLabel(asset.kind)}
                    {typeof asset.size_metric === "number"
                      ? i18nT("· {value0}", {
                          value0:
                            asset.size_metric.toLocaleString(getActiveLocale()),
                        })
                      : ""}
                    {attached ? i18nT("· attached") : ""}
                  </span>
                </span>
              </button>
            );
          })
        )}
      </div>
      <div className="space-y-1">
        {draft.length === 0 ? (
          <div className="rounded-md border border-dashed border-border px-3 py-2 text-xs text-muted-foreground">
            {upstreamWired
              ? i18nT(
                  "None - this step already reads from the step connected on the canvas.",
                )
              : i18nT("None attached.")}
          </div>
        ) : (
          draft.map((asset) => (
            <div
              key={assetKey(asset.asset_kind, asset.asset_id)}
              className="flex items-center gap-2 rounded-md border border-border bg-muted/20 px-2 py-1.5 text-xs"
            >
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">
                  {asset.display_name || asset.asset_id}
                </span>
                <span className="block truncate text-muted-foreground">
                  {inputKindLabel(asset.asset_kind)}
                </span>
              </span>
              <button
                type="button"
                onClick={() =>
                  setDraft((current) =>
                    current.filter(
                      (entry) =>
                        assetKey(entry.asset_kind, entry.asset_id) !==
                        assetKey(asset.asset_kind, asset.asset_id),
                    ),
                  )
                }
                className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
                aria-label={i18nT("Remove {value0}", {
                  value0: asset.display_name || asset.asset_id,
                })}
              >
                <IconTrash className="h-3.5 w-3.5" aria-hidden />
              </button>
            </div>
          ))
        )}
      </div>
      <div className="flex justify-end">
        <Button
          size="sm"
          onClick={() => void save()}
          disabled={!dirty || saving}
        >
          {saving ? i18nT("Saving...") : i18nT("Save inputs")}
        </Button>
      </div>
    </InspectorSection>
  );
}

function staticInputsFromConfig(
  config: Record<string, unknown>,
): PipelineStaticInputAsset[] {
  const raw = config.static_input_assets;
  if (!Array.isArray(raw)) return [];
  return raw
    .filter(
      (item): item is Record<string, unknown> =>
        Boolean(item) && typeof item === "object",
    )
    .map((item) => ({
      asset_kind: typeof item.asset_kind === "string" ? item.asset_kind : "",
      asset_id: typeof item.asset_id === "string" ? item.asset_id : "",
      display_name:
        typeof item.display_name === "string" ? item.display_name : undefined,
    }))
    .filter((item) => item.asset_kind && item.asset_id);
}

function sameInputs(
  left: PipelineStaticInputAsset[],
  right: PipelineStaticInputAsset[],
): boolean {
  if (left.length !== right.length) return false;
  const rightKeys = new Set(
    right.map((asset) => assetKey(asset.asset_kind, asset.asset_id)),
  );
  return left.every((asset) =>
    rightKeys.has(assetKey(asset.asset_kind, asset.asset_id)),
  );
}

function assetKey(kind: string, id: string): string {
  return `${kind}:${id}`;
}

function inputKindLabel(kind: string): string {
  switch (kind) {
    case "datatable":
      return defineSourceText("Data table");
    case "document":
      return defineSourceText("Document");
    case "file":
      return defineSourceText("File");
    case "document_workspace":
      return defineSourceText("Document workspace");
    default:
      return kind.replace(/_/g, " ");
  }
}
