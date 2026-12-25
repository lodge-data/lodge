import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const controls = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  logout: vi.fn(),
  exportFirst: vi.fn(),
  state: [] as unknown[],
  setters: [] as ReturnType<typeof vi.fn>[],
  index: 0,
}));
// No DOM in this repo: call the components as functions and drive the real
// handlers found in the returned element tree.
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useState: (initial: unknown) => {
    const slot = controls.index++;
    const setter = vi.fn();
    controls.setters[slot] = setter;
    return [
      slot < controls.state.length ? controls.state[slot] : initial,
      setter,
    ];
  },
  useEffect: () => {},
}));
vi.mock("@/lib/i18n", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/i18n")>();
  return {
    ...actual,
    useI18n: () => ({
      locale: "en",
      t: (
        text: string,
        values?: Parameters<typeof actual.interpolateMessage>[1],
      ) => actual.interpolateMessage(text, values, "en"),
    }),
  };
});
vi.mock("@/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  apiFetch: controls.apiFetch,
}));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ logout: controls.logout }),
}));

import { ApiRequestError } from "@/api/client";
import {
  DeleteOrganizationDialog,
  OrganizationDangerZone,
} from "./OrganizationDangerZone";
import type { OrganizationDeletion } from "./organizationDeletion";
import { DATA_EXPORT_PAGE } from "./dataExport";

type Props = {
  children?: unknown;
  href?: string;
  onExportFirst?: () => void;
  disabled?: boolean;
  onClick?: (event?: { preventDefault: () => void }) => void;
  onSubmit?: (event: { preventDefault: () => void }) => void;
  onChange?: (event: { target: { value: string } }) => void;
  variant?: string;
};

const DELETION: OrganizationDeletion = {
  name: "Northstar Analytics",
  refusal: null,
  member_count: 3,
};

function elements(node: unknown): ReactElement<Props>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (!node || typeof node !== "object" || !("props" in node)) return [];
  const element = node as ReactElement<Props>;
  return [element, ...elements(element.props.children)];
}

function text(node: unknown): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(text).join(" ");
  if (node && typeof node === "object" && "props" in node)
    return text((node as ReactElement<Props>).props.children);
  return "";
}

function render(component: () => unknown, state: unknown[] = []) {
  controls.index = 0;
  controls.state = state;
  const root = component();
  return { tree: elements(root), all: text(root) };
}

function deleteButton(tree: ReactElement<Props>[]) {
  const found = tree.find(
    (item) =>
      item.props.variant === "destructive" &&
      text(item.props.children).includes("Delete organization"),
  );
  if (!found) throw new Error("Missing the delete button");
  return found;
}

// Dialog state slots: typed, busy, error.
function renderDialog(typed: string) {
  return render(
    () =>
      DeleteOrganizationDialog({
        deletion: DELETION,
        onExportFirst: controls.exportFirst,
      }),
    [typed, false, null],
  );
}

function submit(tree: ReactElement<Props>[]) {
  const form = tree.find((item) => item.props.onSubmit);
  if (!form) throw new Error("Missing the form");
  const preventDefault = vi.fn();
  form.props.onSubmit?.({ preventDefault });
  expect(preventDefault).toHaveBeenCalled();
}

const assign = vi.fn();

beforeEach(() => {
  controls.apiFetch.mockReset();
  controls.logout.mockReset().mockResolvedValue(undefined);
  controls.exportFirst.mockReset();
  assign.mockReset();
  vi.stubGlobal("window", { location: { assign } });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("DeleteOrganizationDialog", () => {
  it("explains what is deleted and that it cannot be undone", () => {
    const { all } = renderDialog("");

    expect(all).toContain("Delete Northstar Analytics?");
    expect(all).toContain("This cannot be undone.");
    expect(all).toContain("Deletes all 3 member accounts, yours included");
    expect(
      text(
        DeleteOrganizationDialog({
          deletion: { ...DELETION, member_count: 1 },
          onExportFirst: controls.exportFirst,
        }),
      ),
    ).toContain("Deletes your account and signs you out.");
    expect(all).toContain("Cancels the subscription now.");
    expect(all).toContain("Type Northstar Analytics to confirm.");
  });

  it("offers to export the data first", () => {
    const { tree, all } = renderDialog("");
    const link = tree.find((item) => item.props.href === DATA_EXPORT_PAGE);
    if (!link) throw new Error("Missing the export link");
    const preventDefault = vi.fn();

    expect(all).toContain("Keep a copy before you delete it.");
    expect(text(link.props.children)).toBe("Export your data first");
    link.props.onClick?.({ preventDefault });

    expect(preventDefault).toHaveBeenCalled();
    expect(controls.exportFirst).toHaveBeenCalledTimes(1);
    expect(controls.apiFetch).not.toHaveBeenCalled();
  });

  it("keeps the delete button disabled until the name is typed exactly", () => {
    expect(deleteButton(renderDialog("").tree).props.disabled).toBe(true);
    expect(
      deleteButton(renderDialog("northstar analytics").tree).props.disabled,
    ).toBe(true);
    expect(
      deleteButton(renderDialog("Northstar Analytics ").tree).props.disabled,
    ).toBe(true);
    expect(
      deleteButton(renderDialog("Northstar Analytics").tree).props.disabled,
    ).toBe(false);
  });

  it("records what is typed", () => {
    const { tree } = renderDialog("");
    const input = tree.find((item) => item.props.onChange);

    input?.props.onChange?.({ target: { value: "Northstar" } });

    expect(controls.setters[0]).toHaveBeenCalledWith("Northstar");
  });

  it("sends the typed name, signs out and lands on the sign-in page", async () => {
    controls.apiFetch.mockResolvedValue(undefined);
    const { tree } = renderDialog("Northstar Analytics");

    submit(tree);
    await vi.waitFor(() => expect(assign).toHaveBeenCalled());

    expect(controls.apiFetch).toHaveBeenCalledWith(
      "/billing/self/delete-organization",
      {
        method: "POST",
        body: JSON.stringify({ confirmation: "Northstar Analytics" }),
      },
    );
    expect(controls.logout).toHaveBeenCalledOnce();
    expect(assign).toHaveBeenCalledWith("/login?notice=organization_deleted");
  });

  it("shows the refusal and stays signed in when deletion fails", async () => {
    controls.apiFetch.mockRejectedValue(
      new ApiRequestError({
        status: 409,
        message: "Cancel the subscription in the Azure portal first.",
      }),
    );
    const { tree } = renderDialog("Northstar Analytics");

    submit(tree);
    await vi.waitFor(() =>
      expect(controls.setters[1]).toHaveBeenCalledWith(false),
    );

    expect(controls.setters[2]).toHaveBeenLastCalledWith(
      "Cancel the subscription in the Azure portal first.",
    );
    expect(controls.logout).not.toHaveBeenCalled();
    expect(assign).not.toHaveBeenCalled();
  });

  it("sends nothing when the name does not match", () => {
    const { tree } = renderDialog("Northstar");

    submit(tree);

    expect(controls.apiFetch).not.toHaveBeenCalled();
  });
});

// Section state slots: deletion, hidden, error, open.
describe("OrganizationDangerZone", () => {
  it("opens the dialog for an organization that can delete itself", () => {
    const { tree } = render(OrganizationDangerZone, [
      DELETION,
      false,
      null,
      false,
    ]);
    const button = deleteButton(tree);

    expect(button.props.disabled).toBe(false);
    button.props.onClick?.();
    expect(controls.setters[3]).toHaveBeenCalledWith(true);
  });

  it("closes the dialog and shows the export section to export first", () => {
    const { tree } = render(OrganizationDangerZone, [
      DELETION,
      false,
      null,
      true,
      false,
    ]);
    const dialog = tree.find((item) => item.props.onExportFirst);
    if (!dialog) throw new Error("Missing the open dialog");

    dialog.props.onExportFirst?.();

    expect(controls.setters[3]).toHaveBeenCalledWith(false);
    expect(controls.setters[4]).toHaveBeenCalledWith(true);
  });

  it("shows why a contract organization cannot delete itself", () => {
    const refusal =
      "This organization's plan is set by its contract. Contact Lodge to delete it.";
    const { tree, all } = render(OrganizationDangerZone, [
      { ...DELETION, refusal },
      false,
      null,
      false,
    ]);

    expect(all).toContain(refusal);
    expect(deleteButton(tree).props.disabled).toBe(true);
  });

  it("renders nothing for someone who cannot administer the organization", () => {
    controls.index = 0;
    controls.state = [null, true, null, false];

    expect(OrganizationDangerZone()).toBeNull();
  });
});
