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
import { useNavigate } from "react-router-dom";

import { useI18n } from "@/lib/i18n";
import { useIsMobile } from "@/hooks/useMediaQuery";
import { cornerCard, padded, placeCard, TOUR_LAYER, type Box } from "./tourGeometry";
import { currentBuiltTour, stopTour } from "./tourStore";
import { BUILT_TOUR_STEPS, SETUP_NAV, TOUR_STEPS } from "./tourSteps";
import { useTourTarget } from "./useTourTarget";
import "./tour.css";

const DIM = "lt-dim fixed z-[200]";
const CARD_FALLBACK = { width: 340, height: 220 };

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
        className={`lt-ring fixed z-[200] ${clickable ? "pointer-events-none" : ""}`}
        style={{ top: hole.top, left: hole.left, width: hole.width, height: hole.height }}
      />
    </>
  );
}

export function ProductTour() {
  const { t } = useI18n();
  const phone = useIsMobile();
  const [built] = useState(currentBuiltTour);
  const steps = useMemo(() => {
    const all = built
      ? BUILT_TOUR_STEPS.filter(
          (item) =>
            (!item.app || built.appPath) &&
            (item.chatHere === undefined || item.chatHere === built.chatHere),
        )
      : TOUR_STEPS;
    return phone ? all.filter((item) => !item.wideOnly) : all;
  }, [built, phone]);
  const names = { value0: built?.aiName ?? "" };
  const [index, setIndex] = useState(0);
  const forward = useRef(true);
  const cardRef = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();
  const openApp = useCallback(() => {
    if (built?.appPath) navigate(built.appPath);
  }, [built, navigate]);
  const [cardSize, setCardSize] = useState(CARD_FALLBACK);
  const [view, setView] = useState(viewport);
  const titleId = useId();
  const step = steps[Math.min(index, steps.length - 1)];
  const last = index >= steps.length - 1;
  const [setupPending, setSetupPending] = useState(false);

  const { box, state } = useTourTarget(step, openApp);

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
      if (!built) document.querySelector<HTMLElement>(SETUP_NAV)?.click();
      return;
    }
    const target = step.advanceOnClick && step.target
      ? document.querySelector<HTMLElement>(step.target)
      : null;
    if (target) target.click();
    else move(1);
  }, [built, last, step, move, end]);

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
  const position =
    step.corner && hole ? cornerCard(cardSize, view) : placeCard(hole, cardSize, view);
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
        className="lt-card fixed z-[201]"
        style={position}
      >
        <div className="lt-inner">
          {step.picture ? (
            <div className="lt-picture" aria-hidden>
              <img key={step.id} src={`/welcome/clay/portrait-${step.picture}.webp`} alt="" />
            </div>
          ) : null}
          <div className="lt-text" key={step.id}>
            <span>
              {t("{value0} of {value1}", {
                value0: index + 1,
                value1: steps.length,
              })}
            </span>
            <h2 id={titleId}>{t(step.title, names)}</h2>
            <p aria-live="polite">{waiting ? t("Opening…") : t(step.body, names)}</p>
          </div>
          <div className="lt-actions">
            {last ? null : (
              <button type="button" onClick={end}>
                {t("Skip tour")}
              </button>
            )}
            <span />
            {index > 0 ? (
              <button type="button" onClick={() => move(-1)}>
                {t("Back")}
              </button>
            ) : null}
            {last && built?.aiLink ? (
              <a href={built.aiLink} target="_blank" rel="noreferrer" onClick={end}>
                {t("Open {value0}", names)}
              </a>
            ) : null}
            <button type="button" data-main onClick={next}>
              {last
                ? setupPending && !built
                  ? t("Go to setup")
                  : t("Done")
                : index === 0
                  ? t("Show me around")
                  : t("Next")}
            </button>
          </div>
        </div>
      </div>
    </>,
    document.body,
  );
}
