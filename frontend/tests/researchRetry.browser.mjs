/** Exercise the real Retry card, replay hook, and stream request in a browser. */
export default async function verifyResearchRetry(page) {
  await page.clock.install();
  await page.evaluate(async () => {
    const React = (await import('/node_modules/.vite/deps/react.js')).default;
    const client = await import('/node_modules/.vite/deps/react-dom_client.js');
    const { useResearchStream } = await import('/src/hooks/useResearchStream.ts');
    const { useResearchMessageReplay } = await import('/src/modules/research-agent/useResearchMessageReplay.ts');
    const { ErrorActionCard } = await import('/src/modules/research-agent/ErrorActionCard.tsx');
    const { setApiFetchTransport } = await import('/src/api/client.ts');
    const state = window.retryTest = { requests: [], fail: false, hold: false, release: null };
    state.initial = [
      { id: 'user-original', role: 'user', blocks: [{ type: 'text', text: 'Research and save every record' }] },
      { id: 'failed-turn', role: 'assistant', blocks: [
        { type: 'text', text: 'Saved the first record' },
        { type: 'tool_result', tool: 'save_record', toolCallId: 'write-1', result: { saved: true }, isError: false },
        { type: 'error', message: 'Rate limited', detail: '429', kind: 'rate_limit', autoRetry: false },
      ] },
    ];
    setApiFetchTransport(async (path, init) => {
      if (path !== '/research/stream' && !path.endsWith('/truncate')) return new Response('{}');
      state.requests.push({ path, body: init.body ? JSON.parse(init.body) : null });
      if (state.hold) await new Promise(resolve => state.release = resolve);
      if (path.endsWith('/truncate')) return new Response(null, { status: 204 });
      if (state.fail) return new Response('{}', { status: 503 });
      const events = [
        ['text_final', { text: 'Finished remaining records' }],
        ['assistant_message', { id: 'resumed-' + state.requests.length }],
        ['done', {}],
      ].map(([type, data]) => `event: ${type}\ndata: ${JSON.stringify(data)}\n\n`).join('');
      return new Response(events, { headers: { 'Content-Type': 'text/event-stream' } });
    });
    document.body.innerHTML = '<div id="retry-test"></div>';
    function Harness() {
      const stream = useResearchStream();
      state.stream = stream;
      const replay = useResearchMessageReplay({ ...stream, conversationId: 'conversation-1', projectId: 'project-1', setComposerInput() {} });
      state.replay = replay;
      return React.createElement(React.Fragment, null,
        React.createElement('div', { id: 'progress' }, stream.messages.flatMap(message => message.blocks.filter(b => b.type === 'text').map(b => b.text)).join('\n')),
        ...stream.messages.flatMap(message => message.blocks.filter(b => b.type === 'error').map((block, index) =>
          React.createElement(ErrorActionCard, { ...block, key: message.id + index, canRetry: !stream.isStreaming, onRetry: () => replay.handleRetryMessage(message.id) }))),
      );
    }
    state.root = (client.createRoot ?? client.default.createRoot)(document.getElementById('retry-test'));
    state.root.render(React.createElement(Harness));
  });
  try {
    await page.waitForFunction(() => window.retryTest?.stream);
    await page.evaluate(() => window.retryTest.stream.setMessages(window.retryTest.initial));
    await page.getByRole('button', { name: 'Retry', exact: true }).click();
    await page.waitForFunction(() => window.retryTest.stream.messages.some(m => m.id === 'resumed-1'));
    await page.evaluate(() => {
      const s = window.retryTest;
      if (s.requests.length !== 1 || s.requests[0].path !== '/research/stream' || !s.requests[0].body.resume_checkpoint) throw new Error('Retry rewound or failed to request a checkpoint resume');
      if (s.stream.messages.filter(m => m.role === 'user').length !== 1 || !s.stream.messages.some(m => m.id === 'failed-turn' && m.blocks.some(b => b.type === 'tool_result'))) throw new Error('Retry lost saved progress or duplicated the user request');
      s.fail = true;
    });
    await page.getByRole('button', { name: 'Retry', exact: true }).first().click();
    await page.waitForFunction(() => window.retryTest.requests.length === 2 && !window.retryTest.stream.isStreaming);
    await page.evaluate(() => {
      const s = window.retryTest;
      if (!s.stream.messages.some(m => m.id === 'failed-turn') || !s.stream.messages.at(-1).blocks.some(b => b.type === 'error')) throw new Error('Failed resume lost progress or failed to render an error');
      s.fail = false; s.hold = true;
      void s.replay.handleRetryMessage('failed-turn');
      void s.replay.handleRetryMessage('failed-turn');
    });
    await page.waitForFunction(() => window.retryTest.requests.length === 3 && window.retryTest.release);
    await page.evaluate(() => { const s = window.retryTest; s.hold = false; s.release(); });
    await page.waitForFunction(() => !window.retryTest.stream.isStreaming);
    await page.evaluate(() => {
      const s = window.retryTest;
      if (s.requests.length !== 3) throw new Error('Double-click started duplicate retries');
      s.stream.setMessages(s.initial.map(m => ({ ...m, id: m.role === 'assistant' ? 'failed-auto' : m.id, blocks: m.blocks.map(b => b.type === 'error' ? { ...b, autoRetry: true } : b) })));
    });
    await page.getByText('Retrying in 60s', { exact: false }).waitFor();
    await page.clock.runFor(61_000);
    await page.waitForFunction(() => window.retryTest.requests.length === 4 && !window.retryTest.stream.isStreaming);
    await page.evaluate(() => {
      const s = window.retryTest;
      if (s.requests.some(r => r.path.endsWith('/truncate') || !r.body.resume_checkpoint)) throw new Error('Automatic retry used destructive replay');
      s.stream.setMessages([{ id: 'user-replay', role: 'user', blocks: [{ type: 'text', text: 'Original prompt' }] }]);
    });
    await page.waitForFunction(() => window.retryTest.stream.messages[0]?.id === 'user-replay');
    await page.evaluate(() => window.retryTest.replay.handleRetryMessage('user-replay'));
    await page.waitForFunction(() => window.retryTest.requests.length === 6 && !window.retryTest.stream.isStreaming);
    await page.evaluate(() => {
      const requests = window.retryTest.requests;
      if (!requests[4].path.endsWith('/user-replay/truncate') || requests[5].body.question !== 'Original prompt' || requests[5].body.resume_checkpoint) throw new Error('Explicit user-message replay changed');
    });
    return { manualResume: true, autoResume: true, preservedProgress: true, failedResume: true, doubleClickGuard: true, explicitReplay: true };
  } finally {
    await page.evaluate(async () => {
      window.retryTest.root.unmount();
      const { setApiFetchTransport } = await import('/src/api/client.ts');
      setApiFetchTransport(null);
      delete window.retryTest;
    });
  }
}
