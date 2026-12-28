import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const SRC_ROOT = path.resolve(__dirname, "../..");

function walkTsx(dir: string): string[] {
  const results: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    const stat = statSync(full);
    if (stat.isDirectory()) {
      results.push(...walkTsx(full));
    } else if (
      entry.endsWith(".tsx") &&
      !entry.includes(".test.") &&
      !entry.includes("TestHarness")
    ) {
      results.push(full);
    }
  }
  return results;
}

const TAB_SIGNALS = /<TabStrip\b|role=["']tablist["']|<Tabs\.List\b|<TabsList\b/;
const FIXED_HEIGHT_CLASS = /(?<![-\w])h-\[/;

describe("modal dimensional stability contract", () => {
  it("gives every tabbed DialogContent an explicit fixed height and overflow-hidden", () => {
    const violations: string[] = [];

    for (const file of walkTsx(SRC_ROOT)) {
      const source = readFileSync(file, "utf8");
      if (!source.includes("<DialogContent") || !TAB_SIGNALS.test(source)) {
        continue;
      }
      const tags = source.match(/<DialogContent\b[\s\S]*?>/g) ?? [];
      for (const tag of tags) {
        const hasFixedHeight = FIXED_HEIGHT_CLASS.test(tag);
        const hasOverflowHidden = tag.includes("overflow-hidden");
        if (!hasFixedHeight || !hasOverflowHidden) {
          violations.push(
            `${path.relative(SRC_ROOT, file)}: missing ${[
              !hasFixedHeight && "fixed height (h-[...])",
              !hasOverflowHidden && "overflow-hidden",
            ]
              .filter(Boolean)
              .join(" and ")}`,
          );
        }
      }
    }

    expect(violations).toEqual([]);
  });
});
