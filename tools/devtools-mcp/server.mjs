#!/usr/bin/env node
// Minimal zero-dep Chrome DevTools MCP server (stdio, JSON-RPC 2.0, Node >= 22).
// Layers: 1) MCP over stdin/stdout  2) CDP over WebSocket  3) tools = thin CDP wrappers.
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const PORT = Number(process.env.CDP_PORT || 9333);
const CHROME = process.env.CHROME_BIN || 'google-chrome';
let proc = null;

// ---------- CDP layer ----------
let ws = null, nextId = 1;
const pending = new Map();

async function cdpHttp(path) {
  const r = await fetch(`http://127.0.0.1:${PORT}${path}`);
  return r.json();
}

async function ensureBrowser() {
  try { await cdpHttp('/json/version'); return; } catch {}
  proc = spawn(CHROME, [
    `--remote-debugging-port=${PORT}`,
    `--user-data-dir=${mkdtempSync(join(tmpdir(), 'devtools-mcp-'))}`,
    '--no-first-run', '--no-default-browser-check',
    ...(process.env.CHROME_ARGS ? process.env.CHROME_ARGS.split(' ') : []), 'about:blank',
  ], { stdio: 'ignore', detached: false });
  proc.on('error', e => { throw new Error('cannot start ' + CHROME + ': ' + e.message); });
  for (let i = 0; i < 50; i++) {
    try { await cdpHttp('/json/version'); return; } catch { await new Promise(r => setTimeout(r, 200)); }
  }
  throw new Error('chrome did not open the debugging port');
}

async function attach() {
  await ensureBrowser();
  if (ws && ws.readyState === 1) return;
  const pages = (await cdpHttp('/json')).filter(t => t.type === 'page');
  const target = pages[0] || await (await fetch(`http://127.0.0.1:${PORT}/json/new`, { method: 'PUT' })).json();
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const { resolve, reject } = pending.get(m.id);
      pending.delete(m.id);
      m.error ? reject(new Error(m.error.message)) : resolve(m.result);
    }
  };
}

async function cdp(method, params = {}) {
  await attach();
  const id = nextId++;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
}

// ---------- tools ----------
const text = t => ({ content: [{ type: 'text', text: String(t) }] });

const TOOLS = {
  navigate: {
    description: 'Open a URL in the browser tab',
    schema: { type: 'object', properties: { url: { type: 'string' } }, required: ['url'] },
    run: async ({ url }) => { await cdp('Page.enable'); await cdp('Page.navigate', { url }); return text(`navigated to ${url}`); },
  },
  evaluate: {
    description: 'Run JavaScript in the page and return the result',
    schema: { type: 'object', properties: { expression: { type: 'string' } }, required: ['expression'] },
    run: async ({ expression }) => {
      const r = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
      if (r.exceptionDetails) return text('error: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
      return text(JSON.stringify(r.result.value ?? r.result.description ?? null));
    },
  },
  screenshot: {
    description: 'Take a PNG screenshot of the page',
    schema: { type: 'object', properties: {} },
    run: async () => {
      const r = await cdp('Page.captureScreenshot', { format: 'png' });
      return { content: [{ type: 'image', data: r.data, mimeType: 'image/png' }] };
    },
  },
  page_text: {
    description: 'Return the visible text of the page',
    schema: { type: 'object', properties: {} },
    run: async () => {
      const r = await cdp('Runtime.evaluate', { expression: 'document.body.innerText', returnByValue: true });
      return text(r.result.value);
    },
  },
  click: {
    description: 'Click the first element matching a CSS selector',
    schema: { type: 'object', properties: { selector: { type: 'string' } }, required: ['selector'] },
    run: async ({ selector }) => {
      const r = await cdp('Runtime.evaluate', {
        expression: `(()=>{const e=document.querySelector(${JSON.stringify(selector)});if(!e)return false;e.click();return true})()`,
        returnByValue: true,
      });
      return text(r.result.value ? 'clicked' : 'no match');
    },
  },
};

// ---------- MCP layer ----------
const send = o => process.stdout.write(JSON.stringify(o) + '\n');

async function handle(msg) {
  const { id, method, params } = msg;
  if (id === undefined) return; // notification (e.g. notifications/initialized)
  try {
    if (method === 'initialize') {
      return send({ jsonrpc: '2.0', id, result: {
        protocolVersion: params?.protocolVersion || '2025-03-26',
        capabilities: { tools: {} },
        serverInfo: { name: 'devtools-mcp', version: '0.1.0' },
      } });
    }
    if (method === 'tools/list') {
      return send({ jsonrpc: '2.0', id, result: { tools: Object.entries(TOOLS).map(([name, t]) => (
        { name, description: t.description, inputSchema: t.schema })) } });
    }
    if (method === 'tools/call') {
      const t = TOOLS[params.name];
      if (!t) throw new Error('unknown tool ' + params.name);
      const result = await t.run(params.arguments || {});
      return send({ jsonrpc: '2.0', id, result });
    }
    send({ jsonrpc: '2.0', id, error: { code: -32601, message: 'method not found: ' + method } });
  } catch (e) {
    send({ jsonrpc: '2.0', id, result: { isError: true, content: [{ type: 'text', text: String(e.message || e) }] } });
  }
}

createInterface({ input: process.stdin }).on('line', l => { try { handle(JSON.parse(l)); } catch {} });
process.on('exit', () => { try { proc?.kill(); } catch {} });
