import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { ReviewFieldEditor } from "@/modules/approvals/ReviewFieldEditor";
import type { ReviewField } from "@/modules/approvals/operationReview";

const requests = [
  {
    name: "Renew CLEANLINESS-TEST qualification for BR-1042",
    status: "open",
    rationale: "Renew the qualification and record a current observation.",
    external_system: "Lodge Build Readiness",
  },
];

const field: ReviewField = {
  key: "parameter:requests",
  scope: "parameter",
  name: "requests",
  label: "Requests",
  readonly: false,
  original: requests,
  text: JSON.stringify(requests),
};

describe("ReviewFieldEditor", () => {
  it("renders structured operation inputs as labeled fields instead of JSON", () => {
    const html = renderToStaticMarkup(
      <ReviewFieldEditor
        field={field}
        value={field.text}
        disabled={false}
        onChange={() => {}}
      />,
    );

    expect(html).toContain("Requests");
    expect(html).toContain("Renew CLEANLINESS-TEST qualification");
    expect(html).toContain("Rationale");
    expect(html).toContain("Destination");
    expect(html).toContain("<textarea");
    expect(html).not.toContain("&quot;name&quot;");
    expect(html).not.toContain("[{&quot;");
  });

  it("keeps primitive values in the compact field editor", () => {
    const html = renderToStaticMarkup(
      <ReviewFieldEditor
        field={{ ...field, original: "open", text: "open" }}
        value="open"
        disabled={false}
        onChange={() => {}}
      />,
    );
    expect(html).toContain('value="open"');
    expect(html).not.toContain("Destination");
  });

  it("uses the nested schema enum for a sourcing request status", () => {
    const html = renderToStaticMarkup(
      <ReviewFieldEditor
        field={{
          ...field,
          schema: {
            type: "array",
            items: {
              type: "object",
              properties: {
                status: {
                  type: "string",
                  enum: ["draft", "open", "cancelled", "fulfilled"],
                },
              },
            },
          },
        }}
        value={field.text}
        disabled={false}
        onChange={() => {}}
      />,
    );

    expect(html).toContain('<select aria-label="Status"');
    expect(html).toContain('<option value="1" selected="">open</option>');
    expect(html).toContain('<option value="3">fulfilled</option>');
    expect(html).not.toContain('<input aria-label="Status"');
  });

  it("shows a declared outcome as text rather than an editable status control", () => {
    const html = renderToStaticMarkup(
      <ReviewFieldEditor
        field={{
          ...field,
          schema: {
            type: "array",
            items: {
              type: "object",
              properties: {
                status: {
                  type: "string",
                  title: "Status after approval",
                  const: "open",
                  readOnly: true,
                },
              },
            },
          },
        }}
        value={field.text}
        disabled={false}
        onChange={() => {}}
      />,
    );
    expect(html).toContain("Status after approval");
    expect(html).toContain('<output aria-label="Status"');
    expect(html).not.toContain('<select aria-label="Status"');
    expect(html).not.toContain('<input aria-label="Status"');
  });
});
