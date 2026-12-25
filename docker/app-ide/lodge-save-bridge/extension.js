'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const vscode = require('vscode');

const CONTROL_ROOT = '/run/lodge-app-ide';
const REQUEST_PATH = path.join(CONTROL_ROOT, 'save-request.json');
const ACK_PATH = path.join(CONTROL_ROOT, 'save-ack.json');
const READY_PATH = path.join(CONTROL_ROOT, 'ready.json');
const MAX_REQUEST_BYTES = 16 * 1024;
let lastNonce = null;
let saving = false;
let initialLayoutPrepared = false;

async function applyThemePolicy() {
  try {
    await Promise.all([
      vscode.workspace.getConfiguration('window').update(
        'autoDetectColorScheme', true, vscode.ConfigurationTarget.Global,
      ),
      vscode.workspace.getConfiguration('workbench').update(
        'preferredDarkColorTheme', 'Default Dark Modern', vscode.ConfigurationTarget.Global,
      ),
      vscode.workspace.getConfiguration('workbench').update(
        'preferredLightColorTheme', 'Default Light Modern', vscode.ConfigurationTarget.Global,
      ),
    ]);
  } catch (error) {
    console.warn('Lodge could not apply the editor theme policy', error);
  }
}

async function openInitialDocument(folder) {
  for (const relative of ['src/App.tsx', 'src/App.jsx', 'src/main.tsx', 'src/main.jsx', 'package.json']) {
    const uri = vscode.Uri.joinPath(folder.uri, ...relative.split('/'));
    try {
      await vscode.workspace.fs.stat(uri);
      await vscode.window.showTextDocument(uri, { preview: false });
      return;
    } catch (error) {
      if (error?.code !== 'FileNotFound') {
        console.warn(`Lodge could not open ${relative}`, error);
      }
    }
  }
}

async function stabilizeWorkbench() {
  try {
    await vscode.commands.executeCommand('workbench.action.closeAuxiliaryBar');
    if (initialLayoutPrepared) {
      await vscode.commands.executeCommand('workbench.files.action.refreshFilesExplorer');
      return;
    }
    await vscode.commands.executeCommand('workbench.action.closeAllEditors');
    initialLayoutPrepared = true;
    for (const folder of vscode.workspace.workspaceFolders ?? []) {
      await vscode.workspace.fs.readDirectory(folder.uri);
      await openInitialDocument(folder);
    }
    await vscode.commands.executeCommand('workbench.files.action.refreshFilesExplorer');
  } catch (error) {
    console.warn('Lodge could not stabilize the editor layout', error);
  }
}

async function writeAck(payload) {
  const temporary = path.join(CONTROL_ROOT, `.save-ack.${process.pid}.${crypto.randomUUID()}.tmp`);
  await fs.promises.writeFile(temporary, JSON.stringify(payload), {
    encoding: 'utf8', mode: 0o600, flag: 'wx',
  });
  await fs.promises.rename(temporary, ACK_PATH);
}

async function writeReady() {
  const temporary = path.join(CONTROL_ROOT, `.ready.${process.pid}.${crypto.randomUUID()}.tmp`);
  await fs.promises.writeFile(temporary, JSON.stringify({
    schema: 'lodge.app-ide-ready.v1', ready: true,
    session_id: process.env.LODGE_APP_IDE_SESSION_ID,
    timestamp: new Date().toISOString(),
  }), { encoding: 'utf8', mode: 0o600, flag: 'wx' });
  await fs.promises.rename(temporary, READY_PATH);
}

async function serviceSaveRequest() {
  if (saving) return;
  saving = true;
  let nonce = null;
  try {
    const stat = await fs.promises.stat(REQUEST_PATH);
    if (!stat.isFile() || stat.size > MAX_REQUEST_BYTES) return;
    const request = JSON.parse(await fs.promises.readFile(REQUEST_PATH, 'utf8'));
    if (request.schema !== 'lodge.app-ide-save-request.v1') return;
    nonce = typeof request.nonce === 'string' && request.nonce.length <= 256 ? request.nonce : null;
    if (!nonce || nonce === lastNonce) return;
    lastNonce = nonce;
    const ok = await vscode.workspace.saveAll(false);
    await writeAck({
      schema: 'lodge.app-ide-save-ack.v1', nonce, ok, completed_at: new Date().toISOString(),
    });
  } catch (error) {
    if (nonce) {
      await writeAck({
        schema: 'lodge.app-ide-save-ack.v1', nonce, ok: false, error: 'save_failed',
        completed_at: new Date().toISOString(),
      });
    }
  } finally {
    saving = false;
  }
}

async function activate(context) {
  await applyThemePolicy();
  await stabilizeWorkbench();
  for (const delay of [250, 1000, 2500, 5000, 10000]) {
    const timer = setTimeout(() => void stabilizeWorkbench(), delay);
    context.subscriptions.push({ dispose: () => clearTimeout(timer) });
  }
  const watcher = fs.watch(CONTROL_ROOT, (_event, filename) => {
    if (filename === 'save-request.json') void serviceSaveRequest();
  });
  context.subscriptions.push({ dispose: () => watcher.close() });
  await serviceSaveRequest();
  await writeReady();
}

function deactivate() {}

module.exports = { activate, deactivate };
