import {
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import {
  IconCheck,
  IconDotsVertical,
  IconPencil,
  IconStar,
  IconStarFilled,
  IconTrash,
  IconX,
} from "@tabler/icons-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { GroupLabel } from "@/components/ui/group-label";
import { IconAction } from "@/components/ui/icon-action";
import { cn } from "@/lib/utils";
import type { ConversationSummary } from "@/providers/ConversationsProvider";
import { useI18n } from "@/lib/i18n";

interface ConversationSectionProps {
  label?: string;
  items: ConversationSummary[];
  activeId: string | null;
  renamingId: string | null;
  selectMode: boolean;
  selected: Set<string>;
  onPick: (id: string) => void;
  onStartRename: (id: string) => void;
  onCommitRename: (id: string, title: string) => void;
  onCancelRename: () => void;
  onToggleStar: (id: string) => void;
  onDelete: (id: string) => void;
}

export function ConversationSection({
  label,
  items,
  activeId,
  renamingId,
  selectMode,
  selected,
  onPick,
  onStartRename,
  onCommitRename,
  onCancelRename,
  onToggleStar,
  onDelete,
}: ConversationSectionProps) {
  return (
    <>
      {label && <GroupLabel className="mt-1">{label}</GroupLabel>}
      <ul className="flex flex-col gap-0.5">
        {items.map((c) => (
          <ConversationRow
            key={c.id}
            conv={c}
            active={c.id === activeId}
            renaming={renamingId === c.id}
            selectMode={selectMode}
            selected={selected.has(c.id)}
            onPick={() => onPick(c.id)}
            onStartRename={() => onStartRename(c.id)}
            onCommitRename={(title) => onCommitRename(c.id, title)}
            onCancelRename={onCancelRename}
            onToggleStar={() => onToggleStar(c.id)}
            onDelete={() => onDelete(c.id)}
          />
        ))}
      </ul>
    </>
  );
}

function ConversationRow({
  conv,
  active,
  renaming,
  selectMode,
  selected,
  onPick,
  onStartRename,
  onCommitRename,
  onCancelRename,
  onToggleStar,
  onDelete,
}: {
  conv: ConversationSummary;
  active: boolean;
  renaming: boolean;
  selectMode: boolean;
  selected: boolean;
  onPick: () => void;
  onStartRename: () => void;
  onCommitRename: (title: string) => void;
  onCancelRename: () => void;
  onToggleStar: () => void;
  onDelete: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [draft, setDraft] = useState(conv.title ?? "");
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (renaming) {
      requestAnimationFrame(() => {
        setDraft(conv.title ?? "");
        inputRef.current?.focus();
        inputRef.current?.select();
      });
    }
  }, [renaming, conv.title]);

  const handleInputKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault();
      onCommitRename(draft);
    } else if (e.key === "Escape") {
      e.preventDefault();
      onCancelRename();
    }
  };

  return (
    <li>
      <div
        role="button"
        tabIndex={0}
        onClick={onPick}
        onKeyDown={(e) => {
          if (renaming) return;
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onPick();
          }
        }}
        className={cn(
          "group flex h-8 cursor-pointer items-center gap-2 rounded-full px-3 text-label transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
          active
            ? "bg-surface-active font-medium text-primary"
            : "text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground",
          selected && "bg-surface-selected text-foreground",
        )}
      >
        {selectMode && (
          <span
            className={cn(
              "flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-sm border",
              selected
                ? "border-primary bg-primary text-primary-foreground"
                : "border-muted-foreground/40",
            )}
            aria-hidden
          >
            {selected && <IconCheck className="h-3 w-3" />}
          </span>
        )}
        {conv.starred && !selectMode && (
          <IconStarFilled className="h-3 w-3 shrink-0 text-amber-700 dark:text-amber-400" />
        )}
        {renaming ? (
          <input
            ref={inputRef}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={handleInputKeyDown}
            onBlur={() => onCommitRename(draft)}
            onClick={(e) => e.stopPropagation()}
            className="h-6 min-w-0 flex-1 rounded-lg border border-input bg-background px-2 text-label text-foreground outline-none focus:border-ring"
          />
        ) : (
          <span className="flex-1 truncate">
            {conv.title || i18nT("Untitled")}
          </span>
        )}
        {!renaming && !selectMode && (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconAction
                label={i18nT("Conversation options")}
                size="compact"
                className="-mr-1.5 opacity-0 group-hover:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100"
                onClick={(e) => e.stopPropagation()}
              >
                <IconDotsVertical className="h-3.5 w-3.5" />
              </IconAction>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              onClick={(e) => e.stopPropagation()}
            >
              <DropdownMenuItem onSelect={onToggleStar}>
                {conv.starred ? (
                  <>
                    <IconStar className="h-3.5 w-3.5" />
                    {i18nT("Unstar")}
                  </>
                ) : (
                  <>
                    <IconStarFilled className="h-3.5 w-3.5 text-amber-700 dark:text-amber-400" />
                    {i18nT("Star")}
                  </>
                )}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={onStartRename}>
                <IconPencil className="h-3.5 w-3.5" />
                {i18nT("Rename")}
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="destructive" onSelect={onDelete}>
                <IconTrash className="h-3.5 w-3.5" />
                {i18nT("Delete")}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )}
        {renaming && (
          <IconAction
            label={i18nT("Cancel rename")}
            size="compact"
            className="-mr-1.5"
            onClick={(e) => {
              e.stopPropagation();
              onCancelRename();
            }}
          >
            <IconX className="h-3.5 w-3.5" />
          </IconAction>
        )}
      </div>
    </li>
  );
}
