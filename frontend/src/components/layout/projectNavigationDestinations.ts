import {
  IconApps,
  IconBooks,
  IconBuildingStore,
  IconChecklist,
  IconGitBranch,
  IconPlug,
  IconTopologyStar3,
  IconUsers,
} from "@tabler/icons-react";
import { defineText } from "@/lib/i18n";

// Also the agents' navigation map: platformGuideFacts.test.ts pins it to
// backend/core/agent/platform_guide/ui_facts.json.
export const PROJECT_NAVIGATION = [
  { label: defineText("Library"), path: "workspace", Icon: IconBooks },
  {
    label: defineText("App store"),
    path: "store",
    Icon: IconBuildingStore,
    // Installing an app needs app.write; the store is for installers.
    capability: "app.write",
  },
  {
    label: defineText("Data Map"),
    path: "studio",
    Icon: IconTopologyStar3,
    capability: "agent.use",
    // Opens Ontology Studio in place instead of navigating to a project page.
    opensStudio: true,
  },
  {
    label: defineText("Connections"),
    path: "connections",
    Icon: IconPlug,
    capability: "connector.read",
  },
  {
    label: defineText("Branches"),
    path: "branches",
    Icon: IconGitBranch,
    capability: "branch.read",
  },
  {
    label: defineText("Members"),
    path: "members",
    Icon: IconUsers,
    capability: "project.member.manage",
  },
  {
    label: defineText("Apps & API access"),
    path: "app-access",
    Icon: IconApps,
    capability: "app.write",
  },
  {
    label: defineText("Setup"),
    path: "setup",
    Icon: IconChecklist,
    capability: "agent.use",
  },
];
