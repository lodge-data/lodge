import { Input } from "@/components/ui/input";
import { SearchField } from "@/components/ui/search-field";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { readableKind } from "./branchReviewText";
import { PILL_FIELD } from "./branchVisuals";

const CHANGE_STATES = [
  "untracked",
  "modified",
  "deleted",
  "staged",
  "committed",
] as const;

export function BranchChangeFilters({
  search,
  status,
  kind,
  onSearch,
  onStatus,
  onKind,
}: {
  search: string;
  status: string;
  kind: string;
  onSearch: (value: string) => void;
  onStatus: (value: string) => void;
  onKind: (value: string) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-1.5 @min-[820px]:flex-nowrap">
      <SearchField
        density="compact"
        label={t("Search changes")}
        placeholder={t("Search changes")}
        value={search}
        onValueChange={onSearch}
        className="min-w-[9rem] flex-1 @min-[820px]:max-w-[14rem]"
      />
      <select
        aria-label={t("Change status")}
        value={status}
        onChange={(event) => onStatus(event.target.value)}
        className={cn(PILL_FIELD, "w-[7.75rem] shrink-0 pl-2.5 pr-2")}
      >
        <option value="">{t("All statuses")}</option>
        {CHANGE_STATES.map((value) => (
          <option key={value} value={value}>
            {readableKind(value)}
          </option>
        ))}
      </select>
      <Input
        aria-label={t("Filter by kind")}
        placeholder={t("Kind (all)")}
        value={kind}
        onChange={(event) => onKind(event.target.value)}
        className={cn(PILL_FIELD, "w-[6.75rem] shrink-0 px-2.5 shadow-none")}
      />
    </div>
  );
}
