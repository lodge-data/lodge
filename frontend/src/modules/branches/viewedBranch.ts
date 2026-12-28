import { getViewAs } from "@/api/viewAs";

const STORAGE_PREFIX = "lodge.projectBranch.";
const VIEWED_KEY = "lodge.viewAsBranch";

const storageKey = (projectId: string) => `${STORAGE_PREFIX}${projectId}`;

/** Whether this tab views ``projectId`` as someone else. */
export function isViewedProject(projectId: string | null): boolean {
  return Boolean(projectId) && getViewAs()?.projectId === projectId;
}

/** The branch chosen for this tab's view-as session, or undefined before one is. */
function viewedChoice(projectId: string): string | null | undefined {
  try {
    const raw = window.sessionStorage.getItem(VIEWED_KEY);
    const saved = raw ? (JSON.parse(raw) as Record<string, unknown>) : null;
    return saved?.projectId === projectId
      ? typeof saved.branchId === "string"
        ? saved.branchId
        : null
      : undefined;
  } catch {
    return undefined;
  }
}

/** The project's selected branch, or null for Main.
 *
 * A tab viewing as someone starts on the branch the administrator works on and
 * then keeps its own choice, so looking around never moves their other tabs. */
export function rememberedBranch(projectId: string): string | null {
  const viewed = isViewedProject(projectId)
    ? viewedChoice(projectId)
    : undefined;
  return viewed === undefined
    ? localStorage.getItem(storageKey(projectId))
    : viewed;
}

export function rememberBranch(
  projectId: string,
  branchId: string | null,
): void {
  if (isViewedProject(projectId)) {
    try {
      window.sessionStorage.setItem(
        VIEWED_KEY,
        JSON.stringify({ projectId, branchId }),
      );
    } catch {
      // Without storage the choice lasts until the page reloads.
    }
    return;
  }
  if (branchId) localStorage.setItem(storageKey(projectId), branchId);
  else localStorage.removeItem(storageKey(projectId));
}
