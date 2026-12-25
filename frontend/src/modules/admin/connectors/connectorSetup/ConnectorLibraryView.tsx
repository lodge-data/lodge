import { IconSearch } from "@tabler/icons-react";
import type { ConnectorTypeSpec } from "@/api/types";
import {
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { ConnectorLogo } from "../ConnectorLogo";
import { LIBRARY_DESCRIPTIONS } from "../connectorLibraryDescriptions";
import { useI18n } from "@/lib/i18n";

interface LibraryViewProps {
  types: ConnectorTypeSpec[] | null;
  typesError: string | null;
  filteredTypes: ConnectorTypeSpec[];
  search: string;
  onSearchChange: (next: string) => void;
  onPick: (connectorType: string) => void;
  mode: "admin" | "pipeline_node" | "project";
}

export function ConnectorLibraryView({
  types,
  typesError,
  filteredTypes,
  search,
  onSearchChange,
  onPick,
  mode,
}: LibraryViewProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="space-y-3">
      <DialogHeader>
        <DialogTitle>
          {mode === "project"
            ? i18nT("Add a connection")
            : i18nT("Add connector node")}
        </DialogTitle>
        <DialogDescription>
          {mode === "project"
            ? i18nT("Choose where your data comes from.")
            : mode === "pipeline_node"
              ? i18nT("Pick the source type this pipeline node should run.")
              : i18nT("Pick a connector type to add to a pipeline.")}
        </DialogDescription>
      </DialogHeader>

      {typesError && (
        <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {typesError}
        </div>
      )}

      {types === null && !typesError && (
        <div className="text-xs text-muted-foreground">
          {i18nT("Loading connector types…")}
        </div>
      )}

      {types && types.length === 0 && (
        <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
          {i18nT("No connector types are registered on this deployment.")}
        </div>
      )}

      {types && types.length > 0 && (
        <>
          <div className="relative">
            <IconSearch
              size={14}
              className="pointer-events-none absolute left-3 top-1/2 z-10 -translate-y-1/2 text-muted-foreground"
            />
            <Input
              type="text"
              value={search}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder={i18nT("Search connectors…")}
              autoFocus
              className="pl-9"
            />
          </div>

          {filteredTypes.length === 0 ? (
            <div className="rounded border border-dashed border-border p-6 text-center text-xs text-muted-foreground">
              {i18nRich('No connectors match " {value0} ".', {
                value0: search,
              })}
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {filteredTypes.map((t) => (
                <ConnectorTypeCard
                  key={t.connector_type}
                  spec={t}
                  onClick={() => onPick(t.connector_type)}
                />
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

interface ConnectorTypeCardProps {
  spec: ConnectorTypeSpec;
  onClick: () => void;
}

function ConnectorTypeCard({ spec, onClick }: ConnectorTypeCardProps) {
  const { t: i18nT } = useI18n();
  const description = LIBRARY_DESCRIPTIONS[spec.connector_type] ?? "";
  return (
    <button
      type="button"
      onClick={onClick}
      className="group flex min-w-0 flex-col items-start gap-2 rounded-md border border-border bg-background p-3 text-left transition hover:border-selection-border hover:bg-surface-hover focus-visible:border-ring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
    >
      <div className="flex min-w-0 items-center gap-2">
        <ConnectorLogo
          connectorType={spec.connector_type}
          size={28}
          className="shrink-0 rounded-sm bg-white p-[2px]"
        />
        <div className="flex min-w-0 flex-col">
          <span className="truncate text-sm font-medium text-foreground">
            {spec.display_name}
          </span>
          {spec.supports_oauth && (
            <span className="text-caption text-muted-foreground">
              {i18nT("Sign in")}
            </span>
          )}
        </div>
      </div>
      {description && (
        <span className="text-xs text-muted-foreground [overflow-wrap:anywhere]">
          {i18nT(description)}
        </span>
      )}
    </button>
  );
}
