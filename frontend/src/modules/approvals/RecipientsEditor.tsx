import { Plus, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  addRecipient,
  parseRecipients,
  removeRecipientAt,
  serializeRecipients,
  updateRecipientAt,
  type Recipient,
} from "@/modules/approvals/operationReview";
import { useI18n } from "@/lib/i18n";

/** Structured editor for a draft's `recipients` list: one row per parish
 * contact (name / email / role) with add + remove, so the operator edits who
 * the single governed email is addressed to before approving. Fully controlled
 * off the same JSON text the review card diffs and submits - no local state, so
 * the parent stays the single source of truth. */
export function RecipientsEditor({
  id,
  value,
  disabled,
  onChange,
}: {
  id: string;
  value: string;
  disabled: boolean;
  onChange: (text: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const rows = parseRecipients(value);
  const emit = (next: Recipient[]) => onChange(serializeRecipients(next));

  return (
    <div className="space-y-2" data-slot="recipients-editor" id={id}>
      {rows.length === 0 ? (
        <p className="text-caption text-muted-foreground">
          {i18nT(
            "No recipients yet. Add each parish contact this email should reach.",
          )}
        </p>
      ) : null}
      {rows.map((row, index) => (
        <div
          key={index}
          className="flex flex-wrap items-center gap-1.5"
          data-slot="recipient-row"
        >
          <Input
            className="h-8 min-w-28 flex-1"
            aria-label={i18nT("Recipient {value0} name", { value0: index + 1 })}
            placeholder={i18nT("Name")}
            value={row.name}
            disabled={disabled}
            onChange={(event) =>
              emit(updateRecipientAt(rows, index, { name: event.target.value }))
            }
          />
          <Input
            className="h-8 min-w-40 flex-[2]"
            type="email"
            aria-label={i18nT("Recipient {value0} email", {
              value0: index + 1,
            })}
            placeholder={i18nT("name@parish.org")}
            value={row.email}
            disabled={disabled}
            onChange={(event) =>
              emit(
                updateRecipientAt(rows, index, { email: event.target.value }),
              )
            }
          />
          <Input
            className="h-8 min-w-28 flex-1"
            aria-label={i18nT("Recipient {value0} role", { value0: index + 1 })}
            placeholder={i18nT("Role")}
            value={row.role}
            disabled={disabled}
            onChange={(event) =>
              emit(updateRecipientAt(rows, index, { role: event.target.value }))
            }
          />
          <Button
            type="button"
            size="icon"
            variant="ghost"
            className="h-8 w-8 shrink-0"
            aria-label={i18nT("Remove recipient {value0}", {
              value0: index + 1,
            })}
            title={i18nT("Remove recipient")}
            disabled={disabled}
            onClick={() => emit(removeRecipientAt(rows, index))}
          >
            <X className="h-4 w-4" />
          </Button>
        </div>
      ))}
      <Button
        type="button"
        size="sm"
        variant="outline"
        className="h-8"
        disabled={disabled}
        onClick={() => emit(addRecipient(rows))}
      >
        <Plus className="mr-1 h-3.5 w-3.5" />
        {i18nT("Add recipient")}
      </Button>
    </div>
  );
}
