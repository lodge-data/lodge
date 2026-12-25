/** Run with a Playwright page on the Vite origin; no model calls are made. */
export default async function verifyAgentModelSelection(page) {
  await page.evaluate(async () => {
    const React = (await import('/node_modules/.vite/deps/react.js')).default;
    const client = await import('/node_modules/.vite/deps/react-dom_client.js');
    const { ComposerControls } = await import('/src/modules/research-agent/ComposerControls.tsx');
    const { useAgentRunSettings, readAgentRunSettings } = await import('/src/modules/research-agent/useAgentRunSettings.ts');
    const { setApiFetchTransport } = await import('/src/api/client.ts');
    const state = window.modelSelectionTest = {
      rows: ['chatgpt_codex', 'openai'].map(provider => ({
        provider, model_id: 'shared', display_name: provider,
        supports_vision: true, context_window: 128000, is_default: provider === 'openai',
      })),
      pending: [], hold: false, fail: false,
      read: readAgentRunSettings,
    };
    setApiFetchTransport(async (path, init) => {
      if (path !== '/research/models') return new Response('{}', { status: 404 });
      if (state.hold) return await new Promise(resolve => state.pending.push({ resolve, signal: init.signal }));
      return new Response(JSON.stringify(state.rows), { status: state.fail ? 503 : 200 });
    });
    localStorage.setItem('lodge.agent.modelId', 'shared');
    document.body.innerHTML = '<div id="model-selection-test" style="position:fixed;bottom:60px;left:40px"></div>';
    function Harness() {
      const settings = useAgentRunSettings();
      state.settings = settings;
      return React.createElement(ComposerControls, {
        permissionMode: settings.permissionMode, onPermissionModeChange: settings.setPermissionMode,
        models: settings.models, modelId: settings.modelId, modelLabel: settings.modelLabel,
        onModelChange: settings.setModelId, onModelPickerOpen: settings.refreshModels,
      });
    }
    const createRoot = client.createRoot ?? client.default.createRoot;
    state.root = createRoot(document.getElementById('model-selection-test'));
    state.root.render(React.createElement(Harness));
  });
  try {
    await page.waitForFunction(() => window.modelSelectionTest.settings?.models.length === 2);
    if (await page.evaluate(() => window.modelSelectionTest.read().modelId) !== null) {
      throw new Error('Ambiguous legacy selection survived validation');
    }
    await page.getByRole('button', { name: 'openai', exact: true }).click();
    await page.getByRole('button', { name: /^openai openai/ }).click();
    if (await page.evaluate(() => window.modelSelectionTest.read().modelId) !== 'openai:shared') {
      throw new Error('The picker lost OpenAI provider identity');
    }
    await page.evaluate(() => {
      const state = window.modelSelectionTest;
      state.settings.setModelId('chatgpt_codex:shared');
      state.hold = true;
      void state.settings.refreshModels();
    });
    await page.waitForFunction(() => window.modelSelectionTest.pending.length === 1);
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('lodge:auth-boundary-changed', {
      detail: { authenticated: false },
    })));
    await page.waitForFunction(() => window.modelSelectionTest.pending.length === 2);
    await page.evaluate(() => {
      const state = window.modelSelectionTest;
      state.rows = state.rows.filter(row => row.provider === 'openai');
      state.pending[1].resolve(new Response(JSON.stringify(state.rows), { status: 200 }));
    });
    await page.waitForFunction(() => window.modelSelectionTest.settings.models.length === 1);
    await page.evaluate(() => {
      const state = window.modelSelectionTest;
      if (!state.pending[0].signal.aborted) throw new Error('Old model request was not cancelled');
      state.pending[0].resolve(new Response(JSON.stringify([{ provider: 'chatgpt_codex', model_id: 'shared' }]), { status: 200 }));
      state.hold = false;
    });
    await page.evaluate(async () => {
      // Flush the late response through the real apiFetch and hook continuations.
      await new Promise(resolve => setTimeout(resolve, 0));
      const state = window.modelSelectionTest;
      if (state.read().modelId !== null || state.settings.models.some(row => row.provider === 'chatgpt_codex')) {
        throw new Error('A stale admin response restored Codex after the auth boundary changed');
      }
      state.settings.setModelId('openai:shared');
      state.fail = true;
      await state.settings.refreshModels();
      if (state.read().modelId !== null) throw new Error('Unavailable selection persisted after refresh failed');
    });
    await page.waitForFunction(() => window.modelSelectionTest.settings.models.length === 0);
    return { providerIdentity: true, staleSelectionCleared: true, staleResponseIgnored: true, failedRefreshCleared: true };
  } finally {
    await page.evaluate(async () => {
      window.modelSelectionTest.root.unmount();
      const { setApiFetchTransport } = await import('/src/api/client.ts');
      setApiFetchTransport(null);
      delete window.modelSelectionTest;
    });
  }
}
