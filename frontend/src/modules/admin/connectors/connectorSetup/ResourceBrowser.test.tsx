// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn(() => new Promise(() => {})) }));
vi.mock("./useLoginPaths", () => ({ useLoginPaths: () => ({ paths: {}, loading: false, error: null }) }));

import { ResourceBrowser } from "./ResourceBrowser";

function checkedScope(everything: boolean | undefined) {
  const host = document.createElement("div");
  host.innerHTML = renderToStaticMarkup(
    <ResourceBrowser
      accountId="a1"
      projectId="p1"
      provider="google_drive"
      providerName="Google Drive"
      value={{ folder_ids: [], file_ids: [] }}
      onChange={vi.fn()}
      everything={everything}
    />,
  );
  const radios = [...host.querySelectorAll<HTMLInputElement>('input[type="radio"]')];
  return radios.findIndex((radio) => radio.checked);
}

describe("the sync-everything choice", () => {
  it("follows the caller's choice, so a remount cannot lose it", () => {
    // Radio 0 is "Choose", radio 1 is "Everything".
    expect(checkedScope(true)).toBe(1);
    expect(checkedScope(false)).toBe(0);
  });

  it("starts at choosing when the picker owns the choice", () => {
    expect(checkedScope(undefined)).toBe(0);
  });
});
