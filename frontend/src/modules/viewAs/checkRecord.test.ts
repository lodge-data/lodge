import { describe, expect, it } from "vitest";

import { factValue, isTypeLabel, recordIdentity } from "./checkRecord";

describe("isTypeLabel", () => {
  it("treats a name that only repeats the type as no name", () => {
    expect(isTypeLabel("Touchpoint summary", "touchpoint summary")).toBe(true);
    expect(isTypeLabel("touchpoint_summary", "touchpoint summary")).toBe(true);
    expect(
      isTypeLabel("An unnamed touchpoint summary", "touchpoint summary"),
    ).toBe(true);
    expect(isTypeLabel("  ", "touchpoint summary")).toBe(true);
  });

  it("keeps a real name, even one that starts like the stored placeholder", () => {
    expect(isTypeLabel("Spring renewal call", "touchpoint summary")).toBe(
      false,
    );
    expect(isTypeLabel("An unnamed hero", "touchpoint summary")).toBe(false);
  });
});

describe("recordIdentity", () => {
  it("prefers the title its type's card chose and links the record", () => {
    const identity = recordIdentity(
      "r1",
      "Touchpoint summary",
      {
        kind: "entity",
        readable: true,
        name: "Touchpoint summary",
        card_title: "Acme renewal",
        properties: { subject: "Acme renewal" },
      },
      "touchpoint summary",
      "p1",
    );
    expect(identity.title).toBe("Acme renewal");
    expect(identity.named).toBe(true);
    expect(identity.details).not.toContain("Touchpoint summary");
    expect(identity.href).toContain("r1");
  });

  it("leads an unnamed record with its subject, its type, dated facts first, and links", () => {
    const identity = recordIdentity(
      "r1",
      "An unnamed touchpoint summary",
      {
        kind: "entity",
        readable: true,
        name: "Touchpoint summary",
        properties: {
          channel: "Email",
          subject: "Spring renewal",
          touchpoint_date: "2026-11-17",
        },
        linked: ["Paylark INC"],
        linked_total: 3,
      },
      "touchpoint summary",
      "p1",
    );
    expect(identity.title).toBe("Spring renewal");
    expect(identity.named).toBe(true);
    expect(identity.details[0]).toBe("Touchpoint summary");
    expect(identity.details[1]).toMatch(/^Touchpoint date: .*26/);
    expect(identity.details[2]).toBe("Channel: Email");
    expect(identity.details[3]).toBe("Linked to Paylark INC and 2 more");
  });

  it("shows only the fields its type's card chose, in that order", () => {
    const identity = recordIdentity(
      "r1",
      "Ada",
      {
        kind: "entity",
        readable: true,
        name: "Ada",
        card_fields: ["role", "missing", "team"],
        properties: { team: "North", role: "Lead", region: "West" },
      },
      "person",
      "p1",
    );
    expect(identity.details).toEqual(["Role: Lead", "Team: North"]);
  });

  it("keeps the stored name of a record the reader cannot open, without a link", () => {
    const identity = recordIdentity(
      "r1",
      "Acme Outreach Group - people",
      { kind: "datatable", readable: false },
      "data table",
      "p1",
    );
    expect(identity.title).toBe("Acme Outreach Group - people");
    expect(identity.href).toBeNull();
    expect(identity.readable).toBe(false);
  });

  it("names a record from a check read before details existed by its stored name", () => {
    const identity = recordIdentity(
      "r1",
      "Paylark INC",
      undefined,
      "organization",
      "p1",
    );
    expect(identity.title).toBe("Paylark INC");
    expect(identity.href).toBeNull();
    expect(identity.readable).toBeNull();
  });

  it("reads as an unnamed record of its type when nothing names it", () => {
    const identity = recordIdentity(
      "r1",
      "Touchpoint summary",
      {
        kind: "entity",
        readable: true,
        name: "Touchpoint summary",
        properties: { channel: "Email" },
      },
      "touchpoint summary",
      "p1",
    );
    expect(identity.title).toBe("Unnamed touchpoint summary");
    expect(identity.named).toBe(false);
    expect(identity.details).toEqual(["Channel: Email"]);
  });
});

describe("factValue", () => {
  it("reads ISO dates in the reader's locale and leaves other text alone", () => {
    expect(factValue("date", "2026-11-17")).not.toBe("2026-11-17");
    expect(factValue("date", "2026-11-17")).toMatch(/26/);
    expect(factValue("subject", "Spring renewal")).toBe("Spring renewal");
    expect(factValue("active", true)).toBe("Yes");
  });
});
