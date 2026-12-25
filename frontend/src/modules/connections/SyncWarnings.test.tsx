// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import type { ConnectorSyncSummary } from "@/api/types";
import { click, mount } from "@/components/ui/__tests__/mount";
import { SyncWarnings } from "./SyncWarnings";
import { groupedSyncWarnings, syncWarnings } from "./syncWarningList";

const RECONNECT = {
  code: "asana_reconnect_for_teams",
  message:
    "Reconnect Asana to see teams and team roles. This login was approved before Lodge asked to read teams.",
};

function render(summary: ConnectorSyncSummary | null | undefined): string {
  return renderToStaticMarkup(<SyncWarnings summary={summary} />);
}

describe("SyncWarnings", () => {
  it("shows each warning from the last sync as plain text", () => {
    const markup = render({ warnings: [RECONNECT] });
    expect(markup).toContain('aria-label="Notes from the last sync"');
    expect(markup).toContain('data-warning-code="asana_reconnect_for_teams"');
    expect(markup).toContain("Reconnect Asana to see teams and team roles.");
    expect(markup).toContain("amber");
  });

  it("renders nothing after a clean sync or before the first one", () => {
    expect(render({})).toBe("");
    expect(render({ warnings: [] })).toBe("");
    expect(render(null)).toBe("");
    expect(render(undefined)).toBe("");
  });

  it("skips malformed warnings rather than rendering them", () => {
    const summary = {
      warnings: [null, { code: "x" }, { code: "y", message: "  " }, RECONNECT],
    } as unknown as ConnectorSyncSummary;
    expect(syncWarnings(summary)).toEqual([RECONNECT]);
    expect(
      syncWarnings({ warnings: "nope" } as unknown as ConnectorSyncSummary),
    ).toEqual([]);
  });
});

const CHANGE = { now: "sgrove@example.com", before: "info@example.com" };

function skipped(name: string, login: string) {
  return {
    kind: "file",
    item: `id-${name}`,
    label: name,
    reason: `It was deleted, moved, or is no longer shared with ${login}.`,
    login,
  };
}

/** A sync that could not open twelve sheets after the login was switched. */
function wall(count: number, login: string): ConnectorSyncSummary {
  const items = Array.from({ length: count }, (_, index) => skipped(`Roster ${index}`, login));
  return {
    skipped_items: items,
    warnings: items.map((item) => ({
      code: "configured_item_unreadable",
      message: `Skipped file ${item.label}. ${item.reason}`,
    })),
  };
}

const buttonNamed = (host: HTMLElement, name: string) =>
  [...host.querySelectorAll<HTMLButtonElement>("button")].find(
    (item) => item.textContent?.trim() === name,
  );

describe("grouped skipped items", () => {
  it("collapses items lost to a switch of account into one sentence and a list", async () => {
    const signIn = vi.fn();
    const { host } = await mount(
      <SyncWarnings summary={wall(12, CHANGE.now)} loginChange={CHANGE} onSignInAs={signIn} />,
    );

    expect(host.textContent).toContain(
      "12 files aren't shared with sgrove@example.com, the account this login now uses. They were last read as info@example.com.",
    );
    expect(host.textContent).not.toContain("Skipped file");
    expect(host.querySelector("summary")?.textContent).toBe("Show the 12 names");
    expect(host.querySelectorAll("details li")).toHaveLength(12);

    await click(buttonNamed(host, "Sign in as info@example.com")!);
    expect(signIn).toHaveBeenCalledWith("info@example.com");
  });

  it("counts skipped items without a switch and offers replacements", async () => {
    const pick = vi.fn();
    const { host } = await mount(
      <SyncWarnings summary={wall(3, CHANGE.now)} onPickReplacements={pick} />,
    );

    expect(host.textContent).toContain("The last sync skipped 3 files.");
    expect(buttonNamed(host, "Sign in as info@example.com")).toBeUndefined();
    await click(buttonNamed(host, "Pick replacements")!);
    expect(pick).toHaveBeenCalled();
  });

  it("tells non-owners who owns the login and offers Switch account instead", async () => {
    const switchAccount = vi.fn();
    const { host } = await mount(
      <SyncWarnings
        summary={wall(4, CHANGE.now)}
        loginChange={CHANGE}
        ownerName="Info@example.com"
        onSwitchAccount={switchAccount}
      />,
    );

    expect(host.textContent).toContain(
      "Only Info@example.com (the Lodge owner of this login) can sign it back in as info@example.com.",
    );
    expect(buttonNamed(host, "Sign in as info@example.com")).toBeUndefined();
    await click(buttonNamed(host, "Switch account")!);
    expect(switchAccount).toHaveBeenCalled();
  });

  it("keeps other notes and puts the items a switch lost first", () => {
    const summary = wall(2, CHANGE.now);
    summary.skipped_items = [skipped("Old plan", "someone@example.com"), ...summary.skipped_items!];
    summary.warnings = [...summary.warnings!, RECONNECT];

    const { groups, others } = groupedSyncWarnings(summary, CHANGE);

    expect(groups.map((group) => [group.lostToSwitch, group.names.length])).toEqual([
      [true, 2],
      [false, 1],
    ]);
    expect(others).toEqual([RECONNECT]);
  });
});
