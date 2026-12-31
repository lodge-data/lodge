import { defineSourceText } from "@/lib/i18n";

/** What a chosen item is: a container, a single file, or a channel, project… */
export type ItemKind = "folder" | "file" | "item";

/** How choosing what to sync works for one provider, so the picker can look
 *  and move like that provider's own navigation. */
export interface ResourcePicker {
  /** Left rail: drives, workspaces, sites or accounts. */
  groups?: {
    label: string;
    /** Config key the chosen group is saved under (Jira's site). */
    field?: string;
    /** Items can't be listed until a group is chosen. */
    required: boolean;
    /** Rail entries that always lead the list (Drive's own locations). */
    fixed?: { id: string; name: string }[];
  };
  /** Folders open like the provider's file browser. */
  folders: boolean;
  /** Config key for chosen containers (folders, channels, projects…). */
  itemField: string;
  /** Config key for single files picked on their own (Drive). */
  fileField?: string;
  /** Older single-value keys that narrow what a source reads just as
   *  `itemField` does, though the picker no longer writes them (Drive's
   *  `folder_id`, which agents and older setups still set). */
  legacyItemFields?: string[];
  /** Older key for a whole location (Drive's `drive_id`). With folders or
   *  files chosen it only says which drive they sit in; alone, the whole
   *  location is what is read. Both pages that describe reach show it so. */
  legacyGroupField?: string;
  /** Pick many (true) or exactly one folder (OneDrive). */
  multiple: boolean;
  search: boolean;
  /** Plain nouns for the summary: [one, many]. */
  noun: [string, string];
  fileNoun?: [string, string];
  /** Where a chosen item opens in the provider's own app, built from its id
   *  and the config that names its site or workspace. Unset where no address
   *  follows from an id (OneDrive), or none opens one label or calendar
   *  (Gmail, Calendar): those link only when a name lookup returns one. */
  link?: (id: string, config: Record<string, unknown>, kind: ItemKind) => string | null;
  /** The name lookup returns each item's address (OneDrive's webUrl), so it
   *  runs even when every name is already saved. */
  linkFromLookup?: boolean;
}

export const DRIVE_SHARED_WITH_ME = "!shared-with-me";

export const RESOURCE_PICKERS: Record<string, ResourcePicker> = {
  google_drive: {
    groups: {
      label: defineSourceText("Locations"),
      required: false,
      fixed: [
        { id: "", name: defineSourceText("My Drive") },
        { id: DRIVE_SHARED_WITH_ME, name: defineSourceText("Shared with me") },
      ],
    },
    folders: true,
    itemField: "folder_ids",
    fileField: "file_ids",
    legacyItemFields: ["folder_id"],
    legacyGroupField: "drive_id",
    multiple: true,
    search: true,
    noun: [defineSourceText("folder"), defineSourceText("folders")],
    fileNoun: [defineSourceText("file"), defineSourceText("files")],
    link: driveLink,
  },
  onedrive: {
    groups: {
      label: defineSourceText("Drives"),
      field: "drive_id",
      required: false,
      fixed: [{ id: "", name: defineSourceText("My files") }],
    },
    folders: true,
    itemField: "folder_id",
    multiple: false,
    search: false,
    noun: [defineSourceText("folder"), defineSourceText("folders")],
    linkFromLookup: true,
  },
  slack: {
    folders: false,
    itemField: "channel_ids",
    multiple: true,
    search: false,
    noun: [defineSourceText("channel"), defineSourceText("channels")],
    link: slackLink,
  },
  asana: {
    groups: { label: defineSourceText("Workspaces"), required: true },
    folders: false,
    itemField: "project_ids",
    multiple: true,
    search: false,
    noun: [defineSourceText("project"), defineSourceText("projects")],
    link: asanaLink,
  },
  jira: {
    groups: { label: defineSourceText("Sites"), field: "site_url", required: true },
    folders: false,
    itemField: "project_keys",
    multiple: true,
    search: false,
    noun: [defineSourceText("project"), defineSourceText("projects")],
    link: jiraLink,
  },
  github: {
    groups: { label: defineSourceText("Accounts"), required: true },
    folders: false,
    itemField: "repos",
    multiple: true,
    search: false,
    noun: [defineSourceText("repository"), defineSourceText("repositories")],
    link: githubLink,
  },
  gmail: {
    folders: false,
    itemField: "label_ids",
    multiple: true,
    search: false,
    noun: [defineSourceText("label"), defineSourceText("labels")],
  },
  google_calendar: {
    folders: false,
    itemField: "calendar_ids",
    multiple: true,
    search: false,
    noun: [defineSourceText("calendar"), defineSourceText("calendars")],
  },
  airtable: {
    folders: false,
    itemField: "base_ids",
    multiple: true,
    search: false,
    noun: [defineSourceText("base"), defineSourceText("bases")],
    link: airtableLink,
  },
};

// Each link is built only from an id of the shape its provider issues, so a
// stray stored value never becomes an address.

/** Shared drives open like folders; files open in whichever Google app fits. */
function driveLink(id: string, _config: Record<string, unknown>, kind: ItemKind): string | null {
  if (!/^[A-Za-z0-9_-]+$/.test(id)) return null;
  return kind === "file"
    ? `https://drive.google.com/open?id=${id}`
    : `https://drive.google.com/drive/folders/${id}`;
}

function slackLink(id: string, config: Record<string, unknown>): string | null {
  const workspace = config.workspace_id;
  if (typeof workspace !== "string" || !/^T[A-Z0-9]+$/.test(workspace)) return null;
  if (!/^[CG][A-Z0-9]+$/.test(id)) return null;
  return `https://app.slack.com/client/${workspace}/${id}`;
}

function asanaLink(id: string): string | null {
  return /^[0-9]+$/.test(id) ? `https://app.asana.com/0/${id}/list` : null;
}

function jiraLink(id: string, config: Record<string, unknown>): string | null {
  const site = typeof config.site_url === "string" ? config.site_url.replace(/\/+$/, "") : "";
  if (!/^https:\/\/[A-Za-z0-9-]+\.atlassian\.net$/.test(site)) return null;
  return /^[A-Z][A-Z0-9_]*$/.test(id) ? `${site}/browse/${id}` : null;
}

function githubLink(id: string): string | null {
  return /^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/.test(id) ? `https://github.com/${id}` : null;
}

function airtableLink(id: string): string | null {
  return /^app[A-Za-z0-9]+$/.test(id) ? `https://airtable.com/${id}` : null;
}

/** Every config key that narrows what a source or login reads. */
function scopeFields(picker: ResourcePicker): string[] {
  return [
    picker.itemField,
    picker.fileField,
    picker.groups?.field,
    picker.legacyGroupField,
    ...(picker.legacyItemFields ?? []),
  ].filter((field): field is string => Boolean(field));
}

/** Every config key a picker writes, hidden from the plain settings form. */
export function pickerFields(provider: string): string[] {
  const picker = RESOURCE_PICKERS[provider];
  if (!picker) return [];
  return [...scopeFields(picker), "resource_labels"];
}

/** The owner browses the provider while first choosing a login's reach, or
 *  when that reach is everything; otherwise anyone picks part of the reach. */
export function canBrowseAccount(
  account: { is_owner: boolean; status: string; resource_config: Record<string, unknown> } | undefined,
  provider: string,
): boolean {
  if (!account?.is_owner) return false;
  if (account.status === "configuring") return true;
  const picker = RESOURCE_PICKERS[provider];
  if (!picker) return false;
  return scopeFields(picker).every((key) => chosenIds(account.resource_config, key).length === 0);
}

/** Whether a config names something to read, in the picker's keys or the older ones. */
export function hasScope(provider: string, value: Record<string, unknown>): boolean {
  const picker = RESOURCE_PICKERS[provider];
  if (!picker) return false;
  return scopeFields(picker).some((key) => chosenIds(value, key).length > 0);
}

/** Whether a source config names at least one item the picker chose. */
export function hasChosenItems(provider: string, value: Record<string, unknown>): boolean {
  const picker = RESOURCE_PICKERS[provider];
  if (!picker) return false;
  const fields = [picker.itemField, picker.fileField].filter(Boolean) as string[];
  return fields.some((field) => chosenIds(value, field).length > 0);
}

/** The containers a config chose: the picker's own key, then older keys. */
export function chosenItems(picker: ResourcePicker, value: Record<string, unknown>): string[] {
  const ids = [picker.itemField, ...(picker.legacyItemFields ?? [])].flatMap((field) =>
    chosenIds(value, field),
  );
  return [...new Set(ids)];
}

export function chosenIds(value: Record<string, unknown>, field: string): string[] {
  const raw = value[field];
  if (Array.isArray(raw)) return raw.filter((item): item is string => typeof item === "string");
  return typeof raw === "string" && raw ? [raw] : [];
}

export function count(n: number, [one, many]: [string, string]): string {
  return `${n} ${n === 1 ? one : many}`;
}
