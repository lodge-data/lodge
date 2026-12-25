import type { PostHog } from "posthog-js/dist/module.full.no-external";

/**
 * The running PostHog instance, or null when analytics is off or not loaded.
 *
 * Code outside React (the error boundary) reports through here, so it never
 * imports posthog-js itself and never forces the analytics chunk to load.
 */
let active: PostHog | null = null;

export function setAnalyticsClient(client: PostHog | null): void {
  active = client;
}

/** Report an error a React error boundary caught (message redacted by `scrubEvent`). */
export function captureReactError(error: Error, componentStack?: string | null): void {
  active?.captureException(error, {
    source: "react_error_boundary",
    component_stack: componentStack ?? undefined,
  });
}
