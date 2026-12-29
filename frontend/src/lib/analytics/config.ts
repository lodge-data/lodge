import type { BeforeSendFn, CaptureResult, PostHogConfig } from "posthog-js/dist/module.full.no-external";

/**
 * PostHog settings for the signed-in web app.
 *
 * Lodge's customers are enterprises: their records, documents and chats must
 * never reach analytics or session replay. Two layers make that hold even
 * for screens built after this file:
 *
 * - Replay masks every input and every piece of text by default. Only text
 *   inside an element marked `data-ph-unmask` (fixed product labels) shows,
 *   and data surfaces marked `ph-no-capture` / `data-ph-block` are not
 *   recorded at all.
 * - Every event passes `scrubEvent`: URLs lose query strings and fragments,
 *   page titles are dropped, exception messages are redacted, and autocapture
 *   records no element text or attributes.
 */

/** Element attribute that marks fixed product chrome whose text may show in replay. */
export const UNMASK_ATTRIBUTE = "data-ph-unmask";
/** Class that keeps an element out of autocapture and replay entirely. */
export const BLOCK_CLASS = "ph-no-capture";
/** Data surfaces marked as never recorded. */
const BLOCKED_SURFACE_SELECTOR = `.${BLOCK_CLASS}, [data-ph-block]`;
const UNMASK_SELECTOR = `[${UNMASK_ATTRIBUTE}]`;
const BLOCK_SELECTOR = `${BLOCKED_SURFACE_SELECTOR}, iframe, canvas, video, img`;
const REDACTED = "<redacted>";
const DROPPED_PROPERTIES = ["$title", "$exception_message", "$el_text"] as const;

export function maskText(text: string, element?: HTMLElement | null): string {
  const chrome = element?.closest?.(UNMASK_SELECTOR);
  if (chrome && !element?.closest?.(BLOCKED_SURFACE_SELECTOR)) return text;
  return text.replace(/\S/g, "*");
}

/**
 * Attributes replay may keep: they shape layout and styling, never carry
 * customer text. Everything else (title, aria-label, alt, href, placeholder,
 * data-*) is masked, because text masking alone does not reach attributes.
 */
const PRESENTATION_ATTRIBUTES = new Set([
  "class", "style", "role", "type", "disabled", "hidden", "tabindex", "dir",
  "width", "height", "viewbox", "d", "fill", "stroke", "stroke-width",
  "transform", "x", "y", "cx", "cy", "r", "rx", "ry", "points", "opacity",
  "data-state", "data-side", "data-align", "data-orientation", "aria-expanded",
  "aria-selected", "aria-checked", "aria-hidden", "aria-disabled",
  // Written by the recorder itself, not by the page: Lodge's own stylesheet
  // text, and the size and place of a box it blocked. Masking these plays the
  // recording back with no styles and no gaps where blocked parts were.
  "_csstext", "rr_width", "rr_height", "rr_left", "rr_top", "rr_position",
  "rr_transform", "rr_display", "rr_scrollleft", "rr_scrolltop", "rr_open_mode",
]);

export function maskAttribute(name: string, value: string): string {
  if (PRESENTATION_ATTRIBUTES.has(name.toLowerCase())) return value;
  return "*".repeat(value.length);
}

function stripUrl(value: string): string {
  if (!/^https?:\/\//i.test(value)) return value;
  try {
    const url = new URL(value);
    return `${url.origin}${url.pathname}`;
  } catch {
    return REDACTED;
  }
}

function scrubProperties(properties: Record<string, unknown> | undefined): void {
  if (!properties) return;
  for (const key of DROPPED_PROPERTIES) delete properties[key];
  for (const [key, value] of Object.entries(properties)) {
    if (typeof value === "string") properties[key] = stripUrl(value);
  }
  const exceptions = properties.$exception_list;
  if (Array.isArray(exceptions)) {
    for (const exception of exceptions) {
      if (exception && typeof exception === "object") {
        (exception as Record<string, unknown>).value = REDACTED;
      }
    }
  }
  if (Array.isArray(properties.$exception_values)) {
    properties.$exception_values = properties.$exception_values.map(() => REDACTED);
  }
}

/**
 * Replay carries page URLs inside its snapshots (rrweb meta events and
 * PostHog's `$url_changed` custom events), not as event properties. Every
 * absolute URL string in the snapshot tree loses its query and fragment. The
 * DOM payloads arrive gzip-compressed (binary strings), which never look like
 * URLs and pass through untouched.
 */
function stripNestedUrls(value: unknown, depth = 0): unknown {
  if (depth > 8) return value;
  if (typeof value === "string") return stripUrl(value);
  if (Array.isArray(value)) return value.map((item) => stripNestedUrls(item, depth + 1));
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    for (const [key, item] of Object.entries(record)) record[key] = stripNestedUrls(item, depth + 1);
  }
  return value;
}

export const scrubEvent: BeforeSendFn = (event: CaptureResult | null) => {
  if (!event) return null;
  if (event.event === "$snapshot" && event.properties) {
    event.properties.$snapshot_data = stripNestedUrls(event.properties.$snapshot_data);
  }
  scrubProperties(event.properties);
  scrubProperties(event.$set as Record<string, unknown> | undefined);
  scrubProperties(event.$set_once as Record<string, unknown> | undefined);
  return event;
};

export function posthogConfig(options: {
  sessionReplay: boolean;
  environment: string;
}): Partial<PostHogConfig> {
  return {
    // Same-origin reverse proxy (nginx `/ingest`): the CSP keeps
    // `script-src 'self'` and ad blockers do not drop product events.
    api_host: "/ingest",
    ui_host: "https://us.posthog.com",
    // Every extension is bundled (module.full.no-external); nothing loads
    // a script from PostHog at runtime.
    disable_external_dependency_loading: true,
    person_profiles: "identified_only",
    capture_pageview: false,
    capture_pageleave: true,
    autocapture: true,
    mask_all_text: true,
    mask_all_element_attributes: true,
    mask_personal_data_properties: true,
    capture_exceptions: true,
    capture_dead_clicks: true,
    capture_heatmaps: false,
    // Network timing records full request URLs, query strings included.
    capture_performance: false,
    enable_recording_console_log: false,
    disable_surveys: true,
    disable_product_tours: true,
    disable_conversations: true,
    disable_session_recording: !options.sessionReplay,
    session_recording: {
      maskAllInputs: true,
      maskTextSelector: "*",
      maskTextFn: maskText,
      maskAttributeFn: maskAttribute,
      blockClass: BLOCK_CLASS,
      blockSelector: BLOCK_SELECTOR,
      recordCrossOriginIframes: false,
      recordHeaders: false,
      recordBody: false,
    },
    before_send: scrubEvent,
    loaded: (instance) => {
      instance.register({ environment: options.environment });
    },
  };
}
