import { useCallback, useEffect, useRef } from "react";

/**
 * Never lose typed text: mirror a draft value into sessionStorage under a
 * stable key, restore it once the editor is ready (after any async load
 * that would otherwise clobber the restore), and clear it on successful
 * save. Survives panel closes, node switches, and reloads in the session.
 */
export function useSessionDraft(
  key: string,
  value: string,
  restore: (stored: string) => void,
  ready = true,
  sourceValue?: string,
  shouldPersist = true,
) {
  const legacyStorageKey = `lodge-draft:${key}`;
  const storageKey = `lodge-draft:v2:${key}`;
  const source = sourceValue ?? "";
  const restoredFor = useRef<string | null>(null);
  const restoredThisPass = useRef(false);
  useEffect(() => {
    if (!ready || restoredFor.current === storageKey) return;
    restoredFor.current = storageKey;
    restoredThisPass.current = false;
    try {
      const stored = window.sessionStorage.getItem(storageKey);
      if (!stored) return;
      const draft = parseDraft(stored);
      if (draft.base === source && draft.value !== value) {
        restoredThisPass.current = true;
        restore(draft.value);
      } else if (draft.base !== source) {
        window.sessionStorage.removeItem(storageKey);
      }
    } catch {
      // storage unavailable - typing still works, just unprotected
    }
    try {
      window.sessionStorage.removeItem(legacyStorageKey);
    } catch {
      // ignore legacy cleanup failures
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per key when ready
  }, [legacyStorageKey, storageKey, ready, source]);
  useEffect(() => {
    if (!ready) return;
    try {
      if (restoredThisPass.current) {
        restoredThisPass.current = false;
        return;
      }
      if (value && value !== source && shouldPersist) {
        window.sessionStorage.setItem(
          storageKey,
          JSON.stringify({ base: source, value }),
        );
      } else {
        window.sessionStorage.removeItem(storageKey);
      }
    } catch {
      // ignore quota errors
    }
  }, [storageKey, value, ready, source, shouldPersist]);
  return useCallback(() => {
    try {
      window.sessionStorage.removeItem(storageKey);
    } catch {
      // ignore
    }
  }, [storageKey]);
}

function parseDraft(raw: string): { base: string; value: string } {
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (
      parsed &&
      typeof parsed === "object" &&
      "base" in parsed &&
      "value" in parsed &&
      typeof parsed.base === "string" &&
      typeof parsed.value === "string"
    ) {
      return { base: parsed.base, value: parsed.value };
    }
  } catch {
    // Legacy draft value from before source tracking.
  }
  return { base: "", value: raw };
}
