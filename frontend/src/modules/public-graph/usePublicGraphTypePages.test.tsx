// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { EMPTY_PUBLIC_GRAPH } from "./publicGraphNodes";
import { readPublicGraphPath } from "./publicGraphRead";
import { usePublicGraphTypePages } from "./usePublicGraphTypePages";

vi.mock("./publicGraphRead", () => ({ readPublicGraphPath: vi.fn() }));
it("loads every type through explicit pages beyond the first hundred", async () => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  const items = (start: number, count: number) => Object.fromEntries(
    Array.from({ length: count }, (_, index) => [`Type ${start + index}`, 1]),
  );
  const meta = { ...EMPTY_PUBLIC_GRAPH.meta, type_counts: items(0, 100),
    type_counts_page: { offset: 0, limit: 100, total: 257, has_more: true, next_offset: 100, complete: false }};
  const page = (offset: number, count: number, next_offset: number | null) => ({ items: items(offset, count),
    page: { offset, limit: 100, total: 257, has_more: next_offset !== null, next_offset, complete: false }});
  vi.mocked(readPublicGraphPath).mockResolvedValueOnce(page(100, 100, 200)).mockResolvedValueOnce(page(200, 57, null));
  let current!: ReturnType<typeof usePublicGraphTypePages>;
  function Probe() {
    current = usePublicGraphTypePages("token", meta, "entity");
    return <span>{Object.keys(current.items).length}/{current.total}</span>;
  }
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    await act(async () => root.render(<Probe />));
    expect(container.textContent).toBe("100/257");
    await act(async () => current.loadMore!());
    expect(container.textContent).toBe("200/257");
    await act(async () => current.loadMore!());
    expect(container.textContent).toBe("257/257");
    expect(current.loadMore).toBeUndefined();
    expect(readPublicGraphPath).toHaveBeenNthCalledWith(2,
      "/embeds/token/graph/type-counts?kind=entity&offset=200&limit=100", expect.objectContaining({ signal: expect.any(AbortSignal) }));
  } finally { await act(async () => root.unmount()); }
});
