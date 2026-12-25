import AnnotatedScreenshot from './AnnotatedScreenshot';
import type {ScreenshotCallout} from './AnnotatedScreenshot';
import screenshots from '@site/src/screenshot-manifest.json';

interface CapturedScreenshot {
  src: string;
  alt: string;
  callouts: ScreenshotCallout[];
}

const captured: Record<string, CapturedScreenshot> = screenshots;

interface ScreenshotProps {
  id: string;
  caption: string;
}

// Renders a screenshot produced by screenshots/capture.mjs. The image path,
// alt text, and callout positions all come from the capture manifest, so a
// page never carries hand-measured coordinates that drift from the image.
export default function Screenshot({id, caption}: ScreenshotProps) {
  const shot = captured[id];
  if (!shot) {
    throw new Error(`Screenshot "${id}" is not in src/screenshot-manifest.json. Run screenshots/capture.mjs.`);
  }
  return <AnnotatedScreenshot src={shot.src} alt={shot.alt} caption={caption} callouts={shot.callouts} />;
}
