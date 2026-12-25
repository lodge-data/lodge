import { defineText, type LocalizedText } from "@/lib/i18n";

export type PrimaryTab =
  | "changes"
  | "verify"
  | "rules"
  | "people"
  | "governance";

export type VerifyMode = "live" | "check" | "view-as" | "persona-checks";
export type RulesMode = "rules" | "dimensions" | "benchmarks";
export type GovernanceMode = "roles" | "markings";

export interface AccessPermissions {
  read: boolean;
  check: boolean;
  roles: boolean;
  markings: boolean;
}

export interface LinkedAccessView {
  tab: PrimaryTab;
  verifyMode?: VerifyMode;
  rulesMode?: RulesMode;
  governanceMode?: GovernanceMode;
}

type Translate = (text: LocalizedText) => string;

const BLURBS: Record<string, LocalizedText> = {
  changes: defineText(
    "Review pending access changes, inspect applied history, or revert a change.",
  ),
  "verify:live": defineText(
    "Who can open what right now, read from what the database enforces.",
  ),
  "verify:check": defineText(
    "Pick a person and a record to see whether they can open it and which rule decided.",
  ),
  "verify:view-as": defineText(
    "See the project exactly as someone else would, read only, and compare what each saved persona can open.",
  ),
  "verify:persona-checks": defineText(
    "Each saved persona held to what it must open and to what was accepted, checked whenever access changes.",
  ),
  "rules:rules": defineText(
    "Which records carry which keys, and which people hold them. Every change previews who and what it affects.",
  ),
  "rules:dimensions": defineText(
    "The ways your data is divided, like department or site, and the sensitivity labels it can carry.",
  ),
  "rules:benchmarks": defineText(
    "Approved totals and averages people can compare against without seeing the records behind them.",
  ),
  people: defineText(
    "Everything a person can reach, and the rule that gave them each part of it.",
  ),
  "governance:roles": defineText(
    "What each role is allowed to do across the tenant.",
  ),
  "governance:markings": defineText(
    "Sensitivity labels, who is cleared for them, and who can grant clearance.",
  ),
};

/**
 * Resolve any current or legacy `?tab=` query param into the consolidated
 * primary tab and sub-mode so existing alerts and bookmarks keep working.
 */
export function resolveLinkedAccessView(
  linkedTab: string | null,
): LinkedAccessView {
  switch (linkedTab) {
    case "changes":
    case "who-sees-what":
      return { tab: "changes" };
    case "verify":
    case "live":
      return { tab: "verify", verifyMode: "live" };
    case "check":
      return { tab: "verify", verifyMode: "check" };
    case "view-as":
      return { tab: "verify", verifyMode: "view-as" };
    case "persona-checks":
      return { tab: "verify", verifyMode: "persona-checks" };
    case "rules":
      return { tab: "rules", rulesMode: "rules" };
    case "dimensions":
      return { tab: "rules", rulesMode: "dimensions" };
    case "benchmarks":
      return { tab: "rules", rulesMode: "benchmarks" };
    case "people":
      return { tab: "people" };
    case "governance":
    case "roles":
      return { tab: "governance", governanceMode: "roles" };
    case "markings":
      return { tab: "governance", governanceMode: "markings" };
    default:
      return { tab: "changes" };
  }
}

export function getPrimaryTabs(
  perms: AccessPermissions,
  t: Translate,
): [PrimaryTab, string][] {
  const governanceLabel =
    perms.roles && perms.markings
      ? t(defineText("Roles & Markings"))
      : perms.roles
        ? t(defineText("Roles"))
        : t(defineText("Markings"));

  return [
    ...(perms.read || perms.check
      ? ([
          ["changes", t(defineText("Changes"))],
          ["verify", t(defineText("Verify"))],
        ] as [PrimaryTab, string][])
      : []),
    ...(perms.read
      ? ([
          ["rules", t(defineText("Rules"))],
          ["people", t(defineText("People"))],
        ] as [PrimaryTab, string][])
      : []),
    ...(perms.roles || perms.markings
      ? ([["governance", governanceLabel]] as [PrimaryTab, string][])
      : []),
  ];
}

export function getVerifyModes(
  perms: AccessPermissions,
  t: Translate,
): [VerifyMode, string][] {
  return [
    ...(perms.check
      ? ([
          ["live", t(defineText("Live summary"))],
          ["check", t(defineText("Check a record"))],
        ] as [VerifyMode, string][])
      : []),
    ...(perms.read
      ? ([["view-as", t(defineText("View as"))]] as [VerifyMode, string][])
      : []),
    ...(perms.check
      ? ([["persona-checks", t(defineText("Persona checks"))]] as [
          VerifyMode,
          string,
        ][])
      : []),
  ];
}

export function getRulesModes(
  perms: AccessPermissions,
  t: Translate,
): [RulesMode, string][] {
  if (!perms.read) return [];
  return [
    ["rules", t(defineText("Rules"))],
    ["dimensions", t(defineText("Dimensions"))],
    ["benchmarks", t(defineText("Benchmarks"))],
  ];
}

export function getGovernanceModes(
  perms: AccessPermissions,
  t: Translate,
): [GovernanceMode, string][] {
  return [
    ...(perms.roles
      ? ([["roles", t(defineText("Roles"))]] as [GovernanceMode, string][])
      : []),
    ...(perms.markings
      ? ([["markings", t(defineText("Markings"))]] as [
          GovernanceMode,
          string,
        ][])
      : []),
  ];
}

export function getAccessControlBlurb(
  tab: PrimaryTab,
  modes: {
    verifyMode: VerifyMode;
    rulesMode: RulesMode;
    governanceMode: GovernanceMode;
  },
): LocalizedText | undefined {
  if (tab === "verify") return BLURBS[`verify:${modes.verifyMode}`];
  if (tab === "rules") return BLURBS[`rules:${modes.rulesMode}`];
  if (tab === "governance") return BLURBS[`governance:${modes.governanceMode}`];
  return BLURBS[tab];
}
