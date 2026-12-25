/** Dispatched on ``window`` after an approve/cancel action so the
 * Approvals-tab pending-count badge re-fetches immediately instead of
 * waiting out its 30s poll. Mirrors ``NOTIFICATIONS_REFRESH_EVENT``. */
export const APPROVALS_REFRESH_EVENT = "lodge:approvals-refresh";
