import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { GeoTemporalController } from "./GeoTemporalController";
import { useGeoTimelineControls } from "./useGeoTimelineControls";
import { useGeoTemporalController } from "./useGeoTemporalController";
import type { RecordedTimeDomain } from "./geoRecordedTime";

const first = Date.UTC(2006, 7, 4) / 1000;
const last = Date.UTC(2024, 3, 12) / 1000;

function renderMap({ allTime = true, domain = [first, last], simulation = false }:
  { allTime?: boolean; domain?: RecordedTimeDomain | null; simulation?: boolean } = {}) {
  const setAllTime = vi.fn();
  let result!: ReturnType<typeof useGeoTimelineControls>;
  let original!: ReturnType<typeof useGeoTemporalController>;
  function Harness() {
    original = useGeoTemporalController({
      start_epoch_seconds: 1_700_000_000, end_epoch_seconds: 1_700_003_600,
      playhead_epoch_seconds: 1_700_001_800, rate: 60,
    });
    original.setCustomWindow = vi.fn(() => true);
    original.setPlayhead = vi.fn();
    original.togglePlayback = vi.fn();
    original.goLive = vi.fn();
    if (simulation) original.simulation = {
      actionEntityId: "plan", label: "Plan", courses: [],
      startEpochSeconds: 1_700_000_000, endEpochSeconds: 1_700_003_600,
    };
    result = useGeoTimelineControls("project-a", original, allTime, setAllTime, domain);
    return <GeoTemporalController controller={result.controls}
      allTime={result.allTimeControl} collapsed={false} onCollapsedChange={() => {}} />;
  }
  const markup = renderToStaticMarkup(<Harness />);
  return { markup, result, original, setAllTime };
}

describe("map timeline overview", () => {
  it("renders the recorded first/last dates without writing the query clock", () => {
    const { markup, result, original } = renderMap();
    expect(result.controls.selection.startEpochSeconds).toBe(first);
    expect(result.controls.selection.endEpochSeconds).toBe(last);
    expect(markup).toContain(`aria-valuemin="${first}"`);
    expect(markup).toContain(`aria-valuemax="${last}"`);
    expect(original.setCustomWindow).not.toHaveBeenCalled();
    expect(result.controls.getPersistedSelection()).toEqual(original.getPersistedSelection());
  });
  it("transfers the whole displayed range before scrubbing or playing", () => {
    const { result, original, setAllTime } = renderMap();
    result.controls.setPlayhead(first + 100);
    expect(original.setCustomWindow).toHaveBeenCalledWith(first, last);
    expect(original.setPlayhead).toHaveBeenCalledWith(first + 100);
    expect(setAllTime).toHaveBeenCalledWith(false);
    result.controls.togglePlayback();
    expect(original.togglePlayback).toHaveBeenCalledOnce();
  });
  it("preserves explicit replay and simulation ranges", () => {
    for (const options of [{ allTime: false }, { simulation: true }]) {
      const { result, original } = renderMap(options);
      expect(result.controls.selection).toBe(original.selection);
    }
  });
  it("leaves all-time enabled after an invalid custom range", () => {
    const { result, original, setAllTime } = renderMap();
    vi.mocked(original.setCustomWindow).mockReturnValue(false);
    expect(result.controls.setCustomWindow(last, first)).toBe(false);
    expect(setAllTime).not.toHaveBeenCalled();
  });
  it("uses the recorded range when toggling from all time to replay", () => {
    const { result, original, setAllTime } = renderMap();
    result.allTimeControl.onChange(false);
    expect(original.setCustomWindow).toHaveBeenCalledWith(first, last);
    expect(setAllTime).toHaveBeenCalledWith(false);
  });
  it("retains the existing clock when there are no recorded dates", () => {
    const { result, original } = renderMap({ domain: null });
    expect(result.controls.selection).toBe(original.selection);
  });
  it("shows a single recorded instant without inventing a range or a broken slider", () => {
    const { result, markup } = renderMap({ domain: [first, first] });
    expect(result.controls.selection.startEpochSeconds).toBe(first);
    expect(result.controls.selection.endEpochSeconds).toBe(first);
    expect(markup).not.toContain('role="slider"');
    expect(markup).not.toContain("NaN");
    expect(markup).toMatch(/aria-label="Play replay"[^>]*disabled/);
  });
  it("lets Live choose now without turning history into the live query window", () => {
    const { result, original, setAllTime } = renderMap();
    result.controls.goLive();
    expect(original.goLive).toHaveBeenCalledOnce();
    expect(original.setCustomWindow).not.toHaveBeenCalled();
    expect(setAllTime).toHaveBeenCalledWith(false);
  });
});
