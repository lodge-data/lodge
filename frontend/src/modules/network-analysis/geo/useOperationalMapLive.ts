import { useEffect, useRef, useState } from "react";

import {
  apiEnvironmentHeaders,
  BASE_URL,
  getApiEnvironmentContext,
} from "@/api/client";
import { defineSourceText } from "@/lib/i18n";


export type OperationalMapTopic =
  | "incidents"
  | "objects"
  | "spatial"
  | "states"
  | "tracks"
  | "workspace";
export type OperationalMapLiveStatus =
  "disabled" | "connecting" | "live" | "reconnecting" | "failed";

export interface OperationalMapInvalidation {
  cursor: string;
  topics: OperationalMapTopic[];
  recorded_at: string;
}

const RECONNECT_MIN_MS = 500;
const RECONNECT_MAX_MS = 10_000;
/** A stream that ran at least this long before ending cleanly resumes at once. */
const CLEAN_END_RESUME_MS = 5_000;
const BURST_FLUSH_MS = 100;
const memoryCursors = new Map<string, string>();

export function operationalMapInvalidationEpoch(
  recordedAt: string,
  nowEpochSeconds = Math.floor(Date.now() / 1_000),
): number {
  const recordedEpoch = Date.parse(recordedAt) / 1_000;
  return Math.max(
    nowEpochSeconds,
    Number.isFinite(recordedEpoch) ? Math.ceil(recordedEpoch) : 0,
  );
}

function readCursor(key: string): string | null {
  try {
    return sessionStorage.getItem(key) ?? memoryCursors.get(key) ?? null;
  } catch {
    return memoryCursors.get(key) ?? null;
  }
}

function writeCursor(key: string, value: string): void {
  memoryCursors.set(key, value);
  try {
    sessionStorage.setItem(key, value);
  } catch {
    // Sandboxed native embeds use the in-memory cursor for this session.
  }
}

function removeCursor(key: string): void {
  memoryCursors.delete(key);
  try {
    sessionStorage.removeItem(key);
  } catch {
    // Sandboxed native embeds have no origin-backed session storage.
  }
}

/** Follow the durable SSE cursor and coalesce bursts into one map refresh. */
export function useOperationalMapLive({
  projectId,
  enabled,
  onInvalidation,
  cursorScope = "map",
}: {
  projectId: string;
  enabled: boolean;
  onInvalidation: (
    topics: ReadonlySet<OperationalMapTopic>,
    recordedAt: string,
  ) => void;
  cursorScope?: string;
}): OperationalMapLiveStatus {
  const callbackRef = useRef(onInvalidation);
  useEffect(() => {
    callbackRef.current = onInvalidation;
  }, [onInvalidation]);
  const [status, setStatus] = useState<OperationalMapLiveStatus>(
    enabled ? "connecting" : "disabled",
  );

  useEffect(() => {
    if (!enabled || !projectId) {
      return;
    }
    const controller = new AbortController();
    const cursorKey = operationalMapCursorKey(projectId, cursorScope);
    let flushTimer: ReturnType<typeof setTimeout> | null = null;
    let pendingTopics = new Set<OperationalMapTopic>();
    let latestRecordedAt = "";
    let pendingCursor = "";

    const flush = () => {
      flushTimer = null;
      if (pendingTopics.size === 0) return;
      const topics = pendingTopics;
      pendingTopics = new Set();
      callbackRef.current(topics, latestRecordedAt);
      // Advance the durable client cursor only after the invalidation was
      // applied. Persisting it when bytes arrived would lose the update if the
      // tab closed during the burst window: reconnect would resume after work
      // the UI never performed.
      writeCursor(cursorKey, pendingCursor);
    };

    const queue = (invalidation: OperationalMapInvalidation) => {
      for (const topic of invalidation.topics) pendingTopics.add(topic);
      latestRecordedAt = invalidation.recorded_at;
      pendingCursor = invalidation.cursor;
      if (flushTimer === null) flushTimer = setTimeout(flush, BURST_FLUSH_MS);
    };

    void followOperationalMapStream({
      projectId,
      cursorKey,
      signal: controller.signal,
      setStatus,
      queue,
    });
    return () => {
      controller.abort();
      if (flushTimer !== null) clearTimeout(flushTimer);
    };
  }, [cursorScope, enabled, projectId]);

  return enabled && projectId ? status : "disabled";
}

/**
 * Follow the stream until ``signal`` aborts: reconnect with backoff after a
 * failure, stop on a refusal, and resume at once, still live, after a stream
 * the server ended cleanly once it had run a while.
 */
async function followOperationalMapStream({
  projectId,
  cursorKey,
  signal,
  setStatus,
  queue,
}: {
  projectId: string;
  cursorKey: string;
  signal: AbortSignal;
  setStatus: (status: OperationalMapLiveStatus) => void;
  queue: (invalidation: OperationalMapInvalidation) => void;
}): Promise<void> {
  let reconnectMs = RECONNECT_MIN_MS;
  let first = true;
  let resume = false;
  while (!signal.aborted) {
    // A stream the server ended cleanly after a while (a published app's
    // stream is bounded) resumes from its cursor at once and stays live.
    if (!resume) setStatus(first ? "connecting" : "reconnecting");
    first = false;
    resume = false;
    const cursor = readCursor(cursorKey);
    const query = cursor ? `?after=${encodeURIComponent(cursor)}` : "";
    try {
      const response = await fetch(
        `${BASE_URL}/realtime/projects/${projectId}/operational-map/events${query}`,
        {
          credentials: "include",
          headers: apiEnvironmentHeaders({ Accept: "text/event-stream" }),
          signal,
        },
      );
      if (response.status === 422 && cursor) {
        removeCursor(cursorKey);
        continue;
      }
      if (
        response.status === 401 ||
        response.status === 403 ||
        // A public app's refusal: a revoked link, or a gate, is one 404.
        response.status === 404
      ) {
        setStatus("failed");
        return;
      }
      if (!response.ok || !response.body) {
        throw new Error(
          defineSourceText("operational map stream failed ({value0})", { value0: response.status }),
        );
      }
      setStatus("live");
      reconnectMs = RECONNECT_MIN_MS;
      const openedAt = Date.now();
      await readOperationalMapStream(response.body, (event, data) => {
        if (event === "ready") {
          const ready = parseReady(data);
          if (ready) writeCursor(cursorKey, ready.cursor);
          return;
        }
        if (event === "operational-map") {
          const invalidation = parseInvalidation(data);
          if (invalidation) queue(invalidation);
        }
      });
      if (Date.now() - openedAt >= CLEAN_END_RESUME_MS) {
        resume = true;
        continue;
      }
    } catch {
      if (signal.aborted) break;
    }
    setStatus("reconnecting");
    await abortableDelay(reconnectMs, signal);
    reconnectMs = Math.min(reconnectMs * 2, RECONNECT_MAX_MS);
  }
}

function operationalMapCursorKey(
  projectId: string,
  cursorScope: string,
): string {
  const branch = getApiEnvironmentContext()?.environmentId ?? "main";
  return `lodge:operational-map:${projectId}:${branch}:${cursorScope}:cursor`;
}

async function readOperationalMapStream(
  stream: ReadableStream<Uint8Array>,
  onEvent: (event: string, data: string) => void,
): Promise<void> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    buffer += decoder.decode(value, { stream: !done }).replaceAll("\r\n", "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const parsed = parseSseBlock(block);
      if (parsed) onEvent(parsed.event, parsed.data);
      boundary = buffer.indexOf("\n\n");
    }
    if (done) return;
  }
}

function parseSseBlock(block: string): { event: string; data: string } | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith(":")) continue;
    if (line.startsWith("event:")) event = line.slice(6).trimStart();
    if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  return data.length > 0 ? { event, data: data.join("\n") } : null;
}

function parseReady(data: string): { cursor: string } | null {
  try {
    const value: unknown = JSON.parse(data);
    if (!value || typeof value !== "object") return null;
    const cursor = (value as Record<string, unknown>).cursor;
    return typeof cursor === "string" ? { cursor } : null;
  } catch {
    return null;
  }
}

function parseInvalidation(data: string): OperationalMapInvalidation | null {
  try {
    const value: unknown = JSON.parse(data);
    if (!value || typeof value !== "object") return null;
    const row = value as Record<string, unknown>;
    if (
      typeof row.cursor !== "string" ||
      typeof row.recorded_at !== "string" ||
      !Array.isArray(row.topics) ||
      !row.topics.every(isOperationalMapTopic)
    ) {
      return null;
    }
    return {
      cursor: row.cursor,
      recorded_at: row.recorded_at,
      topics: row.topics,
    };
  } catch {
    return null;
  }
}

function isOperationalMapTopic(value: unknown): value is OperationalMapTopic {
  return (
    value === "incidents" ||
    value === "objects" ||
    value === "spatial" ||
    value === "states" ||
    value === "tracks" ||
    value === "workspace"
  );
}

function abortableDelay(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const timer = setTimeout(resolve, ms);
    signal.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}

export const operationalMapStreamInternals = {
  followOperationalMapStream,
  parseInvalidation,
  parseReady,
  parseSseBlock,
  readOperationalMapStream,
};
