// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { Field, fieldClass, inputClass } from "./field";
import { mount, query } from "./__tests__/mount";

describe("Field", () => {
  it("labels its control and shows help under it", async () => {
    const { host } = await mount(
      <Field label="Name" help="Shown to members">
        <input className={fieldClass} />
      </Field>,
    );
    const label = query(host, "label");
    expect(label.textContent).toBe("NameShown to members");
    expect(label.querySelector("input")).not.toBeNull();
  });

  it("fills the field while the plain input sizes itself", () => {
    expect(fieldClass).toContain("w-full");
    expect(inputClass).not.toContain("w-full");
  });
});
