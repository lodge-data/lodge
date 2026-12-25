#!/usr/bin/env node
// Full frontend navigation regression, with deterministic API responses.
// Usage: node scripts/smoke/smoke-home-workspace-panel.mjs http://127.0.0.1:<frontend-port>
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { execFileSync } from 'node:child_process';
const require = createRequire(import.meta.url);
const { chromium } = require('../frontend/node_modules/playwright');
const base = process.argv[2];
assert(base, 'Pass the frontend URL');
execFileSync(`${process.env.HOME}/.codex/bin/codex-browser-guard`, ['check'], { stdio: 'inherit' });
const project = '11111111-1111-4111-8111-111111111111';
const workspace = '22222222-2222-4222-8222-222222222222';
const conversationId = '33333333-3333-4333-8333-333333333333';
const stamp = '2026-10-09T12:00:00Z';
const conversation = { id: conversationId, title: 'Saved workspace chat', project_id: project, created_at: stamp, updated_at: stamp, active_tab_id: 'tab-one', message_count: 1 };
const tab = { id: 'tab-one', conversation_id: conversationId, position: 0, workspace_kind: 'transform', workspace_id: workspace, workspace_name: 'Panel verification', opened_at: stamp, is_active: true };
const browser = await chromium.launch({ headless: true, channel: process.env.PLAYWRIGHT_CHANNEL || undefined });
const page = await browser.newPage();
page.setDefaultTimeout(30000);
const errors = [];
page.on('console', message => { if (message.type() === 'error') console.error(message.text()); });
page.on('pageerror', error => errors.push(error.message));
try {
  await page.route('**/api/**', async route => {
    const pathname = new URL(route.request().url()).pathname;
    if (!pathname.startsWith('/api/')) return route.continue();
    const path = pathname.slice(4);
    let data = [];
    if (path === '/auth/me') data = { id: 'user', email: 'test@example.invalid', name: 'Panel tester', is_admin: false, force_password_change: false };
    else if (path === '/projects') data = [{ id: project, name: 'Panel test', role: 'admin' }];
    else if (path.endsWith('/workspace')) data = { assets: [{ id: workspace, kind: 'transform', name: 'Panel verification', project_id: project, created_at: stamp, updated_at: stamp, tags: [], description: null }], total: 1, facets: [] };
    else if (path.endsWith('/activity/home')) data = { entries: [] };
    else if (path.endsWith('/active-work')) data = { items: [] };
    else if (path === '/research/conversations') data = [conversation];
    else if (path === `/research/conversations/${conversationId}`) data = [{ id: 'message', role: 'user', content: 'Saved chat context', created_at: stamp, metadata_json: {} }];
    else if (path.endsWith('/seed')) data = { tabs: [tab], active_tab_id: tab.id, seed: null };
    else if (path.endsWith('/tabs')) data = { tabs: [tab], active_tab_id: tab.id };
    else if (path === `/transforms/${workspace}`) data = { id: workspace, project_id: project, display_name: 'Panel verification', kind: 'sql', operation_kind: 'sql', operation_config: {}, source_code: 'select 1', inputs: [], version: 1 };
    else if (path === '/research/capabilities' || path === '/branding') data = {};
    else if (path === '/users/me/locale') data = { locale_preference: 'en' };
    else if (path === '/i18n/locales') data = [{ code: 'en', native_name: 'English', english_name: 'English', rtl: false }];
    else if (path.endsWith('/branches')) data = { branches: [], active_branch_id: null };
    else if (path.endsWith('/run')) data = null;
    await route.fulfill({ json: data });
  });
  await page.goto(`${base}/projects/${project}/home`);
  await page.getByRole('link', { name: /Panel verification/ }).last().click();
  await page.waitForURL(`**/research?conversation=${conversationId}*`);
  await page.getByRole('button', { name: 'Show the agent chat panel', exact: true }).waitFor({ timeout: 10000 });
  await page.getByRole('button', { name: 'Show the agent chat panel', exact: true }).click();
  await page.getByText('Saved chat context', { exact: true }).waitFor();
  await page.getByRole('button', { name: 'Close agent panel', exact: true }).click();
  await page.getByRole('button', { name: 'Show the agent chat panel', exact: true }).waitFor({ timeout: 10000 });
  await page.reload();
  await page.getByRole('button', { name: 'Show the agent chat panel', exact: true }).waitFor({ timeout: 10000 });
  await page.goto(`${base}/projects/${project}/home`);
  await page.getByRole('link', { name: /Saved workspace chat/ }).last().click();
  await page.getByText('Saved chat context', { exact: true }).waitFor();
  assert.deepEqual(errors, []);
  console.log('PASS: Home workspace resume collapses chat; manual open/close, reload, and ordinary chat entry work.');
} catch (error) {
  console.error('URL:', page.url(), '\nBody:', await page.locator('body').innerText(), '\nPage errors:', errors);
  throw error;
} finally {
  await browser.close();
}
