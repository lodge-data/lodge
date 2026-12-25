import { useEffect } from "react";
import { toast } from "sonner";
import { subscribeToasts } from "@/lib/toastBus";

export function SonnerToastBridge() {
  useEffect(
    () =>
      subscribeToasts((event) => {
        if (event.kind === "error") toast.error(event.message);
        else if (event.kind === "success") toast.success(event.message);
        else if (event.kind === "warning") toast.warning(event.message);
        else toast.message(event.message);
      }),
    [],
  );
  return null;
}
