/**
 * Who is using a published app, as app code may know them.
 *
 * One app serves every audience: the server reads each viewer's data as that
 * viewer, and this module lets the app decide what to draw. `getViewer()`
 * returns the person's identity, the data keys they hold, the records that
 * represent them, and whether each tile the app declared in `lodge.app.json`
 * is theirs. Hiding a tile is presentation only: the data behind it is
 * filtered for the viewer whatever the app renders.
 *
 * `linkedRecords` lists every record linked to the viewer that they may read
 * (their own staff or athlete record, say), so an app can personalize: "my
 * athletes" are the athletes those records manage. The App Workspace preview
 * fills it for the Lodge user previewing the app, or for the person an
 * administrator is viewing the project as.
 *
 *     const viewer = await getViewer();
 *     {tileVisible(viewer, "team-view") && <TeamView />}
 *     {viewer.linkedRecords.map((record) => <MyStats key={record.entityId} id={record.entityId} />)}
 */

export interface ViewerKey {
  /** The dimension's key, such as `department`. */
  dimension: string;
  dimensionName: string;
  /** `scope` for a data key, `marking` for a clearance. */
  kind: "scope" | "marking";
  /** `null` when the viewer holds the whole dimension. */
  value: string | null;
  name: string | null;
  wholeDimension: boolean;
}

export interface ViewerGuest {
  id: string;
  displayName: string;
  email: string | null;
  isMinor: boolean;
  method: "identity_provider" | "sign_in_link";
}

/** A Lodge user: a published app's signed-in Lodge user, or the one previewing it. */
export interface ViewerUser {
  id: string;
  displayName: string;
  email: string | null;
}

export interface ViewerLinkedRecord {
  entityId: string;
  entityType: string | null;
  /** `null` when the record is not readable by the viewer. */
  name: string | null;
}

/** A minor the signed-in guardian may consent for. */
export interface ViewerDependent {
  guestId: string;
  name: string;
  relationship: "parent" | "guardian" | "other";
  consentGiven: boolean;
}

export type Viewer =
  | {
      signedIn: true;
      /** The token's `sub` (the guest id for an emailed Lodge sign-in link). */
      subject: string;
      /** Only the claims the app's sign-in settings allow. */
      claims: Record<string, unknown>;
      guest: ViewerGuest | null;
      user: ViewerUser | null;
      keys: ViewerKey[];
      /** The first record linked to the viewer, readable or not. Prefer `linkedRecords`. */
      linkedRecord: ViewerLinkedRecord | null;
      /** Every record linked to the viewer that they may read. */
      linkedRecords: ViewerLinkedRecord[];
      /** Each tile declared in `lodge.app.json` and whether this viewer holds its audience. */
      tiles: Record<string, boolean>;
      dependents: ViewerDependent[];
      /** Other projects the app reads that their owners approved; see `sources()`. */
      sourceProjectIds?: string[];
    }
  | {
      signedIn: false;
      /** True in the App Workspace preview, where the author sees every tile. */
      preview?: boolean;
      /**
       * In the App Workspace preview, the Lodge user previewing the app, so a
       * sign-off or note can name them; null while an administrator views the
       * project as someone. Absent for a published app's anonymous visitor.
       */
      user?: ViewerUser | null;
      tiles?: Record<string, boolean>;
      /**
       * Every record linked to the person the app runs for that they may read:
       * the previewing Lodge user, or the person an administrator views as.
       * Empty for an app's anonymous visitor.
       */
      linkedRecords: ViewerLinkedRecord[];
      /**
       * Other projects the app reads that their owners approved; see `sources()`.
       * In the preview, those the previewing person can read too.
       */
      sourceProjectIds?: string[];
    };

/** A linked record as the Lodge API sends it. */
export interface ViewerLinkedRecordWire {
  entity_id: string;
  entity_type: string | null;
  name: string | null;
}

function parseLinkedRecord(wire: ViewerLinkedRecordWire): ViewerLinkedRecord {
  return { entityId: wire.entity_id, entityType: wire.entity_type, name: wire.name };
}

interface ViewerWire {
  signed_in: boolean;
  subject?: string | null;
  claims?: Record<string, unknown>;
  user?: { id: string; display_name: string; email: string | null } | null;
  guest?: {
    id: string;
    display_name: string;
    email: string | null;
    is_minor: boolean;
    method: ViewerGuest["method"];
  } | null;
  keys?: {
    dimension: string;
    dimension_name: string;
    kind: ViewerKey["kind"];
    value: string | null;
    name: string | null;
    whole_dimension: boolean;
  }[];
  linked_record?: ViewerLinkedRecordWire | null;
  linked_records?: ViewerLinkedRecordWire[];
  source_project_ids?: string[];
  tiles?: Record<string, boolean>;
  dependents?: {
    guest_id: string;
    name: string;
    relationship: ViewerDependent["relationship"];
    consent_given: boolean;
  }[];
}

/** The source projects a published app reports; absent for a viewer that has none to report. */
function sourceProjects(wire: ViewerWire): { sourceProjectIds?: string[] } {
  return wire.source_project_ids ? { sourceProjectIds: wire.source_project_ids } : {};
}

/** The viewer a `GET /public-apps/{app}/viewer` response describes. */
export function parseViewer(wire: ViewerWire): Viewer {
  const linkedRecords = (wire.linked_records ?? []).map(parseLinkedRecord);
  if (!wire.signed_in || !wire.subject) {
    return {
      signedIn: false,
      tiles: wire.tiles ?? {},
      linkedRecords,
      ...sourceProjects(wire),
    };
  }
  return {
    signedIn: true,
    subject: wire.subject,
    claims: wire.claims ?? {},
    user: wire.user
      ? {
          id: wire.user.id,
          displayName: wire.user.display_name,
          email: wire.user.email,
        }
      : null,
    guest: wire.guest
      ? {
          id: wire.guest.id,
          displayName: wire.guest.display_name,
          email: wire.guest.email,
          isMinor: wire.guest.is_minor,
          method: wire.guest.method,
        }
      : null,
    keys: (wire.keys ?? []).map((key) => ({
      dimension: key.dimension,
      dimensionName: key.dimension_name,
      kind: key.kind,
      value: key.value,
      name: key.name,
      wholeDimension: key.whole_dimension,
    })),
    linkedRecord: wire.linked_record ? parseLinkedRecord(wire.linked_record) : null,
    linkedRecords,
    ...sourceProjects(wire),
    tiles: wire.tiles ?? {},
    dependents: (wire.dependents ?? []).map((item) => ({
      guestId: item.guest_id,
      name: item.name,
      relationship: item.relationship,
      consentGiven: item.consent_given,
    })),
  };
}

/**
 * Whether the viewer holds a data key: `"department:quality"`, or
 * `"department:*"` for any key of that dimension. A viewer holding the whole
 * dimension holds every key in it.
 */
export function holdsKey(viewer: Viewer, key: string): boolean {
  if (!viewer.signedIn) return false;
  const split = key.indexOf(":");
  if (split < 1) return false;
  const dimension = key.slice(0, split);
  const value = key.slice(split + 1);
  return viewer.keys.some(
    (held) =>
      held.dimension === dimension &&
      (held.wholeDimension || value === "*" || held.value === value),
  );
}

/**
 * Whether to draw the tile `id`. A tile the app did not declare is for
 * everyone. The App Workspace preview shows every tile to its author.
 */
export function tileVisible(viewer: Viewer, id: string): boolean {
  if (!viewer.signedIn && viewer.preview) return true;
  const declared = viewer.tiles;
  return declared === undefined || declared[id] === undefined
    ? true
    : declared[id];
}
