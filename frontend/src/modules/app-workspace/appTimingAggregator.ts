import {
  emptyHistogram,
  histogramIndex,
  wholeMilliseconds,
} from "./appTimingHistogram";

/**
 * Latency aggregates for one running app, kept small enough to report on a
 * timer and shaped so the report cannot hold anything identifying: counters,
 * byte totals and fixed-width histograms keyed by route template or screen
 * label. There is no field for a request body, query value, entity id, user
 * id or token, and no per-request or per-visitor record is retained at all.
 *
 * `drain` returns what was recorded since the last drain and resets, so each
 * report is a disjoint slice the server can add together.
 */

export const MAX_ROUTES = 64;
export const MAX_SCREENS = 24;
export const MAX_LAST_MARKS = 20;
const OTHER_ROUTE = "RPC other";
const OTHER_SCREEN = "other";
const UNNAMED_SCREEN = "unnamed";
const MAX_SCREEN_NAME_CHARS = 48;
const MAX_ROUTE_CHARS = 128;
const ROUTE_PATTERN = /^(?:(?:GET|POST|PATCH) \/[a-z0-9:/_-]*|RPC [A-Za-z]{1,32})$/;
const SCREEN_PATTERN = /^[A-Za-z0-9][A-Za-z0-9 _.:/-]*$/;
const IDENTIFIER_PATTERN =
  /[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[0-9]{8,}/;

export interface AppRequestSample {
  /** A route template from `appRouteTemplate`, e.g. `GET /ontology/entities/:id`. */
  route: string;
  /** HTTP status, or 0 for a request that failed before getting one. */
  status: number;
  /** Call in the app to result delivered back into the app. */
  wallMs: number;
  /** The server's own handler time, when it reported one. */
  serverMs?: number | null;
  /** Decoded response size. */
  bytes?: number;
  /** The host had to repeat the request, e.g. after refreshing the session. */
  retried?: boolean;
}

interface RouteAggregate {
  count: number;
  errors: number;
  throttled: number;
  retried: number;
  bytes: number;
  server_count: number;
  wall_max_ms: number;
  server_max_ms: number;
  wall_ms: number[];
  server_ms: number[];
}

interface TimedAggregate {
  count: number;
  max_ms: number;
  hist: number[];
}

interface ScreenAggregate extends TimedAggregate {
  last: number[];
}

export interface AppTimingReport {
  reports: number;
  routes: Record<string, RouteAggregate>;
  screens: Record<string, ScreenAggregate>;
  vitals: {
    first_render?: TimedAggregate;
    app_start?: TimedAggregate;
    long_task_ms?: number;
    long_task_count?: number;
  };
}

const emptyTimed = (): TimedAggregate => ({
  count: 0,
  max_ms: 0,
  hist: emptyHistogram(),
});

function addTimed(target: TimedAggregate, ms: number): void {
  target.count += 1;
  target.max_ms = Math.max(target.max_ms, ms);
  target.hist[histogramIndex(ms)] += 1;
}

/** The screen label an app passed, or `unnamed` when it is not a plain label. */
export function screenLabel(name: unknown): string {
  if (
    typeof name !== "string" ||
    name.length === 0 ||
    name.length > MAX_SCREEN_NAME_CHARS ||
    !SCREEN_PATTERN.test(name) ||
    IDENTIFIER_PATTERN.test(name)
  ) {
    return UNNAMED_SCREEN;
  }
  return name;
}

export class AppTimingAggregator {
  private routes = new Map<string, RouteAggregate>();
  private screens = new Map<string, ScreenAggregate>();
  private firstRender: TimedAggregate | null = null;
  private appStart: TimedAggregate | null = null;
  private longTaskMs = 0;
  private longTaskCount = 0;

  recordRequest(sample: AppRequestSample): void {
    const wall = wholeMilliseconds(sample.wallMs);
    if (wall === null) return;
    const aggregate = this.routeFor(sample.route);
    aggregate.count += 1;
    if (sample.status === 0 || sample.status >= 400) aggregate.errors += 1;
    if (sample.status === 429 || sample.status === 503) aggregate.throttled += 1;
    if (sample.retried) aggregate.retried += 1;
    aggregate.bytes += Math.max(0, Math.round(sample.bytes ?? 0));
    aggregate.wall_max_ms = Math.max(aggregate.wall_max_ms, wall);
    aggregate.wall_ms[histogramIndex(wall)] += 1;
    const server = wholeMilliseconds(sample.serverMs);
    if (server !== null) {
      aggregate.server_count += 1;
      aggregate.server_max_ms = Math.max(aggregate.server_max_ms, server);
      aggregate.server_ms[histogramIndex(server)] += 1;
    }
  }

  recordScreen(name: unknown, ms: number): void {
    const duration = wholeMilliseconds(ms);
    if (duration === null) return;
    let label = screenLabel(name);
    if (
      label !== OTHER_SCREEN &&
      !this.screens.has(label) &&
      this.screens.size >= MAX_SCREENS - 1
    ) {
      label = OTHER_SCREEN;
    }
    let aggregate = this.screens.get(label);
    if (!aggregate) {
      aggregate = { ...emptyTimed(), last: [] };
      this.screens.set(label, aggregate);
    }
    addTimed(aggregate, duration);
    aggregate.last = [...aggregate.last, duration].slice(-MAX_LAST_MARKS);
  }

  /** Time from the app frame loading to its first non-empty DOM. */
  recordFirstRender(ms: number): void {
    const duration = wholeMilliseconds(ms);
    if (duration === null) return;
    this.firstRender ??= emptyTimed();
    addTimed(this.firstRender, duration);
  }

  /** Time from the app frame loading to the host starting the app's code. */
  recordAppStart(ms: number): void {
    const duration = wholeMilliseconds(ms);
    if (duration === null) return;
    this.appStart ??= emptyTimed();
    addTimed(this.appStart, duration);
  }

  recordLongTasks(totalMs: number, count: number): void {
    const duration = wholeMilliseconds(totalMs);
    if (duration === null || !Number.isSafeInteger(count) || count < 0) return;
    this.longTaskMs += duration;
    this.longTaskCount += count;
  }

  /** Everything recorded since the last drain, or null when nothing was. */
  drain(): AppTimingReport | null {
    const vitals: AppTimingReport["vitals"] = {};
    if (this.firstRender) vitals.first_render = this.firstRender;
    if (this.appStart) vitals.app_start = this.appStart;
    if (this.longTaskCount > 0 || this.longTaskMs > 0) {
      vitals.long_task_ms = this.longTaskMs;
      vitals.long_task_count = this.longTaskCount;
    }
    if (
      this.routes.size === 0 &&
      this.screens.size === 0 &&
      Object.keys(vitals).length === 0
    ) {
      return null;
    }
    const report: AppTimingReport = {
      reports: 1,
      routes: Object.fromEntries(this.routes),
      screens: Object.fromEntries(this.screens),
      vitals,
    };
    this.routes = new Map();
    this.screens = new Map();
    this.firstRender = null;
    this.appStart = null;
    this.longTaskMs = 0;
    this.longTaskCount = 0;
    return report;
  }

  private routeFor(route: string): RouteAggregate {
    let key =
      route.length <= MAX_ROUTE_CHARS && ROUTE_PATTERN.test(route)
        ? route
        : OTHER_ROUTE;
    // One slot stays free for the overflow bucket, so the report never
    // exceeds the server's cap.
    if (
      key !== OTHER_ROUTE &&
      !this.routes.has(key) &&
      this.routes.size >= MAX_ROUTES - 1
    ) {
      key = OTHER_ROUTE;
    }
    let aggregate = this.routes.get(key);
    if (!aggregate) {
      aggregate = {
        count: 0,
        errors: 0,
        throttled: 0,
        retried: 0,
        bytes: 0,
        server_count: 0,
        wall_max_ms: 0,
        server_max_ms: 0,
        wall_ms: emptyHistogram(),
        server_ms: emptyHistogram(),
      };
      this.routes.set(key, aggregate);
    }
    return aggregate;
  }
}
