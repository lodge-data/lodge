import { GroupLabel } from "@/components/ui/group-label";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";

/** Class of the chat list's "Select" toggle, shared so the loading header
 *  reserves exactly the height of the loaded one. */
export const SELECT_TOGGLE =
  "rounded-full px-2 py-0.5 text-label font-medium text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

const ROW_WIDTHS = ["w-32", "w-24", "w-28", "w-20", "w-28", "w-24"];

/** The sidebar chat list while it loads: the same header and row geometry as
 *  the loaded list, so the chats fill in without the sidebar shifting. */
export function SidebarChatListSkeleton() {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex min-h-0 flex-1 flex-col" aria-busy="true">
      <div className="mt-3 flex items-center justify-between pr-2">
        <GroupLabel className="w-auto">{i18nT("Chats")}</GroupLabel>
        <span aria-hidden="true" className={`${SELECT_TOGGLE} invisible`}>
          {i18nT("Select")}
        </span>
      </div>
      <div
        className="mt-1 flex flex-col gap-0.5 px-1.5 pb-2"
        role="status"
        aria-label={i18nT("Loading chats")}
      >
        {ROW_WIDTHS.map((width, index) => (
          <div key={index} className="flex h-8 items-center px-3">
            <Skeleton className={`h-3 rounded bg-foreground/[0.08] ${width}`} />
          </div>
        ))}
      </div>
    </div>
  );
}
