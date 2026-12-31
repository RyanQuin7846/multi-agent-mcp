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
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Multi-Agent Monitor</title>
<style>
  /* Apple semantic tokens: dark (default when the host sets no theme) */
  :root {
    color-scheme: dark;

    --bg-grouped: #000000;
    --bg-cell: #1c1c1e;
    --bg-elevated: #1c1c1e;
    --label: #ffffff;
    --label-2: rgba(235, 235, 245, 0.6);
    --separator: rgba(84, 84, 88, 0.6);
    --fill: rgba(120, 120, 128, 0.36);
    --fill-2: rgba(120, 120, 128, 0.24);
    --segment-track: rgba(118, 118, 128, 0.24);
    --segment-selected: #636366;
    --accent: #0a84ff;
    --accent-fill: #0974df;
    --accent-text: #3f9eff;
    --red-fill: #d83b31;
    --red: #ff453a;
    --orange: #ff9f0a;
    --green: #30d158;
    --glass-bg: rgba(30, 30, 32, 0.55);
    --glass-border: rgba(255, 255, 255, 0.12);

    /* Readable status text */
    --success-text: #30d158;
    --warn-text: #ffd60a;
    --danger-text: #ff6961;

    /* Host --color-* variables always win over the tokens above */
    --page: var(--color-background-primary, var(--bg-grouped));
    --surface: var(--color-background-secondary, var(--bg-cell));
    --well: var(--color-background-tertiary, var(--fill-2));
    --text: var(--color-text-primary, var(--label));
    --text-2: var(--color-text-secondary, var(--label-2));
    --text-3: var(--color-text-tertiary, var(--label-2));
    --line: var(--color-border-primary, var(--separator));
    --line-soft: var(--color-border-secondary, var(--separator));
    --success: var(--color-text-success, var(--success-text));
    --warn: var(--color-text-warning, var(--warn-text));
    --danger: var(--color-text-danger, var(--danger-text));
    --info: var(--color-text-info, var(--accent-text));

    --highlight: inset 0 1px 0 rgba(255, 255, 255, 0.045);
    --shadow-card: 0 1px 2px rgba(0, 0, 0, 0.24);

    /* Radius ladder 10 / 14 / 22 / pill; segments are concentric (10 - 2) */
    --r-card: 22px;
    --r-group: 14px;
    --r-inner: 10px;
    --r-segment: 8px;
    --r-pill: 999px;

    --ease: cubic-bezier(0.32, 0.72, 0, 1);
    --font-ui: var(--font-sans, -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", Roboto, "Helvetica Neue", Arial, "PingFang SC", "Microsoft YaHei UI", sans-serif);
    --font-code: ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace;

    /* Gemini: system purple */
    --gemini-accent: #cf8ef7;
    --gemini-accent-soft: rgba(191, 90, 242, 0.14);
    --gemini-border: rgba(191, 90, 242, 0.26);
    --gemini-bar: #bf5af2;
    --gemini-badge-bg: rgba(191, 90, 242, 0.16);
    --gemini-badge-fg: #dda8fb;

    /* Codex: monochrome */
    --codex-accent: #f5f5f7;
    --codex-bar: #d1d1d6;
    --codex-badge-bg: rgba(255, 255, 255, 0.11);
    --codex-badge-fg: #f5f5f7;
    --codex-avatar-bg: #18181b;

    /* Claude: system orange */
    --claude-accent: #ffab45;
    --claude-accent-soft: rgba(255, 159, 10, 0.14);
    --claude-bar: var(--orange);
    --claude-badge-bg: rgba(255, 159, 10, 0.16);
    --claude-badge-fg: #ffbd6b;

    /* DeepSeek: system blue */
    --deepseek-accent: var(--accent-text);
    --deepseek-accent-soft: rgba(10, 132, 255, 0.15);
    --deepseek-border: rgba(10, 132, 255, 0.45);
    --deepseek-bar: var(--accent);
    --deepseek-badge-bg: rgba(10, 132, 255, 0.18);
    --deepseek-badge-fg: #86c2ff;
  }

  :root[data-theme="light"] {
    color-scheme: light;
    --bg-grouped: #f2f2f7;
    --bg-cell: #ffffff;
    --bg-elevated: #f2f2f7;
    --label: #000000;
    --label-2: rgba(60, 60, 67, 0.73);
    --separator: rgba(60, 60, 67, 0.29);
    --fill: rgba(120, 120, 128, 0.2);
    --fill-2: rgba(120, 120, 128, 0.12);
    --segment-track: rgba(118, 118, 128, 0.12);
    --segment-selected: #ffffff;
    --accent: #007aff;
    --accent-fill: #0071ec;
    --accent-text: #0062ce;
    --red-fill: #de332a;
    --red: #ff3b30;
    --orange: #ff9500;
    --green: #34c759;
    --glass-bg: rgba(255, 255, 255, 0.55);
    --glass-border: rgba(255, 255, 255, 0.6);

    --success-text: #1a7431;
    --warn-text: #8f5100;
    --danger-text: #c80014;

    --highlight: inset 0 1px 0 rgba(255, 255, 255, 0.6);
    --shadow-card: 0 1px 2px rgba(0, 0, 0, 0.05), 0 4px 14px rgba(0, 0, 0, 0.04);

    --codex-accent: #1d1d1f;
    --codex-bar: #3a3a3c;
    --codex-badge-bg: rgba(0, 0, 0, 0.07);
    --codex-badge-fg: #1d1d1f;
    --codex-avatar-bg: #27272a;

    --gemini-accent: #8235b4;
    --gemini-bar: #af52de;
    --gemini-badge-fg: #7a2ea8;
    --claude-accent: #b33f00;
    --claude-badge-fg: #a63a00;
    --deepseek-badge-fg: #004fb3;
  }

  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    background: var(--page);
    color: var(--text);
    font-family: var(--font-ui);
    font-size: 13px;
    line-height: 1.45;
    font-variant-numeric: tabular-nums;
    -webkit-font-smoothing: antialiased;
  }
  button { font-family: inherit; font-variant-numeric: tabular-nums; }
  strong { font-weight: 600; }
  button, summary, [role="button"] { -webkit-tap-highlight-color: transparent; }
  :is(button, summary, [role="button"]):focus-visible {
    outline: 3px solid var(--accent);
    outline-offset: 1px;
  }

  .shell {
    max-width: 1240px;
    margin: 0 auto;
    padding: 0 16px 24px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  /* Floating layer: glass is allowed only here and on the detail drawer */
  .topbar {
    position: sticky;
    top: 0;
    z-index: 10;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    margin: 0 -16px;
    padding: 12px 16px;
    background: var(--glass-bg);
    -webkit-backdrop-filter: blur(24px) saturate(1.4);
    backdrop-filter: blur(24px) saturate(1.4);
    border-bottom: 1px solid var(--line);
  }
  h1 {
    margin: 0;
    font-size: 18px;
    font-weight: 600;
    letter-spacing: -0.018em;
  }
  .subtitle { font-size: 11px; color: var(--text-2); }
  .top-actions {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  /* Buttons: neutral by default, one solid accent (refresh) */
  .btn-ghost, .btn-primary {
    min-width: 28px;
    min-height: 28px;
    background: var(--well);
    color: var(--text);
    border: 1px solid transparent;
    border-radius: var(--r-pill);
    cursor: pointer;
    transition: filter 0.15s var(--ease), transform 0.15s var(--ease), opacity 0.15s var(--ease);
  }
  .btn-ghost {
    padding: 4px 12px;
    font-size: 11px;
    font-weight: 500;
  }
  .btn-sm {
    padding: 4px 8px;
    font-size: 12px;
  }
  .btn-primary {
    background: var(--accent-fill);
    color: #ffffff;
    padding: 4px 12px;
    font-size: 12px;
    font-weight: 600;
  }
  .btn-ghost:hover:not(:disabled) { filter: brightness(1.18); }
  :root[data-theme="light"] .btn-ghost:hover:not(:disabled) { filter: brightness(0.95); }
  .btn-primary:hover:not(:disabled) { filter: brightness(0.92); }
  :is(.btn-ghost, .btn-primary, .btn-cancel):active:not(:disabled) { transform: scale(0.96); }
  .btn-ghost:disabled, .btn-primary:disabled { opacity: 0.45; cursor: default; }
  select[data-locale] { color-scheme: dark; }
  :root[data-theme="light"] select[data-locale] { color-scheme: light; }
  select[data-locale] option {
    background: var(--bg-cell);
    color: var(--text);
  }

  .banner {
    background: var(--color-background-warning, color-mix(in srgb, var(--orange) 14%, transparent));
    color: var(--warn);
    border: 1px solid var(--color-border-warning, color-mix(in srgb, var(--orange) 28%, transparent));
    border-radius: var(--r-inner);
    padding: 8px 12px;
    font-size: 12px;
  }

  /* Content layer: solid cells, no blur */
  .quota-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(245px, 1fr));
    gap: 12px;
  }
  .card, .tasks-panel, .mini-row, .mini-tasks-panel {
    background: var(--surface);
    border: 1px solid var(--line-soft);
    box-shadow: var(--shadow-card), var(--highlight);
  }
  .card {
    border-radius: var(--r-card);
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 12px;
    position: relative;
    overflow: hidden;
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
    gap: 8px;
  }
  .card-head h3 {
    margin: 0;
    font-size: 15px;
    font-weight: 600;
    letter-spacing: -0.012em;
  }
  .card > .mini-head {
    border-top: 1px solid var(--line-soft);
    padding-top: 12px;
  }
  .avatar, .avatar-mini, .mini-avatar {
    object-fit: contain;
    flex-shrink: 0;
    background: transparent;
    border: none;
    border-radius: 0;
  }
  .avatar { width: 40px; height: 40px; }
  .avatar-mini { width: 20px; height: 20px; }
  .avatar-gemini, .avatar-claude, .avatar-deepseek {
    filter: drop-shadow(0 1px 2px rgba(0, 0, 0, 0.18));
  }
  .avatar-codex { filter: drop-shadow(0 0 2px rgba(255, 255, 255, 0.28)); }

  /* Badges */
  .badge {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    font-size: 11px;
    font-weight: 500;
    line-height: 1.35;
    padding: 2px 8px;
    border-radius: var(--r-pill);
    white-space: nowrap;
  }
  .badge-gemini { background: var(--gemini-badge-bg); color: var(--gemini-badge-fg); }
  .badge-codex { background: var(--codex-badge-bg); color: var(--codex-badge-fg); }
  .badge-claude { background: var(--claude-badge-bg); color: var(--claude-badge-fg); }
  .badge-deepseek { background: var(--deepseek-badge-bg); color: var(--deepseek-badge-fg); }
  .badge-ok { background: var(--color-background-success, color-mix(in srgb, var(--green) 14%, transparent)); color: var(--success); }
  .badge-warn { background: var(--color-background-warning, color-mix(in srgb, var(--orange) 14%, transparent)); color: var(--warn); }
  .badge-danger { background: var(--color-background-danger, color-mix(in srgb, var(--red) 14%, transparent)); color: var(--danger); }
  .badge-info { background: var(--color-background-info, color-mix(in srgb, var(--accent) 14%, transparent)); color: var(--info); }
  .accent-gemini { color: var(--gemini-accent); }
  .accent-codex { color: var(--codex-accent); }
  .accent-claude { color: var(--claude-accent); }
  .accent-deepseek { color: var(--deepseek-accent); }

  /* Quota rows & capsule meters */
  .quota-row {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .quota-row-head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
  }
  .quota-label {
    font-size: 12px;
    font-weight: 500;
    color: var(--text-2);
  }
  .quota-val { font-size: 13px; }
  .quota-sub, .quota-muted, .quota-reset {
    font-size: 11px;
    color: var(--text-3);
  }
  .quota-reset {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
  }
  .quota-reset span + span { text-align: right; }
  .bar-wrap { position: relative; }
  .bar-time-marker {
    position: absolute;
    inset-block: -3px;
    width: 2px;
    transform: translateX(-50%);
    border-radius: 2px;
    background: currentColor;
    box-shadow: 0 0 0 1.5px var(--surface);
  }
  .mini-track + .bar-time-marker { inset-block: -2px; }
  .bar-track {
    height: 6px;
    width: 100%;
    border-radius: var(--r-pill);
    background: var(--color-background-tertiary, var(--fill));
    overflow: hidden;
  }
  .bar-fill {
    height: 100%;
    border-radius: var(--r-pill);
    transition: width 0.35s var(--ease);
  }
  .bar-gemini { background: var(--gemini-bar); }
  .bar-codex { background: var(--codex-bar); }
  .bar-claude { background: var(--claude-bar); }
  .bar-deepseek { background: var(--deepseek-bar); }
  .tone-danger { background: var(--color-text-danger, var(--red)); }
  .tone-warn { background: var(--color-text-warning, var(--orange)); }
  .tone-muted { background: var(--text-3); }
  .quota-flag {
    display: inline-block;
    margin-left: 4px;
    padding: 0 8px;
    border-radius: var(--r-pill);
    font-size: 10px;
    font-weight: 600;
    vertical-align: middle;
  }
  .quota-flag-warn {
    background: var(--color-background-warning, color-mix(in srgb, var(--orange) 16%, transparent));
    color: var(--warn);
  }
  .quota-flag-danger {
    background: var(--color-background-danger, color-mix(in srgb, var(--red) 16%, transparent));
    color: var(--danger);
  }
  .mini-val .quota-flag-danger { padding: 0 4px; border-radius: var(--r-segment); }

  .sub-pills {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .pill {
    font-size: 11px;
    padding: 2px 8px;
    border-radius: var(--r-pill);
    background: var(--well);
    color: var(--text-2);
  }
  .pill-gemini { background: var(--gemini-accent-soft); color: var(--gemini-badge-fg); }
  .pill-claude { background: var(--claude-accent-soft); color: var(--claude-badge-fg); }

  /* Balances & stats */
  .balance-secondary { padding-top: 4px; }
  .balance-main {
    font-size: 30px;
    font-weight: 600;
    line-height: 1.2;
    letter-spacing: -0.025em;
  }
  .balance-secondary .balance-main { font-size: 17px; }
  .balance-cur {
    font-size: 12px;
    font-weight: 500;
    letter-spacing: 0;
    color: var(--text-2);
  }
  .balance-split {
    margin-top: 4px;
    display: flex;
    gap: 12px;
    font-size: 11px;
    color: var(--text-2);
  }
  .local-stat-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .stat-box {
    background: var(--well);
    border-radius: var(--r-inner);
    padding: 8px 12px;
  }
  .stat-k { font-size: 11px; color: var(--text-2); }
  .stat-v {
    font-size: 19px;
    font-weight: 600;
    letter-spacing: -0.015em;
  }
  .card-note, .card-err {
    font-size: 11px;
    color: var(--text-2);
    word-break: break-word;
  }
  .card-err { color: var(--danger); }
  code {
    font-family: var(--font-code);
    font-size: 11px;
  }

  /* Tasks */
  .tasks-panel {
    border-radius: var(--r-card);
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .tasks-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }
  .tasks-head h3 { margin: 0; font-size: 14px; font-weight: 600; }

  /* Segmented control: primary level only */
  .panel-tabs {
    display: inline-flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 2px;
    padding: 2px;
    border-radius: var(--r-inner);
    background: var(--segment-track);
  }
  .tab-btn {
    min-width: 28px;
    background: transparent;
    color: var(--text-2);
    border: none;
    border-radius: var(--r-segment);
    cursor: pointer;
    font-weight: 500;
    transition: background-color 0.3s var(--ease), color 0.3s var(--ease);
  }
  .tab-btn { min-height: 28px; padding: 4px 12px; font-size: 12px; }
  .tab-btn:hover { color: var(--text); }
  .tab-btn.active {
    background: var(--segment-selected);
    color: var(--text);
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.16), 0 0 0 0.5px rgba(0, 0, 0, 0.06);
  }
  .tab-btn-xs { min-height: 24px; padding: 2px 8px; font-size: 11px; }

  /* Secondary filter: trackless single row under a hairline, underline marks selection */
  .filter-group {
    flex: 0 0 100%;
    min-width: 0;
    display: flex;
    flex-wrap: nowrap;
    gap: 4px;
    overflow-x: auto;
    scrollbar-width: none;
    border-bottom: 1px solid var(--line-soft);
  }
  .filter-group::-webkit-scrollbar { display: none; }
  .filter-btn {
    flex-shrink: 0;
    white-space: nowrap;
    background: transparent;
    color: var(--text-2);
    border: none;
    border-bottom: 2px solid transparent;
    cursor: pointer;
    font-weight: 500;
    transition: border-color 0.3s var(--ease), color 0.3s var(--ease);
  }
  .filter-btn:hover { color: var(--text); }
  .filter-btn.active {
    color: var(--accent-text);
    border-bottom-color: var(--accent-text);
    font-weight: 600;
  }
  /* Inset ring so the scroll container does not clip it */
  .filter-btn:focus-visible { outline-offset: -3px; }
  .filter-count { opacity: 0.8; }

  .task-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .task-row, .mini-task-card {
    border: 1px solid var(--line-soft);
    border-radius: var(--r-inner);
    display: flex;
    flex-direction: column;
  }
  .task-row { padding: 8px 12px; gap: 4px; }
  .task-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .task-left, .task-right {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .task-label {
    font-weight: 500;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .task-title-2 {
    font-weight: 500;
    line-height: 1.38;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    white-space: normal;
    overflow-wrap: anywhere;
  }
  .task-meta-1 {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .task-preview-2 {
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    white-space: normal;
    line-height: 1.4;
    overflow-wrap: anywhere;
  }
  .type-pill, .worker-tag {
    font-size: 10px;
    font-weight: 500;
    border-radius: var(--r-pill);
    flex-shrink: 0;
    padding: 1px 8px;
  }
  .type-pill {
    display: inline-flex;
    align-items: center;
    background: var(--well);
    color: var(--text-2);
  }
  .worker-tag { text-transform: uppercase; }
  .worker-codex { background: var(--codex-badge-bg); color: var(--codex-badge-fg); }
  .worker-claude { background: var(--claude-badge-bg); color: var(--claude-badge-fg); }
  .worker-gemini { background: var(--gemini-badge-bg); color: var(--gemini-badge-fg); }
  .worker-deepseek { background: var(--deepseek-badge-bg); color: var(--deepseek-badge-fg); }
  .task-meta { font-size: 11px; color: var(--text-2); }
  .task-log {
    font-family: var(--font-code);
    font-size: 11px;
    color: var(--text-3);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .task-err {
    font-size: 11px;
    color: var(--danger);
    word-break: break-word;
  }
  .btn-cancel {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 28px;
    min-height: 28px;
    background: var(--color-background-danger, color-mix(in srgb, var(--red) 14%, transparent));
    color: var(--danger);
    border: 1px solid transparent;
    border-radius: var(--r-pill);
    padding: 2px 12px;
    font-size: 11px;
    font-weight: 600;
    line-height: 1.3;
    white-space: nowrap;
    cursor: pointer;
    transition: background-color 0.15s var(--ease), color 0.15s var(--ease), transform 0.15s var(--ease);
  }
  .btn-cancel:hover:not(:disabled) { background: var(--red-fill); color: #ffffff; }
  .btn-cancel-xs { min-width: 24px; min-height: 22px; font-size: 10px; padding: 1px 8px; }
  .empty-tasks {
    text-align: center;
    padding: 24px 8px;
    font-size: 12px;
    color: var(--text-3);
  }

  /* Compact Side-Pane Mini Mode */
  .shell-compact {
    padding: 0 12px 16px;
    gap: 8px;
  }
  .topbar-compact {
    margin: 0 -12px;
    padding: 8px 12px;
  }
  .compact-title-wrap {
    display: flex;
    align-items: baseline;
    gap: 8px;
  }
  .topbar-compact h1 { font-size: 14px; }
  .banner-sm { padding: 8px 12px; font-size: 11px; }
  .mini-stack {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .mini-row {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 8px 12px;
    border-radius: var(--r-group);
  }
  .mini-avatar { width: 32px; height: 32px; }
  .mini-mid {
    flex: 1;
    min-width: 0;
    display: grid;
    gap: 8px;
  }
  .mini-window {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .mini-period {
    font-size: 10px;
    font-weight: 500;
    color: var(--text-2);
  }
  .mini-head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 8px;
  }
  .mini-name { font-size: 12px; font-weight: 600; }
  .mini-val {
    display: flex;
    align-items: baseline;
    gap: 8px;
    font-size: 12px;
  }
  .mini-reset, .mini-muted { font-size: 10px; color: var(--text-3); }
  .mini-track { height: 4px; }
  .mini-tasks-panel {
    margin-top: 4px;
    border-radius: var(--r-group);
    padding: 8px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .mini-tasks-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }
  .mini-tasks-head h3 { margin: 0; font-size: 12px; font-weight: 600; }
  .filter-btn-xs { min-height: 24px; padding: 2px 8px; font-size: 11px; }
  .badge-xs { font-size: 10px; padding: 1px 8px; }
  .mini-task-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .mini-task-card { padding: 8px; gap: 4px; }
  .mini-task-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .mini-task-left {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .mini-task-right {
    display: flex;
    align-items: center;
    gap: 4px;
    flex-shrink: 0;
  }
  .mini-task-name {
    font-size: 12px;
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .mini-task-meta { font-size: 10px; color: var(--text-2); }
  .empty-tasks-sm { padding: 16px 8px; font-size: 11px; }

  /* Clickable task cards & readable previews */
  .task-clickable {
    cursor: pointer;
    transition: border-color 0.15s var(--ease), background-color 0.15s var(--ease), transform 0.15s var(--ease);
  }
  .task-clickable:hover { border-color: var(--line); background: var(--well); }
  .task-clickable:active { transform: scale(0.99); }
  .task-chevron { font-size: 11px; color: var(--text-3); flex-shrink: 0; }
  .task-preview {
    font-size: 11px;
    color: var(--text-2);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .task-preview-out { color: var(--text); }
  .btn-xs {
    min-width: 24px;
    min-height: 22px;
    padding: 2px 8px;
    font-size: 10px;
  }

  /* Task Detail Drawer Overlay */
  .detail-backdrop {
    position: fixed;
    inset: 0;
    z-index: 50;
    background: rgba(0, 0, 0, 0.4);
    display: flex;
    justify-content: flex-end;
  }
  .detail-drawer {
    width: 100%;
    max-width: 720px;
    height: 100%;
    background: var(--glass-bg);
    -webkit-backdrop-filter: blur(24px) saturate(1.4);
    backdrop-filter: blur(24px) saturate(1.4);
    border-left: 1px solid var(--glass-border);
    border-radius: var(--r-card) 0 0 var(--r-card);
    box-shadow: -12px 0 32px rgba(0, 0, 0, 0.18);
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .detail-head {
    padding: 12px 16px;
    border-bottom: 1px solid var(--line-soft);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-shrink: 0;
  }
  .detail-head-left, .detail-head-right {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .detail-title-wrap { min-width: 0; }
  .detail-title {
    margin: 0;
    font-size: 14px;
    font-weight: 600;
    letter-spacing: -0.01em;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .detail-sub {
    font-size: 10px;
    color: var(--text-2);
    font-family: var(--font-code);
  }
  .detail-body {
    flex: 1;
    overflow-y: auto;
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .detail-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .pill-usage { background: var(--deepseek-accent-soft); color: var(--deepseek-badge-fg); }
  .detail-kv, .detail-section, .detail-fold {
    background: var(--surface);
    border: 1px solid var(--line-soft);
    box-shadow: var(--highlight);
  }
  .detail-kv {
    display: flex;
    align-items: baseline;
    gap: 8px;
    font-size: 11px;
    border-radius: var(--r-inner);
    padding: 8px 12px;
  }
  .detail-k { color: var(--text-3); flex-shrink: 0; }
  .detail-v { word-break: break-all; color: var(--text-2); }
  .detail-section {
    border-radius: var(--r-group);
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .detail-section-err { border-color: var(--color-border-danger, color-mix(in srgb, var(--red) 35%, transparent)); }
  .detail-sec-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .detail-sec-head h4 { margin: 0; font-size: 12px; font-weight: 600; }
  .detail-pre, .detail-log-list, .detail-md {
    background: var(--page);
    border: 1px solid var(--line-soft);
    border-radius: var(--r-inner);
  }
  .detail-pre {
    margin: 0;
    white-space: pre-wrap;
    word-break: break-word;
    font-family: var(--font-ui);
    font-size: 12px;
    line-height: 1.55;
    max-height: 420px;
    overflow-y: auto;
    padding: 8px 12px;
  }
  .detail-pre-err {
    color: var(--danger);
    font-family: var(--font-code);
    font-size: 11px;
  }
  .detail-prompt {
    font-size: 11px;
    color: var(--text-2);
    max-height: 260px;
  }
  .detail-empty { font-size: 12px; color: var(--text-2); padding: 8px 4px; }
  .detail-file-list {
    margin: 0;
    padding-left: 16px;
    display: flex;
    flex-direction: column;
    gap: 4px;
    max-height: 160px;
    overflow-y: auto;
  }
  .detail-file-list li { font-size: 11px; word-break: break-all; }
  .detail-log-list {
    display: flex;
    flex-direction: column;
    gap: 4px;
    max-height: 260px;
    overflow-y: auto;
    padding: 8px;
  }
  .detail-log-item {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    font-size: 11px;
    line-height: 1.45;
    color: var(--text-2);
  }
  .detail-log-raw .log-txt {
    font-family: var(--font-code);
    font-size: 10px;
    color: var(--text-3);
  }
  .log-idx {
    flex-shrink: 0;
    min-width: 20px;
    text-align: right;
    color: var(--text-3);
    font-family: var(--font-code);
    font-size: 10px;
  }
  .log-txt { word-break: break-word; }
  .detail-fold { border-radius: var(--r-inner); padding: 8px 12px; }
  .detail-fold summary {
    cursor: pointer;
    min-height: 20px;
    font-size: 12px;
    font-weight: 500;
    color: var(--text-2);
  }
  .detail-fold[open] summary { margin-bottom: 8px; }
  .detail-sec-actions {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  #detail-backdrop .detail-title {
    flex: 1;
    min-width: 0;
    white-space: normal;
    overflow-wrap: anywhere;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
  }
  #detail-backdrop .detail-head { padding: 9px 12px; gap: 6px; }
  #detail-backdrop .detail-body { padding: 10px 12px; gap: 8px; min-height: 0; overflow-wrap: anywhere; }
  #detail-backdrop .detail-body > * { flex-shrink: 0; }
  #detail-backdrop .detail-sec-head { flex-wrap: wrap; }
  #detail-backdrop .detail-output { max-height: none; }
  #detail-backdrop .detail-fold > * + * { margin-top: 6px; }
  .detail-meta {
    background: transparent;
    border: none;
    box-shadow: none;
    padding: 0 2px;
    color: var(--text-2);
    font-size: 11px;
    line-height: 1.5;
  }
  .detail-meta summary { font-size: 11px; }
  .detail-alert { margin: 0; white-space: normal; }
  .detail-sticky-footer {
    position: sticky;
    bottom: 0;
    flex: none;
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 8px;
    padding: 10px 12px;
    border-top: 1px solid var(--glass-border);
    background: var(--glass-bg);
    -webkit-backdrop-filter: blur(24px) saturate(1.4);
    backdrop-filter: blur(24px) saturate(1.4);
  }
  .detail-sticky-footer button { flex: none; }
  @media (max-width: 420px) {
    #detail-backdrop .detail-section, #detail-backdrop .detail-md { padding: 8px; }
    #detail-backdrop .detail-sec-head { gap: 4px; }
  }

  /* Rich Markdown output renderer */
  .detail-md {
    padding: 12px;
    font-size: 13px;
    line-height: 1.6;
    color: var(--text);
    word-break: break-word;
  }
  .detail-md > :first-child { margin-top: 0; }
  .detail-md > :last-child { margin-bottom: 0; }
  .md-h {
    margin: 16px 0 8px;
    font-weight: 600;
    line-height: 1.35;
    letter-spacing: -0.008em;
    color: var(--text);
  }
  .md-h1 { font-size: 15px; padding-bottom: 4px; border-bottom: 1px solid var(--line-soft); }
  .md-h2 { font-size: 14px; }
  .md-h3 { font-size: 13px; }
  .md-h4 { font-size: 13px; color: var(--text-2); }
  .md-p { margin: 8px 0; }
  .md-list {
    margin: 8px 0;
    padding-left: 20px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .md-list li { line-height: 1.55; }
  .md-inline-code {
    padding: 1px 4px;
    border-radius: 4px;
    background: var(--well);
    color: var(--text);
    font-size: 11px;
  }
  .md-code-block {
    margin: 8px 0;
    padding: 8px 12px;
    border-radius: var(--r-inner);
    background: var(--surface);
    border: 1px solid var(--line-soft);
    overflow-x: auto;
    font-family: var(--font-code);
    font-size: 11px;
    line-height: 1.5;
  }
  .md-code-lang {
    font-size: 10px;
    color: var(--text-3);
    margin-bottom: 4px;
    text-transform: uppercase;
  }
  .md-quote {
    margin: 8px 0;
    padding: 4px 12px;
    border-left: 3px solid var(--deepseek-border);
    background: var(--surface);
    color: var(--text-2);
    border-radius: 0 var(--r-inner) var(--r-inner) 0;
  }
  .md-hr {
    border: none;
    border-top: 1px solid var(--line-soft);
    margin: 12px 0;
  }
  .md-link {
    color: var(--accent-text);
    text-decoration: underline;
    text-decoration-style: dotted;
    text-underline-offset: 2px;
  }
  .md-table-wrap { overflow-x: auto; margin: 8px 0; }
  .md-table { width: 100%; border-collapse: collapse; font-size: 11px; }
  .md-table th, .md-table td {
    border: 1px solid var(--line-soft);
    padding: 4px 8px;
    text-align: left;
  }
  .md-table th { background: var(--surface); font-weight: 600; }
  .banner-danger {
    background: var(--color-background-danger, color-mix(in srgb, var(--red) 14%, transparent));
    color: var(--danger);
    border-color: var(--color-border-danger, color-mix(in srgb, var(--red) 32%, transparent));
  }
  .cost-box {
    background: var(--well);
    border-radius: var(--r-inner);
    padding: 8px 12px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .cost-k { font-size: 10px; color: var(--text-2); }
  .cost-v { font-size: 16px; font-weight: 600; letter-spacing: -0.012em; }
  .cost-sub { font-size: 10px; color: var(--text-2); }

  /* Blind Benchmark Leaderboard */
  .bench-panel-body {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .bench-cat-card, .bench-eval-card {
    background: var(--page);
    border: 1px solid var(--line-soft);
    border-radius: var(--r-inner);
    display: flex;
    flex-direction: column;
  }
  .bench-cat-card { padding: 8px 12px; gap: 8px; }
  .bench-cat-head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }
  .bench-cat-name { font-size: 12px; font-weight: 600; color: var(--gemini-accent); }
  .bench-rank-list {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .bench-rank-row {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 11px;
  }
  .bench-rank-pos { min-width: 24px; font-weight: 600; }
  .bench-rank-prof {
    font-family: var(--font-code);
    font-weight: 600;
    color: var(--text);
  }
  .bench-rank-stat { margin-left: auto; color: var(--text-2); }
  .bench-dim-pills {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    padding-top: 8px;
    border-top: 1px solid var(--line-soft);
  }
  .bench-hist-title {
    font-size: 11px;
    font-weight: 600;
    color: var(--text-2);
    margin-top: 4px;
  }
  .bench-winner-box {
    background: var(--gemini-accent-soft);
    border: 1px solid var(--gemini-border);
    border-radius: var(--r-inner);
    padding: 8px 12px;
    font-size: 12px;
    color: var(--text);
  }
  .bench-winner-sum {
    margin-top: 4px;
    font-size: 12px;
    color: var(--text-2);
    line-height: 1.5;
  }
  .bench-eval-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-top: 4px;
  }
  .bench-eval-card { padding: 8px 12px; gap: 4px; font-size: 11px; }
  .bench-eval-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .bench-pros { color: var(--success); }
  .bench-cons { color: var(--warn); }

  /* Multi-select and Agent Dock */
  .task-select {
    width: 16px;
    height: 16px;
    margin: 2px 0 0;
    flex-shrink: 0;
    accent-color: var(--accent);
    cursor: pointer;
  }
  .agent-dock {
    position: sticky;
    bottom: 0;
    z-index: 15;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: flex-end;
    gap: 8px;
    padding: 10px 12px;
    background: var(--glass-bg);
    -webkit-backdrop-filter: blur(24px) saturate(1.4);
    backdrop-filter: blur(24px) saturate(1.4);
    border: 1px solid var(--line);
    border-radius: var(--r-group);
  }
  .dock-count { margin-right: auto; font-weight: 600; font-size: 12px; }
  .dock-note { flex: 0 0 100%; font-size: 11px; color: var(--text-2); }
  .dock-manual {
    flex: 0 0 100%;
    max-height: 120px;
    overflow: auto;
    margin: 0;
    white-space: pre-wrap;
    font-size: 11px;
    user-select: all;
  }

  /* Accessibility preferences */
  @media (prefers-contrast: more) {
    :root, :root[data-theme="light"] {
      --line: var(--text);
      --line-soft: var(--text);
      --text-2: var(--text);
      --text-3: var(--text);
      --well: var(--color-background-tertiary, var(--fill));
    }
    :is(.btn-ghost, .btn-primary, .btn-cancel, .badge, .pill, .panel-tabs, .stat-box, .cost-box, .bar-track) {
      border: 1px solid var(--line);
    }
  }
  @media (prefers-reduced-transparency: reduce) {
    .topbar, .detail-drawer {
      background: var(--bg-elevated);
      -webkit-backdrop-filter: none;
      backdrop-filter: none;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { transition: none !important; animation: none !important; }
    :is(button, .task-clickable):active { transform: none !important; }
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

// Inline chat review mini-app: same tokens, buttons and badges as the Monitor, no avatars.
const cssSection = (from, to) => {
  const start = html.indexOf(from);
  const end = html.indexOf(to, start);
  if (start < 0 || end < 0) throw new Error(`Shared CSS section not found: ${from}`);
  return html.slice(start, end);
};
const sharedCss = [
  cssSection('  /* Apple semantic tokens', '  .shell {'),
  cssSection('  /* Buttons: neutral by default', '  .banner {'),
  cssSection('  /* Badges */', '  .accent-gemini {'),
].join('');
const reviewOut = resolve(__dirname, 'dist', 'review.html');
const reviewResult = await build({
  entryPoints: [resolve(__dirname, 'src', 'review.ts')],
  bundle: true,
  minify: true,
  format: 'iife',
  target: ['es2022'],
  write: false,
});
const reviewBundle = reviewResult.outputFiles[0].text.replace(/<\/script>/gi, '<\\/script>');
const reviewHtml = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Multi-Agent Review</title>
<style>
${sharedCss}
  .review { display: flex; flex-direction: column; gap: 8px; padding: 12px; }
  .review h1 { margin: 0; font-size: 14px; font-weight: 600; }
  .review-card {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 10px 12px;
    background: var(--surface);
    border: 1px solid var(--line-soft);
    border-radius: var(--r-inner);
    overflow-wrap: anywhere;
  }
  .review-title { font-weight: 600; }
  .review-meta, .review-preview, .review-note { font-size: 11px; color: var(--text-2); }
  .review-pills { display: flex; flex-wrap: wrap; gap: 6px; }
  .review-pills button[aria-pressed="true"] { background: var(--accent-fill); color: #ffffff; }
  .review-reason {
    width: 100%;
    padding: 6px 8px;
    font: inherit;
    color: var(--text);
    background: var(--page);
    border: 1px solid var(--line);
    border-radius: var(--r-segment);
  }
  .review-footer { display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
  .review-footer .review-note { margin-right: auto; }
  .review-manual { margin: 0; white-space: pre-wrap; font-size: 11px; user-select: all; }
</style>
</head>
<body>
<div id="app"></div>
<script>${reviewBundle}</script>
</body>
</html>
`;
writeFileSync(reviewOut, reviewHtml, 'utf-8');
console.log(`Built ${reviewOut} (${(Buffer.byteLength(reviewHtml, 'utf-8') / 1024).toFixed(1)} KiB)`);
