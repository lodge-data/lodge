import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import { createPortal } from "react-dom";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { useIsMobile } from "@/hooks/useMediaQuery";
import { padded, placeCard, TOUR_LAYER, type Box } from "./tourGeometry";
import { stopTour } from "./tourStore";
import { SETUP_NAV, TOUR_STEPS } from "./tourSteps";
import { useTourTarget } from "./useTourTarget";

const DIM = "fixed z-[200] bg-black/50";
const CARD_FALLBACK = { width: 320, height: 180 };

function viewport() {
  return { width: window.innerWidth, height: window.innerHeight };
}

/** Dims everything except the hole. Clicks outside the hole are swallowed;
 * the hole itself is clickable only when the step asks for a click. */
function Spotlight({ hole, clickable }: { hole: Box | null; clickable: boolean }) {
  const layer = { [TOUR_LAYER]: "" };
  if (!hole) return <div aria-hidden {...layer} className={`${DIM} inset-0`} />;
  const bottom = hole.top + hole.height;
  const right = hole.left + hole.width;
  const panes: CSSProperties[] = [
    { top: 0, left: 0, right: 0, height: Math.max(hole.top, 0) },
    { top: bottom, left: 0, right: 0, bottom: 0 },
    { top: hole.top, left: 0, width: Math.max(hole.left, 0), height: hole.height },
    { top: hole.top, left: right, right: 0, height: hole.height },
  ];
  return (
    <>
      {panes.map((style, index) => (
        <div key={index} aria-hidden {...layer} className={DIM} style={style} />
      ))}
      <div
        aria-hidden
        {...layer}
        className={`fixed z-[200] rounded-md ring-2 ring-primary ${clickable ? "pointer-events-none" : ""}`}
        style={{ top: hole.top, left: hole.left, width: hole.width, height: hole.height }}
      />
    </>
  );
}

export function ProductTour() {
  const { t } = useI18n();
  const phone = useIsMobile();
  const steps = useMemo(
    () => (phone ? TOUR_STEPS.filter((item) => !item.wideOnly) : TOUR_STEPS),
    [phone],
  );
  const [index, setIndex] = useState(0);
  const forward = useRef(true);
  const cardRef = useRef<HTMLDivElement>(null);
  const [cardSize, setCardSize] = useState(CARD_FALLBACK);
  const [view, setView] = useState(viewport);
  const titleId = useId();
  const step = steps[Math.min(index, steps.length - 1)];
  const last = index >= steps.length - 1;
  const [setupPending, setSetupPending] = useState(false);

  const { box, state } = useTourTarget(step);

  const end = stopTour;
  const move = useCallback(
    (delta: 1 | -1) => {
      forward.current = delta === 1;
      const next = index + delta;
      if (next >= steps.length) end();
      else setIndex(Math.max(next, 0));
    },
    [end, index, steps.length],
  );

  // Next on a "click this" step clicks it, so the place opens exactly as a
  // person's click would; the click listener below then moves the tour on.
  // The last step hands an unfinished project to its setup checklist.
  const next = useCallback(() => {
    if (last) {
      end();
      document.querySelector<HTMLElement>(SETUP_NAV)?.click();
      return;
    }
    const target = step.advanceOnClick && step.target
      ? document.querySelector<HTMLElement>(step.target)
      : null;
    if (target) target.click();
    else move(1);
  }, [last, step, move, end]);

  useEffect(() => {
    if (last) setSetupPending(document.querySelector(SETUP_NAV) !== null);
  }, [last]);

  // An optional step whose target never appeared is passed over in the
  // direction the person was going.
  useEffect(() => {
    if (state === "missing" && step.optional) move(forward.current ? 1 : -1);
  }, [state, step, move]);

  useEffect(() => {
    cardRef.current?.focus();
  }, [index]);

  // The card's height follows its text, so measure it per step and per state.
  useLayoutEffect(() => {
    const card = cardRef.current;
    if (!card) return;
    const size = { width: card.offsetWidth, height: card.offsetHeight };
    setCardSize((previous) =>
      previous.width === size.width && previous.height === size.height ? previous : size,
    );
  }, [index, state, view]);

  useEffect(() => {
    const onResize = () => setView(viewport());
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") end();
      else if (event.key === "ArrowRight") next();
      else if (event.key === "ArrowLeft") move(-1);
    };
    window.addEventListener("resize", onResize);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("resize", onResize);
      window.removeEventListener("keydown", onKey);
    };
  }, [end, move, next]);

  // A click on the spotlit element does what it normally does and moves on.
  useEffect(() => {
    if (!step.advanceOnClick || !step.target) return;
    const selector = step.target;
    const onClick = (event: MouseEvent) => {
      if (event.target instanceof Element && event.target.closest(selector)) {
        window.setTimeout(() => move(1), 0);
      }
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [step, move]);

  const hole = box ? padded(box) : null;
  const position = placeCard(hole, cardSize, view);
  const waiting = state === "waiting";

  return createPortal(
    <>
      <Spotlight hole={hole} clickable={Boolean(step.advanceOnClick)} />
      <div
        ref={cardRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        data-testid="product-tour"
        {...{ [TOUR_LAYER]: "" }}
        data-step={step.id}
        className="fixed z-[201] flex w-[min(320px,calc(100vw-32px))] flex-col gap-2 rounded-lg border border-border bg-popover p-4 text-popover-foreground shadow-xl outline-none transition-[top,left] duration-200"
        style={position}
      >
        <div className="flex items-baseline justify-between gap-3">
          <h2 id={titleId} className="min-w-0 break-words text-sm font-semibold">
            {t(step.title)}
          </h2>
          <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
            {t("{value0} of {value1}", {
              value0: index + 1,
              value1: steps.length,
            })}
          </span>
        </div>
        <p className="break-words text-sm text-muted-foreground" aria-live="polite">
          {waiting ? t("Opening…") : t(step.body)}
        </p>
        <div className="mt-1 flex items-center gap-2">
          {last ? null : (
            <Button size="sm" variant="ghost" onClick={end}>
              {t("Skip tour")}
            </Button>
          )}
          <span className="flex-1" />
          {index > 0 ? (
            <Button size="sm" variant="outline" onClick={() => move(-1)}>
              {t("Back")}
            </Button>
          ) : null}
          <Button size="sm" onClick={next}>
            {last
              ? setupPending
                ? t("Go to setup")
                : t("Done")
              : index === 0
                ? t("Show me around")
                : t("Next")}
          </Button>
        </div>
      </div>
    </>,
    document.body,
  );
}
