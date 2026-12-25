import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";
import { sourceText } from "@/lib/i18n/catalog";
import {
  ADMIN_DASHBOARD_ENTRY,
  ADMIN_NAV_GROUPS,
  ADMIN_UNLISTED_ROUTE_RULES,
} from "@/modules/admin/adminNav";
import type { AdminSurfaceAccess } from "@/modules/admin/adminAccess";
import { PROJECT_NAVIGATION } from "./projectNavigationDestinations";

// The Lodge agents read this file to tell people where things are. It is
// generated from the navigation the app actually renders, so a renamed,
// added, or removed destination fails here until the facts are regenerated:
//   UPDATE_PLATFORM_GUIDE_FACTS=1 npx vitest run src/components/layout/platformGuideFacts.test.ts
const FACTS_PATH = resolve(
  __dirname,
  "../../../../backend/core/agent/platform_guide/ui_facts.json",
);

function access(surface: AdminSurfaceAccess) {
  return {
    access: surface.access,
    ...(surface.requiredEntitlement
      ? { required_entitlement: surface.requiredEntitlement }
      : {}),
  };
}

function currentFacts() {
  return {
    generated_by: "frontend/src/components/layout/platformGuideFacts.test.ts",
    project_navigation: PROJECT_NAVIGATION.map((item) => ({
      label: sourceText(item.label),
      path: item.path,
      capability: "capability" in item ? item.capability : null,
      opens_studio: "opensStudio" in item && item.opensStudio === true,
    })),
    admin_navigation: [
      {
        group: "Admin",
        label: sourceText(ADMIN_DASHBOARD_ENTRY.label),
        description: sourceText(ADMIN_DASHBOARD_ENTRY.description),
        path: ADMIN_DASHBOARD_ENTRY.path,
        ...access(ADMIN_DASHBOARD_ENTRY),
      },
      ...ADMIN_NAV_GROUPS.flatMap((group) =>
        group.entries.map((entry) => ({
          group: sourceText(group.title),
          label: sourceText(entry.label),
          description: sourceText(entry.description),
          path: entry.path,
          ...access(entry),
        })),
      ),
    ],
    admin_unlisted_routes: ADMIN_UNLISTED_ROUTE_RULES.map((rule) => ({
      path: rule.path,
      ...access(rule),
    })),
  };
}

it("pins the agents' navigation facts to the navigation Lodge renders", () => {
  const expected = `${JSON.stringify(currentFacts(), null, 2)}\n`;
  if (process.env.UPDATE_PLATFORM_GUIDE_FACTS === "1") {
    writeFileSync(FACTS_PATH, expected);
  }
  expect(readFileSync(FACTS_PATH, "utf8")).toBe(expected);
});
