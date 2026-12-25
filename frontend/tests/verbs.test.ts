import { afterEach, describe, expect, it, vi } from "vitest";

import { formatVerb } from "../src/modules/activity/verbs";
import type { ActivityEntry } from "../src/modules/activity/api";
import { setSourceTextTranslator, translateMessage } from "../src/lib/i18n";
import russianCatalog from "../src/locales/ru.json";

function entry(
  verb: string,
  payload: Record<string, unknown> = {},
  asset_kind: string | null = null,
): ActivityEntry {
  return {
    id: "00000000-0000-0000-0000-000000000000",
    verb,
    actor_id: null,
    project_id: null,
    asset_kind,
    asset_id: null,
    payload,
    emitted_at: new Date().toISOString(),
  };
}

describe("formatVerb", () => {
  afterEach(() => {
    setSourceTextTranslator(null);
    vi.useRealTimers();
  });

  it("labels unknown machine verbs in the active language", () => {
    setSourceTextTranslator((descriptor, values) =>
      translateMessage(
        russianCatalog,
        {},
        descriptor.id,
        descriptor.defaultMessage,
        values ?? descriptor.values,
        "ru",
      ),
    );

    expect(formatVerb(entry("totally.unknown"))).toBe(
      "зарегистрировано действие: totally.unknown",
    );
  });

  describe("saved_search.alert", () => {
    it("renders count + name with no overflow", () => {
      const out = formatVerb(
        entry("saved_search.alert", {
          saved_search_name: "stale-tagged",
          new_hit_count: 3,
          total_new_hits: 3,
        }),
      );
      expect(out).toBe('3 new matches for "stale-tagged"');
    });

    it("singularizes match for count=1", () => {
      const out = formatVerb(
        entry("saved_search.alert", {
          saved_search_name: "x",
          new_hit_count: 1,
          total_new_hits: 1,
        }),
      );
      expect(out).toBe('1 new match for "x"');
    });

    it("surfaces overflow when total exceeds new_hit_count", () => {
      // The backend caps the per-tick payload at 100 hits; total_new_hits
      // > new_hit_count means the user has more leftovers coming next
      // tick. Show "(of N)" so they know.
      const out = formatVerb(
        entry("saved_search.alert", {
          saved_search_name: "burst",
          new_hit_count: 100,
          total_new_hits: 105,
        }),
      );
      expect(out).toBe('100 new matches (of 105) for "burst"');
    });

    it("falls back to default name when payload missing", () => {
      const out = formatVerb(entry("saved_search.alert", {}));
      expect(out).toBe('0 new matches for "saved search"');
    });
  });

  describe("ontology.operation.approval_requested", () => {
    it("labels branch approval requests explicitly", () => {
      expect(
        formatVerb(
          entry("ontology.operation.approval_requested", {
            operation: "send_approved_campaign_email",
            project_branch_id: "branch-1",
          }),
        ),
      ).toBe(
        '[Branch approval] requested approval for an operation ("send_approved_campaign_email")',
      );
    });

    it("labels grouped branch approval gates with the approval count", () => {
      expect(
        formatVerb(
          entry("ontology.operation.approval_requested", {
            approval_count: 343,
            project_branch_id: "branch-1",
          }),
        ),
      ).toBe("[Branch approval] 343 operations need approval");
    });
  });

  it("labels agent input requests and answers with the card title", () => {
    expect(
      formatVerb(entry("agent.input_requested", { title: "Connect Gmail" })),
    ).toBe('needs your input: "Connect Gmail"');
    expect(formatVerb(entry("agent.input_requested", {}))).toBe(
      "needs your input",
    );
    expect(
      formatVerb(entry("agent.input_answered", { title: "Connect Gmail" })),
    ).toBe('answered "Connect Gmail"');
  });

  it("project.created uses payload.name", () => {
    expect(formatVerb(entry("project.created", { name: "Lab Notes" }))).toBe(
      "created the project (Lab Notes)",
    );
  });

  it("asset.tag.added pulls label + asset_kind", () => {
    expect(
      formatVerb(entry("asset.tag.added", { label: "pii" }, "document")),
    ).toBe('tagged document "pii"');
  });
});

describe("relativeTime", () => {
  it("localizes relative activity timestamps", async () => {
    const { relativeTime } = await import("../src/modules/activity/verbs");
    setSourceTextTranslator((descriptor, values) =>
      translateMessage(
        russianCatalog,
        {},
        descriptor.id,
        descriptor.defaultMessage,
        values ?? descriptor.values,
        "ru",
      ),
    );
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-08-25T12:00:00Z"));

    expect(relativeTime("2026-08-25T11:55:00Z")).toBe("5 мин назад");
  });
});
