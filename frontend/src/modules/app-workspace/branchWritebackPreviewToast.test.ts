// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { toast } from "sonner";
import {
  extractBranchWritebackOutcomes,
  notifyBranchWritebackPreview,
} from "./branchWritebackPreviewToast";

vi.mock("sonner", () => ({
  toast: {
    info: vi.fn(),
  },
}));

describe("branchWritebackPreviewToast", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows the change, the cell it goes to, a dismiss button and a link to the cell", () => {
    const cellUrl =
      "https://docs.google.com/spreadsheets/d/sheet-123/edit?gid=42#gid=42&range=D12";
    notifyBranchWritebackPreview({
      id: "run-1",
      status: "succeeded",
      result: {
        source_writeback: [
          {
            property: "pipeline_stage",
            mapping_id: "m-1",
            mapping_name: "Athlete record",
            status: "not_written",
            deferred_on_branch: true,
            message:
              "This edit was made on a branch. Lodge writes it to the source when the branch merges into Main.",
            locations: ["Acme Service Requests / Requests Sheet, cell D12"],
            location_urls: [cellUrl],
            read_value: "Work Scoped",
            lodge_value: "Scheduled",
            source_value: "Scheduled",
            source_current_values: [],
            writeback_id: "wb-1",
          },
        ],
      },
    });

    expect(toast.info).toHaveBeenCalledOnce();
    const [title, options] = vi.mocked(toast.info).mock.calls[0];
    expect(title).toBe("Saved. The source updates when this branch merges.");
    expect(options).toMatchObject({ duration: 8_000, closeButton: true });
    const shown = renderToStaticMarkup(options?.description as never);
    expect(shown).toContain("Work Scoped → Scheduled");
    expect(shown).toContain(
      "Acme Service Requests / Requests Sheet, cell D12",
    );
    expect(shown).toContain(cellUrl.replaceAll("&", "&amp;"));
    expect(shown).toContain('rel="noopener noreferrer"');
  });

  it("ignores written Main outcomes and non-branch responses", () => {
    expect(
      extractBranchWritebackOutcomes({
        result: {
          source_writeback: [
            {
              property: "pipeline_stage",
              status: "written",
              locations: ["Acme Service Requests / Requests Sheet, cell D12"],
            },
          ],
        },
      }),
    ).toEqual([]);
    notifyBranchWritebackPreview({ ok: true });
    expect(toast.info).not.toHaveBeenCalled();
  });
});
