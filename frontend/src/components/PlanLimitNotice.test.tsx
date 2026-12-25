import type { ReactElement } from "react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({
    t: (text: string, values?: Record<string, unknown>) =>
      text.replace(/\{(\w+)\}/g, (_, key: string) => String(values?.[key])),
  }),
}));

import {
  atPlanLimit,
  OpenBillingLink,
  PlanLimitNotice,
  type OwnPlanLimits,
} from "./PlanLimitNotice";

type Props = { children?: unknown };

function elements(node: unknown): ReactElement<Props>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (!node || typeof node !== "object" || !("props" in node)) return [];
  const element = node as ReactElement<Props>;
  return [element, ...elements(element.props.children)];
}

function text(node: unknown): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(text).join(" ");
  if (node && typeof node === "object" && "props" in node)
    return text((node as ReactElement<Props>).props.children);
  return "";
}

const STARTER: OwnPlanLimits = {
  plan: "starter",
  billing_state: "active",
  self_serve: true,
  users: { used: 5, limit: 5 },
  projects: { used: 2, limit: 3 },
  concurrent_jobs: { used: 0, limit: 2 },
};

describe("atPlanLimit", () => {
  it("is true only for a self-serve organization at or over a limit", () => {
    expect(atPlanLimit(STARTER, "users")).toBe(true);
    expect(atPlanLimit(STARTER, "projects")).toBe(false);
    expect(
      atPlanLimit({ ...STARTER, users: { used: 8, limit: 5 } }, "users"),
    ).toBe(true);
    expect(atPlanLimit({ ...STARTER, self_serve: false }, "users")).toBe(false);
    expect(
      atPlanLimit(
        { ...STARTER, projects: { used: 9, limit: null } },
        "projects",
      ),
    ).toBe(false);
    expect(atPlanLimit(null, "users")).toBe(false);
  });
});

describe("PlanLimitNotice", () => {
  it("shows the usage under the limit without an upgrade link", () => {
    const root = PlanLimitNotice({ limits: STARTER, resource: "projects" });
    expect(text(root)).toContain("2 of 3 projects on the Starter plan.");
    expect(elements(root).some((item) => item.type === OpenBillingLink)).toBe(
      false,
    );
  });

  it("names the limit and links to billing at the limit", () => {
    const root = PlanLimitNotice({ limits: STARTER, resource: "users" });
    expect(text(root)).toContain("5 of 5 users on the Starter plan.");
    expect(text(root)).toContain("every user its plan includes");
    expect(elements(root).some((item) => item.type === OpenBillingLink)).toBe(
      true,
    );
  });

  it("names the Growth plan as a plan", () => {
    const root = PlanLimitNotice({
      limits: { ...STARTER, plan: "growth" },
      resource: "projects",
    });
    expect(text(root)).toContain("on the Growth plan.");
    expect(text(root).toLowerCase()).not.toContain("trial");
  });

  it("names the Growth trial and asks to choose a plan at its limit", () => {
    const TRIAL: OwnPlanLimits = {
      ...STARTER,
      plan: "growth",
      billing_state: "trialing",
      users: { used: 10, limit: 10 },
      projects: { used: 4, limit: 20 },
    };
    const under = PlanLimitNotice({ limits: TRIAL, resource: "projects" });
    expect(text(under)).toContain("4 of 20 projects on the Growth trial.");
    expect(elements(under).some((item) => item.type === OpenBillingLink)).toBe(
      false,
    );

    const full = PlanLimitNotice({ limits: TRIAL, resource: "users" });
    expect(text(full)).toContain("10 of 10 users on the Growth trial.");
    expect(text(full)).toContain(
      "This organization has every user the Growth trial includes. An administrator can choose a plan to add more.",
    );
    expect(elements(full).some((item) => item.type === OpenBillingLink)).toBe(
      true,
    );
  });

  it("stays silent on the Free plan until the limit is reached", () => {
    const FREE: OwnPlanLimits = {
      ...STARTER,
      plan: "free",
      users: { used: 1, limit: 3 },
      projects: { used: 2, limit: 2 },
    };
    expect(PlanLimitNotice({ limits: FREE, resource: "users" })).toBeNull();

    const root = PlanLimitNotice({ limits: FREE, resource: "projects" });
    expect(text(root)).toContain("2 of 2 projects on the Free plan.");
    expect(text(root)).toContain(
      "This free workspace has every project the Free plan includes. An administrator can upgrade to add more.",
    );
    expect(text(root).toLowerCase()).not.toContain("trial");
    expect(elements(root).some((item) => item.type === OpenBillingLink)).toBe(
      true,
    );
  });

  it("renders nothing for enterprise or an unlimited resource", () => {
    expect(
      PlanLimitNotice({
        limits: { ...STARTER, self_serve: false },
        resource: "users",
      }),
    ).toBeNull();
    expect(
      PlanLimitNotice({
        limits: { ...STARTER, projects: { used: 4, limit: null } },
        resource: "projects",
      }),
    ).toBeNull();
    expect(PlanLimitNotice({ limits: null, resource: "users" })).toBeNull();
  });
});
