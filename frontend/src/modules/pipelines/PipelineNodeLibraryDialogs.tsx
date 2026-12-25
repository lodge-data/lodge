import { useMemo, useState } from "react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";

import type { ManagedPipelineNodeTypeDefinition } from "./api";
import { PipelineNodeTypeLogo } from "./PipelineNodeRuntimeLogo";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function ConnectorTypeLibraryDialog({
  open,
  loading,
  error,
  nodeTypes,
  onOpenChange,
  onPick,
}: {
  open: boolean;
  loading: boolean;
  error: string | null;
  nodeTypes: ManagedPipelineNodeTypeDefinition[];
  onOpenChange: (open: boolean) => void;
  onPick: (nodeType: ManagedPipelineNodeTypeDefinition) => void;
}) {
  const { t: i18nT } = useI18n();
  const [search, setSearch] = useState("");
  const filtered = useNodeLibrarySearch(nodeTypes, search);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>{i18nT("Add connector node")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Pick the source type this node represents. You will configure the actual connector after the typed node is on the canvas.",
            )}
          </DialogDescription>
        </DialogHeader>
        <NodeLibrarySearch
          value={search}
          onChange={setSearch}
          placeholder={i18nT("Search connector types...")}
        />
        <NodeLibraryState
          loading={loading}
          error={error}
          empty={filtered.length === 0}
          emptyLabel={defineSourceText("No connector types match \"{value0}\".", { value0: search })}
          loadingLabel={defineSourceText("Loading connector types...")}
        />
        {!loading && filtered.length > 0 && (
          <div className="grid max-h-[56vh] gap-2 overflow-y-auto pr-1 sm:grid-cols-2 lg:grid-cols-3">
            {filtered.map((nodeType) => (
              <button
                key={nodeType.key}
                type="button"
                onClick={() => onPick(nodeType)}
                className="group flex items-start gap-3 rounded-md border border-border bg-background p-3 text-left transition hover:border-selection-border hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
              >
                <PipelineNodeTypeLogo
                  nodeTypeDefinition={nodeType}
                  connectorSize={32}
                  connectorClassName="mt-0.5 shrink-0 rounded-sm bg-white p-[2px]"
                />
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium">
                    {nodeType.label}
                  </span>
                  <span className="mt-0.5 block text-xs text-muted-foreground">
                    {nodeType.description}
                  </span>
                </span>
              </button>
            ))}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function TransformTypeLibraryDialog({
  open,
  loading,
  error,
  nodeTypes,
  onOpenChange,
  onPick,
}: {
  open: boolean;
  loading: boolean;
  error: string | null;
  nodeTypes: ManagedPipelineNodeTypeDefinition[];
  onOpenChange: (open: boolean) => void;
  onPick: (nodeType: ManagedPipelineNodeTypeDefinition) => void;
}) {
  const { t: i18nT } = useI18n();
  const [search, setSearch] = useState("");
  const filtered = useNodeLibrarySearch(nodeTypes, search);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>{i18nT("Add step")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Pick the transform type. After it is on the canvas, use the node panel to create a node-owned transform or copy an existing transform into it.",
            )}
          </DialogDescription>
        </DialogHeader>
        <NodeLibrarySearch
          value={search}
          onChange={setSearch}
          placeholder={i18nT("Search steps...")}
        />
        <NodeLibraryState
          loading={loading}
          error={error}
          empty={filtered.length === 0}
          emptyLabel={defineSourceText("No transform types match \"{value0}\".", { value0: search })}
          loadingLabel={defineSourceText("Loading transform types...")}
        />
        {!loading && filtered.length > 0 && (
          <div className="grid max-h-[56vh] gap-2 overflow-y-auto pr-1 sm:grid-cols-2 lg:grid-cols-3">
            {filtered.map((nodeType) => (
              <button
                key={nodeType.key}
                type="button"
                onClick={() => onPick(nodeType)}
                className="group flex items-start gap-3 rounded-md border border-border bg-background p-3 text-left transition hover:border-selection-border hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
              >
                <span className="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border bg-muted text-muted-foreground">
                  <PipelineNodeTypeLogo
                    nodeTypeDefinition={nodeType}
                    className="h-4 w-4"
                  />
                </span>
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium">
                    {nodeType.label}
                  </span>
                  <span className="mt-0.5 line-clamp-2 block text-xs text-muted-foreground">
                    {nodeType.description}
                  </span>
                </span>
              </button>
            ))}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function OutputTypeLibraryDialog({
  open,
  loading,
  error,
  nodeTypes,
  onOpenChange,
  onPick,
}: {
  open: boolean;
  loading: boolean;
  error: string | null;
  nodeTypes: ManagedPipelineNodeTypeDefinition[];
  onOpenChange: (open: boolean) => void;
  onPick: (nodeType: ManagedPipelineNodeTypeDefinition) => void;
}) {
  const { t: i18nT } = useI18n();
  const [search, setSearch] = useState("");
  const filtered = useNodeLibrarySearch(nodeTypes, search);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>{i18nT("Add output or writeback step")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Pick what the pipeline should produce or send after upstream data is ready. Configure templates, destinations, and review rules from the node panel.",
            )}
          </DialogDescription>
        </DialogHeader>
        <NodeLibrarySearch
          value={search}
          onChange={setSearch}
          placeholder={i18nT("Search output and writeback steps...")}
        />
        <NodeLibraryState
          loading={loading}
          error={error}
          empty={filtered.length === 0}
          emptyLabel={defineSourceText("No output or writeback steps match \"{value0}\".", { value0: search })}
          loadingLabel={defineSourceText("Loading output and writeback steps...")}
        />
        {!loading && filtered.length > 0 && (
          <div className="grid max-h-[56vh] gap-2 overflow-y-auto pr-1 sm:grid-cols-2 lg:grid-cols-3">
            {filtered.map((nodeType) => (
              <button
                key={nodeType.key}
                type="button"
                onClick={() => onPick(nodeType)}
                className="group flex items-start gap-3 rounded-md border border-border bg-background p-3 text-left transition hover:border-selection-border hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
              >
                <span className="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border bg-muted text-muted-foreground">
                  <PipelineNodeTypeLogo
                    nodeTypeDefinition={nodeType}
                    className="h-4 w-4"
                  />
                </span>
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium">
                    {nodeType.label}
                  </span>
                  <span className="mt-0.5 line-clamp-2 block text-xs text-muted-foreground">
                    {nodeType.description}
                  </span>
                </span>
              </button>
            ))}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function useNodeLibrarySearch(
  nodeTypes: ManagedPipelineNodeTypeDefinition[],
  search: string,
): ManagedPipelineNodeTypeDefinition[] {
  return useMemo(() => {
    const query = search.trim().toLowerCase();
    if (!query) return nodeTypes;
    return nodeTypes.filter((nodeType) =>
      `${nodeType.label} ${nodeType.concrete_type ?? ""} ${nodeType.description}`
        .toLowerCase()
        .includes(query),
    );
  }, [search, nodeTypes]);
}

function NodeLibrarySearch({
  value,
  onChange,
  placeholder,
}: {
  value: string;
  onChange: (next: string) => void;
  placeholder: string;
}) {
  return (
    <Input
      value={value}
      onChange={(event) => onChange(event.target.value)}
      placeholder={placeholder}
      className="h-9"
    />
  );
}

function NodeLibraryState({
  loading,
  error,
  empty,
  emptyLabel,
  loadingLabel,
}: {
  loading: boolean;
  error: string | null;
  empty: boolean;
  emptyLabel: string;
  loadingLabel: string;
}) {
  if (error) {
    return (
      <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
        {error}
      </div>
    );
  }
  if (loading) {
    return (
      <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
        {loadingLabel}
      </div>
    );
  }
  if (empty) {
    return (
      <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
        {emptyLabel}
      </div>
    );
  }
  return null;
}
