import { createRoot } from "react-dom/client";
import { useState } from "react";
import { LibraryViewport } from "../../src/modules/library/LibraryViewport";
import type { LibraryItem } from "../../src/modules/library/api";
import { useLibraryDrag } from "../../src/modules/library/useLibraryDrag";
import type { useLibraryActions } from "../../src/modules/library/useLibraryActions";
import "../../src/index.css";

const items: LibraryItem[] = Array.from({ length: 80 }, (_, index) => ({
  id: String(index),
  type: "app_workspace",
  item_type: "asset",
  name: `App ${index}`,
  created_at: "2026-01-01T00:00:00Z",
  modified_at: "2026-01-01T00:00:00Z",
  starred: false,
  restricted: false,
  folder_id: "root",
  path: null,
  asset: null,
  trashed_at: null,
  trash_id: null,
  days_remaining: null,
  transfers: [],
}));

export function Proof() {
  const [selected, setSelected] = useState(new Set<string>());
  const [grid, setGrid] = useState(false);
  const [drags, setDrags] = useState(0);
  const [trash, setTrash] = useState(false);
  const [restored, setRestored] = useState("");
  const shown = trash
    ? items.map((item) => ({ ...item, trash_id: `trash-${item.id}` }))
    : items;
  const drag = useLibraryDrag({
    projectId: "fixture",
    folderId: "root",
    canWrite: true,
    trash,
    selected,
    selection: shown.filter((item) => selected.has(`${item.type}:${item.id}`)),
    setSelected,
    setFocused: () => {},
    upload: null,
    setUpload: () => {},
    setTransfer: () => {},
    actions: {
      run: async (action: () => Promise<void>) => action(),
      move: async () => true,
      restore: async (chosen: LibraryItem[], destination: string) => {
        if (!chosen.every((item) => item.trash_id))
          throw Error("Restored a live item");
        setRestored(destination);
      },
    } as unknown as ReturnType<typeof useLibraryActions>,
  });
  return (
    <main data-library-selection-surface className="flex h-screen flex-col p-5">
      <div className="flex shrink-0 gap-4">
        <button
          onClick={() => {
            setGrid(!grid);
            setSelected(new Set());
          }}
        >
          Toggle grid
        </button>
        <output aria-label="Selection" className="w-56 shrink-0 truncate">
          {[...selected].join(",")}
        </output>
        <output aria-label="Item drags">{drags}</output>
        <button
          onClick={() => {
            setTrash(!trash);
            setSelected(new Set());
          }}
        >
          Toggle trash
        </button>
        <button
          onDragOver={(event) => event.preventDefault()}
          onDrop={(event) => drag.drop(event, "destination")}
        >
          Destination folder
        </button>
        <output aria-label="Restore destination">{restored}</output>
        <select aria-label="Recipient type" className="rounded border px-2">
          <option>People</option>
          <option>Groups</option>
        </select>
        <select aria-label="Choose recipient" className="rounded border px-2">
          <option>Choose recipient</option>
          <option>Test owner</option>
        </select>
      </div>
      <div data-testid="selection-header" className="h-12 shrink-0" />
      <LibraryViewport
        items={shown}
        selected={selected}
        focused={null}
        grid={grid}
        comfortable={false}
        loading={false}
        loadingMore={false}
        hasMore={false}
        loadMore={() => {}}
        select={(item) => setSelected(new Set([`${item.type}:${item.id}`]))}
        setSelected={setSelected}
        open={() => {}}
        context={() => {}}
        menu={null}
        emptyMenu={null}
        onDrop={() => {}}
        dragStart={(event, item) => {
          drag.dragStart(event, item);
          if (!event.defaultPrevented) setDrags((value) => value + 1);
        }}
        onHoverFolder={() => {}}
        view="folder"
        searching={false}
        sort="name"
        direction="asc"
        onSort={() => {}}
        row={{
          trash,
          canWrite: true,
          owner: () => ({ label: "Me", mine: true }),
          command: () => {},
          prepareMenu: () => {},
          menu: null,
        }}
      />
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<Proof />);
