import { ApiRequestError } from "@/api/client";
import { setViewAs, type ViewAsState } from "@/api/viewAs";
import { defineSourceText as i18nT } from "@/lib/i18n";
import {
  accessRequest,
  type AccessContext,
} from "@/modules/admin/dataAccess/api";
import type { Expectation } from "./checksApi";

export type SubjectKind =
  "user" | "guest" | "hypothetical_member" | "hypothetical_guest";

export interface Subject {
  kind: SubjectKind;
  subject_id: string | null;
  role_id: string | null;
  entity_ids: string[];
  group_ids: string[];
  claims: Record<string, string | number | boolean>;
  publication_id: string | null;
}

export interface ViewSession {
  id: string;
  project_id: string;
  label: string;
  status: "preparing" | "ready" | "failed" | "ended";
  error: string | null;
  withheld: number;
  admin_user_id: string;
  persona_id: string | null;
  subject: Subject;
  started_at: string;
  expires_at: string;
  ended_at: string | null;
  requests?: number;
  app_path?: string | null;
  /** While preparing: whether its step is still ``queued`` or already ``running``. */
  preparation?: string | null;
}

export interface StartedSession extends ViewSession {
  token: string;
}

export interface Persona {
  id: string;
  name: string;
  label: string;
  /** Why the persona can no longer be viewed, when it cannot. */
  problem: string | null;
  subject: Subject;
  /** The linked records, named as the reader can see them. */
  linked_records: { id: string; name: string }[];
  /** What the persona must or must not open, held by every persona check. */
  expectations: Expectation[];
  updated_at: string;
}

export interface ViewEvent {
  method: string;
  path: string;
  refused: boolean;
  at: string;
  detail: { refused?: string };
}

export interface CompareResult {
  groups: { key: string; singular: string; plural: string; total: number }[];
  records_on_hold: number;
  /** Each protected field, per record kind, and how many records carry it. */
  fields?: { group: string; name: string; records: number }[];
  personas: {
    id: string;
    name: string;
    opens_project: boolean;
    groups: Record<string, { count: number; total: number }>;
    /** Aligned with ``fields``: records opened that carry it, and how many it reads. */
    fields?: { opened: number; readable: number }[];
  }[];
}

export const emptySubject = (kind: SubjectKind): Subject => ({
  kind,
  subject_id: null,
  role_id: null,
  entity_ids: [],
  group_ids: [],
  claims: {},
  publication_id: null,
});

export const startSession = (
  context: AccessContext,
  body: { subject: Subject } | { persona_id: string },
) => accessRequest<StartedSession>(context, "/view-as", "POST", body);

export const readSession = (context: AccessContext, sessionId: string) =>
  accessRequest<ViewSession>(context, `/view-as/${sessionId}`);

export const endSession = (context: AccessContext, sessionId: string) =>
  accessRequest<ViewSession>(context, `/view-as/${sessionId}/end`, "POST");

/** A guest linked to a record of the project, and the records their view reads. */
export interface LinkedGuest {
  id: string;
  name: string;
  /** ``invited`` until their first sign-in; an invited guest is viewed as that sign-in will leave them. */
  status: "invited" | "active";
  records: string[];
}

export const listSessions = (context: AccessContext) =>
  accessRequest<{
    sessions: ViewSession[];
    apps: { id: string; name: string; workspace_id: string }[];
    guests: LinkedGuest[];
  }>(context, "/view-as");

export const listEvents = (context: AccessContext, sessionId: string) =>
  accessRequest<{ total: number; events: ViewEvent[] }>(
    context,
    `/view-as/${sessionId}/events`,
  );

export const listPersonas = (context: AccessContext) =>
  accessRequest<{ personas: Persona[]; max: number; compare_max: number }>(
    context,
    "/personas",
  );

export const savePersona = (
  context: AccessContext,
  body: { name: string; subject: Subject },
  personaId?: string,
) =>
  personaId
    ? accessRequest<Persona>(context, `/personas/${personaId}`, "PUT", body)
    : accessRequest<Persona>(context, "/personas", "POST", body);

export const deletePersona = (context: AccessContext, personaId: string) =>
  accessRequest<void>(context, `/personas/${personaId}`, "DELETE");

/** Queue a comparison; poll it as an access job under ``/personas/compare``. */
export const startCompare = (context: AccessContext, personaIds: string[]) =>
  accessRequest<{ id: string }>(context, "/personas/compare", "POST", {
    persona_ids: personaIds,
  });

const sleep = (ms: number) => new Promise((done) => setTimeout(done, ms));

/** Told how a preparing session is going, with the time since it started. */
export type OnPreparing = (session: ViewSession, elapsedMs: number) => void;

/** Wait until a started session is ready to view, or say why it is not. */
export async function untilReady(
  context: AccessContext,
  started: StartedSession,
  onPreparing?: OnPreparing,
): Promise<ViewSession> {
  const since = Date.now();
  let session: ViewSession = started;
  for (
    let attempt = 0;
    session.status === "preparing" && attempt < 120;
    attempt++
  ) {
    onPreparing?.(session, Date.now() - since);
    await sleep(attempt < 10 ? 200 : 1000);
    session = await readSession(context, started.id);
  }
  return session;
}

/** Start a session and wait until it is ready to view, or throw why it is not. */
export async function startReady(
  context: AccessContext,
  body: { subject: Subject } | { persona_id: string },
  onPreparing?: OnPreparing,
): Promise<{ started: StartedSession; ready: ViewSession }> {
  const started = await startSession(context, body);
  const ready = await untilReady(context, started, onPreparing);
  if (ready.status !== "ready")
    throw new Error(
      ready.error ??
        i18nT("This view is still being prepared. Try again in a moment."),
    );
  return { started, ready };
}

/** What a browser tab keeps while it views as the started session's person. */
export const viewStateOf = (
  context: AccessContext,
  started: StartedSession,
  ready: ViewSession,
): ViewAsState => ({
  token: started.token,
  sessionId: started.id,
  projectId: context.projectId,
  tenantId: context.tenantId,
  label: ready.label,
  withheld: ready.withheld,
});

/** Make this tab view the project as the started session's person, then reload.
 *
 * ``path`` opens a page of the project other than its entry, in place of the
 * current address, so Back does not start the view again. */
export function enterSession(
  context: AccessContext,
  started: StartedSession,
  ready: ViewSession,
  path?: string,
): void {
  setViewAs(viewStateOf(context, started, ready));
  if (path) window.location.replace(path);
  else
    window.location.assign(
      `/projects/${encodeURIComponent(context.projectId)}`,
    );
}

/** End a view, in the tenant it was started in. Already ended counts as ended. */
export async function endViewAs(view: ViewAsState): Promise<void> {
  try {
    await endSession(
      { projectId: view.projectId, tenantId: view.tenantId },
      view.sessionId,
    );
  } catch (error) {
    if (error instanceof ApiRequestError && [404, 410].includes(error.status))
      return;
    throw error;
  }
}
