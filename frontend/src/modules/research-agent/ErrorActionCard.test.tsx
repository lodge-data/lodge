import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import { ErrorActionCard } from "./ErrorActionCard";

/** No jsdom/@testing-library in this repo, so the card is pinned via
 *  static-markup rendering (initial state; effects do not run). The
 *  countdown's tick/fire/cancel semantics are pinned separately in
 *  streamErrorModel.test.ts with fake timers. */
describe("ErrorActionCard", () => {
  it("renders an armed rate-limit card with a visible countdown and cancel", () => {
    const html = renderToStaticMarkup(
      <ErrorActionCard
        message="The selected model provider rejected the request because of a quota or rate-limit error."
        detail="Error code: 429 - Too Many Requests"
        kind="rate_limit"
        autoRetry
        canRetry
        onRetry={() => undefined}
      />,
    );
    expect(html).toContain("Hit the model provider&#x27;s rate limit");
    expect(html).toContain("Retrying in 60s");
    expect(html).toContain("Cancel");
    expect(html).toContain("Copy details");
    expect(html).toContain('data-error-kind="rate_limit"');
    expect(html).toContain("Technical details");
    expect(html).toContain("Error code: 429 - Too Many Requests");
    expect(html).not.toContain(">Retry<");
  });

  it("shows a disabled manual retry while the stream is still open", () => {
    const html = renderToStaticMarkup(
      <ErrorActionCard
        message="Rate limited."
        detail={null}
        kind="rate_limit"
        autoRetry
        canRetry={false}
        onRetry={() => undefined}
      />,
    );
    // Not armed yet (canRetry false): no countdown, manual Retry is
    // rendered but disabled until the stream fully closes.
    expect(html).not.toContain("Retrying in");
    expect(html).toContain(">Retry<");
    expect(html).toContain("disabled");
  });

  it("renders one-click retry plus copy details for non-rate-limit kinds", () => {
    const html = renderToStaticMarkup(
      <ErrorActionCard
        message="The connection to Lodge dropped before the run finished."
        detail="Failed to fetch"
        kind="network"
        autoRetry={false}
        canRetry
        onRetry={() => undefined}
      />,
    );
    expect(html).toContain("Connection dropped mid-run");
    expect(html).toContain(">Retry<");
    expect(html).toContain("Copy details");
    expect(html).not.toContain("Retrying in");
    expect(html).not.toContain("Cancel");
  });

  it("does not mislabel a provider context failure as a connection drop", () => {
    const html = renderToStaticMarkup(
      <ErrorActionCard
        message="The conversation exceeded the model context limit."
        detail="context_length_exceeded"
        kind="context_length"
        autoRetry={false}
        canRetry
        onRetry={() => undefined}
      />,
    );
    expect(html).toContain("The model context could not be compacted");
    expect(html).not.toContain("Connection dropped mid-run");
  });

  it("never arms the countdown for history-replayed errors", () => {
    const html = renderToStaticMarkup(
      <ErrorActionCard
        message="Rate limited."
        detail={null}
        kind="rate_limit"
        autoRetry={false}
        canRetry
        onRetry={() => undefined}
      />,
    );
    expect(html).not.toContain("Retrying in");
    expect(html).toContain(">Retry<");
  });

  it("omits retry entirely when no retry pipeline is available", () => {
    const html = renderToStaticMarkup(
      <ErrorActionCard
        message="The run failed unexpectedly."
        detail={null}
        kind="internal"
        autoRetry={false}
        canRetry={false}
      />,
    );
    expect(html).toContain("The run hit an error");
    expect(html).not.toContain(">Retry<");
    expect(html).not.toContain("Technical details");
    expect(html).toContain("Copy details");
  });
});

describe("ErrorActionCard for a used-up free AI allowance", () => {
  it("offers an AI key of the organization's own and an upgrade, never a retry", () => {
    const message =
      "Your free workspace used this month's AI. Connect your own AI key or upgrade to keep going.";
    const html = renderToStaticMarkup(
      <ErrorActionCard
        message={message}
        detail={null}
        kind="free_ai_limit_reached"
        autoRetry={false}
        canRetry
        onRetry={() => undefined}
      />,
    );
    expect(html).toContain("This month&#x27;s included AI is used up");
    expect(html).toContain("Your free workspace used this month&#x27;s AI.");
    expect(html).toMatch(/href="\/admin\/ai"[^>]*>Use your own AI key</);
    expect(html).toMatch(/href="\/admin\/billing-usage"[^>]*>Upgrade</);
    expect(html).not.toContain(">Retry<");
    expect(html).not.toContain("Open AI settings");
  });

  it("renders the same card on a Growth trial, with the server's trial sentence", () => {
    const message =
      "Your Growth trial used this month's AI. Connect your own AI key or choose a plan to keep going.";
    const html = renderToStaticMarkup(
      <ErrorActionCard
        message={message}
        detail={null}
        kind="free_ai_limit_reached"
        autoRetry={false}
        canRetry
        onRetry={() => undefined}
      />,
    );
    expect(html).toContain("This month&#x27;s included AI is used up");
    expect(html).toContain("Your Growth trial used this month&#x27;s AI.");
    expect(html).not.toContain("free workspace");
    expect(html).toMatch(/href="\/admin\/ai"[^>]*>Use your own AI key</);
    expect(html).toMatch(/href="\/admin\/billing-usage"[^>]*>Upgrade</);
    expect(html).not.toContain(">Retry<");
  });
});
