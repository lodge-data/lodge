// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import type { CaptureResult } from "posthog-js/dist/module.full.no-external";
import {
  BLOCK_CLASS,
  UNMASK_ATTRIBUTE,
  maskAttribute,
  maskText,
  posthogConfig,
  scrubEvent,
} from "@/lib/analytics/config";

function element(html: string, selector: string): HTMLElement {
  const host = document.createElement("div");
  host.innerHTML = html;
  const found = host.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no ${selector}`);
  return found;
}

function event(properties: Record<string, unknown>, extra: Partial<CaptureResult> = {}): CaptureResult {
  return { uuid: "u", event: "$pageview", properties, ...extra } as CaptureResult;
}

describe("maskText", () => {
  it("masks every visible character of ordinary text", () => {
    expect(maskText("Northstar Q3 supplier list", element("<p>x</p>", "p"))).toBe(
      "********* ** ******** ****",
    );
  });

  it("shows fixed product chrome marked for unmasking", () => {
    const label = element(`<nav ${UNMASK_ATTRIBUTE}><span>Data</span></nav>`, "span");
    expect(maskText("Data", label)).toBe("Data");
  });

  it("keeps a blocked data surface masked even inside unmasked chrome", () => {
    const cell = element(
      `<nav ${UNMASK_ATTRIBUTE}><div class="${BLOCK_CLASS}"><span>Acme</span></div></nav>`,
      "span",
    );
    expect(maskText("Acme", cell)).toBe("****");
  });

  it("masks text with no element", () => {
    expect(maskText("Acme")).toBe("****");
  });
});

describe("maskAttribute", () => {
  it("keeps attributes that only shape layout", () => {
    expect(maskAttribute("class", "flex gap-2")).toBe("flex gap-2");
    expect(maskAttribute("style", "width: 4px")).toBe("width: 4px");
    expect(maskAttribute("data-state", "open")).toBe("open");
  });

  it("keeps the stylesheet and box sizes the recorder writes, so replays keep their look", () => {
    expect(maskAttribute("_cssText", ".flex { display: flex; }")).toBe(".flex { display: flex; }");
    expect(maskAttribute("rr_width", "320px")).toBe("320px");
    expect(maskAttribute("rr_dataURL", "data:x")).toBe("******");
  });

  it("masks attributes that can carry customer text", () => {
    for (const name of ["title", "aria-label", "alt", "href", "placeholder", "data-entity-name", "value"]) {
      expect(maskAttribute(name, "Acme Corp")).toBe("*********");
    }
  });
});

describe("scrubEvent", () => {
  it("strips query strings and fragments from every URL property", () => {
    const scrubbed = scrubEvent(
      event(
        {
          $current_url: "https://app.lodge.dev/p/1/search?q=Acme#row-3",
          $referrer: "https://app.lodge.dev/p/1?token=secret",
        },
        { $set: { $initial_current_url: "https://app.lodge.dev/x?email=a@b.c" } },
      ),
    );
    expect(scrubbed?.properties.$current_url).toBe("https://app.lodge.dev/p/1/search");
    expect(scrubbed?.properties.$referrer).toBe("https://app.lodge.dev/p/1");
    expect(scrubbed?.$set?.$initial_current_url).toBe("https://app.lodge.dev/x");
  });

  it("drops page titles and element text", () => {
    const scrubbed = scrubEvent(event({ $title: "Acme | Lodge", $el_text: "Acme Corp", $pathname: "/p" }));
    expect(scrubbed?.properties).not.toHaveProperty("$title");
    expect(scrubbed?.properties).not.toHaveProperty("$el_text");
    expect(scrubbed?.properties.$pathname).toBe("/p");
  });

  it("redacts exception messages but keeps their type", () => {
    const scrubbed = scrubEvent(
      event({
        $exception_list: [{ type: "TypeError", value: "Cannot read Acme Corp" }],
        $exception_values: ["Cannot read Acme Corp"],
        $exception_message: "Cannot read Acme Corp",
      }),
    );
    const sent = JSON.stringify(scrubbed);
    expect(sent).not.toContain("Acme");
    expect(scrubbed?.properties.$exception_list).toEqual([{ type: "TypeError", value: "<redacted>" }]);
  });

  it("strips query strings from page URLs recorded inside replay snapshots", () => {
    const compressed = "\u001f\u008b\b\u0000binary";
    const scrubbed = scrubEvent({
      uuid: "u",
      event: "$snapshot",
      properties: {
        $snapshot_data: [
          { type: 4, data: { href: "https://app.lodge.dev/p/1?token=secret#row", width: 1280 } },
          { type: 5, data: { tag: "$url_changed", payload: { href: "https://app.lodge.dev/p/2?q=Acme" } } },
          { type: 3, data: { source: 0, texts: compressed } },
        ],
      },
    } as unknown as CaptureResult);
    const sent = JSON.stringify(scrubbed);
    expect(sent).not.toContain("secret");
    expect(sent).not.toContain("Acme");
    const snapshots = scrubbed?.properties.$snapshot_data as Array<{ data: Record<string, unknown> }>;
    expect(snapshots[0].data).toEqual({ href: "https://app.lodge.dev/p/1", width: 1280 });
    expect(snapshots[2].data.texts).toBe(compressed);
  });
});

describe("posthogConfig", () => {
  it("sends through the same-origin proxy and never loads remote scripts", () => {
    const config = posthogConfig({ sessionReplay: true, environment: "test" });
    expect(config.api_host).toBe("/ingest");
    expect(config.disable_external_dependency_loading).toBe(true);
    expect(config.capture_performance).toBe(false);
    expect(config.mask_all_text).toBe(true);
    expect(config.mask_all_element_attributes).toBe(true);
  });

  it("records replay only when the session allows it, with every input masked", () => {
    expect(posthogConfig({ sessionReplay: false, environment: "test" }).disable_session_recording).toBe(true);
    const config = posthogConfig({ sessionReplay: true, environment: "test" });
    expect(config.disable_session_recording).toBe(false);
    expect(config.session_recording?.maskAllInputs).toBe(true);
    expect(config.session_recording?.maskTextSelector).toBe("*");
    expect(config.session_recording?.blockClass).toBe(BLOCK_CLASS);
    expect(config.session_recording?.recordBody).toBe(false);
    expect(config.session_recording?.recordCrossOriginIframes).toBe(false);
  });
});
