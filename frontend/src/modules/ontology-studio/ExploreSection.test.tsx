import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { ExploreSection } from "./ExploreSection";
import type { StudioSectionProps } from "./api";
vi.mock("@/modules/operations/OperationsRuntimeView", () => ({
  OperationsRuntimeView: () => <div>Operations runtime</div>,
}));
vi.mock("@/modules/data-browser/DataBrowser", () => ({
  DataBrowser: ({ viewControl }: { viewControl: ReactNode }) => (
    <div>{viewControl}Record browser</div>
  ),
}));
const props = {
  projectId: "project",
  workspaceId: "studio",
  refreshToken: 0,
  onNavigate: vi.fn(),
} as unknown as StudioSectionProps;
it("retains the Operations runtime for existing runtime links", () => {
  expect(
    renderToStaticMarkup(<ExploreSection {...props} navigatePayload={null} />),
  ).toContain("Operations runtime");
});
it("opens the shared record browser for the Records tab", () => {
  const html = renderToStaticMarkup(
    <ExploreSection {...props} navigatePayload={{ tab: "records" }} />,
  );
  expect(html).toContain("Record browser");
  expect(html).toContain('aria-haspopup="menu"');
  expect(html).toContain(">Items<");
});
