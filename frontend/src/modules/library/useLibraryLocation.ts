import { useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import type { AssetKind } from "@/modules/workspace/api";
import type { LibrarySortKey } from "./api";
import type { LibraryView } from "./useLibraryData";
import {
  modifiedBounds,
  type LibraryFilterState,
  type ModifiedRange,
} from "./libraryFormat";

export function useLibraryLocation() {
  const [params, setParams] = useSearchParams();
  const folderId = params.get("folder") ?? "root";
  const viewValue = params.get("library_view");
  const view: LibraryView =
    viewValue === "shared" ||
    viewValue === "recent" ||
    viewValue === "starred" ||
    viewValue === "apps" ||
    viewValue === "trash"
      ? viewValue
      : "folder";
  const query = params.get("q") ?? "";
  const sortValue = params.get("sort") ?? "name";
  const sort: LibrarySortKey = [
    "name",
    "modified",
    "created",
    "size",
    "kind",
  ].includes(sortValue)
    ? (sortValue as LibrarySortKey)
    : "name";
  const direction: "asc" | "desc" =
    params.get("direction") === "desc" ? "desc" : "asc";
  const modifiedValue = params.get("modified");
  const modified: ModifiedRange | null =
    modifiedValue === "today" ||
    modifiedValue === "week" ||
    modifiedValue === "month" ||
    modifiedValue === "year" ||
    modifiedValue === "last-year"
      ? modifiedValue
      : null;
  const filterState: LibraryFilterState = {
    kind: params.getAll("kind")[0] ?? null,
    owner: params.get("owner_id"),
    modified,
  };
  const search = useMemo(() => {
    const range = modified ? modifiedBounds(modified) : null;
    return {
      q: query,
      kind: params.getAll("kind") as AssetKind[],
      owner_id: params.get("owner_id") ?? undefined,
      modified_after: range?.after ?? params.get("modified_after") ?? undefined,
      modified_before:
        range?.before ?? params.get("modified_before") ?? undefined,
    };
  }, [query, params, modified]);
  const searching = Boolean(
    search.q.trim() ||
    search.kind.length ||
    search.owner_id ||
    search.modified_after ||
    search.modified_before,
  );
  const visit = (id: string, nextView: LibraryView = "folder") => {
    setParams((previous) => {
      const next = new URLSearchParams(previous);
      next.delete("q");
      next.delete("kind");
      next.delete("owner_id");
      next.delete("modified_after");
      next.delete("modified_before");
      next.delete("modified");
      if (id === "root") next.delete("folder");
      else next.set("folder", id);
      if (nextView === "folder") next.delete("library_view");
      else next.set("library_view", nextView);
      return next;
    });
  };
  const setFilters = (change: Partial<LibraryFilterState>) =>
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        if ("kind" in change) {
          next.delete("kind");
          if (change.kind) next.set("kind", change.kind);
        }
        if ("owner" in change) {
          if (change.owner) next.set("owner_id", change.owner);
          else next.delete("owner_id");
        }
        if ("modified" in change) {
          next.delete("modified_after");
          next.delete("modified_before");
          if (change.modified) next.set("modified", change.modified);
          else next.delete("modified");
        }
        return next;
      },
      { replace: true },
    );
  const sortBy = (key: LibrarySortKey, order: "asc" | "desc") =>
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.set("sort", key);
        next.set("direction", order);
        return next;
      },
      { replace: true },
    );
  const setSearch = (value: string) =>
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        if (value) next.set("q", value);
        else next.delete("q");
        return next;
      },
      { replace: true },
    );
  const showAllAssets = () =>
    setParams((previous) => {
      const next = new URLSearchParams(previous);
      next.set("library_view", "all");
      return next;
    });
  return {
    folderId,
    view,
    query,
    sort,
    direction,
    search,
    searching,
    filterState,
    setFilters,
    sortBy,
    visit,
    setSearch,
    showAllAssets,
  };
}
