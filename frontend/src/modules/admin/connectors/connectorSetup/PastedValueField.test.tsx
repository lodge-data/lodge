import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { ConnectionSetupItem } from "@/api/types";
import { PastedValueField } from "./ConnectionFinishSetup";

const item: ConnectionSetupItem = {
  key: "connect_key",
  label: "Paste your DocuSign Connect key",
  value: null,
  instructions: "",
  status: "todo",
  can_apply: false,
  input: { secret: true, placeholder: "44 characters ending in =" },
};

describe("pasted setup value", () => {
  it("masks a secret and cannot be saved empty", () => {
    const html = renderToStaticMarkup(
      <PastedValueField
        item={item}
        input={item.input!}
        busy={false}
        saving={false}
        onSave={async () => true}
      />,
    );
    expect(html).toContain('type="password"');
    expect(html).toContain('aria-label="Paste your DocuSign Connect key"');
    expect(html).toContain("disabled");
  });
});
