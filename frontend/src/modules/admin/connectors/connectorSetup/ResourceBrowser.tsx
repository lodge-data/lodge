import { useEffect, useRef, useState, type ComponentType } from "react";
import {
  IconBrandGithub,
  IconBuilding,
  IconCalendar,
  IconChevronRight,
  IconFile,
  IconFileSpreadsheet,
  IconFileText,
  IconFolder,
  IconFolderOpen,
  IconHash,
  IconLayoutKanban,
  IconLock,
  IconPhoto,
  IconSearch,
  IconTable,
  IconTag,
} from "@tabler/icons-react";

import { apiFetch } from "@/api/client";
import type { SchemaFormValue } from "@/api/types";
import { formatRelativeAge } from "@/lib/format";
import { defineSourceText } from "@/lib/i18n";
import { namedLabels } from "./namedLabels";
import { SelectionSummary } from "./SelectionSummary";
import { useLoginPaths } from "./useLoginPaths";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { CopyableCode } from "@/modules/admin/adminUxControls";
import {
  RESOURCE_PICKERS,
  chosenIds,
  type ResourcePicker,
} from "./resourcePickers";

export interface ResourceItem {
  id: string;
  name: string;
  kind?: string;
  mime_type?: string | null;
  modified?: string | null;
  detail?: string | null;
  selectable?: boolean;
}

interface Page {
  items: ResourceItem[];
  cursor: string | null;
  installation_url?: string | null;
}

const EMPTY: Page = { items: [], cursor: null };

function iconFor(item: ResourceItem): ComponentType<{ className?: string }> {
  if (item.kind === "folder") return IconFolder;
  if (item.kind === "private_channel") return IconLock;
  if (item.kind === "channel") return IconHash;
  if (item.kind === "project") return IconLayoutKanban;
  if (item.kind === "workspace" || item.kind === "site" || item.kind === "drive")
    return IconBuilding;
  const mime = item.mime_type ?? "";
  if (mime.includes("spreadsheet") || mime.includes("excel") || mime.includes("csv"))
    return IconFileSpreadsheet;
  if (mime.startsWith("image/")) return IconPhoto;
  if (mime.includes("document") || mime.includes("pdf") || mime.startsWith("text/"))
    return IconFileText;
  if (item.kind === "file") return IconFile;
  return IconTag;
}

function railIcon(provider: string): ComponentType<{ className?: string }> {
  if (provider === "github") return IconBrandGithub;
  if (provider === "google_calendar") return IconCalendar;
  if (provider === "airtable") return IconTable;
  return IconBuilding;
}

/**
 * Choose what a login syncs by moving through the provider the way its own
 * app does: locations on the left, folders that open, a path you can click
 * back through, search, and a summary of everything chosen that is always in
 * view. "Everything" is an explicit choice, never what an empty list means by
 * accident.
 */
export function ResourceBrowser({
  accountId,
  projectId,
  provider,
  providerName,
  value,
  onChange,
  everything: controlledEverything,
  onEverythingChange,
  pickOnly = false,
}: {
  accountId: string;
  projectId: string;
  provider: string;
  providerName: string;
  value: SchemaFormValue;
  onChange: (value: SchemaFormValue) => void;
  /** Whether "Sync everything" is chosen, when the caller owns that choice
   *  (setup must not lose it when the picker remounts). Left out, the picker
   *  keeps the choice itself. */
  everything?: boolean;
  onEverythingChange?: (everything: boolean) => void;
  /** The provider needs its items named, so "everything" is not offered. */
  pickOnly?: boolean;
}) {
  const picker = RESOURCE_PICKERS[provider] as ResourcePicker;
  const { paths } = useLoginPaths(accountId, projectId, provider);
  const labels = namedLabels(
    (value.resource_labels as Record<string, string> | undefined) ?? {},
    paths,
  );
  const items = chosenIds(value, picker.itemField);
  const files = picker.fileField ? chosenIds(value, picker.fileField) : [];
  // Choosing is the default; syncing everything is a deliberate choice.
  const [localMode, setLocalMode] = useState<"all" | "pick">("pick");
  const mode =
    controlledEverything === undefined ? localMode : controlledEverything ? "all" : "pick";
  const setMode = (next: "all" | "pick") => {
    setLocalMode(next);
    onEverythingChange?.(next === "all");
  };
  const initialGroup =
    (picker.groups?.field && typeof value[picker.groups.field] === "string"
      ? (value[picker.groups.field] as string)
      : "") || "";
  const [group, setGroup] = useState(initialGroup);
  const [groups, setGroups] = useState<Page>(EMPTY);
  const rootName = (id: string) =>
    picker.groups?.fixed?.find((item) => item.id === id)?.name ??
    groups.items.find((item) => item.id === id)?.name ??
    providerName;
  const [path, setPath] = useState<ResourceItem[]>([]);
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState<Page>(EMPTY);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const searchTimer = useRef<number | null>(null);
  const parent =
    path.at(-1)?.id ??
    (provider === "google_drive" ? group || "root" : "root");
  const needsGroup = picker.groups?.required && !group;

  const url = (kind: "groups" | "resources", cursor?: string | null) => {
    const params = new URLSearchParams({ project_id: projectId, kind, parent, group });
    if (cursor) params.set("cursor", cursor);
    if (kind === "resources" && search) params.set("search", search);
    return `/connectors/accounts/${encodeURIComponent(accountId)}/resources?${params}`;
  };

  useEffect(() => {
    if (!picker.groups) return;
    const controller = new AbortController();
    apiFetch<Page>(url("groups"), { signal: controller.signal })
      .then(setGroups)
      .catch((reason: unknown) => {
        if (!controller.signal.aborted)
          setError(
            reason instanceof Error
              ? reason.message
              : defineSourceText("Could not load {value0} locations.", {
                  value0: providerName,
                }),
          );
      });
    return () => controller.abort();
    // The rail does not change while moving through folders.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accountId, projectId, provider, retry]);

  useEffect(() => {
    if (mode === "all" || needsGroup) {
      setPage(EMPTY);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    apiFetch<Page>(url("resources"), { signal: controller.signal })
      .then(setPage)
      .catch((reason: unknown) => {
        if (!controller.signal.aborted)
          setError(
            reason instanceof Error
              ? reason.message
              : defineSourceText("Could not load this location."),
          );
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accountId, projectId, provider, parent, group, search, mode, retry]);

  const more = async (kind: "groups" | "resources") => {
    const current = kind === "groups" ? groups : page;
    setLoading(true);
    try {
      const next = await apiFetch<Page>(url(kind, current.cursor));
      (kind === "groups" ? setGroups : setPage)({
        ...current,
        items: [...current.items, ...next.items],
        cursor: next.cursor,
      });
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : defineSourceText("Could not load more."),
      );
    } finally {
      setLoading(false);
    }
  };

  const write = (patch: SchemaFormValue, label?: [string, string]) =>
    onChange({
      ...value,
      // Drive's older single-folder keys give way to the chosen lists.
      ...(provider === "google_drive" ? { folder_id: "", drive_id: "" } : {}),
      ...patch,
      resource_labels: label ? { ...labels, [label[0]]: label[1] } : labels,
    });

  const toggle = (item: ResourceItem, on: boolean) => {
    const field = item.kind === "file" && picker.fileField ? picker.fileField : picker.itemField;
    const current = chosenIds(value, field);
    if (!picker.multiple) {
      write({ [field]: on ? item.id : "" }, [item.id, item.name]);
      return;
    }
    write(
      {
        [field]: on ? [...new Set([...current, item.id])] : current.filter((id) => id !== item.id),
      },
      [item.id, item.name],
    );
  };

  const isChosen = (item: ResourceItem) =>
    (item.kind === "file" && picker.fileField ? files : items).includes(item.id);

  const chooseGroup = (id: string) => {
    setGroup(id);
    setPath([]);
    setQuery("");
    setSearch("");
    if (picker.groups?.field) {
      // A different site is a different set of projects.
      write({ [picker.groups.field]: id, [picker.itemField]: [] });
    }
  };

  const everything = () => {
    setMode("all");
    const cleared: SchemaFormValue = { [picker.itemField]: picker.multiple ? [] : "" };
    if (picker.fileField) cleared[picker.fileField] = [];
    if (provider === "google_drive") Object.assign(cleared, { folder_id: "", drive_id: "" });
    write(cleared);
  };

  const RailIcon = railIcon(provider);
  const currentFolder = path.at(-1);
  const lockedChannels = page.items.some((item) => item.selectable === false);
  const chosenTotal = items.length + files.length;

  return (
    <div className="space-y-3">
      {!pickOnly && (
        <fieldset className="grid gap-2 sm:grid-cols-2">
          <legend className="mb-2 text-sm font-semibold">
            {defineSourceText("What should Lodge sync from {value0}?", { value0: providerName })}
          </legend>
          {(
            [
              [
                "pick",
                defineSourceText("Only what I pick"),
                defineSourceText("Choose specific {value0}. Nothing else is read.", {
                  value0: picker.fileField
                    ? `${picker.noun[1]} ${defineSourceText("and")} ${picker.fileNoun?.[1]}`
                    : picker.noun[1],
                }),
              ],
              [
                "all",
                defineSourceText("Everything this login can see"),
                defineSourceText("Every {value0} the login reaches, including new ones.", {
                  value0: picker.noun[0],
                }),
              ],
            ] as const
          ).map(([key, title, detail]) => (
            <label
              key={key}
              className={cn(
                "flex cursor-pointer gap-3 rounded-lg border p-3",
                mode === key ? "selection-glass" : "hover:bg-surface-hover",
              )}
            >
              <input
                type="radio"
                className="sr-only"
                name={`sync-scope-${accountId}`}
                checked={mode === key}
                onChange={() => (key === "all" ? everything() : setMode("pick"))}
              />
              <span>
                <span className="block text-sm font-medium">{title}</span>
                <span className="block text-xs text-muted-foreground">{detail}</span>
              </span>
            </label>
          ))}
        </fieldset>
      )}

      {mode === "pick" && provider === "slack" && lockedChannels && (
        <div className="space-y-2 rounded-lg border bg-muted/30 p-3 text-sm">
          <p>
            {defineSourceText(
              "Slack only lets Lodge read channels it has been added to. In Slack, open the channel and send this, then refresh the list.",
            )}
          </p>
          <div className="flex flex-wrap items-center gap-3">
            <CopyableCode value="/invite @Lodge" />
            <Button
              size="sm"
              variant="outline"
              disabled={loading}
              onClick={() => setRetry((n) => n + 1)}
            >
              {defineSourceText("Refresh list")}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">
            {defineSourceText("If your Slack app has another name, use that name.")}
          </p>
        </div>
      )}
      {mode === "pick" && (
        <div className="overflow-hidden rounded-lg border">
          <div
            className={cn(
              "grid min-h-72",
              picker.groups ? "sm:grid-cols-[13rem_minmax(0,1fr)]" : "grid-cols-1",
            )}
          >
            {picker.groups && (
              <nav
                aria-label={picker.groups.label}
                className="max-h-96 overflow-y-auto border-b bg-muted/30 p-2 sm:border-b-0 sm:border-r"
              >
                <p className="px-2 pb-1 text-xs font-medium text-muted-foreground">
                  {picker.groups.label}
                </p>
                {[
                  ...(picker.groups.fixed ?? []),
                  // The provider may list a fixed location too (Drive's Shared with me).
                  ...groups.items.filter(
                    (item) => !picker.groups?.fixed?.some((fixed) => fixed.id === item.id),
                  ),
                ].map((item) => (
                  <button
                    key={item.id || "default"}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm",
                      group === item.id ? "bg-surface-active font-medium" : "hover:bg-surface-hover",
                    )}
                    onClick={() => chooseGroup(item.id)}
                  >
                    <RailIcon className="size-4 shrink-0 text-muted-foreground" />
                    <span className="truncate">{item.name}</span>
                  </button>
                ))}
                {groups.cursor && (
                  <button
                    className="px-2 py-1 text-xs text-primary hover:underline"
                    disabled={loading}
                    onClick={() => void more("groups")}
                  >
                    {defineSourceText("Show more")}
                  </button>
                )}
                {provider === "github" && groups.installation_url && (
                  <a
                    href={groups.installation_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="mt-2 block px-2 text-xs text-primary hover:underline"
                  >
                    {defineSourceText("Add repositories on GitHub")}
                  </a>
                )}
              </nav>
            )}

            <div className="flex min-w-0 flex-col">
              <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2">
                {picker.folders && !search ? (
                  <nav aria-label={defineSourceText("Folder path")} className="flex min-w-0 flex-1 flex-wrap items-center gap-0.5 text-sm">
                    <button
                      className={cn("rounded px-1 hover:bg-surface-hover", path.length === 0 && "font-medium")}
                      onClick={() => setPath([])}
                    >
                      {rootName(group)}
                    </button>
                    {path.map((crumb, index) => (
                      <span key={crumb.id} className="flex items-center gap-0.5">
                        <IconChevronRight className="size-3.5 text-muted-foreground" />
                        <button
                          className={cn(
                            "max-w-48 truncate rounded px-1 hover:bg-surface-hover",
                            index === path.length - 1 && "font-medium",
                          )}
                          onClick={() => setPath(path.slice(0, index + 1))}
                        >
                          {crumb.name}
                        </button>
                      </span>
                    ))}
                  </nav>
                ) : (
                  <span className="min-w-0 flex-1 text-sm font-medium">
                    {search
                      ? defineSourceText("Results for “{value0}”", { value0: search })
                      : group
                        ? rootName(group)
                        : providerName}
                  </span>
                )}
                {picker.search && (
                  <label className="relative w-full sm:w-56">
                    <IconSearch className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
                    <input
                      value={query}
                      placeholder={defineSourceText("Search in {value0}", { value0: providerName })}
                      aria-label={defineSourceText("Search in {value0}", { value0: providerName })}
                      className="h-8 w-full rounded-md border bg-background pl-7 pr-2 text-sm"
                      onChange={(event) => {
                        const next = event.target.value;
                        setQuery(next);
                        if (searchTimer.current) window.clearTimeout(searchTimer.current);
                        searchTimer.current = window.setTimeout(() => setSearch(next.trim()), 300);
                      }}
                    />
                  </label>
                )}
              </div>

              {picker.folders &&
                picker.multiple &&
                currentFolder &&
                !search && (
                  <label className="flex items-center gap-3 border-b bg-muted/20 px-3 py-2 text-sm">
                    <input
                      type="checkbox"
                      className="size-4"
                      checked={items.includes(currentFolder.id)}
                      onChange={(event) => toggle({ ...currentFolder, kind: "folder" }, event.target.checked)}
                    />
                    <IconFolderOpen className="size-4 text-muted-foreground" />
                    <span className="font-medium">
                      {defineSourceText("Sync all of “{value0}”", { value0: currentFolder.name })}
                    </span>
                  </label>
                )}

              <ul className="max-h-80 min-h-40 flex-1 divide-y overflow-y-auto">
                {page.items.map((item) => {
                  const Icon = iconFor(item);
                  const selectable = item.selectable !== false;
                  const chosen = isChosen(item);
                  const opens = picker.folders && item.kind === "folder";
                  return (
                    <li
                      key={item.id}
                      className={cn(
                        "flex items-center gap-3 px-3 py-2 text-sm",
                        chosen && "bg-surface-selected",
                        !selectable && "opacity-60",
                      )}
                    >
                      <input
                        type={picker.multiple ? "checkbox" : "radio"}
                        className="size-4"
                        aria-label={defineSourceText("Sync {value0}", { value0: item.name })}
                        checked={chosen}
                        disabled={!selectable}
                        onChange={(event) => toggle(item, event.target.checked)}
                      />
                      <Icon className="size-4 shrink-0 text-muted-foreground" />
                      {opens ? (
                        <button
                          className="min-w-0 flex-1 truncate text-left hover:underline"
                          onClick={() => {
                            setSearch("");
                            setQuery("");
                            setPath([...path, item]);
                          }}
                        >
                          {item.name}
                        </button>
                      ) : (
                        <span className="min-w-0 flex-1 truncate">{item.name}</span>
                      )}
                      <span className="hidden shrink-0 text-xs text-muted-foreground sm:block">
                        {item.detail ?? (item.modified ? formatRelativeAge(item.modified) : "")}
                      </span>
                      {opens && <IconChevronRight className="size-4 shrink-0 text-muted-foreground" />}
                    </li>
                  );
                })}
                {loading && (
                  <li role="status" className="px-3 py-3 text-sm text-muted-foreground">
                    {defineSourceText("Loading…")}
                  </li>
                )}
                {!loading && !error && page.items.length === 0 && (
                  <li className="px-3 py-6 text-center text-sm text-muted-foreground">
                    {needsGroup
                      ? defineSourceText("Choose one of the {value0} on the left.", {
                          value0: picker.groups?.label.toLowerCase() ?? "",
                        })
                      : search
                        ? defineSourceText("Nothing matches.")
                        : defineSourceText("Nothing here.")}
                  </li>
                )}
                {error && (
                  <li role="alert" className="px-3 py-3 text-sm">
                    {error}{" "}
                    <button className="text-primary hover:underline" onClick={() => setRetry((n) => n + 1)}>
                      {defineSourceText("Try again")}
                    </button>
                  </li>
                )}
              </ul>
              {page.cursor && (
                <button
                  className="border-t px-3 py-2 text-left text-sm text-primary hover:underline"
                  disabled={loading}
                  onClick={() => void more("resources")}
                >
                  {defineSourceText("Show more")}
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      <SelectionSummary
        everything={mode === "all"}
        picker={picker}
        providerName={providerName}
        items={items}
        files={files}
        labels={labels}
        onRemove={(id, isFile) =>
          toggle({ id, name: labels[id] ?? id, kind: isFile ? "file" : "folder" }, false)
        }
      />
      {mode === "pick" && chosenTotal === 0 && (
        <p className="text-xs text-amber-700 dark:text-amber-400">
          {defineSourceText("Pick at least one {value0}, or choose Everything above.", {
            value0: picker.noun[0],
          })}
        </p>
      )}
    </div>
  );
}

