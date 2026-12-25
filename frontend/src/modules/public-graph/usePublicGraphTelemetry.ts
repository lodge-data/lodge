import { useCallback, useEffect, useRef } from "react";
import { BASE_URL } from "@/api/client";
import { createClientId } from "@/lib/clientId";

export type PublicGraphEventType =
  | "viewer_loaded"
  | "graph_loaded"
  | "search"
  | "node_selected"
  | "neighborhood_opened"
  | "filter_changed"
  | "view_changed"
  | "cta_clicked"
  | "session_ended"
  | "error";

interface QueuedEvent {
  event_type: PublicGraphEventType;
  properties: Record<string, unknown>;
}

const FLUSH_DELAY_MS = 1000;
const MAX_BATCH_SIZE = 25;

export function usePublicGraphTelemetry(token: string) {
  const sessionIdRef = useRef(createClientId());
  const queueRef = useRef<QueuedEvent[]>([]);
  const timerRef = useRef<number | null>(null);
  const startedAtRef = useRef<number | null>(null);
  const countersRef = useRef({
    searches: 0,
    selections: 0,
    expansions: 0,
    filter_changes: 0,
  });
  const commonRef = useRef({
    surface: "public_graph",
    embedded: isEmbedded(),
    referrer: classifyReferrer(document.referrer),
    viewport: classifyViewport(window.innerWidth),
  });

  const flush = useCallback(
    (beacon = false) => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      const events = queueRef.current.splice(0);
      if (events.length === 0) return;
      const url = `${BASE_URL}/embeds/${encodeURIComponent(token)}/telemetry`;
      for (let offset = 0; offset < events.length; offset += MAX_BATCH_SIZE) {
        const body = JSON.stringify({
          session_id: sessionIdRef.current,
          events: events.slice(offset, offset + MAX_BATCH_SIZE),
        });
        if (beacon && navigator.sendBeacon) {
          navigator.sendBeacon(
            url,
            new Blob([body], { type: "application/json" }),
          );
        } else {
          void fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body,
            keepalive: true,
          }).catch(() => undefined);
        }
      }
    },
    [token],
  );

  const track = useCallback(
    (
      eventType: PublicGraphEventType,
      properties: Record<string, unknown> = {},
    ) => {
      if (eventType === "search") countersRef.current.searches += 1;
      if (eventType === "node_selected") countersRef.current.selections += 1;
      if (eventType === "neighborhood_opened")
        countersRef.current.expansions += 1;
      if (eventType === "filter_changed")
        countersRef.current.filter_changes += 1;
      queueRef.current.push({
        event_type: eventType,
        properties: { ...commonRef.current, ...properties },
      });
      if (queueRef.current.length >= MAX_BATCH_SIZE) {
        flush(false);
      } else if (timerRef.current === null) {
        timerRef.current = window.setTimeout(
          () => flush(false),
          FLUSH_DELAY_MS,
        );
      }
    },
    [flush],
  );

  useEffect(() => {
    startedAtRef.current = Date.now();
    const finish = () => {
      const counters = countersRef.current;
      queueRef.current.push({
        event_type: "session_ended",
        properties: {
          ...commonRef.current,
          duration_seconds: Math.round(
            (Date.now() - (startedAtRef.current ?? Date.now())) / 1000,
          ),
          ...counters,
        },
      });
      flush(true);
    };
    window.addEventListener("pagehide", finish, { once: true });
    return () => {
      window.removeEventListener("pagehide", finish);
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      flush(false);
    };
  }, [flush]);

  return track;
}

function isEmbedded(): boolean {
  try {
    return window.self !== window.top;
  } catch {
    return true;
  }
}

function isHostOrSubdomain(host: string, domain: string): boolean {
  return host === domain || host.endsWith(`.${domain}`);
}

export function classifyReferrer(referrer: string): string {
  if (!referrer) return "direct";
  try {
    const host = new URL(referrer).hostname.toLowerCase();
    // The Lodge site moved to lodgelabs.ai on 2026-11-23. Both hosts keep the
    // "joinlodge" label so referral counts stay continuous.
    if (isHostOrSubdomain(host, "lodgelabs.ai") || isHostOrSubdomain(host, "joinlodge.com"))
      return "joinlodge";
    if (isHostOrSubdomain(host, "reddit.com")) return "reddit";
    if (isHostOrSubdomain(host, "github.com")) return "github";
    return "other";
  } catch {
    return "other";
  }
}

export function classifyViewport(width: number): string {
  if (width < 640) return "compact";
  if (width < 1200) return "standard";
  return "wide";
}
