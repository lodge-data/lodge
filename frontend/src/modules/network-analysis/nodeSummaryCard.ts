/**
 * Author-supplied configuration for the node summary card.
 *
 * App embeds pass it as the `card` prop on `EmbeddedNetworkPane` (landing in
 * `embed_options.card`); network workspaces may colocate the same JSON in
 * pane settings (`initialState.card`). Either place accepts one config or a
 * `{ default, by_type }` set with per-entity-type overrides.
 *
 * Everything here is parsing and resolution — the card renders the result.
 */

export interface NodeSummaryCardLink {
  label: string;
  /** URL template with `{id}` and `{property_key}` placeholders. Opens in a
   *  new tab. Only http(s) and site-relative results are honored. */
  href?: string;
  /** Event name delivered to the embedding app's `onCardLink` callback so
   *  the app can route to one of its own pages. */
  action?: string;
}

export interface NodeSummaryCardConfig {
  /** Property whose value replaces the entity display name as the title. */
  title_property?: string;
  /** Ordered property keys to show, replacing the curated default facts.
   *  Every listed key with a value renders — the author owns the length. */
  fields?: string[];
  /** `true` shows the entity's picture (its avatar, as the server resolves
   *  it: upload, agent, or avatar_property); a `{ property }` object reads
   *  an image URL out of that property instead. */
  image?: boolean | { property: string };
  /** Whether the connections/mentions/sources row renders. Default true. */
  stats?: boolean;
  links?: NodeSummaryCardLink[];
  /** Show the entity brief (what it touches, what is active around it, a
   *  named-parts score) in place of the raw connections list. `true` asks
   *  for it with defaults; an object names the numeric property the score
   *  reads off the entity and its neighbours, and how far back signals go. */
  brief?: NodeSummaryCardBrief;
}

export interface NodeSummaryCardBrief {
  score_property?: string;
  signal_days?: number;
  /** Numeric properties each connected entity is shown with ("Copper +4.9",
   *  "China 29.5"). At most eight. */
  glance_properties?: string[];
}

export interface NodeSummaryCardOptions {
  /** `card={false}`: a node click opens no card. The click still selects the
   *  node, so the app reads it from onStateChange and opens its own detail. */
  disabled?: boolean;
  default?: NodeSummaryCardConfig;
  by_type?: Record<string, NodeSummaryCardConfig>;
}

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/** An explicit empty list is a choice ("no fact rows"), distinct from the
 *  key being absent (curated default facts) — so `[]` survives parsing. */
function stringList(value: unknown): string[] | undefined {
  if (!Array.isArray(value)) return undefined;
  return value.filter(
    (item): item is string => typeof item === "string" && item.length > 0,
  );
}

function parseLinks(value: unknown): NodeSummaryCardLink[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const links: NodeSummaryCardLink[] = [];
  for (const item of value) {
    const raw = record(item);
    if (!raw || typeof raw.label !== "string" || !raw.label) continue;
    const href = typeof raw.href === "string" && raw.href ? raw.href : undefined;
    const action =
      typeof raw.action === "string" && raw.action ? raw.action : undefined;
    // A link must lead somewhere; label-only entries are author mistakes and
    // rendering them as dead buttons would hide the mistake.
    if (!href && !action) continue;
    links.push({ label: raw.label, href, action });
  }
  return links.length > 0 ? links : undefined;
}

function parseConfig(value: unknown): NodeSummaryCardConfig | undefined {
  const raw = record(value);
  if (!raw) return undefined;
  const config: NodeSummaryCardConfig = {};
  if (typeof raw.title_property === "string" && raw.title_property) {
    config.title_property = raw.title_property;
  }
  const fields = stringList(raw.fields);
  if (fields) config.fields = fields;
  if (raw.image === true) {
    config.image = true;
  } else {
    const image = record(raw.image);
    if (image && typeof image.property === "string" && image.property) {
      config.image = { property: image.property };
    }
  }
  if (raw.stats === false) config.stats = false;
  const links = parseLinks(raw.links);
  if (links) config.links = links;
  const brief = parseBrief(raw.brief);
  if (brief) config.brief = brief;
  return Object.keys(config).length > 0 ? config : undefined;
}

function parseBrief(value: unknown): NodeSummaryCardBrief | undefined {
  if (value === true) return {};
  const raw = record(value);
  if (!raw) return undefined;
  const brief: NodeSummaryCardBrief = {};
  if (typeof raw.score_property === "string" && raw.score_property) {
    brief.score_property = raw.score_property;
  }
  if (
    typeof raw.signal_days === "number" &&
    Number.isInteger(raw.signal_days) &&
    raw.signal_days > 0
  ) {
    brief.signal_days = raw.signal_days;
  }
  const glance = stringList(raw.glance_properties);
  if (glance && glance.length > 0) brief.glance_properties = glance.slice(0, 8);
  return brief;
}

/** One bare config (the shape stored on an entity type's ``summary_card``),
 *  or null when the value is empty or malformed — malformed is "no
 *  customization", never an error, because this JSON is author input. */
export function parseNodeSummaryCardConfig(
  value: unknown,
): NodeSummaryCardConfig | null {
  return parseConfig(value) ?? null;
}

const CONFIG_KEYS = new Set([
  "title_property",
  "fields",
  "image",
  "stats",
  "links",
  "brief",
]);

/**
 * Accepts either a bare config (`{ fields: [...] }`) or a config set
 * (`{ default: {...}, by_type: { airport: {...} } }`). Unknown shapes parse
 * to null, which means "no customization" — never an error, because this
 * JSON is author input arriving through embed options. `false` turns the
 * card off.
 */
export function parseNodeSummaryCardOptions(
  value: unknown,
): NodeSummaryCardOptions | null {
  if (value === false) return { disabled: true };
  const raw = record(value);
  if (!raw) return null;
  const looksLikeSet =
    ("default" in raw || "by_type" in raw) &&
    !Object.keys(raw).some((key) => CONFIG_KEYS.has(key));
  if (!looksLikeSet) {
    const single = parseConfig(raw);
    return single ? { default: single } : null;
  }
  const options: NodeSummaryCardOptions = {};
  const fallback = parseConfig(raw.default);
  if (fallback) options.default = fallback;
  const byTypeRaw = record(raw.by_type);
  if (byTypeRaw) {
    const byType: Record<string, NodeSummaryCardConfig> = {};
    for (const [entityType, config] of Object.entries(byTypeRaw)) {
      const parsed = parseConfig(config);
      if (parsed) byType[entityType] = parsed;
    }
    if (Object.keys(byType).length > 0) options.by_type = byType;
  }
  return options.default || options.by_type ? options : null;
}

/** Whether a node click opens a card at all: every card path asks this one
 *  question, so `card={false}` cannot be honored in one place and missed in
 *  another. */
export function summaryCardEnabled(
  options: NodeSummaryCardOptions | null | undefined,
): boolean {
  return !options?.disabled;
}

/** Per-entity-type override wins key-by-key over the default config. */
export function resolveNodeSummaryCard(
  options: NodeSummaryCardOptions | null,
  entityType: string | null,
): NodeSummaryCardConfig | null {
  if (!options || !summaryCardEnabled(options)) return null;
  const byType = entityType ? options.by_type?.[entityType] : undefined;
  if (!byType) return options.default ?? null;
  if (!options.default) return byType;
  return { ...options.default, ...byType };
}

/**
 * Substitute `{id}` and `{property_key}` placeholders and admit only
 * destinations a card is allowed to open: http(s) URLs and site-relative
 * paths. Property values are URL-encoded; a template referencing a missing
 * property resolves to null rather than emitting a literal placeholder.
 */
export function resolveCardHref(
  template: string,
  entityId: string,
  properties: Record<string, unknown>,
): string | null {
  let missing = false;
  const resolved = template.replace(/\{([a-zA-Z0-9_.-]+)\}/g, (_, key: string) => {
    if (key === "id") return encodeURIComponent(entityId);
    const value = properties[key];
    if (value === null || value === undefined || typeof value === "object") {
      missing = true;
      return "";
    }
    return encodeURIComponent(String(value));
  });
  if (missing) return null;
  return safeCardUrl(resolved);
}

/** The only destinations a card may open or embed: http(s) URLs and
 *  site-relative paths. Everything else (javascript:, data:, protocol-
 *  relative) is author input the card refuses. */
export function safeCardUrl(url: string): string | null {
  if (/^https?:\/\//i.test(url)) return url;
  if (url.startsWith("/") && !url.startsWith("//")) return url;
  return null;
}
