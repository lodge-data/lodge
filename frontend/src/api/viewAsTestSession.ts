import { setViewAs, type ViewAsState } from "./viewAs";

/** Tests: start viewing as Avery Auditor, with any fields overridden. */
export function viewAsSomeone(overrides: Partial<ViewAsState> = {}): void {
  setViewAs({
    token: "t",
    sessionId: "s",
    projectId: "p",
    tenantId: null,
    label: "Avery Auditor",
    withheld: 0,
    ...overrides,
  });
}
