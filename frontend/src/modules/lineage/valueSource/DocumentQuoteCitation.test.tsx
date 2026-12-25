// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PropertyDocumentCitation } from "@/modules/network-analysis/types";

vi.mock("@/lib/i18n", async (importOriginal) => {
  const format = (text: string, values: Record<string, unknown> = {}) =>
    text.replace(/\{(\w+)\}/g, (_m, key: string) => String(values[key] ?? `{${key}}`));
  return {
    ...(await importOriginal<typeof import("@/lib/i18n")>()),
    useI18n: () => ({ t: format }),
  };
});

import { DocumentQuoteCitation } from "./DocumentQuoteCitation";

const CITED: PropertyDocumentCitation = {
  document_id: "doc-1",
  document_title: "Discharge Permit",
  page_number: 14,
  chunk_id: "chunk-1",
  quote: "shall not exceed 120 gallons per minute",
  quote_withheld: false,
  verification: { status: "verified" },
};

describe("DocumentQuoteCitation", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(() => {
    act(() => root.unmount());
    host.remove();
  });

  function show(citation: PropertyDocumentCitation, href: string | null) {
    act(() => {
      root.render(
        createElement(MemoryRouter, null, createElement(DocumentQuoteCitation, { citation, href })),
      );
    });
  }

  it("names the page and document, links to it, and shows the verified quote", () => {
    show(CITED, "/projects/p/documents/doc-1/open?page=14");

    const link = host.querySelector("a");
    expect(link?.textContent).toBe("From page 14 of Discharge Permit");
    expect(link?.getAttribute("href")).toBe("/projects/p/documents/doc-1/open?page=14");
    expect(host.textContent).toContain("“shall not exceed 120 gallons per minute”");
    expect(host.textContent).toContain("Quote verified on this page");
  });

  it("shows the citation without its own link inside a link row", () => {
    show(CITED, null);

    expect(host.querySelector("a")).toBeNull();
    expect(host.textContent).toContain("From page 14 of Discharge Permit");
  });

  it("names neither the words nor the title for a reader who may not read the document", () => {
    show(
      { ...CITED, quote: null, document_title: null, quote_withheld: true },
      "/projects/p/documents/doc-1/open?page=14",
    );

    expect(host.querySelector("a")).toBeNull();
    expect(host.textContent).toContain("From page 14 of a document");
    expect(host.textContent).not.toContain("Discharge Permit");
    expect(host.textContent).not.toContain("gallons");
    expect(host.textContent).toContain("The quote is hidden because you cannot read this document.");
    expect(host.textContent).not.toContain("Quote verified");
  });
});
