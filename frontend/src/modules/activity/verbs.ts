import type { ActivityEntry } from "@/modules/activity/api";
import { defineSourceText, getActiveLocale } from "@/lib/i18n";

function messageValue(
  value: unknown,
  fallback = "",
): string | number | boolean {
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return value;
  }
  if (value == null) return fallback;
  return JSON.stringify(value);
}

/** The action an operation event names: its display name, else its key. */
function operationName(payload: ActivityEntry["payload"]): string {
  for (const key of ["operation_display_name", "operation"]) {
    const value = payload[key];
    if (typeof value === "string" && value) return value;
  }
  return "";
}

/** Shape a single activity entry into a human sentence.
 *
 * The verb strings come from the backend's DomainEvent log (see
 * ``backend/api/*`` — grep ``verb="..."``). Unknown verbs remain available as
 * technical evidence, but are wrapped in a localized activity label instead
 * of appearing as untranslated UI copy.
 */
export function formatVerb(entry: ActivityEntry): string {
  const p = entry.payload;
  switch (entry.verb) {
    case "project.created":
      return defineSourceText("created the project ({value0})", {
        value0: messageValue(p.name, defineSourceText("unnamed")),
      });
    case "project.renamed":
      return defineSourceText(
        'renamed the project from "{value0}" to "{value1}"',
        { value0: messageValue(p.old_name), value1: messageValue(p.new_name) },
      );
    case "project.deleted":
      return defineSourceText("deleted the project ({value0})", {
        value0: messageValue(p.name, defineSourceText("unnamed")),
      });
    case "project.member.added":
      return defineSourceText("added a member (role: {value0})", {
        value0: messageValue(p.role, "?"),
      });
    case "project.member.role_changed":
      return defineSourceText(
        "changed a member's role from {value0} to {value1}",
        {
          value0: messageValue(p.old_role, "?"),
          value1: messageValue(p.new_role, "?"),
        },
      );
    case "project.member.removed":
      return defineSourceText("removed a member (was {value0})", {
        value0: messageValue(p.role, "?"),
      });
    case "project.access_request.created":
      return defineSourceText("requested {value0} access", {
        value0: messageValue(p.requested_role, "?"),
      });
    case "project.access_request.approved":
      return defineSourceText("approved an access request ({value0})", {
        value0: messageValue(p.requested_role, "?"),
      });
    case "project.access_request.denied":
      return defineSourceText(`denied an access request`);
    case "asset.tag.added":
      return defineSourceText('tagged {value0} "{value1}"', {
        value0: entry.asset_kind ?? defineSourceText("asset"),
        value1: messageValue(p.label),
      });
    case "asset.tag.removed":
      return defineSourceText('removed tag "{value0}" from {value1}', {
        value0: messageValue(p.label),
        value1: entry.asset_kind ?? defineSourceText("asset"),
      });
    case "asset.archive":
      return defineSourceText("archived {value0}", {
        value0: entry.asset_kind ?? defineSourceText("asset"),
      });
    case "asset.restore":
      return defineSourceText("restored {value0}", {
        value0: entry.asset_kind ?? defineSourceText("asset"),
      });
    case "asset.renamed": {
      const oldName = p.old_name ?? "";
      const newName = p.new_name ?? "";
      return defineSourceText(
        'renamed {value0} from "{value1}" to "{value2}"',
        {
          value0: entry.asset_kind ?? defineSourceText("asset"),
          value1: messageValue(oldName),
          value2: messageValue(newName),
        },
      );
    }
    case "asset.share.granted":
      return defineSourceText("shared {value0} (role: {value1})", {
        value0: entry.asset_kind ?? defineSourceText("asset"),
        value1: messageValue(p.role, "?"),
      });
    case "asset.share.role_changed":
      return defineSourceText(
        "changed share role on {value0} from {value1} to {value2}",
        {
          value0: entry.asset_kind ?? defineSourceText("asset"),
          value1: messageValue(p.old_role, "?"),
          value2: messageValue(p.role, "?"),
        },
      );
    case "asset.share.revoked":
      return defineSourceText("revoked share on {value0}", {
        value0: entry.asset_kind ?? defineSourceText("asset"),
      });
    case "note.upsert":
      return defineSourceText("updated notes on {value0}", {
        value0: entry.asset_kind ?? defineSourceText("asset"),
      });
    case "note.delete":
      return defineSourceText("deleted notes on {value0}", {
        value0: entry.asset_kind ?? defineSourceText("asset"),
      });
    case "ontology.operation.approval_requested": {
      const name = operationName(p);
      const operation = name ? ` ("${name}")` : "";
      if (p.review === "agent_output") {
        // Sent when an agent finishes, not when the actor asked: the actor
        // proposed the operation whose result is now waiting.
        return defineSourceText(
          "has an agent result waiting for review{value0}",
          { value0: operation },
        );
      }
      if (typeof p.project_branch_id === "string" && p.project_branch_id) {
        const count =
          typeof p.approval_count === "number" ? p.approval_count : null;
        if (count && count > 1) {
          return defineSourceText(
            "[Branch approval] {value0} operations need approval",
            { value0: count },
          );
        }
        return defineSourceText(
          "[Branch approval] requested approval for an operation{value0}",
          { value0: operation },
        );
      }
      return defineSourceText("requested approval for an operation{value0}", {
        value0: operation,
      });
    }
    case "ontology.operation.succeeded": {
      const name = operationName(p);
      return name
        ? defineSourceText("ran {value0}", { value0: name })
        : defineSourceText("ran an operation");
    }
    case "ontology.operation.executed": {
      // A notification action's message, sent alongside the run's own
      // succeeded event, so it reads as the notice rather than a second run.
      const name = operationName(p);
      return name
        ? defineSourceText("sent the {value0} notification", { value0: name })
        : defineSourceText("sent an operation notification");
    }
    case "ontology.operation.failed": {
      const name = operationName(p);
      return name
        ? defineSourceText("ran {value0}, which failed", { value0: name })
        : defineSourceText("ran an operation, which failed");
    }
    case "ontology.operation.cancelled": {
      const name = operationName(p);
      return name
        ? defineSourceText("cancelled {value0}", { value0: name })
        : defineSourceText("cancelled an operation");
    }
    case "entity.merged":
      return typeof p.retired_name === "string" && p.retired_name
        ? defineSourceText("merged the duplicate record {value0} into this one", {
            value0: p.retired_name,
          })
        : defineSourceText("merged a duplicate record into this one");
    case "access.check_failed":
      return typeof p.message === "string" && p.message
        ? defineSourceText("flagged an access change: {value0}", {
            value0: p.message,
          })
        : defineSourceText("flagged an access change");
    case "connector.login.requested": {
      const sources = Array.isArray(p.sources) ? p.sources : [];
      const names = sources
        .map((item) =>
          item && typeof item === "object" && "name" in item
            ? String(item.name)
            : "",
        )
        .filter(Boolean);
      return names.length
        ? defineSourceText("asked you to sign in for {value0}", {
            value0: names.join(", "),
          })
        : defineSourceText("asked you to sign in");
    }
    case "connector.login.request_resolved": {
      const name =
        typeof p.name === "string" && p.name
          ? p.name
          : defineSourceText("a source");
      if (p.outcome === "declined")
        return defineSourceText("declined to sign in for {value0}", {
          value0: name,
        });
      return Array.isArray(p.lost) && p.lost.length > 0
        ? defineSourceText(
            "moved {value0} to their login, which can do less",
            { value0: name },
          )
        : defineSourceText("moved {value0} to their login", { value0: name });
    }
    case "agent.input_requested":
      return typeof p.title === "string" && p.title
        ? defineSourceText('needs your input: "{value0}"', { value0: p.title })
        : defineSourceText("needs your input");
    case "agent.input_answered":
      return typeof p.title === "string" && p.title
        ? defineSourceText('answered "{value0}"', { value0: p.title })
        : defineSourceText("answered a question from an agent");
    case "glossary.term.proposed":
      return defineSourceText('proposed glossary term "{value0}"', {
        value0: messageValue(p.term),
      });
    case "glossary.term.approved":
      return defineSourceText('approved glossary term "{value0}"', {
        value0: messageValue(p.term),
      });
    case "glossary.term.rejected":
      return defineSourceText('rejected glossary term "{value0}"', {
        value0: messageValue(p.term),
      });
    case "glossary.term.deprecated":
      return defineSourceText('deprecated glossary term "{value0}"', {
        value0: messageValue(p.term),
      });
    case "glossary.term.reinstated":
      return defineSourceText('reinstated glossary term "{value0}"', {
        value0: messageValue(p.term),
      });
    case "saved_search.alert": {
      // Owner-only alert — the saved-search owner gets a self-
      // notification when the scheduler picks up new matches. The
      // payload carries the saved-search name + new-hit count, so
      // surface them rather than the raw verb. ``total_new_hits``
      // can exceed ``new_hit_count`` when the dispatcher hit its
      // per-tick cap; show "(of N)" so the user
      // knows there are more leftovers coming next tick.
      //
      // Defensive coercion via typeof: a ``string`` or ``null`` in
      // these slots (mis-coded payload, future codec drift) would
      // otherwise pass through ``as`` casts and produce wrong
      // pluralization or string-vs-string comparisons. Default to
      // 0 + the literal "saved search".
      const name =
        typeof p.saved_search_name === "string"
          ? p.saved_search_name
          : defineSourceText("saved search");
      const count = typeof p.new_hit_count === "number" ? p.new_hit_count : 0;
      const total =
        typeof p.total_new_hits === "number" ? p.total_new_hits : count;
      const overflow =
        total > count ? defineSourceText(" (of {total})", { total }) : "";
      return defineSourceText(
        '{count, plural, one {# new match} other {# new matches}}{overflow} for "{name}"',
        { count, overflow, name },
      );
    }
    default:
      return defineSourceText("recorded activity: {value0}", {
        value0: entry.verb,
      });
  }
}

/** Render the actor side of an activity entry: prefer the
 * server-hydrated display name, fall back to an 8-char UUID prefix
 * for events whose actor row was deleted between emission + read,
 * and "system" when the event had no actor (scheduler ticks etc.).
 *
 * Centralized so the project + asset feeds render the same shape
 * regardless of which page is viewing.
 */
export function actorLabel(entry: ActorRef): string {
  // Explicit null check: an empty-string display_name (allowed by
  // the User.display_name schema, which has no min_length) is still
  // a real user with a deliberately-blank name. Treating "" as a
  // truthy fallback would render the UUID prefix as if the user
  // were deleted — visually confusing.
  if (entry.actor_display_name !== null) return entry.actor_display_name;
  if (entry.actor_id) return entry.actor_id.slice(0, 8);
  return defineSourceText("system");
}

interface ActorRef {
  actor_display_name: string | null;
  actor_id: string | null;
}

export function relativeTime(iso: string): string {
  const then = new Date(iso).getTime();
  const now = Date.now();
  const sec = Math.max(0, Math.floor((now - then) / 1000));
  if (sec < 45) return defineSourceText("just now");
  if (sec < 90) return defineSourceText("a minute ago");
  const min = Math.floor(sec / 60);
  if (min < 60) return defineSourceText("{value0}m ago", { value0: min });
  const hr = Math.floor(min / 60);
  if (hr < 24) return defineSourceText("{value0}h ago", { value0: hr });
  const day = Math.floor(hr / 24);
  if (day < 30) return defineSourceText("{value0}d ago", { value0: day });
  return new Date(iso).toLocaleDateString(getActiveLocale());
}
