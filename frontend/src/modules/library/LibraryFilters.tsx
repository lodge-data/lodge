import { useEffect, useState } from "react";
import { IconCheck } from "@tabler/icons-react";
import { FilterChip } from "@/components/ui/chip";
import { DropdownMenuItem } from "@/components/ui/dropdown-menu";
import { listMembers, type ProjectMember } from "@/modules/members/api";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { AssetKind } from "@/modules/workspace/api";
import { useI18n } from "@/lib/i18n";
import type { LibraryFilterState, ModifiedRange } from "./libraryFormat";

/** The kinds people look for by type, in Drive's order of commonness. */
const TYPE_OPTIONS: AssetKind[] = [
  "datatable",
  "document",
  "file",
  "spreadsheet_workspace",
  "document_workspace",
  "video",
  "app_workspace",
  "network_workspace",
  "transform",
  "workflow_automation",
  "model",
  "published_dataset",
  "connector",
] as AssetKind[];

export function LibraryFilters({
  projectId,
  state,
  onChange,
  showType = true,
  canReadMembers,
}: {
  projectId: string;
  showType?: boolean;
  canReadMembers: boolean;
  state: LibraryFilterState;
  onChange: (next: Partial<LibraryFilterState>) => void;
}) {
  const { t: i18nT } = useI18n();
  const [members, setMembers] = useState<ProjectMember[] | null>(null);
  useEffect(() => {
    if (!canReadMembers) return;
    let cancelled = false;
    listMembers(projectId)
      .then((result) => {
        if (!cancelled) setMembers(result.members);
      })
      .catch(() => {
        // People is an enrichment; without membership access it lists nobody.
        if (!cancelled) setMembers([]);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, canReadMembers]);
  const person = (member: ProjectMember) =>
    member.display_name?.trim() || member.email?.trim() || member.user_id;
  const ranges: [ModifiedRange, string][] = [
    ["today", i18nT("Today")],
    ["week", i18nT("Last 7 days")],
    ["month", i18nT("Last 30 days")],
    ["year", i18nT("This year")],
    ["last-year", i18nT("Last year")],
  ];
  const owner = members?.find((member) => member.user_id === state.owner);
  return (
    <div className="flex min-w-0 items-center gap-2 overflow-x-auto">
      {showType && (
        <FilterChip
          label={i18nT("Type")}
          value={
            state.kind
              ? i18nT(getAssetKindMeta(state.kind as AssetKind).displayName)
              : null
          }
          onClear={() => onChange({ kind: null })}
        >
          {TYPE_OPTIONS.map((kind) => {
            const meta = getAssetKindMeta(kind);
            return (
              <DropdownMenuItem key={kind} onSelect={() => onChange({ kind })}>
                <span
                  className={`grid size-4 place-items-center ${meta.accentTextClass}`}
                >
                  <meta.Icon size={16} />
                </span>
                <span className="flex-1">{i18nT(meta.displayName)}</span>
                {state.kind === kind && <IconCheck size={14} />}
              </DropdownMenuItem>
            );
          })}
        </FilterChip>
      )}
      {canReadMembers && <FilterChip
        label={i18nT("People")}
        value={
          state.owner
            ? owner
              ? person(owner)
              : i18nT("Selected person")
            : null
        }
        onClear={() => onChange({ owner: null })}
      >
        {members === null ? (
          <DropdownMenuItem disabled>
            {i18nT("Loading people")}
          </DropdownMenuItem>
        ) : members.length === 0 ? (
          <DropdownMenuItem disabled>
            {i18nT("No people to show")}
          </DropdownMenuItem>
        ) : (
          members.map((member) => (
            <DropdownMenuItem
              key={member.user_id}
              onSelect={() => onChange({ owner: member.user_id })}
            >
              <span className="grid size-6 shrink-0 place-items-center rounded-full bg-primary/15 text-caption font-medium text-primary">
                {person(member)[0]?.toUpperCase()}
              </span>
              <span className="min-w-0 flex-1 truncate">{person(member)}</span>
              {state.owner === member.user_id && <IconCheck size={14} />}
            </DropdownMenuItem>
          ))
        )}
      </FilterChip>}
      <FilterChip
        label={i18nT("Modified")}
        value={
          state.modified
            ? (ranges.find(([value]) => value === state.modified)?.[1] ?? null)
            : null
        }
        onClear={() => onChange({ modified: null })}
      >
        {ranges.map(([value, label]) => (
          <DropdownMenuItem
            key={value}
            onSelect={() => onChange({ modified: value })}
          >
            <span className="flex-1">{label}</span>
            {state.modified === value && <IconCheck size={14} />}
          </DropdownMenuItem>
        ))}
      </FilterChip>
    </div>
  );
}
