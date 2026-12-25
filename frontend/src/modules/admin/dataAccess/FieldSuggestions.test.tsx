// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { expect, it } from "vitest";
import { SuggestedInput } from "./SuggestedInput";
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

it("offers named schema choices with keyboard selection and keeps manual names", async () => {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  function Harness() {
    const [value, setValue] = useState("");
    return (
      <SuggestedInput
        aria-label="Measured property"
        value={value}
        onValueChange={setValue}
        choices={[
          { id: "score", name: "Score" },
          { id: "athlete_id", name: "Athlete" },
        ]}
      />
    );
  }
  try {
    await act(async () => root.render(<Harness />));
    const input = host.querySelector("input")!;
    await act(async () => input.focus());
    expect(host.querySelectorAll('[role="option"]')).toHaveLength(2);
    await act(async () =>
      input.dispatchEvent(
        new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }),
      ),
    );
    await act(async () =>
      input.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
      ),
    );
    expect(input.value).toBe("score");
    expect(input.getAttribute("aria-expanded")).toBe("false");
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});
