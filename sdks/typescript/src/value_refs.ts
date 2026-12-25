/**
 * Tags that name the Lodge data a rendered value came from.
 *
 * Spread `lodgeRef(entity, "property")` onto the element that shows a value
 * and, inside App Workspace or a published app, a right-click on it opens
 * Lodge's source menu: the source row, the value's lineage, and why it has
 * that value. A value computed from many reads carries every input instead
 * (`derivedSum`, `derivedCount`, `derivedAverage`, `derivedCompleteness`,
 * `derivedValue`), and the menu breaks it down: how it was computed, its
 * inputs grouped by type, status, linked record, category or month, and each
 * input on its own. The helpers also say how the value was computed (`how`),
 * so the menu can say "Sum of amount over 95 invoices where status is open".
 * Canvas marks (maps, charts) have no element to tag, so their pick handler
 * calls `openValueMenu(event, ref)` instead.
 *
 * Untagged elements keep the browser's own menu. Outside a Lodge host (an
 * external app, a test) the tags are inert attributes and `openValueMenu`
 * returns false.
 */

/** One value Lodge stores: an entity, a relationship, or one property of
 *  either. */
export interface ValueRef {
  entityId?: string;
  relationshipId?: string;
  property?: string;
}

/** How a derived value was computed from its inputs. */
export type AggregateOp = "count" | "sum" | "average" | "min" | "max" | "completeness" | "other";

export interface AggregateHow {
  op: AggregateOp;
  /** The numeric property the value adds up, averages or compares. */
  measure?: string;
  /** The filter the app applied, in plain words: "status is open". */
  where?: string;
}

/** A value computed in the app, with every stored value it read. */
export interface DerivedValue<T> {
  value: T;
  from: ValueRef[];
  /** How it was computed, when the app says. */
  how?: AggregateHow;
}

/** What a right-click on a tagged value asks the host to show. */
export interface ValueMenuRequest {
  x: number;
  y: number;
  refs: ValueRef[];
  derived: boolean;
  /** How a derived value was computed, when its tag says. */
  how?: AggregateHow;
  /** The value as the app shows it ("$58,406"), when short enough to repeat. */
  label?: string;
  /** The derived value itself, when it is a finite number. */
  value?: number;
}

/** Options every aggregate helper takes. */
export interface DerivedOptions {
  /** The filter the app applied to pick the inputs, in plain words. */
  where?: string;
}

export type ValueRefAttributes = {
  "data-lodge-entity"?: string;
  "data-lodge-relationship"?: string;
  "data-lodge-property"?: string;
  "data-lodge-derived"?: string;
};

type Identified = string | { id: string };
type EntityLike = { id: string; properties?: Record<string, unknown> | null };

/** The longest property name Lodge accepts on its provenance reads. */
export const MAX_VALUE_REF_PROPERTY_LENGTH = 128;
/** The longest filter description a derived value may carry. */
export const MAX_AGGREGATE_WHERE_LENGTH = 200;
/** The longest shown value the menu repeats as its title. */
export const MAX_VALUE_LABEL_LENGTH = 80;
const AGGREGATE_OPS: readonly AggregateOp[] = [
  "count",
  "sum",
  "average",
  "min",
  "max",
  "completeness",
  "other",
];
const VALUE_REF_SELECTOR =
  "[data-lodge-entity],[data-lodge-relationship],[data-lodge-derived]";
const EDITABLE_SELECTOR =
  'input,textarea,select,[contenteditable=""],[contenteditable="true"]';

function isProperty(property: unknown): property is string {
  return (
    typeof property === "string" &&
    property.length > 0 &&
    property.length <= MAX_VALUE_REF_PROPERTY_LENGTH
  );
}

function checkedProperty(property: string | undefined, name: string) {
  if (property !== undefined && !isProperty(property)) {
    throw new TypeError(
      `${name}: property must be 1 to ${MAX_VALUE_REF_PROPERTY_LENGTH} characters`,
    );
  }
  return property;
}

function makeRef(
  field: "entityId" | "relationshipId",
  target: Identified,
  property: string | undefined,
  name: string,
): ValueRef {
  const id = typeof target === "string" ? target : target?.id;
  if (typeof id !== "string" || id.length === 0) {
    throw new TypeError(`${name}: expected an id or an object with an id`);
  }
  const ref: ValueRef = { [field]: id };
  if (checkedProperty(property, name)) ref.property = property;
  return ref;
}

/** An entity, or one of its properties, as a reference. */
export function valueRef(entity: Identified, property?: string): ValueRef {
  return makeRef("entityId", entity, property, "valueRef");
}

/** A relationship, or one of its properties, as a reference. */
export function relationshipValueRef(
  relationship: Identified,
  property?: string,
): ValueRef {
  return makeRef("relationshipId", relationship, property, "relationshipValueRef");
}

/**
 * A reference read from untrusted data (a DOM attribute, a frame message),
 * or null when it does not name exactly one entity or relationship with an
 * acceptable property. `isId` narrows which ids count, such as UUIDs only.
 * Fields beyond the reference shape are dropped.
 */
export function parseValueRef(
  value: unknown,
  isId: (id: string) => boolean = (id) => id.length > 0,
): ValueRef | null {
  if (!value || typeof value !== "object") return null;
  const { entityId, relationshipId, property } = value as Record<string, unknown>;
  if (property !== undefined && !isProperty(property)) return null;
  const named = property === undefined ? {} : { property };
  if ((entityId === undefined) === (relationshipId === undefined)) return null;
  const id = entityId ?? relationshipId;
  if (typeof id !== "string" || !isId(id)) return null;
  return entityId !== undefined
    ? { entityId: id, ...named }
    : { relationshipId: id, ...named };
}

/** Plain text: no control characters, within ``max`` characters once trimmed. */
function plainText(value: unknown, max: number): string | null {
  if (typeof value !== "string") return null;
  const text = value.replace(/\s+/g, " ").trim();
  // eslint-disable-next-line no-control-regex
  if (!text || text.length > max || /[\u0000-\u001f\u007f]/.test(text)) return null;
  return text;
}

/**
 * How a derived value was computed, read from untrusted data, or null when
 * it is not a valid description. Fields beyond the shape are dropped.
 */
export function parseAggregateHow(value: unknown): AggregateHow | null {
  if (!value || typeof value !== "object") return null;
  const { op, measure, where } = value as Record<string, unknown>;
  if (!AGGREGATE_OPS.includes(op as AggregateOp)) return null;
  const how: AggregateHow = { op: op as AggregateOp };
  if (measure !== undefined) {
    if (!isProperty(measure)) return null;
    how.measure = measure;
  }
  if (where !== undefined) {
    const text = plainText(where, MAX_AGGREGATE_WHERE_LENGTH);
    if (text === null) return null;
    how.where = text;
  }
  return how;
}

function checkedHow(how: AggregateHow | undefined, name: string): AggregateHow | undefined {
  if (how === undefined) return undefined;
  const parsed = parseAggregateHow(how);
  if (!parsed) {
    throw new TypeError(
      `${name}: how must name an operation, an optional property and a filter of at most ${MAX_AGGREGATE_WHERE_LENGTH} characters`,
    );
  }
  return parsed;
}

/** The shown value the menu may repeat, or null when it is too long or empty. */
export function valueLabel(value: unknown): string | null {
  if (typeof value === "number") return Number.isFinite(value) ? String(value) : null;
  return plainText(value, MAX_VALUE_LABEL_LENGTH);
}

/** One reference's identity, for keys and comparisons. */
export function refKey(ref: ValueRef): string {
  return `${ref.entityId ?? ""}|${ref.relationshipId ?? ""}|${ref.property ?? ""}`;
}

function refAttributes(ref: ValueRef): ValueRefAttributes {
  const attributes: ValueRefAttributes = ref.relationshipId
    ? { "data-lodge-relationship": ref.relationshipId }
    : { "data-lodge-entity": ref.entityId };
  if (ref.property) attributes["data-lodge-property"] = ref.property;
  return attributes;
}

/** Attributes naming an entity value: `<td {...lodgeRef(row, "height")}>`. */
export function lodgeRef(entity: Identified, property?: string) {
  return refAttributes(valueRef(entity, property));
}

/** Attributes naming a relationship value. */
export function lodgeRelationshipRef(relationship: Identified, property?: string) {
  return refAttributes(relationshipValueRef(relationship, property));
}

/** `lodgeRef` for data the caller does not control, such as arbitrary
 *  property keys: no attributes, rather than an error, when the property is
 *  not one Lodge's provenance reads accept. */
export function lodgeRefIfValid(entityId: string, property: string) {
  const ref = parseValueRef({ entityId, property });
  return ref ? refAttributes(ref) : {};
}

// Derived values can read thousands of inputs, so the element carries a key
// and the inputs stay in this registry. The key is the inputs' content hash:
// the same derived value rendered again reuses its entry. Entries whose key
// no element shows any more are swept once the registry grows.
interface DerivedEntry {
  refs: ValueRef[];
  how?: AggregateHow;
  label?: string;
  value?: number;
  seenAt: number;
}
const derivedRegistry = new Map<string, DerivedEntry>();
// Keys already computed for an input list, so a memoized derived value
// costs nothing to tag again.
const derivedKeys = new WeakMap<object, string>();
const SWEEP_GRACE_MS = 5_000;
const MIN_SWEEP_REFS = 100_000;
let sweepThreshold = MIN_SWEEP_REFS;
let registeredRefs = 0;

function contentKey(refs: readonly ValueRef[], extra = ""): string {
  // Two independent FNV-1a passes: a 64-bit key, so two different input
  // lists showing the same menu would need a collision at that width. How
  // the value was computed and its shown text are part of the key: the same
  // inputs summed and counted are two different values.
  let a = 0x811c9dc5;
  let b = 0xcbf29ce4;
  const mix = (text: string) => {
    for (let index = 0; index < text.length; index += 1) {
      const code = text.charCodeAt(index);
      a = Math.imul(a ^ code, 0x01000193);
      b = Math.imul(b ^ code, 0x01000197);
    }
  };
  for (const ref of refs) mix(refKey(ref) + "\n");
  mix(extra);
  const hex = (value: number) => (value >>> 0).toString(16).padStart(8, "0");
  return `${hex(a)}${hex(b)}-${refs.length}`;
}

/** Drops entries no element shows any more, in one pass over the DOM.
 *  Bounded by the inputs held, not the entry count: a few large stale lists
 *  are what hold memory. */
function sweepDerived(now: number) {
  const root = (globalThis as { document?: Document }).document;
  if (!root) return;
  const shown = new Set<string>();
  root.querySelectorAll("[data-lodge-derived]").forEach((element) => {
    shown.add(element.getAttribute("data-lodge-derived") ?? "");
  });
  for (const [key, entry] of derivedRegistry) {
    if (now - entry.seenAt < SWEEP_GRACE_MS || shown.has(key)) continue;
    derivedRegistry.delete(key);
    registeredRefs -= entry.refs.length;
  }
  sweepThreshold = Math.max(MIN_SWEEP_REFS, registeredRefs * 2);
}

function checkedRefs(refs: readonly ValueRef[], name: string): ValueRef[] {
  if (!Array.isArray(refs)) throw new TypeError(`${name}: expected references`);
  return refs.map((ref) =>
    ref?.relationshipId
      ? relationshipValueRef(ref.relationshipId, ref.property)
      : valueRef(ref?.entityId as string, ref?.property),
  );
}

type RefTarget = ValueRef | readonly ValueRef[] | DerivedValue<unknown>;

/** ``value`` when it is a finite number, so the menu can compare it exactly. */
function numericValue(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

/** The references a tag or menu target names, whether they are the inputs
 *  of a derived value rather than one stored value, and, for a derived
 *  value, how it was computed and how it reads. */
function refsOf(target: RefTarget): {
  list: readonly ValueRef[];
  derived: boolean;
  how?: AggregateHow;
  label?: string;
  value?: number;
} {
  if (Array.isArray(target)) return { list: target, derived: true };
  if ("from" in (target as object)) {
    const derived = target as DerivedValue<unknown>;
    const label = valueLabel(derived.value);
    const value = numericValue(derived.value);
    return {
      list: derived.from,
      derived: true,
      ...(derived.how ? { how: derived.how } : {}),
      ...(label ? { label } : {}),
      ...(value !== undefined ? { value } : {}),
    };
  }
  return { list: [target as ValueRef], derived: false };
}

/** Attributes naming every input of a derived value. */
export function lodgeDerivedRef(
  derived: DerivedValue<unknown> | readonly ValueRef[],
): ValueRefAttributes {
  const { list, how, label, value } = refsOf(derived);
  const now = Date.now();
  let key = derivedKeys.get(derived);
  if (key === undefined || !derivedRegistry.has(key)) {
    const refs = checkedRefs(list, "lodgeDerivedRef");
    const checked = checkedHow(how, "lodgeDerivedRef");
    key = contentKey(refs, JSON.stringify([checked ?? null, label ?? null, value ?? null]));
    derivedKeys.set(derived, key);
    if (!derivedRegistry.has(key)) {
      registeredRefs += refs.length;
      derivedRegistry.set(key, {
        refs,
        ...(checked ? { how: checked } : {}),
        ...(label ? { label } : {}),
        ...(value !== undefined ? { value } : {}),
        seenAt: now,
      });
    }
  }
  (derivedRegistry.get(key) as { seenAt: number }).seenAt = now;
  if (registeredRefs > sweepThreshold) sweepDerived(now);
  return { "data-lodge-derived": key };
}

/** A value the app computed, with the stored values it read and, when the
 *  app says, how: `derivedValue(total, refs, { op: "sum", measure: "amount" })`. */
export function derivedValue<T>(
  value: T,
  from: readonly ValueRef[],
  how?: AggregateHow,
): DerivedValue<T> {
  const checked = checkedHow(how, "derivedValue");
  return { value, from: checkedRefs(from, "derivedValue"), ...(checked ? { how: checked } : {}) };
}

function withWhere(how: AggregateHow, options: DerivedOptions | undefined, name: string): AggregateHow {
  return checkedHow(options?.where === undefined ? how : { ...how, where: options.where }, name) as AggregateHow;
}

/** How many entities a read returned, derived from each of them. Pass
 *  `{ where: "status is open" }` to say which ones were counted. */
export function derivedCount(
  entities: readonly Identified[],
  options?: DerivedOptions,
): DerivedValue<number> {
  return {
    value: entities.length,
    from: entities.map((entity) => valueRef(entity)),
    how: withWhere({ op: "count" }, options, "derivedCount"),
  };
}

/** Each finite number of `property`, and the references it was read from.
 *  Numeric text such as "1,200.50" counts, as Lodge stores sheet values. */
function numbersOf(
  entities: readonly EntityLike[],
  property: string,
): { values: number[]; from: ValueRef[] } {
  const values: number[] = [];
  const from: ValueRef[] = [];
  for (const entity of entities) {
    const raw = entity.properties?.[property];
    const value =
      typeof raw === "number"
        ? raw
        : typeof raw === "string" && raw.trim() && /^[-+]?[$€£¥]?\s*[-+]?\d[\d,]*(\.\d+)?$/.test(raw.trim())
          ? Number(raw.replace(/[$€£¥,\s]/g, ""))
          : Number.NaN;
    if (!Number.isFinite(value)) continue;
    values.push(value);
    from.push(valueRef(entity, property));
  }
  return { values, from };
}

/** The total of a numeric property, derived from each value it added.
 *  Entities without a number for the property are not inputs. */
export function derivedSum(
  entities: readonly EntityLike[],
  property: string,
  options?: DerivedOptions,
): DerivedValue<number> {
  checkedProperty(property, "derivedSum");
  const { values, from } = numbersOf(entities, property);
  return {
    value: values.reduce((total, value) => total + value, 0),
    from,
    how: withWhere({ op: "sum", measure: property }, options, "derivedSum"),
  };
}

/** The mean of a numeric property, derived from each value it averaged.
 *  Entities without a finite number for the property are not inputs. */
export function derivedAverage(
  entities: readonly EntityLike[],
  property: string,
  options?: DerivedOptions,
): DerivedValue<number | null> {
  checkedProperty(property, "derivedAverage");
  const from: ValueRef[] = [];
  let total = 0;
  for (const entity of entities) {
    const value = entity.properties?.[property];
    if (typeof value !== "number" || !Number.isFinite(value)) continue;
    total += value;
    from.push(valueRef(entity, property));
  }
  return {
    value: from.length ? total / from.length : null,
    from,
    how: withWhere({ op: "average", measure: property }, options, "derivedAverage"),
  };
}

function isFilled(value: unknown): boolean {
  if (value === null || value === undefined) return false;
  if (typeof value === "string") return value.trim().length > 0;
  if (Array.isArray(value)) return value.length > 0;
  return true;
}

/** The share (0 to 1) of the given properties that are filled in, derived
 *  from every entity and property it checked, filled or not. */
export function derivedCompleteness(
  entities: readonly EntityLike[],
  properties: readonly string[],
): DerivedValue<number | null> {
  for (const property of properties) checkedProperty(property, "derivedCompleteness");
  const from: ValueRef[] = [];
  let filled = 0;
  for (const entity of entities) {
    for (const property of properties) {
      if (isFilled(entity.properties?.[property])) filled += 1;
      from.push(valueRef(entity, property));
    }
  }
  return { value: from.length ? filled / from.length : null, from, how: { op: "completeness" } };
}

function attributeRef(element: Element): ValueRef | null {
  const relationshipId = element.getAttribute("data-lodge-relationship");
  return parseValueRef({
    ...(relationshipId
      ? { relationshipId }
      : { entityId: element.getAttribute("data-lodge-entity") ?? "" }),
    ...(element.hasAttribute("data-lodge-property")
      ? { property: element.getAttribute("data-lodge-property") }
      : {}),
  });
}

/** The references on the nearest tagged element at or above `start`, or
 *  null when nothing there names Lodge data. */
export function valueRefsFromElement(start: Element | null): {
  refs: ValueRef[];
  derived: boolean;
  element: Element;
  how?: AggregateHow;
  label?: string;
  value?: number;
} | null {
  const element = start?.closest?.(VALUE_REF_SELECTOR) ?? null;
  if (!element) return null;
  const key = element.getAttribute("data-lodge-derived");
  if (key) {
    const entry = derivedRegistry.get(key);
    if (!entry) return null;
    // What the person sees beats the raw value: "$58,406", not 58406.
    const label = valueLabel(element.textContent) ?? entry.label;
    return {
      refs: entry.refs,
      derived: true,
      element,
      ...(entry.how ? { how: entry.how } : {}),
      ...(label ? { label } : {}),
      ...(entry.value !== undefined ? { value: entry.value } : {}),
    };
  }
  const ref = attributeRef(element);
  return ref ? { refs: [ref], derived: false, element } : null;
}

/**
 * Opens the value menu from `root`'s right-clicks on tagged elements. The
 * app's own handler wins: an event it already prevented is left alone, and
 * an untagged target keeps the browser menu. Returns the unsubscribe.
 */
export function listenForValueMenus(
  root: Pick<Document, "addEventListener" | "removeEventListener">,
  open: (request: ValueMenuRequest) => void,
): () => void {
  const onContextMenu = (event: Event) => {
    const mouse = event as MouseEvent;
    if (mouse.defaultPrevented) return;
    const target = mouse.target as Element | null;
    // A field being typed in keeps its own menu (paste, spelling).
    if (target?.closest?.(EDITABLE_SELECTOR)) return;
    const found = valueRefsFromElement(target);
    if (!found) return;
    mouse.preventDefault();
    let { clientX: x, clientY: y } = mouse;
    // The keyboard's menu key reports no pointer; anchor on the value.
    if (x === 0 && y === 0) {
      const box = found.element.getBoundingClientRect();
      x = box.left;
      y = box.bottom;
    }
    open({
      x,
      y,
      refs: found.refs,
      derived: found.derived,
      ...(found.how ? { how: found.how } : {}),
      ...(found.label ? { label: found.label } : {}),
      ...(found.value !== undefined ? { value: found.value } : {}),
    });
  };
  root.addEventListener("contextmenu", onContextMenu);
  return () => root.removeEventListener("contextmenu", onContextMenu);
}

/**
 * Opens the value menu for a mark with no element of its own: a map
 * feature, a chart point. Pass the pointer event the pick came with
 * (deck.gl `info.srcEvent`, maplibre `event.originalEvent`, a chart's
 * `onContextMenu` event) and the mark's reference or derived value.
 * Returns false where no Lodge host shows the menu.
 */
export function openValueMenu(
  event: { clientX: number; clientY: number; preventDefault?: () => void },
  target: RefTarget,
): boolean {
  const hook = (globalThis as { __lodgeValueMenu?: unknown }).__lodgeValueMenu;
  if (typeof hook !== "function") return false;
  const { list, derived, how, label, value } = refsOf(target);
  const refs = checkedRefs(list, "openValueMenu");
  const checked = checkedHow(how, "openValueMenu");
  event.preventDefault?.();
  return (
    hook({
      x: event.clientX,
      y: event.clientY,
      refs,
      derived,
      ...(checked ? { how: checked } : {}),
      ...(label ? { label } : {}),
      ...(value !== undefined ? { value } : {}),
    }) !== false
  );
}
