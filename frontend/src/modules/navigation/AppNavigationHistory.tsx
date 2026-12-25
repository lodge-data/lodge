/* eslint-disable react-refresh/only-export-components */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { ShellArrowLeftIcon } from "@/components/layout/ShellIcons";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { cn } from "@/lib/utils";
import { defineSourceText } from "@/lib/i18n";

const STORAGE_KEY = "lodge.appNavigationHistory.v1";
const MAX_ENTRIES = 30;

export interface AppNavigationEntry {
  fullPath: string;
  label: string;
}

interface AppNavigationHistoryContextValue {
  entries: AppNavigationEntry[];
  currentEntry: AppNavigationEntry | null;
  previousEntry: AppNavigationEntry | null;
  goBack: (fallbackPath: string) => void;
  goToEntry: (entry: AppNavigationEntry) => void;
  setCurrentLabel: (label: string) => void;
}

const AppNavigationHistoryContext =
  createContext<AppNavigationHistoryContextValue | null>(null);

export function AppNavigationHistoryProvider({
  children,
  storageKey = STORAGE_KEY,
}: {
  children: ReactNode;
  storageKey?: string | null;
}) {
  const location = useLocation();
  const navigate = useNavigate();
  const skipNextLocationRef = useRef(false);
  const [entries, setEntries] = useState<AppNavigationEntry[]>(() =>
    storageKey ? readStoredEntries(storageKey) : [],
  );

  const currentFullPath = `${location.pathname}${location.search}${location.hash}`;

  useEffect(() => {
    if (skipNextLocationRef.current) {
      skipNextLocationRef.current = false;
      return;
    }
    // Navigation history is derived from the router's external location state.
    // Keep the update centralized here so individual pages only set labels.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setEntries((current) => {
      const last = current[current.length - 1];
      if (last?.fullPath === currentFullPath) return current;

      const existingIndex = current.findIndex(
        (entry) => entry.fullPath === currentFullPath,
      );
      if (existingIndex >= 0) {
        return current.slice(0, existingIndex + 1);
      }

      return [
        ...current,
        {
          fullPath: currentFullPath,
          label: deriveNavigationLabel(location.pathname),
        },
      ].slice(-MAX_ENTRIES);
    });
  }, [currentFullPath, location.pathname]);

  useEffect(() => {
    if (storageKey) sessionStorage.setItem(storageKey, JSON.stringify(entries));
  }, [entries, storageKey]);

  const setCurrentLabel = useCallback(
    (label: string) => {
      const trimmed = label.trim();
      if (!trimmed) return;
      setEntries((current) => {
        const index = current.findIndex(
          (entry) => entry.fullPath === currentFullPath,
        );
        if (index < 0 || current[index].label === trimmed) return current;
        const next = [...current];
        next[index] = { ...next[index], label: trimmed };
        return next;
      });
    },
    [currentFullPath],
  );

  const goToEntry = useCallback(
    (entry: AppNavigationEntry) => {
      const index = entries.findIndex(
        (item) => item.fullPath === entry.fullPath,
      );
      const nextEntries = index >= 0 ? entries.slice(0, index + 1) : [entry];
      setEntries(nextEntries);
      skipNextLocationRef.current = true;
      navigate(entry.fullPath);
    },
    [entries, navigate],
  );

  const goBack = useCallback(
    (fallbackPath: string) => {
      const currentIndex = entries.findIndex(
        (entry) => entry.fullPath === currentFullPath,
      );
      const previous =
        currentIndex > 0
          ? entries[currentIndex - 1]
          : entries.length > 1
            ? entries[entries.length - 2]
            : null;
      if (!previous) {
        navigate(fallbackPath);
        return;
      }
      const nextEntries = entries.slice(0, entries.indexOf(previous) + 1);
      setEntries(nextEntries);
      skipNextLocationRef.current = true;
      navigate(previous.fullPath);
    },
    [currentFullPath, entries, navigate],
  );

  const value = useMemo<AppNavigationHistoryContextValue>(() => {
    const currentEntry =
      entries.find((entry) => entry.fullPath === currentFullPath) ?? null;
    const currentIndex = currentEntry ? entries.indexOf(currentEntry) : -1;
    return {
      entries,
      currentEntry,
      previousEntry: currentIndex > 0 ? entries[currentIndex - 1] : null,
      goBack,
      goToEntry,
      setCurrentLabel,
    };
  }, [currentFullPath, entries, goBack, goToEntry, setCurrentLabel]);

  return (
    <AppNavigationHistoryContext.Provider value={value}>
      {children}
    </AppNavigationHistoryContext.Provider>
  );
}

export function useAppNavigationHistory() {
  const context = useContext(AppNavigationHistoryContext);
  if (!context) {
    throw new Error(
      defineSourceText("useAppNavigationHistory must be used inside AppNavigationHistoryProvider"),
    );
  }
  return context;
}

export function AppHistoryBackButton({
  fallbackPath,
  className,
  iconOnly = false,
}: {
  fallbackPath: string;
  className?: string;
  iconOnly?: boolean;
}) {
  const { previousEntry, goBack } = useAppNavigationHistory();
  const label = previousEntry ? previousEntry.label : defineSourceText("Workspace");
  const ariaLabel = defineSourceText("Back to {value0}", { value0: label });
  const button = (
    <button
      type="button"
      onClick={() => goBack(fallbackPath)}
      className={cn(
        "group text-muted-foreground hover:text-foreground inline-flex items-center gap-1 text-label font-medium",
        className,
      )}
      aria-label={ariaLabel}
    >
      <ShellArrowLeftIcon className="h-3.5 w-3.5" />
      {iconOnly ? <span className="sr-only">{ariaLabel}</span> : ariaLabel}
    </button>
  );
  return iconOnly ? (
    <ShellTooltip label={ariaLabel}>
      {button}
    </ShellTooltip>
  ) : (
    button
  );
}

function readStoredEntries(storageKey: string): AppNavigationEntry[] {
  try {
    const raw = sessionStorage.getItem(storageKey);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter(
        (entry): entry is AppNavigationEntry =>
          typeof entry?.fullPath === "string" &&
          typeof entry?.label === "string",
      )
      .slice(-MAX_ENTRIES);
  } catch {
    return [];
  }
}

function deriveNavigationLabel(pathname: string): string {
  if (pathname === "/research" || pathname.endsWith("/research"))
    return defineSourceText("Research");
  if (pathname === "/artifacts" || pathname.endsWith("/workspace"))
    return defineSourceText("Workspace");
  if (pathname.endsWith("/members")) return defineSourceText("Members");
  if (/\/projects\/[^/]+\/app-access$/.test(pathname)) return defineSourceText("Apps & API access");
  if (pathname.includes("/documents/")) return defineSourceText("Document");
  if (pathname.includes("/document-workspaces/")) return defineSourceText("Document Workspace");
  if (pathname.includes("/entities/")) return defineSourceText("Entity");
  if (pathname.includes("/tables/")) return defineSourceText("Data Table");
  if (pathname.includes("/transforms/")) return defineSourceText("Transform");
  if (pathname.includes("/network/workspaces/")) return defineSourceText("Network Workspace");
  if (pathname.includes("/publications/")) return defineSourceText("Publication");
  if (pathname.includes("/spreadsheet/")) return defineSourceText("Spreadsheet");
  if (pathname.includes("/ontology-studio/")) return defineSourceText("Data Map");
  if (pathname.includes("/workspaces/")) return defineSourceText("Workspace");
  return defineSourceText("Page");
}
