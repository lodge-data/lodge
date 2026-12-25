import { IconLoader2 } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { defineSourceText } from "@/lib/i18n";

/** Shown while the provider's sign-in window is open, with a real way out. */
export function SignInWaiting({
  provider,
  onStop,
}: {
  provider: string;
  onStop: () => void;
}) {
  return (
    <div role="status" className="space-y-3 rounded-lg border bg-surface-raised p-3 text-body">
      <p className="flex items-center gap-2 font-medium">
        <IconLoader2 className="size-4 animate-spin" />
        {defineSourceText("Waiting for {value0}", { value0: provider })}
      </p>
      <p className="text-muted-foreground">
        {defineSourceText(
          "Finish signing in in the window that opened. Nothing is connected until you approve there.",
        )}
      </p>
      <Button variant="outline" size="sm" className="w-full" onClick={onStop}>
        {defineSourceText("Stop waiting")}
      </Button>
    </div>
  );
}
