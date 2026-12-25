import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";
export function LibraryKeyboardHelp({ onClose }: { onClose: () => void }) {
  const { t: i18nT } = useI18n();
  const modifier = navigator.platform.includes("Mac") ? "⌘" : "Ctrl";
  const shortcuts = [
    ["↑ ↓ ← →", i18nT("Select items")],
    ["Shift + ↑ ↓", i18nT("Extend selection")],
    [`${modifier} + ↑ ↓`, i18nT("Move focus")],
    ["Shift + Space", i18nT("Toggle selection")],
    [`${modifier} + A`, i18nT("Select loaded items")],
    ["Esc", i18nT("Clear selection")],
    ["Enter", i18nT("Open")],
    [`${modifier} + Enter`, i18nT("Open in new tab")],
    ["F2", i18nT("Rename")],
    ["Delete", i18nT("Move to trash")],
    [`${modifier} + X / C / V`, i18nT("Cut, copy, paste")],
    [`${modifier} + Shift + V`, i18nT("Paste shortcut")],
    [`${modifier} + Z / Shift + Z`, i18nT("Undo / redo")],
    [
      `${modifier} + Alt + A / M / S / R / L`,
      i18nT("Share / move / star / shortcut / copy link"),
    ],
    [`${modifier} + Shift + C`, i18nT("Copy names")],
    ["/", i18nT("Search Library")],
    ["Alt + R", i18nT("Sort")],
    ["Alt + N", i18nT("New menu")],
    ["Shift + F10", i18nT("Item menu")],
    [
      "Alt + G, N / I / D / T / A / U",
      i18nT("Folders / items / details / toolbar / downloads / uploads"),
    ],
    ["Alt + V, L / D", i18nT("Toggle layout / details")],
    ["Alt + T, Q", i18nT("Toggle density")],
    [
      "Alt + C, F / U / I / T / S",
      i18nT(
        "New folder / upload files / upload folder / document / spreadsheet",
      ),
    ],
    ["Type letters", i18nT("Find by name")],
    [`${modifier} + /`, i18nT("Keyboard shortcuts")],
  ];
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>{i18nT("Keyboard shortcuts")}</DialogTitle>
          <DialogDescription>
            {i18nT("Available while the Library has focus")}
          </DialogDescription>
        </DialogHeader>
        <dl className="grid max-h-[60vh] grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-x-4 gap-y-2 overflow-auto text-xs">
          {shortcuts.map(([keys, label]) => (
            <div key={keys} className="contents">
              <dt className="font-mono">{keys}</dt>
              <dd>{label}</dd>
            </div>
          ))}
        </dl>
      </DialogContent>
    </Dialog>
  );
}
