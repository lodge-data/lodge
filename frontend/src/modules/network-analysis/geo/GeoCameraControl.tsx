import { IconNavigationFilled } from "@tabler/icons-react";

import { Slider } from "@/components/ui/slider";
import { HeaderIconButton } from "../HeaderIconButton";
import { isBearingNorth, MAX_PITCH, normalizeBearing } from "./geoCamera";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface GeoCameraControlProps {
  /** Current camera pitch in degrees, from the pane's view state. */
  pitch: number;
  /** Current camera bearing in degrees. May be unfolded -- deck accumulates it
   *  across repeated drags -- so it is normalized before it is drawn. */
  bearing: number;
  onPitchChange: (pitch: number) => void;
  onBearingChange: (bearing: number) => void;
}

/**
 * Pitch and bearing for the geographic pane.
 *
 * There is deliberately no 3D/flat toggle. The scene is 3D; what this exposes
 * is where the camera stands in it, which is a different question and one the
 * operator genuinely has to be able to answer -- a pitched camera hides what
 * is behind a ridge, and a rotated one makes north an assumption rather than a
 * given.
 *
 * The compass is the more important of the two. Rotation is the easiest camera
 * state to enter by accident (a two-finger drag does it) and the hardest to
 * notice afterwards, because a map with no coastline in frame looks the same
 * at every bearing. So the needle always shows the true heading and the
 * control announces when it is not north, rather than only offering a reset.
 *
 * It is never DISABLED at north, even though the reset would be a no-op there.
 * A control that is inert in the state it spends most of its life in is the
 * shape this pane just deleted an extrude button for: present, clickable-
 * looking and structurally unable to do anything. An idempotent click costs
 * nothing, and the label still carries the reading.
 */
export function GeoCameraControl({
  pitch,
  bearing,
  onPitchChange,
  onBearingChange,
}: GeoCameraControlProps) {
  const { t: i18nT } = useI18n();
  const heading = normalizeBearing(bearing);
  const north = isBearingNorth(heading);
  const pitchDegrees = Math.round(pitch);

  return (
    <div
      className="flex shrink-0 items-center gap-1.5"
      data-testid="geo-camera-control"
    >
      <HeaderIconButton
        label={
          north
            ? defineSourceText("Oriented north")
            : defineSourceText("Rotated {value0}° — reset to north", { value0: Math.abs(Math.round(heading)) })
        }
        variant={north ? "ghost" : "secondary"}
        aria-pressed={!north}
        data-testid="geo-compass"
        onClick={() => onBearingChange(0)}
      >
        {/* The needle carries the reading. Rotating the icon by the NEGATIVE
         *  heading is what makes it point at where north actually is on the
         *  canvas rather than at where the camera is facing. */}
        <IconNavigationFilled
          className="h-3.5 w-3.5"
          style={{ transform: `rotate(${-heading}deg)` }}
        />
      </HeaderIconButton>

      <div className="flex shrink-0 items-center gap-1 text-caption text-muted-foreground">
        <span className="">{i18nT("Tilt")}</span>
        <Slider
          min={0}
          max={MAX_PITCH}
          step={1}
          value={[pitchDegrees]}
          onValueChange={(values) => {
            const next = values[0];
            if (typeof next === "number") onPitchChange(next);
          }}
          aria-label={i18nT("Camera tilt in degrees")}
          data-testid="geo-pitch-slider"
          className="w-16"
        />
        {/* Tabular numerals so the label does not reflow while dragging. */}
        <span className="w-6 text-right tabular-nums">
          {i18nT("{value0}°", { value0: pitchDegrees })}
        </span>
      </div>
    </div>
  );
}
