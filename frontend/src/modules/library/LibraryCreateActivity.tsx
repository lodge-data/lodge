import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { toast } from "sonner";
import { apiContextScope } from "@/api/readScope";
import { LibraryCreateTray } from "./LibraryCreateTray";
import {
  CreateContext,
  type CreateActivity,
  type OpenCreated,
  type StartCreate,
} from "./createActivity";

/** Lives above workspace routes so changing panes never loses an in-flight create. */
export function LibraryCreateActivity({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<CreateActivity[]>([]);
  const [toastId] = useState(() => `library-create-${crypto.randomUUID()}`);
  const alive = useRef(true);
  const interactions = useRef(0);
  useEffect(() => {
    alive.current = true;
    const interacted = () => {
      interactions.current += 1;
    };
    window.addEventListener("pointerdown", interacted, true);
    window.addEventListener("keydown", interacted, true);
    window.addEventListener("wheel", interacted, { capture: true, passive: true });
    return () => {
      alive.current = false;
      window.removeEventListener("pointerdown", interacted, true);
      window.removeEventListener("keydown", interacted, true);
      window.removeEventListener("wheel", interacted, true);
      toast.dismiss(toastId);
    };
  }, [toastId]);

  const start = useCallback<StartCreate>((name, run) => {
    const id = crypto.randomUUID();
    const origin = window.location.href;
    const context = apiContextScope();
    const interaction = interactions.current;
    const update = (change: Partial<CreateActivity>) => {
      if (alive.current)
        setItems((rows) =>
          rows.map((row) => (row.id === id ? { ...row, ...change } : row)),
        );
    };
    setItems((rows) => [...rows, { id, name, state: "creating" }]);
    void (async () => {
      let open: OpenCreated | void;
      try {
        open = await run();
      } catch (error) {
        update({
          state: "failed",
          error: error instanceof Error ? error.message : String(error),
        });
        return;
      }
      if (!alive.current) return;
      const openSaved = open
        ? async () => {
            try {
              await open();
              update({ error: undefined });
            } catch (error) {
              // The item is already saved. Opening can be retried without creating it again.
              update({
                error: error instanceof Error ? error.message : String(error),
              });
            }
          }
        : undefined;
      update({ state: "created", open: openSaved });
      // Keep the usual immediate-open workflow, but never pull someone away
      // from another page or a different request identity after a slow create.
      if (
        openSaved &&
        window.location.href === origin &&
        apiContextScope() === context &&
        interactions.current === interaction
      ) {
        await openSaved();
      }
    })();
  }, []);

  useEffect(() => {
    if (!items.length) {
      toast.dismiss(toastId);
      return;
    }
    toast.custom(
      () => (
        <LibraryCreateTray
          items={items}
          onDismiss={() =>
            setItems((rows) => rows.filter((row) => row.state === "creating"))
          }
        />
      ),
      {
        id: toastId,
        duration: Infinity,
        dismissible: false,
        position: "bottom-right",
        unstyled: true,
      },
    );
  }, [items, toastId]);

  return (
    <CreateContext.Provider value={start}>{children}</CreateContext.Provider>
  );
}
