import { useCallback, useSyncExternalStore } from "react";

import { apiFetch } from "@/api/client";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { accessControlRequest } from "@/modules/admin/accessControlApi";
import {
  PERSONA_CHECK_CHANGED_EVENT,
  REVIEW_CAPABILITIES,
} from "./unapprovedChanges";

const POLL_MS = 60_000;

interface AccessProjects {
  projects: { id: string; name: string; unapproved_changes: number }[];
}

export interface UnapprovedCounts {
  /** Changes nobody approved in each project that has any. */
  byProject: ReadonlyMap<string, number>;
  total: number;
}

const NONE: UnapprovedCounts = { byProject: new Map(), total: 0 };

/**
 * One poll per tenant, shared by every component that shows the count: the
 * admin navigation, the dashboard and the access control tabs read the same
 * answer instead of each asking the server.
 */
interface Poll {
  tenantId: string | null;
  counts: UnapprovedCounts;
  listeners: Set<() => void>;
  timer: number | null;
  controller: AbortController | null;
}

const polls = new Map<string, Poll>();

function countsOf(data: AccessProjects): UnapprovedCounts {
  const byProject = new Map<string, number>();
  let total = 0;
  for (const project of data.projects) {
    if (project.unapproved_changes <= 0) continue;
    byProject.set(project.id, project.unapproved_changes);
    total += project.unapproved_changes;
  }
  return { byProject, total };
}

function read(poll: Poll) {
  if (poll.timer !== null) window.clearTimeout(poll.timer);
  poll.timer = null;
  poll.controller?.abort();
  const controller = new AbortController();
  poll.controller = controller;
  const schedule = () => {
    if (!controller.signal.aborted && poll.listeners.size > 0)
      poll.timer = window.setTimeout(() => read(poll), POLL_MS);
  };
  if (document.hidden) {
    schedule();
    return;
  }
  apiFetch<AccessProjects>(
    "/admin/access/projects",
    accessControlRequest(poll.tenantId, { signal: controller.signal }),
  )
    .then((data) => {
      if (controller.signal.aborted) return;
      poll.counts = countsOf(data);
      poll.listeners.forEach((listener) => listener());
    })
    // A failed read keeps the last count; the next poll tries again.
    .catch(() => undefined)
    .finally(schedule);
}

function rereadAll() {
  polls.forEach((poll) => {
    if (poll.listeners.size > 0) read(poll);
  });
}

function subscribe(key: string, tenantId: string | null, listener: () => void) {
  let poll = polls.get(key);
  if (!poll) {
    if (polls.size === 0)
      window.addEventListener(PERSONA_CHECK_CHANGED_EVENT, rereadAll);
    poll = { tenantId, counts: NONE, listeners: new Set(), timer: null, controller: null };
    polls.set(key, poll);
  }
  poll.listeners.add(listener);
  if (poll.listeners.size === 1) read(poll);
  const current = poll;
  return () => {
    current.listeners.delete(listener);
    if (current.listeners.size > 0) return;
    current.controller?.abort();
    if (current.timer !== null) window.clearTimeout(current.timer);
    polls.delete(key);
    if (polls.size === 0)
      window.removeEventListener(PERSONA_CHECK_CHANGED_EVENT, rereadAll);
  };
}

const noSubscription = () => () => undefined;
const none = () => NONE;

/**
 * Access changes nobody approved, per project of the tenant, for someone who
 * can review and accept them. Everyone else gets none, without a request.
 * `tenantId` is the tenant a system administrator chose; null is the caller's
 * own tenant, and `enabled` false skips the read.
 */
export function useUnapprovedCounts(
  tenantId: string | null,
  enabled = true,
): UnapprovedCounts {
  const { can } = useAdminCan();
  const active = enabled && REVIEW_CAPABILITIES.every((capability) => can(capability));
  const key = tenantId ?? "";
  const subscribeTo = useCallback(
    (listener: () => void) => subscribe(key, tenantId, listener),
    [key, tenantId],
  );
  const snapshot = useCallback(() => polls.get(key)?.counts ?? NONE, [key]);
  return useSyncExternalStore(
    active ? subscribeTo : noSubscription,
    active ? snapshot : none,
    // Server rendering has no poll to read.
    none,
  );
}
