import { useI18n } from "@/lib/i18n";
import type { AppDataSource } from "./appData";

/**
 * Why the viewer can't see a source's table: its access is being re-checked
 * after its data changed, or the viewer may not open it. `null` when visible.
 */
export function tableHiddenReason(
  source: AppDataSource,
): "updating" | "restricted" | null {
  if (source.table) return null;
  return source.table_access_updating ? "updating" : "restricted";
}

/** The table a source loads from, or a stand-in that says why it is hidden. */
export function useSourceTableName(source: AppDataSource): string {
  const { t: i18nT } = useI18n();
  const reason = tableHiddenReason(source);
  if (reason === "updating") {
    return i18nT("A source table whose access is being re-checked");
  }
  if (reason === "restricted") return i18nT("A source table you can't open");
  return source.table?.name ?? "";
}
