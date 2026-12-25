import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { NotificationEventFilters } from "./NotificationEventFilters";
import {
  updateSubscription,
  type NotificationEventType,
  type NotificationSubscription,
} from "./subscriptionsApi";

export function NotificationSubscriptionEditor({
  subscription,
  projectName,
  targetUserId,
  events,
  onSaved,
  onClose,
}: {
  subscription: NotificationSubscription;
  projectName: string;
  targetUserId?: string | null;
  events: NotificationEventType[];
  onSaved: (updated: NotificationSubscription) => void;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [patterns, setPatterns] = useState(subscription.verb_patterns);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const updated = await updateSubscription(
        subscription.id,
        { verb_patterns: patterns },
        targetUserId,
      );
      onSaved(updated);
      toast.success(i18nT("Notification activity saved"));
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : i18nT("Update failed"));
    } finally {
      setSaving(false);
    }
  };
  return (
    <section
      className="space-y-3 border-t border-border bg-muted/20 p-3"
      aria-label={i18nT("Edit subscription")}
    >
      <h3 className="font-medium">{projectName}</h3>
      <NotificationEventFilters
        value={patterns}
        onChange={setPatterns}
        events={events}
        disabled={saving}
      />
      {error && (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      )}
      <div className="flex justify-end gap-2">
        <Button variant="outline" disabled={saving} onClick={onClose}>
          {i18nT("Cancel")}
        </Button>
        <Button disabled={saving} onClick={save}>
          {saving ? i18nT("Saving…") : i18nT("Save subscription")}
        </Button>
      </div>
    </section>
  );
}
