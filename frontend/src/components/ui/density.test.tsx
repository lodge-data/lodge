// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { DensityProvider } from "./density";
import { useDensity, type Density } from "./density-context";
import { mount } from "./__tests__/mount";

function Probe({ override }: { override?: Density }) {
  return <span>{useDensity(override)}</span>;
}

describe("density", () => {
  it("is comfortable by default", async () => {
    const { host } = await mount(<Probe />);
    expect(host.textContent).toBe("comfortable");
  });

  it("comes from the nearest provider, and a prop wins", async () => {
    const { host } = await mount(
      <DensityProvider density="compact">
        <Probe />
        <Probe override="comfortable" />
      </DensityProvider>,
    );
    expect(host.textContent).toBe("compactcomfortable");
  });
});
