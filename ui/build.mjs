import { build } from 'esbuild';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const entry = resolve(__dirname, 'src', 'app.ts');
const outFile = resolve(__dirname, 'dist', 'monitor.html');

function loadDataUri(filename) {
  const buf = readFileSync(resolve(__dirname, 'assets', filename));
  return `data:image/png;base64,${buf.toString('base64')}`;
}

const result = await build({
  entryPoints: [entry],
  bundle: true,
  minify: true,
  format: 'iife',
  target: ['es2022'],
  write: false,
  define: {
    __AVATAR_GEMINI__: JSON.stringify(loadDataUri('gemini.png')),
    __AVATAR_CODEX__: JSON.stringify(loadDataUri('codex.png')),
    __AVATAR_CLAUDE__: JSON.stringify(loadDataUri('claude.png')),
    __AVATAR_DEEPSEEK__: JSON.stringify(loadDataUri('deepseek.png')),
  },
});

const jsBundle = result.outputFiles[0].text.replace(/<\/script>/gi, '<\\/script>');

const html = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Multi-Agent Monitor</title>
<style>
  :root {
    color-scheme: light dark;
    /* Gemini: Royal Purple */
    --gemini-accent: #c084fc;
    --gemini-accent-soft: rgba(168, 85, 247, 0.14);
    --gemini-border: rgba(168, 85, 247, 0.38);
    --gemini-glow: rgba(168, 85, 247, 0.13);
    --gemini-bar: linear-gradient(90deg, #9333ea, #c084fc);
    --gemini-badge-bg: rgba(168, 85, 247, 0.18);
    --gemini-badge-fg: #e9d5ff;

    /* Codex: Monochrome Black & White */
    --codex-accent: #f4f4f5;
    --codex-accent-soft: rgba(255, 255, 255, 0.12);
    --codex-border: rgba(255, 255, 255, 0.24);
    --codex-glow: rgba(255, 255, 255, 0.06);
    --codex-bar: linear-gradient(90deg, #a1a1aa, #ffffff);
    --codex-badge-bg: rgba(255, 255, 255, 0.14);
    --codex-badge-fg: #fafafa;
    --codex-avatar-bg: #18181b;

    /* Claude: Warm Orange */
    --claude-accent: #fb923c;
    --claude-accent-soft: rgba(249, 115, 22, 0.14);
    --claude-border: rgba(249, 115, 22, 0.36);
    --claude-glow: rgba(249, 115, 22, 0.11);
    --claude-bar: linear-gradient(90deg, #ea580c, #fb923c);
    --claude-badge-bg: rgba(249, 115, 22, 0.18);
    --claude-badge-fg: #fdba74;

    /* DeepSeek: Ocean Blue */
    --deepseek-accent: #60a5fa;
    --deepseek-accent-soft: rgba(59, 130, 246, 0.14);
    --deepseek-border: rgba(59, 130, 246, 0.38);
    --deepseek-glow: rgba(59, 130, 246, 0.12);
    --deepseek-bar: linear-gradient(90deg, #2563eb, #60a5fa);
    --deepseek-badge-bg: rgba(59, 130, 246, 0.18);
    --deepseek-badge-fg: #93c5fd;
  }

  :root[data-theme="light"] {
    --codex-accent: #18181b;
    --codex-accent-soft: rgba(24, 24, 27, 0.08);
    --codex-border: rgba(24, 24, 27, 0.22);
    --codex-glow: rgba(24, 24, 27, 0.04);
    --codex-bar: linear-gradient(90deg, #52525b, #18181b);
    --codex-badge-bg: rgba(24, 24, 27, 0.1);
    --codex-badge-fg: #18181b;
    --codex-avatar-bg: #27272a;

    --gemini-accent: #7e22ce;
    --gemini-badge-fg: #7e22ce;
    --claude-accent: #c2410c;
    --claude-badge-fg: #c2410c;
    --deepseek-accent: #1d4ed8;
    --deepseek-badge-fg: #1d4ed8;
  }

  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    background: var(--color-background-primary, #111318);
    color: var(--color-text-primary, #e6e8ee);
    font-family: var(--font-sans, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif);
    font-size: 13px;
    line-height: 1.45;
  }
  .shell {
    max-width: 1240px;
    margin: 0 auto;
    padding: 14px 16px 24px;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--color-border-primary, rgba(255,255,255,0.1));
  }
  h1 {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    letter-spacing: -0.01em;
  }
  .subtitle {
    margin-top: 2px;
    font-size: 11px;
    color: var(--color-text-secondary, #9aa1b2);
  }
  .top-actions {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .btn-ghost {
    background: transparent;
    color: var(--color-text-secondary, #9aa1b2);
    border: 1px solid var(--color-border-primary, rgba(255,255,255,0.14));
    border-radius: 7px;
    padding: 5px 9px;
    font-size: 11px;
    cursor: pointer;
  }
  .btn-ghost:hover {
    color: var(--color-text-primary, #e6e8ee);
    background: var(--color-background-secondary, #1c202a);
  }
  .btn-sm {
    padding: 4px 8px;
    font-size: 12px;
  }
  .btn-primary {
    background: var(--color-background-secondary, #1c202a);
    color: var(--color-text-primary, #e6e8ee);
    border: 1px solid var(--color-border-primary, rgba(255,255,255,0.16));
    border-radius: 7px;
    padding: 6px 11px;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    transition: opacity 0.15s ease;
  }
  .btn-primary:hover:not(:disabled) { opacity: 0.85; }
  .btn-primary:disabled { opacity: 0.5; cursor: default; }
  .banner {
    background: var(--color-background-warning, rgba(245, 158, 11, 0.14));
    color: var(--color-text-warning, #f59e0b);
    border: 1px solid var(--color-border-warning, rgba(245, 158, 11, 0.35));
    border-radius: 8px;
    padding: 7px 10px;
    font-size: 12px;
  }
  .quota-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(245px, 1fr));
    gap: 12px;
  }
  .card {
    background: var(--color-background-secondary, #171a22);
    border: 1px solid var(--color-border-primary, rgba(255,255,255,0.1));
    border-radius: 12px;
    padding: 13px 14px;
    display: flex;
    flex-direction: column;
    gap: 11px;
    position: relative;
    overflow: hidden;
  }
  .card-gemini {
    border-color: var(--gemini-border);
    background-image: linear-gradient(180deg, var(--gemini-glow), transparent 72px);
  }
  .card-codex {
    border-color: var(--codex-border);
    background-image: linear-gradient(180deg, var(--codex-glow), transparent 72px);
  }
  .card-claude {
    border-color: var(--claude-border);
    background-image: linear-gradient(180deg, var(--claude-glow), transparent 72px);
  }
  .card-deepseek {
    border-color: var(--deepseek-border);
    background-image: linear-gradient(180deg, var(--deepseek-glow), transparent 72px);
  }
  .card-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .card-title-wrap {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .card-head h3 {
    margin: 0;
    font-size: 15px;
    font-weight: 600;
  }
  .avatar {
    width: 44px;
    height: 44px;
    object-fit: contain;
    flex-shrink: 0;
    background: transparent;
    border: none;
    border-radius: 0;
  }
  .avatar-gemini {
    filter: drop-shadow(0 2px 6px rgba(168, 85, 247, 0.48));
  }
  .avatar-codex {
    filter: drop-shadow(0 2px 6px rgba(244, 244, 245, 0.38));
  }
  .avatar-claude {
    filter: drop-shadow(0 2px 6px rgba(249, 115, 22, 0.48));
  }
  .avatar-deepseek {
    filter: drop-shadow(0 2px 6px rgba(59, 130, 246, 0.48));
  }
  .avatar-mini {
    width: 20px;
    height: 20px;
    object-fit: contain;
    flex-shrink: 0;
    background: transparent;
    border: none;
    border-radius: 0;
  }
  .badge {
    font-size: 11px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    white-space: nowrap;
  }
  .badge-gemini {
    background: var(--gemini-badge-bg);
    color: var(--gemini-badge-fg);
    border: 1px solid var(--gemini-border);
  }
  .badge-codex {
    background: var(--codex-badge-bg);
    color: var(--codex-badge-fg);
    border: 1px solid var(--codex-border);
  }
  .badge-claude {
    background: var(--claude-badge-bg);
    color: var(--claude-badge-fg);
    border: 1px solid var(--claude-border);
  }
  .badge-deepseek {
    background: var(--deepseek-badge-bg);
    color: var(--deepseek-badge-fg);
    border: 1px solid var(--deepseek-border);
  }
  .badge-ok {
    background: var(--color-background-success, rgba(16, 185, 129, 0.15));
    color: var(--color-text-success, #34d399);
  }
  .badge-warn {
    background: var(--color-background-warning, rgba(245, 158, 11, 0.15));
    color: var(--color-text-warning, #fbbf24);
  }
  .badge-danger {
    background: var(--color-background-danger, rgba(239, 68, 68, 0.15));
    color: var(--color-text-danger, #f87171);
  }
  .badge-info {
    background: var(--color-background-info, rgba(59, 130, 246, 0.16));
    color: var(--color-text-info, #60a5fa);
  }
  .accent-gemini { color: var(--gemini-accent); }
  .accent-codex { color: var(--codex-accent); }
  .accent-claude { color: var(--claude-accent); }
  .accent-deepseek { color: var(--deepseek-accent); }
  .quota-row {
    display: flex;
    flex-direction: column;
    gap: 5px;
  }
  .quota-row-head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 6px;
  }
  .quota-label {
    font-size: 12px;
    color: var(--color-text-secondary, #9aa1b2);
  }
  .quota-val { font-size: 12px; }
  .quota-sub, .quota-muted, .quota-reset {
    font-size: 11px;
    color: var(--color-text-tertiary, #7f8799);
  }
  .bar-track {
    height: 8px;
    width: 100%;
    border-radius: 999px;
    background: var(--color-background-tertiary, rgba(127,127,127,0.22));
    overflow: hidden;
  }
  .bar-fill {
    height: 100%;
    border-radius: 999px;
    transition: width 0.3s ease;
  }
  .bar-gemini { background: var(--gemini-bar); }
  .bar-codex { background: var(--codex-bar); }
  .bar-claude { background: var(--claude-bar); }
  .bar-deepseek { background: var(--deepseek-bar); }
  .tone-danger { background: var(--color-text-danger, #ef4444); }
  .tone-muted { background: #64748b; }
  .sub-pills {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .pill {
    font-size: 11px;
    padding: 2px 7px;
    border-radius: 6px;
    background: var(--color-background-tertiary, rgba(127,127,127,0.14));
    color: var(--color-text-secondary, #9aa1b2);
  }
  .pill-gemini {
    background: var(--gemini-accent-soft);
    color: var(--gemini-badge-fg);
  }
  .pill-claude {
    background: var(--claude-accent-soft);
    color: var(--claude-badge-fg);
  }
  .balance-hero {
    padding: 4px 0 2px;
  }
  .balance-secondary {
    opacity: 0.72;
    padding-top: 2px;
  }
  .balance-secondary .balance-main {
    font-size: 16px;
    font-weight: 600;
  }
  .balance-main {
    font-size: 25px;
    font-weight: 700;
    letter-spacing: -0.02em;
  }
  .balance-cur {
    font-size: 12px;
    font-weight: 500;
    color: var(--color-text-secondary, #9aa1b2);
  }
  .balance-split {
    margin-top: 4px;
    display: flex;
    gap: 12px;
    font-size: 11px;
    color: var(--color-text-secondary, #9aa1b2);
  }
  .local-stat-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .stat-box {
    background: var(--color-background-tertiary, rgba(127,127,127,0.1));
    border-radius: 7px;
    padding: 8px;
  }
  .stat-k {
    font-size: 11px;
    color: var(--color-text-secondary, #9aa1b2);
  }
  .stat-v {
    margin-top: 2px;
    font-size: 16px;
    font-weight: 600;
  }
  .card-note, .card-err {
    font-size: 11px;
    color: var(--color-text-secondary, #9aa1b2);
    word-break: break-word;
  }
  .card-err { color: var(--color-text-danger, #f87171); }
  .card-foot {
    margin-top: auto;
    padding-top: 7px;
    border-top: 1px dashed var(--color-border-secondary, rgba(127,127,127,0.2));
    font-size: 11px;
    color: var(--color-text-tertiary, #7f8799);
  }
  code {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 11px;
  }
  .tasks-panel {
    background: var(--color-background-secondary, #171a22);
    border: 1px solid var(--color-border-primary, rgba(255,255,255,0.1));
    border-radius: 12px;
    padding: 12px 14px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .tasks-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }
  .tasks-head h3 {
    margin: 0;
    font-size: 14px;
    font-weight: 600;
  }
  .filter-group {
    display: flex;
    gap: 4px;
    flex-wrap: wrap;
  }
  .filter-btn {
    background: transparent;
    color: var(--color-text-secondary, #9aa1b2);
    border: 1px solid var(--color-border-primary, rgba(127,127,127,0.22));
    border-radius: 6px;
    padding: 3px 8px;
    font-size: 11px;
    cursor: pointer;
  }
  .filter-btn.active {
    background: var(--color-background-tertiary, rgba(127,127,127,0.22));
    color: var(--color-text-primary, #e6e8ee);
    font-weight: 600;
  }
  .task-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .task-row {
    border: 1px solid var(--color-border-secondary, rgba(127,127,127,0.18));
    border-radius: 8px;
    padding: 8px 10px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .task-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .task-left, .task-right {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
  }
  .task-label {
    font-weight: 500;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .worker-tag {
    font-size: 10px;
    font-weight: 600;
    text-transform: uppercase;
    padding: 1px 6px;
    border-radius: 4px;
    flex-shrink: 0;
  }
  .worker-codex { background: var(--codex-badge-bg); color: var(--codex-badge-fg); }
  .worker-claude { background: var(--claude-badge-bg); color: var(--claude-badge-fg); }
  .worker-deepseek { background: var(--deepseek-badge-bg); color: var(--deepseek-badge-fg); }
  .task-meta {
    font-size: 11px;
    color: var(--color-text-secondary, #9aa1b2);
  }
  .task-log {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 11px;
    color: var(--color-text-tertiary, #7f8799);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .task-err {
    font-size: 11px;
    color: var(--color-text-danger, #f87171);
    word-break: break-word;
  }
  .btn-cancel {
    background: var(--color-background-danger, rgba(239, 68, 68, 0.16));
    color: var(--color-text-danger, #f87171);
    border: 1px solid var(--color-border-danger, rgba(239, 68, 68, 0.35));
    border-radius: 5px;
    padding: 2px 7px;
    font-size: 11px;
    cursor: pointer;
  }
  .empty-tasks {
    text-align: center;
    padding: 18px 8px;
    font-size: 12px;
    color: var(--color-text-secondary, #9aa1b2);
  }

  /* Compact Side-Pane Mini Mode */
  .shell-compact {
    padding: 10px 11px 14px;
    gap: 8px;
  }
  .topbar-compact {
    padding-bottom: 6px;
  }
  .compact-title-wrap {
    display: flex;
    align-items: baseline;
    gap: 7px;
  }
  .topbar-compact h1 {
    font-size: 13px;
  }
  .banner-sm {
    padding: 5px 8px;
    font-size: 11px;
  }
  .mini-stack {
    display: flex;
    flex-direction: column;
    gap: 7px;
  }
  .mini-row {
    display: flex;
    align-items: center;
    gap: 9px;
    padding: 7px 9px;
    border-radius: 10px;
    background: var(--color-background-secondary, #171a22);
    border: 1px solid var(--color-border-primary, rgba(255,255,255,0.1));
  }
  .mini-row-gemini {
    border-color: var(--gemini-border);
    background-image: linear-gradient(90deg, var(--gemini-glow), transparent 70%);
  }
  .mini-row-codex {
    border-color: var(--codex-border);
    background-image: linear-gradient(90deg, var(--codex-glow), transparent 70%);
  }
  .mini-row-claude {
    border-color: var(--claude-border);
    background-image: linear-gradient(90deg, var(--claude-glow), transparent 70%);
  }
  .mini-row-deepseek {
    border-color: var(--deepseek-border);
    background-image: linear-gradient(90deg, var(--deepseek-glow), transparent 70%);
  }
  .mini-avatar {
    width: 32px;
    height: 32px;
    object-fit: contain;
    flex-shrink: 0;
    background: transparent;
    border: none;
    border-radius: 0;
  }
  .mini-mid {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .mini-head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 6px;
  }
  .mini-name {
    font-size: 12px;
    font-weight: 600;
  }
  .mini-val {
    display: flex;
    align-items: baseline;
    gap: 5px;
    font-size: 12px;
  }
  .mini-reset, .mini-muted {
    font-size: 10px;
    color: var(--color-text-tertiary, #7f8799);
  }
  .mini-track {
    height: 6px;
  }
  .mini-tasks-panel {
    margin-top: 4px;
    background: var(--color-background-secondary, #171a22);
    border: 1px solid var(--color-border-primary, rgba(255,255,255,0.1));
    border-radius: 10px;
    padding: 9px 10px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .mini-tasks-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    flex-wrap: wrap;
  }
  .mini-tasks-head h3 {
    margin: 0;
    font-size: 12px;
    font-weight: 600;
  }
  .filter-btn-xs {
    padding: 2px 6px;
    font-size: 10px;
  }
  .badge-xs {
    font-size: 10px;
    padding: 1px 6px;
  }
  .mini-task-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .mini-task-card {
    border: 1px solid var(--color-border-secondary, rgba(127,127,127,0.18));
    border-radius: 8px;
    padding: 7px 8px;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .mini-task-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }
  .mini-task-left, .mini-task-right {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
  }
  .mini-task-name {
    font-size: 12px;
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .mini-task-meta {
    font-size: 10px;
    color: var(--color-text-secondary, #9aa1b2);
  }
  .empty-tasks-sm {
    padding: 12px 6px;
    font-size: 11px;
  }
</style>
</head>
<body>
<div id="app"></div>
<script>${jsBundle}</script>
</body>
</html>
`;

mkdirSync(dirname(outFile), { recursive: true });
writeFileSync(outFile, html, 'utf-8');
console.log(`Built ${outFile} (${(Buffer.byteLength(html, 'utf-8') / 1024).toFixed(1)} KiB)`);
