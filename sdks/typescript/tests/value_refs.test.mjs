import assert from "node:assert/strict";
import test from "node:test";

import {
  derivedAverage,
  derivedCompleteness,
  derivedCount,
  derivedSum,
  derivedValue,
  listenForValueMenus,
  lodgeDerivedRef,
  lodgeRef,
  lodgeRelationshipRef,
  openValueMenu,
  parseAggregateHow,
  parseValueRef,
  valueRefsFromElement,
} from "../dist/index.js";
import { lodgeRefIfValid } from "../dist/value_refs.js";

const A = "a0000135-1111-4a5b-9c3d-000000000001";
const B = "a0000135-1111-4a5b-9c3d-000000000002";
const R = "a0000135-1111-4a5b-9c3d-0000000000aa";

/** A minimal element: attributes, a parent chain, and a box. */
function element(attributes = {}, parent = null) {
  const node = {
    parent,
    getAttribute: (name) => (name in attributes ? attributes[name] : null),
    hasAttribute: (name) => name in attributes,
    getBoundingClientRect: () => ({ left: 40, bottom: 90 }),
    closest(selector) {
      // Only the input fixture below is an editable field.
      if (selector.startsWith("input")) return null;
      for (let current = node; current; current = current.parent) {
        const tagged = ["data-lodge-entity", "data-lodge-relationship", "data-lodge-derived"].some(
          (name) => current.getAttribute(name) !== null,
        );
        if (tagged) return current;
      }
      return null;
    },
  };
  return node;
}

function contextMenu(target, point = { clientX: 12, clientY: 34 }) {
  return {
    target,
    ...point,
    defaultPrevented: false,
    preventDefault() {
      this.defaultPrevented = true;
    },
  };
}

test("lodgeRef names an entity property and lodgeRelationshipRef a relationship", () => {
  assert.deepEqual(lodgeRef({ id: A }, "height_in"), {
    "data-lodge-entity": A,
    "data-lodge-property": "height_in",
  });
  assert.deepEqual(lodgeRef(A), { "data-lodge-entity": A });
  assert.deepEqual(lodgeRelationshipRef({ id: R }, "since"), {
    "data-lodge-relationship": R,
    "data-lodge-property": "since",
  });
});

test("lodgeRef refuses a missing id or an unusable property name", () => {
  assert.throws(() => lodgeRef(undefined, "x"), TypeError);
  assert.throws(() => lodgeRef({ id: "" }), TypeError);
  assert.throws(() => lodgeRef(A, ""), TypeError);
  assert.throws(() => lodgeRef(A, "p".repeat(129)), TypeError);
});

test("derived helpers compute the value and list every input they read", () => {
  const rows = [
    { id: A, properties: { height_in: 70, school: "Ridge" } },
    { id: B, properties: { height_in: "tall", school: "" } },
  ];
  assert.deepEqual(derivedCount(rows), {
    value: 2,
    from: [{ entityId: A }, { entityId: B }],
    how: { op: "count" },
  });
  // A non-numeric value is not an input to the mean.
  assert.deepEqual(derivedAverage(rows, "height_in"), {
    value: 70,
    from: [{ entityId: A, property: "height_in" }],
    how: { op: "average", measure: "height_in" },
  });
  const completeness = derivedCompleteness(rows, ["height_in", "school"]);
  assert.equal(completeness.value, 3 / 4);
  // Completeness reads every cell, filled or empty.
  assert.equal(completeness.from.length, 4);
  assert.deepEqual(derivedAverage([], "height_in"), {
    value: null,
    from: [],
    how: { op: "average", measure: "height_in" },
  });
  assert.deepEqual(derivedValue("x", [{ entityId: A }]).from, [{ entityId: A }]);
});

test("a derived value's element carries a stable key that resolves to its inputs", () => {
  const derived = derivedCount([{ id: A }, { id: B }]);
  const first = lodgeDerivedRef(derived);
  assert.deepEqual(lodgeDerivedRef(derivedCount([{ id: A }, { id: B }])), first);
  assert.notDeepEqual(lodgeDerivedRef(derivedCount([{ id: B }, { id: A }])), first);

  const found = valueRefsFromElement(element({}, element(first)));
  assert.equal(found.derived, true);
  assert.deepEqual(found.refs, [{ entityId: A }, { entityId: B }]);
  assert.equal(valueRefsFromElement(element({ "data-lodge-derived": "unknown-1" })), null);
});

test("valueRefsFromElement reads the nearest tagged ancestor and ignores untagged ones", () => {
  const cell = element({ "data-lodge-entity": A, "data-lodge-property": "school" });
  assert.deepEqual(valueRefsFromElement(element({}, cell)).refs, [
    { entityId: A, property: "school" },
  ]);
  assert.equal(valueRefsFromElement(element({ class: "button" })), null);
  assert.equal(valueRefsFromElement(null), null);
});

test("listenForValueMenus opens only for tagged values the app did not handle", () => {
  let handler = null;
  const root = {
    addEventListener: (_name, listener) => (handler = listener),
    removeEventListener: () => (handler = null),
  };
  const opened = [];
  const stop = listenForValueMenus(root, (request) => opened.push(request));

  const untagged = contextMenu(element({ class: "button" }));
  handler(untagged);
  assert.equal(untagged.defaultPrevented, false);

  const handled = contextMenu(element({ "data-lodge-entity": A }));
  handled.defaultPrevented = true;
  handler(handled);

  const tagged = contextMenu(element({ "data-lodge-entity": A, "data-lodge-property": "school" }));
  handler(tagged);
  assert.equal(tagged.defaultPrevented, true);

  // A field being typed in keeps its own menu even inside a tagged value.
  const input = element({ "data-lodge-entity": A });
  input.closest = (selector) => (selector.startsWith("input") ? input : null);
  const typing = contextMenu(input);
  handler(typing);
  assert.equal(typing.defaultPrevented, false);

  // The menu key reports no pointer; the menu anchors on the value.
  handler(contextMenu(element({ "data-lodge-entity": B }), { clientX: 0, clientY: 0 }));

  assert.deepEqual(opened, [
    { x: 12, y: 34, refs: [{ entityId: A, property: "school" }], derived: false },
    { x: 40, y: 90, refs: [{ entityId: B }], derived: false },
  ]);
  stop();
  assert.equal(handler, null);
});

test("openValueMenu forwards a canvas mark's reference only where a host listens", () => {
  delete globalThis.__lodgeValueMenu;
  const event = contextMenu(null, { clientX: 5, clientY: 6 });
  assert.equal(openValueMenu(event, { entityId: A }), false);
  assert.equal(event.defaultPrevented, false);

  const forwarded = [];
  globalThis.__lodgeValueMenu = (request) => forwarded.push(request);
  try {
    assert.equal(openValueMenu(event, { entityId: A, property: "school" }), true);
    assert.equal(event.defaultPrevented, true);
    openValueMenu(event, derivedCount([{ id: A }, { id: B }]));
    assert.throws(() => openValueMenu(event, { entityId: "" }), TypeError);
  } finally {
    delete globalThis.__lodgeValueMenu;
  }
  assert.deepEqual(forwarded, [
    { x: 5, y: 6, refs: [{ entityId: A, property: "school" }], derived: false },
    { x: 5, y: 6, refs: [{ entityId: A }, { entityId: B }], derived: true, how: { op: "count" }, label: "2" },
  ]);
});

test("derivedSum adds stored numbers, sheet text included, and says how and over what", () => {
  const invoices = [
    { id: A, properties: { amount: 1200.5 } },
    { id: B, properties: { amount: "$1,000" } },
    { id: R, properties: { amount: "unpaid" } },
  ];
  assert.deepEqual(derivedSum(invoices, "amount", { where: "status is open" }), {
    value: 2200.5,
    from: [
      { entityId: A, property: "amount" },
      { entityId: B, property: "amount" },
    ],
    how: { op: "sum", measure: "amount", where: "status is open" },
  });
  assert.equal(derivedSum([], "amount").value, 0);
  assert.throws(() => derivedSum(invoices, ""), TypeError);
  assert.throws(() => derivedSum(invoices, "amount", { where: "x".repeat(201) }), TypeError);
});

test("parseAggregateHow keeps only a known operation, a readable property and plain words", () => {
  assert.deepEqual(parseAggregateHow({ op: "sum", measure: "amount", where: "status is open", extra: 1 }), {
    op: "sum",
    measure: "amount",
    where: "status is open",
  });
  assert.equal(parseAggregateHow({ op: "drop table" }), null);
  assert.equal(parseAggregateHow({ op: "sum", measure: "" }), null);
  assert.equal(parseAggregateHow({ op: "sum", where: 5 }), null);
  assert.equal(parseAggregateHow(null), null);
});

test("parseValueRef keeps only a well-formed reference to one thing", () => {
  const uuid = (id) => /^[0-9a-f-]{36}$/.test(id);
  assert.deepEqual(parseValueRef({ entityId: A, property: "school", extra: 1 }, uuid), {
    entityId: A,
    property: "school",
  });
  assert.deepEqual(parseValueRef({ relationshipId: R }, uuid), { relationshipId: R });
  assert.equal(parseValueRef({ entityId: A, relationshipId: R }), null);
  assert.equal(parseValueRef({ entityId: "x" }, uuid), null);
  assert.equal(parseValueRef({ entityId: A, property: "" }), null);
  assert.equal(parseValueRef({}), null);
  assert.equal(parseValueRef("nope"), null);
});

test("lodgeRefIfValid tags nothing for a property key Lodge cannot read", () => {
  assert.deepEqual(lodgeRefIfValid(A, "school"), {
    "data-lodge-entity": A,
    "data-lodge-property": "school",
  });
  assert.deepEqual(lodgeRefIfValid(A, "p".repeat(129)), {});
});

test("a memoized derived value is tagged again without rehashing", () => {
  const derived = derivedCount([{ id: A }]);
  const first = lodgeDerivedRef(derived);
  // Mutating the list after tagging shows the key came from the cache.
  derived.from.push({ entityId: B });
  assert.deepEqual(lodgeDerivedRef(derived), first);
});
