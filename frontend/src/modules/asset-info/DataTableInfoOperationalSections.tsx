import { lazy, Suspense, type ReactNode } from "react";
import { DataTableVersionsWorkbench } from "@/modules/data-table-branches/DataTableVersionsWorkbench";
import { SchemaHistorySection } from "@/modules/schema-history/SchemaHistorySection";
import { useI18n } from "@/lib/i18n";
import { Disclosure } from "@/components/ui/disclosure";
import { AssetInfoToolSkeleton } from "./AssetInfoSkeletons";

const LazyTabularOntologyMappingPanel = lazy(() =>
  import("@/modules/tabular-ontology/TabularOntologyMappingPanel").then(
    (module) => ({ default: module.TabularOntologyMappingPanel }),
  ),
);

interface DataTableInfoWorkbenchProps {
  projectId: string | undefined;
  assetId: string | undefined;
  datatableName: string;
  onChanged?: () => void;
  primaryContent: ReactNode;
}

export function DataTableInfoWorkbench({
  projectId,
  assetId,
  datatableName,
  onChanged,
  primaryContent,
}: DataTableInfoWorkbenchProps) {
  const { t: i18nT } = useI18n();
  if (!assetId) return null;

  return (
    <div
      className="grid min-w-0 items-start gap-4 xl:col-span-2 @[64rem]:grid-cols-[minmax(0,1fr)_18rem]"
      data-testid="datatable-info-workbench"
    >
      <div className="grid min-w-0 gap-3">{primaryContent}</div>
      <aside
        className="grid min-w-0 content-start gap-3"
        aria-label={i18nT("Table details")}
      >
        {projectId ? (
          <Disclosure summary={i18nT("Ontology mapping")} mountOnOpen>
            <Suspense fallback={<AssetInfoToolSkeleton rows={5} compact />}>
              <LazyTabularOntologyMappingPanel
                projectId={projectId}
                datatableId={assetId}
                datatableName={datatableName}
                compact
                className="max-h-80 overflow-auto border-0 p-0"
              />
            </Suspense>
          </Disclosure>
        ) : null}
        <Disclosure summary={i18nT("Schema history")} mountOnOpen>
          <SchemaHistorySection tableId={assetId} compact />
        </Disclosure>
      </aside>
      <div className="min-w-0 @[64rem]:col-span-2">
        <DataTableVersionsWorkbench tableId={assetId} onChanged={onChanged} />
      </div>
    </div>
  );
}
