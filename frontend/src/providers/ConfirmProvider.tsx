import {
  createContext,
  lazy,
  Suspense,
  useCallback,
  useContext,
  useRef,
  useState,
} from "react";
import type { LocalizedText } from "@/lib/i18n";
import { defineSourceText } from "@/lib/i18n";

export interface ConfirmPreparation {
  initialDescription: LocalizedText;
  errorDescription: LocalizedText;
  run: (
    update: (description: LocalizedText) => void,
    signal: AbortSignal,
  ) => Promise<LocalizedText>;
}

export interface ConfirmOptions {
  title: LocalizedText;
  description?: LocalizedText;
  /**
   * Optional asynchronous work that must finish before confirmation is safe.
   * The dialog opens immediately with its preparation message and keeps the
   * confirm action disabled while this resolves. Progress updates replace the
   * visible description without closing the dialog.
   */
  preparation?: ConfirmPreparation;
  confirmLabel?: LocalizedText;
  cancelLabel?: LocalizedText;
  variant?: "default" | "destructive";
  /**
   * GitHub-style "type the exact name to confirm" guard for
   * irreversible actions. When set to a non-empty string, an input
   * is rendered and the confirm button stays disabled until the
   * user types this value verbatim (after trim on both sides).
   * Pass the noun being deleted — project name, tenant name — so
   * the typed string is meaningful, not a magic phrase. An empty
   * or undefined value disables the gate.
   */
  requireText?: string;
}

type ConfirmFn = (options: ConfirmOptions) => Promise<boolean>;

const ConfirmContext = createContext<ConfirmFn | null>(null);
const LazyConfirmDialogBody = lazy(() =>
  import("@/providers/ConfirmDialogBody").then((module) => ({
    default: module.ConfirmDialogBody,
  })),
);

export function ConfirmProvider({ children }: { children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const [options, setOptions] = useState<ConfirmOptions | null>(null);
  // Increments on every open so ``ConfirmDialogBody`` gets a fresh
  // ``key`` per prompt. Without this, React would keep the body
  // mounted across close/open cycles and the previous prompt's
  // ``typed`` text would leak into the next one.
  const [nonce, setNonce] = useState(0);
  const resolveRef = useRef<((value: boolean) => void) | null>(null);

  const confirm = useCallback<ConfirmFn>((opts) => {
    if (resolveRef.current) {
      resolveRef.current(false);
    }
    setOptions(opts);
    setNonce((n) => n + 1);
    setOpen(true);
    return new Promise<boolean>((resolve) => {
      resolveRef.current = resolve;
    });
  }, []);

  const handleResult = useCallback((value: boolean) => {
    setOpen(false);
    resolveRef.current?.(value);
    resolveRef.current = null;
  }, []);

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      {open && options ? (
        <Suspense fallback={null}>
          <LazyConfirmDialogBody
            key={nonce}
            options={options}
            onResult={handleResult}
          />
        </Suspense>
      ) : null}
    </ConfirmContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useConfirm(): ConfirmFn {
  const ctx = useContext(ConfirmContext);
  if (!ctx)
    throw new Error(
      defineSourceText("useConfirm must be used within ConfirmProvider"),
    );
  return ctx;
}
