import { saveLocale, selectLocale, t as tr, type Message } from './i18n';
import { deliver, deliveryMessage, formatTaskBundle, type Delivery } from './bridge';
import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';

interface QuotaWindow {
  used_percent: number;
  remaining_percent: number;
  resets_at: string | null;
  window_mins?: number | null;
}

interface GeminiQuota {
  status: string;
  plan_type?: string | null;
  five_hour?: QuotaWindow | null;
  weekly?: QuotaWindow | null;
  third_party_5h?: QuotaWindow | null;
  third_party_weekly?: QuotaWindow | null;
  error?: string | null;
  fetched_at?: string | null;
}

interface CodexQuota {
  status: string;
  plan_type?: string | null;
  five_hour?: QuotaWindow | null;
  weekly?: QuotaWindow | null;
  error?: string | null;
  fetched_at?: string | null;
}

interface ClaudeQuota {
  status: string;
  plan_type?: string | null;
  five_hour?: QuotaWindow | null;
  weekly?: QuotaWindow | null;
  weekly_sonnet?: QuotaWindow | null;
  weekly_opus?: QuotaWindow | null;
  local_usage?: {
    five_hour_tokens: number;
    weekly_tokens: number;
    sessions_scanned: number;
  };
  stale_note?: string | null;
  note?: string | null;
  error?: string | null;
  fetched_at?: string | null;
}

interface DeepSeekBalance {
  currency: string;
  total_balance: string;
  granted_balance?: string;
  topped_up_balance?: string;
}

interface DeepSeekQuota {
  status: string;
  is_available?: boolean;
  balances?: DeepSeekBalance[];
  default_model?: string;
  reasoner_model?: string;
  error?: string | null;
  fetched_at?: string | null;
}

interface ColabUsage {
  status: string;
  balance?: number;
  usage_rate_per_hr?: number;
  active_assignments?: number;
  burning?: boolean;
  error?: string | null;
}

interface QuotaGuard {
  level?: 'ok' | 'warning' | 'critical';
  auto_downgraded?: boolean;
  downgraded_from?: string | null;
  effective_effort?: string | null;
  model_downgraded?: boolean;
  model_downgraded_from?: string | null;
  effective_model?: string | null;
  window?: string | null;
  remaining_percent?: number | null;
  message?: string | null;
  suggested_effort?: string | null;
  suggested_model?: string | null;
  alternative_workers?: string[];
}

interface CostSummary {
  input_tokens?: number;
  output_tokens?: number;
  cache_read_tokens?: number;
  cache_hit_percent?: number | null;
  thinking_tokens?: number;
  turns_or_steps?: number | null;
  cost_usd?: number | null;
  estimated_cny?: number | null;
  five_hour_delta_percent?: number | null;
}

interface AcGate {
  declared: number;
  cited: number[];
  missing: number[];
  unexecuted: number[];
}

interface ReadOnlyAudit {
  status: 'clean' | 'changed' | 'unverified';
  violations?: string[];
  note?: string;
}

interface RuntimeHints {
  runtime_state?: 'working' | 'blocked' | 'idle' | null;
  stall_seconds?: number | null;
  context_estimate?: { tokens: number; window_tokens: number; percent: number; estimated: true } | null;
}

interface TaskItem extends RuntimeHints {
  role?: string | null;
  created_at?: number | null;
  created_at_iso?: string | null;
  benchmark_id?: string | null;
  ac_gate?: AcGate | null;
  read_only_audit?: ReadOnlyAudit | null;
  task_id: string;
  worker: string;
  label: string;
  status: string;
  rounds: number;
  model?: string | null;
  reasoning_effort?: string | null;
  sandbox_mode?: string | null;
  elapsed_seconds?: number | null;
  updated_at?: number | null;
  files_touched?: string[];
  error?: string | null;
  quota_guard?: QuotaGuard | null;
  cost_summary?: CostSummary | null;
  has_output?: boolean;
  report?: {
    conclusion?: string | null;
    status?: string | null;
    pending?: string | null;
    conform?: boolean;
  } | null;
  report_conform?: boolean;
  acked?: boolean;
  acked_round?: number | null;
  ack_note?: string | null;
  output_preview?: string | null;
  activity_preview?: string | null;
  recent_logs?: string[];
}

interface TaskDetail extends RuntimeHints, Pick<TaskItem, 'acked' | 'acked_round' | 'ack_note'> {
  depends_on?: string[];
  task_id: string;
  worker: string;
  label: string;
  status: string;
  rounds: number;
  model?: string | null;
  reasoning_effort?: string | null;
  sandbox_mode?: string | null;
  working_dir?: string | null;
  session_id?: string | null;
  elapsed_seconds?: number | null;
  created_at?: number | null;
  updated_at?: number | null;
  prompt?: string;
  last_feedback?: string;
  output?: string;
  error?: string | null;
  usage?: Record<string, unknown>;
  cost_summary?: CostSummary | null;
  quota_guard?: QuotaGuard | null;
  files_touched?: string[];
  git_status?: string[];
  base_commit?: string | null;
  acceptance?: string[];
  ac_gate?: AcGate | null;
  read_only_audit?: ReadOnlyAudit | null;
  formatted_logs?: string[];
  raw_logs?: string[];
}

interface BenchmarkResultEntry {
  blind_label: string;
  profile: string;
  worker: string;
  model?: string | null;
  reasoning_effort?: string | null;
  task_id?: string | null;
  elapsed_seconds?: number | null;
  overall_score: number;
  dimension_scores?: Record<string, number>;
  strengths?: string[];
  weaknesses?: string[];
}

interface BenchmarkSummary {
  benchmark_id: string;
  title: string;
  category: string;
  status: string;
  phase?: string;
  winner_profile?: string | null;
  winner_blind_label?: string | null;
  judge_summary?: string | null;
  judge?: { worker?: string; model?: string | null; reasoning_effort?: string | null };
  rubric?: string[];
  results?: BenchmarkResultEntry[];
  candidate_count?: number;
  elapsed_seconds?: number | null;
  updated_at?: number | null;
  error?: string | null;
}

interface BenchmarkDetail extends BenchmarkSummary {
  prompt?: string;
  working_dir?: string;
  candidates?: Array<{
    profile: string;
    worker: string;
    model?: string | null;
    reasoning_effort?: string | null;
    blind_label?: string | null;
    task_id?: string | null;
    status?: string;
    elapsed_seconds?: number | null;
    output?: string;
    error?: string | null;
  }>;
}

interface LeaderboardCategory {
  rounds: number;
  top_profile?: string | null;
  best_by_dimension?: Record<string, { profile: string; avg_score: number }>;
  ranking?: Array<{
    profile: string;
    worker: string;
    rounds: number;
    wins: number;
    win_rate_percent: number;
    avg_score: number;
    dimension_averages?: Record<string, number>;
  }>;
}

interface MonitorSnapshot {
  locale?: string;
  report_locale?: string;
  gemini_worker?: { enabled: boolean };
  quotas?: {
    gemini?: GeminiQuota;
    codex?: CodexQuota;
    claude?: ClaudeQuota;
    deepseek?: DeepSeekQuota;
    colab?: ColabUsage;
    updated_at?: string;
    cached?: boolean;
    cache_age_seconds?: number;
    cooldown_note?: string;
  };
  tasks?: TaskItem[];
  benchmarks?: BenchmarkSummary[];
  leaderboard?: {
    total_completed_benchmarks?: number;
    categories?: Record<string, LeaderboardCategory>;
  };
  defaults?: Record<string, string>;
  preferred_view_mode?: 'compact' | 'full' | 'auto';
}

declare const __AVATAR_GEMINI__: string;
declare const __AVATAR_CODEX__: string;
declare const __AVATAR_CLAUDE__: string;
declare const __AVATAR_DEEPSEEK__: string;

const AVATARS: Record<string, string> = {
  gemini: __AVATAR_GEMINI__,
  codex: __AVATAR_CODEX__,
  claude: __AVATAR_CLAUDE__,
  deepseek: __AVATAR_DEEPSEEK__,
};

const app = new App({ name: 'Multi-Agent Monitor', version: '1.0.0' }, {});

let latestSnapshot: MonitorSnapshot | null = null;
let panelTab: 'tasks' | 'benchmarks' = 'tasks';
let compactBoardFilter: 'all' | 'running' | 'todo' | 'done' = 'all';
let viewMode: 'auto' | 'compact' | 'full' = 'auto';
let userToggledMode = false;
let isRefreshing = false;
// Resolve transient notices at render time so an open drawer can change language.
type Notice = () => string;
let bannerNote: Notice | undefined;

let selectedTaskId: string | null = null;
let selectedTaskDetail: TaskDetail | null = null;
let detailLoading = false;
let detailRequest = 0;
let detailError: Notice | undefined;
interface TaskDiff {
  task_id: string;
  changed_file_count: number;
  untracked_count: number;
  diff_stat: string;
  base_commit?: string | null;
  preexisting_dirty_count?: number;
  preexisting_dirty_paths?: string[];
  timed_out?: boolean;
  error?: string | null;
}
let diffState: { loading?: boolean; result?: TaskDiff; error?: Notice } = {};
const ackInFlight = new Set<string>();
let ackError: Notice | undefined;
let showRawLogs = false;
let showRawOutput = false;
let copyFeedback: Message | '' = '';

// Agent Dock multi-select; survives re-renders and polling.
const selectedIds = new Set<string>();
let dockBusy = false;
let dockResult: { delivery: Delivery; text: string } | undefined;

let selectedBenchmarkId: string | null = null;
let selectedBenchmarkDetail: BenchmarkDetail | null = null;
let benchDetailLoading = false;
let benchDetailError: Notice | undefined;

function isCompactActive(): boolean {
  if (viewMode === 'compact') return true;
  if (viewMode === 'full') return false;
  return window.innerWidth <= 560;
}

function formatShortCountdown(iso: string | null | undefined): string {
  if (!iso) return '--';
  const target = Date.parse(iso);
  if (Number.isNaN(target)) return '';
  const diffMs = target - Date.now();
  if (diffMs <= 0) return 'Resetting soon';
  const totalMin = Math.floor(diffMs / 60_000);
  const days = Math.floor(totalMin / 1440);
  const hours = Math.floor((totalMin % 1440) / 60);
  const mins = totalMin % 60;
  if (days > 0) return `${days}d${hours}h`;
  if (hours > 0) return `${hours}h${mins}m`;
  return `${Math.max(1, mins)}m`;
}

// @md-renderer-begin (pure helpers; also exercised by tests/test_p1_manager_quota_bench_ui.py)
function escapeHtml(text: unknown): string {
  return String(text ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function renderInlineMarkdown(text: string): string {
  const codeSlots: string[] = [];
  let s = text.replace(/`([^`]+)`/g, (_m, code: string) => {
    const idx = codeSlots.length;
    codeSlots.push(`<code class="md-inline-code">${escapeHtml(code)}</code>`);
    return `\u0000CODE${idx}\u0000`;
  });

  s = escapeHtml(s);

  // Markdown links [label](target) -> styled pill/code or safe label
  s = s.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_m, label: string, target: string) => {
    return `<span class="md-link" title="${target}">${label}</span>`;
  });

  // Bold & italic
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/__([^_]+)__/g, '<strong>$1</strong>');
  s = s.replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?:;]|$)/g, '$1<em>$2</em>');

  // Restore inline code
  s = s.replace(/\u0000CODE(\d+)\u0000/g, (_m, idx: string) => codeSlots[Number(idx)] ?? '');
  return s;
}

interface FenceInfo {
  char: string;
  len: number;
  lang: string;
}

// Opening code fence: 0-3 spaces indent, 3+ backticks or tildes, then an optional info string
// (e.g. ```c++, ```c#, ```` (4+), ~~~python, ``` js title="a.ts"). Backtick info strings may not contain backticks.
function parseFenceOpen(line: string): FenceInfo | null {
  const m = line.match(/^ {0,3}(`{3,}|~{3,})(.*)$/);
  if (!m) return null;
  const marker = m[1];
  const info = m[2] || '';
  if (marker[0] === '`' && info.includes('`')) return null;
  const lang = info.trim().split(/\s+/)[0] || '';
  return { char: marker[0], len: marker.length, lang };
}

// Closing fence: same fence char, at least as long as the opener, nothing but whitespace after.
function isFenceClose(line: string, fence: FenceInfo): boolean {
  const m = line.match(/^ {0,3}(`{3,}|~{3,})\s*$/);
  return !!m && m[1][0] === fence.char && m[1].length >= fence.len;
}

function renderMarkdown(md: string): string {
  const normalized = md.replace(/\r\n?/g, '\n').trim();
  if (!normalized) return '';

  const lines = normalized.split('\n');
  const out: string[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block (``` / ```` / ~~~, any info string such as c++, c#, "js title=x")
    const fence = parseFenceOpen(line);
    if (fence) {
      const lang = fence.lang;
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !isFenceClose(lines[i], fence)) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++; // skip closing fence
      out.push(
        `<pre class="md-code-block">${lang ? `<div class="md-code-lang">${escapeHtml(lang)}</div>` : ''}<code>${escapeHtml(codeLines.join('\n'))}</code></pre>`,
      );
      continue;
    }

    // Blank line
    if (!line.trim()) {
      i++;
      continue;
    }

    // Horizontal rule
    if (/^\s*(?:---+|___+|\*\*\*+)\s*$/.test(line)) {
      out.push('<hr class="md-hr" />');
      i++;
      continue;
    }

    // Heading (# .. ####)
    const heading = line.match(/^\s*(#{1,4})\s+(.+?)\s*#*$/);
    if (heading) {
      const level = Math.min(4, heading[1].length);
      out.push(`<h${level} class="md-h md-h${level}">${renderInlineMarkdown(heading[2])}</h${level}>`);
      i++;
      continue;
    }

    // Blockquote
    if (/^\s*>\s?/.test(line)) {
      const quoteLines: string[] = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        quoteLines.push(lines[i].replace(/^\s*>\s?/, ''));
        i++;
      }
      out.push(`<blockquote class="md-quote">${quoteLines.map((l) => renderInlineMarkdown(l)).join('<br/>')}</blockquote>`);
      continue;
    }

    // Table (header | sep | rows)
    if (
      line.includes('|') &&
      i + 1 < lines.length &&
      /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(lines[i + 1])
    ) {
      const splitRow = (r: string) =>
        r
          .trim()
          .replace(/^\|/, '')
          .replace(/\|$/, '')
          .split('|')
          .map((c) => c.trim());
      const headers = splitRow(line);
      i += 2;
      const bodyRows: string[][] = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        bodyRows.push(splitRow(lines[i]));
        i++;
      }
      out.push(
        `<div class="md-table-wrap"><table class="md-table"><thead><tr>${headers
          .map((h) => `<th>${renderInlineMarkdown(h)}</th>`)
          .join('')}</tr></thead><tbody>${bodyRows
          .map((r) => `<tr>${r.map((c) => `<td>${renderInlineMarkdown(c)}</td>`).join('')}</tr>`)
          .join('')}</tbody></table></div>`,
      );
      continue;
    }

    // Unordered list
    if (/^\s*[-*+]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*+]\s+/, ''));
        i++;
      }
      out.push(`<ul class="md-list">${items.map((it) => `<li>${renderInlineMarkdown(it)}</li>`).join('')}</ul>`);
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ''));
        i++;
      }
      out.push(`<ol class="md-list">${items.map((it) => `<li>${renderInlineMarkdown(it)}</li>`).join('')}</ol>`);
      continue;
    }

    // Paragraph (coalesce contiguous plain lines)
    const paraLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !parseFenceOpen(lines[i]) &&
      !/^\s*(?:#{1,4}\s|>\s?|[-*+]\s|\d+\.\s|(?:---+|___+|\*\*\*+)\s*$)/.test(lines[i])
    ) {
      paraLines.push(lines[i].trim());
      i++;
    }
    // Dead-loop guard: a line that looks block-level but matched no block branch above (e.g. a bare "# ")
    // must still be consumed so every iteration advances `i`.
    if (paraLines.length === 0) {
      paraLines.push(lines[i].trim());
      i++;
    }
    out.push(`<p class="md-p">${paraLines.map((l) => renderInlineMarkdown(l)).join('<br/>')}</p>`);
  }

  return out.join('');
}
// @md-renderer-end

function formatTokens(n: number | undefined): string {
  if (!n) return '0';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

function formatResetCountdown(iso: string | null | undefined): string {
  if (!iso) return tr('Reset time unknown');
  const target = Date.parse(iso);
  if (Number.isNaN(target)) return iso;
  const diffMs = target - Date.now();
  if (diffMs <= 0) return tr('Resetting soon');
  const totalMin = Math.floor(diffMs / 60_000);
  const days = Math.floor(totalMin / 1440);
  const hours = Math.floor((totalMin % 1440) / 60);
  const mins = totalMin % 60;
  if (days > 0) return `${tr('Resets in')} ${days}d ${hours}h`;
  if (hours > 0) return `${tr('Resets in')} ${hours}h ${mins}m`;
  return `${tr('Resets in')} ${Math.max(1, mins)}m`;
}

function formatStatusLabel(status: string, compact: boolean): string {
  switch (status) {
    case 'running':
      return tr('Running');
    case 'judging':
      return tr('Judging');
    case 'completed':
      return compact ? tr('Done') : tr('Completed');
    case 'failed':
      return tr('Failed');
    case 'cancelled':
      return compact ? tr('Cancel') : tr('Cancelled');
    case 'interrupted':
      return compact ? tr('Halted') : tr('Interrupted');
    default:
      return status ? providerStatus(status) : tr('Unknown');
  }
}

function renderStatusBadge(status: string, compact: boolean): string {
  const cls =
    status === 'running' || status === 'judging'
      ? 'badge-info'
      : status === 'completed'
        ? 'badge-ok'
        : 'badge-danger';
  const sizeCls = compact ? ' badge-xs' : '';
  return `<span class="badge ${cls}${sizeCls}">${escapeHtml(formatStatusLabel(status, compact))}</span>`;
}

function formatRelativeTime(epochSec: number | null | undefined): string {
  if (!epochSec) return '';
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - epochSec));
  if (diff < 60) return tr('{time} ago', { time: `${diff}s` });
  if (diff < 3600) return tr('{time} ago', { time: `${Math.floor(diff / 60)}m` });
  if (diff < 86400) return tr('{time} ago', { time: `${Math.floor(diff / 3600)}h` });
  return tr('{time} ago', { time: `${Math.floor(diff / 86400)}d` });
}

function formatElapsedDuration(startEpochSec: number | null | undefined): string {
  if (!startEpochSec) return '';
  const secs = Math.max(0, Math.floor(Date.now() / 1000 - startEpochSec));
  if (secs < 60) return `${secs}s`;
  const mins = Math.floor(secs / 60);
  if (mins < 60) return `${mins}m ${secs % 60}s`;
  const hrs = Math.floor(mins / 60);
  return `${hrs}h ${mins % 60}m`;
}

function unescapeJsonFragment(raw: string): string {
  try {
    return JSON.parse(`"${raw}"`);
  } catch {
    return raw.replace(/\\n/g, ' ').replace(/\\"/g, '"').replace(/\\\\/g, '\\');
  }
}

function humanizeLogLine(line: string | null | undefined): string {
  const s = String(line ?? '').trim();
  if (!s) return '';

  if (s.startsWith('[out]')) {
    const raw = s.slice(5).trim();
    if (raw.startsWith('{')) {
      try {
        const obj = JSON.parse(raw) as Record<string, unknown>;
        const evType = String(obj.type ?? '');
        if (evType === 'thread.started') return tr('Session started');
        if (evType === 'turn.started') return tr('Thinking & executing');
        if (evType === 'turn.completed') {
          const u = (obj.usage || {}) as Record<string, number>;
          const parts: string[] = [];
          if (u.input_tokens != null) parts.push(`in ${formatTokens(u.input_tokens)}`);
          if (u.output_tokens != null) parts.push(`out ${formatTokens(u.output_tokens)}`);
          return parts.length ? `${tr('Turn completed')} (${parts.join(' · ')} tok)` : tr('Turn completed');
        }
        if (evType === 'item.completed' || evType === 'item.started') {
          const item = (obj.item || {}) as Record<string, unknown>;
          const itype = String(item.type ?? '');
          if (itype === 'agent_message' && item.text) {
            return `💬 ${String(item.text).replace(/\s+/g, ' ').trim().slice(0, 160)}`;
          }
          if (itype === 'command_execution' && item.command) {
            return `⚙️ Running command:${String(item.command).replace(/\s+/g, ' ').trim().slice(0, 140)}`;
          }
          if (itype === 'reasoning') return '💭 Reasoning...';
          if (itype === 'file_change') return '📝 Editing file';
        }
        if ('duration_api_ms' in obj || 'total_cost_usd' in obj) {
          const parts: string[] = [];
          if (typeof obj.duration_api_ms === 'number') {
            parts.push(`API ${(obj.duration_api_ms / 1000).toFixed(1)}s`);
          }
          const u = (obj.usage || {}) as Record<string, number>;
          if (u.output_tokens != null) parts.push(`out ${formatTokens(u.output_tokens)} tok`);
          if (typeof obj.total_cost_usd === 'number') parts.push(`$${obj.total_cost_usd.toFixed(2)}`);
          return parts.length ? `${tr('Completed')} (${parts.join(' · ')})` : tr('Completed');
        }
      } catch {
        // Fallback for truncated JSON lines
        const mText = raw.match(/"type"\s*:\s*"agent_message".*?"text"\s*:\s*"((?:[^"\\]|\\.)*)/);
        if (mText) {
          return `💬 ${unescapeJsonFragment(mText[1]).replace(/\s+/g, ' ').trim().slice(0, 160)}`;
        }
        const mCmd = raw.match(/"type"\s*:\s*"command_execution".*?"command"\s*:\s*"((?:[^"\\]|\\.)*)/);
        if (mCmd) {
          return `⚙️ Running command:${unescapeJsonFragment(mCmd[1]).replace(/\s+/g, ' ').trim().slice(0, 140)}`;
        }
        if (raw.includes('"duration_api_ms"') || raw.includes('"total_cost_usd"')) {
          const parts: string[] = [];
          const mMs = raw.match(/"duration_api_ms"\s*:\s*(\d+)/);
          if (mMs) parts.push(`API ${(Number(mMs[1]) / 1000).toFixed(1)}s`);
          const mOut = raw.match(/"output_tokens"\s*:\s*(\d+)/);
          if (mOut) parts.push(`out ${formatTokens(Number(mOut[1]))} tok`);
          const mCost = raw.match(/"total_cost_usd"\s*:\s*([0-9.]+)/);
          if (mCost) parts.push(`$${Number(mCost[1]).toFixed(2)}`);
          return parts.length ? `${tr('Completed')} (${parts.join(' · ')})` : tr('Completed');
        }
        if (raw.includes('"turn.completed"')) return tr('Turn completed');
      }
    }
  }

  if (s.startsWith('[err]')) return `⚠️ ${s.slice(5).trim().slice(0, 160)}`;
  if (s.startsWith('[quota]')) return `⚡ ${tr('Quota protection')}:${s.slice(7).trim().slice(0, 180)}`;
  if (s.startsWith('[gemini]')) {
    const summary = s.slice(8).trim();
    return `Gemini · ${summary.slice(0, 160)}`;
  }
  const mDsStep = s.match(/^\[deepseek\]\s+step\s+(\d+)\s+->\s+tool\s+(.+)$/);
  if (mDsStep) return `⚙️ Step ${mDsStep[1]} · tool ${mDsStep[2]}`;
  const mDsDone = s.match(/^\[deepseek\]\s+finished in (\d+) step\(s\), touched (\d+) file\(s\)/);
  if (mDsDone) return `Completed (steps: ${mDsDone[1]} · files changed: ${mDsDone[2]})`;
  if (s.startsWith('[orchestrator]')) return `🎯 ${s.replace(/^\[orchestrator\]\s*/, '')}`;
  return s.slice(0, 180);
}

function getTaskPreviewText(t: TaskItem): { text: string; isOutput: boolean } {
  if (t.output_preview && t.output_preview.trim()) {
    return { text: t.output_preview.trim(), isOutput: true };
  }
  if (t.activity_preview && t.activity_preview.trim()) {
    return { text: t.activity_preview.trim(), isOutput: false };
  }
  const logs = t.recent_logs || [];
  for (let i = logs.length - 1; i >= 0; i--) {
    const h = humanizeLogLine(logs[i]);
    if (h) return { text: h, isOutput: false };
  }
  return { text: '', isOutput: false };
}

// @quota-time-begin
function computeWindowTimeProgress(
  win: QuotaWindow | null | undefined, defaultWindowMins: number, nowMs: number,
) {
  if (!win?.resets_at) return null;
  const resetMs = Date.parse(win.resets_at);
  const mins = win.window_mins && win.window_mins > 0 ? win.window_mins : defaultWindowMins;
  const windowMs = mins * 60_000;
  if (!Number.isFinite(resetMs) || !Number.isFinite(windowMs) || windowMs <= 0) return null;
  // Match the fill: both time and quota are measured as the amount remaining.
  const remainingMs = Math.max(0, Math.min(windowMs, resetMs - nowMs));
  const elapsedMs = windowMs - remainingMs;
  return {
    windowMs, elapsedMs,
    remainingTimePct: remainingMs / windowMs * 100,
    elapsedTimePct: elapsedMs / windowMs * 100,
  };
}

type WindowProgress = NonNullable<ReturnType<typeof computeWindowTimeProgress>>;

function formatWindowElapsedLabel({ windowMs, elapsedMs }: WindowProgress): string {
  const dayMs = 86_400_000;
  if (windowMs >= dayMs) {
    const totalDays = Math.ceil(windowMs / dayMs);
    const day = Math.min(totalDays, Math.floor(elapsedMs / dayMs) + 1);
    return tr('Day {day} of {total}', { day, total: totalDays });
  }
  function duration(ms: number): string {
    const minutes = Math.floor(ms / 60_000);
    if (!minutes) return '<1m';
    if (minutes < 60) return `${minutes}m`;
    return `${Math.floor(minutes / 60)}h` + (minutes % 60 ? `${minutes % 60}m` : '');
  }
  return `${tr('Elapsed')} ${duration(elapsedMs)} / ${duration(windowMs)}`;
}

function windowTimeHint(progress: WindowProgress): string {
  return tr('Time marker: {pct}% time left ({elapsed})', { pct: progress.remainingTimePct.toFixed(0), elapsed: formatWindowElapsedLabel(progress) });
}
// @quota-time-end

function quotaNotice(note: string): string {
  const cooldown = note.match(/^To avoid rate limits, wait (\d+)s before forcing another refresh\.$/);
  if (cooldown) return tr('To avoid rate limits, wait {n}s before forcing another refresh.', { n: cooldown[1] });
  const stale = note.match(/^Using the last successful cached result \(latest request: (.*)\)$/);
  return stale ? tr('Using the last successful cached result (latest request: {error})', { error: stale[1] }) : note;
}

function providerStatus(status: string): string {
  return status === 'loading' || status === 'error' || status === 'unknown' || status === 'idle' || status === 'blocked' ? tr(status) : status;
}

function renderTimeMarker(theme: 'gemini' | 'codex' | 'claude', progress: WindowProgress | null): string {
  if (!progress) return '';
  return `<span class="bar-time-marker accent-${theme}" style="left:${progress.remainingTimePct.toFixed(2)}%" title="${escapeHtml(windowTimeHint(progress))}"></span>`;
}

function renderWindowRow(
  label: string,
  win: QuotaWindow | null | undefined,
  theme: 'gemini' | 'codex' | 'claude',
  defaultWindowMins: number,
): string {
  if (!win) {
    return `
      <div class="quota-row">
        <div class="quota-row-head">
          <span class="quota-label">${escapeHtml(label)}</span>
          <span class="quota-muted">${tr('No data')}</span>
        </div>
        <div class="bar-track"><div class="bar-fill tone-muted" style="width:0%"></div></div>
      </div>
    `;
  }
  const progress = computeWindowTimeProgress(win, defaultWindowMins, Date.now());
  const used = Math.max(0, Math.min(100, Number(win.used_percent ?? 0)));
  const rem = Math.max(0, Math.min(100, Number(win.remaining_percent ?? (100 - used))));
  const fillClass = rem <= 10 ? 'tone-danger' : rem < 20 ? 'tone-warn' : `bar-${theme}`;
  const warnTag =
    rem <= 10
      ? `<span class="quota-flag quota-flag-danger">${tr('Critical')}</span>`
      : rem < 20
        ? `<span class="quota-flag quota-flag-warn">${tr('Low')}</span>`
        : '';
  return `
    <div class="quota-row">
      <div class="quota-row-head">
        <span class="quota-label">${escapeHtml(label)}${warnTag}</span>
        <span class="quota-val">
          <strong class="accent-${theme}">${rem.toFixed(0)}% ${tr('left')}</strong>
          <span class="quota-sub">(${used.toFixed(0)}% ${tr('used')})</span>
        </span>
      </div>
      <div class="bar-wrap">
        <div class="bar-track bar-track-${theme}">
          <div class="bar-fill ${fillClass}" style="width:${rem}%"></div>
        </div>
        ${renderTimeMarker(theme, progress)}
      </div>
      <div class="quota-reset">
        <span>${escapeHtml(formatResetCountdown(win.resets_at))}</span>
        ${progress ? `<span>${escapeHtml(formatWindowElapsedLabel(progress))}</span>` : ''}
      </div>
    </div>
  `;
}

function renderGeminiCard(
  gemini: GeminiQuota | undefined,
  enabled: boolean,
  defaults: Record<string, string>,
  colab: ColabUsage | undefined,
): string {
  const status = gemini?.status ?? 'loading';
  const ok = status === 'ok';
  const badge = ok
    ? `<span class="badge badge-gemini">${enabled ? tr('Lead + Worker') : tr('Lead')}</span>`
    : `<span class="badge badge-warn">${escapeHtml(providerStatus(status))}</span>`;

  let body = '';
  if (ok) {
    body = `
      ${renderWindowRow(tr('5h window'), gemini?.five_hour, 'gemini', 300)}
      ${renderWindowRow(tr('7d quota'), gemini?.weekly, 'gemini', 10080)}
    `;
  } else {
    body = `<div class="card-err">${escapeHtml(gemini?.error || tr('Reading agy usage --json quota...'))}</div>`;
  }

  return `
    <section class="card card-gemini">
      <header class="card-head">
        <div class="card-title-wrap">
          <img class="avatar avatar-gemini" src="${AVATARS.gemini}" alt="Gemini" />
          <h3>Gemini</h3>
        </div>
        ${badge}
      </header>
      ${body}
      ${renderColabRow(colab)}
    </section>
  `;
}

function renderCodexCard(codex: CodexQuota | undefined, defaults: Record<string, string>): string {
  const status = codex?.status ?? 'loading';
  const ok = status === 'ok';
  const badge = ok
    ? `<span class="badge badge-codex">${escapeHtml(codex?.plan_type || tr('Connected'))}</span>`
    : `<span class="badge badge-warn">${escapeHtml(providerStatus(status))}</span>`;

  let body = '';
  if (ok) {
    body = `
      ${renderWindowRow(tr('5h window'), codex?.five_hour, 'codex', 300)}
      ${renderWindowRow(tr('7d quota'), codex?.weekly, 'codex', 10080)}
    `;
  } else {
    body = `<div class="card-err">${escapeHtml(codex?.error || tr('Reading codex app-server quota...'))}</div>`;
  }

  return `
    <section class="card card-codex">
      <header class="card-head">
        <div class="card-title-wrap">
          <img class="avatar avatar-codex" src="${AVATARS.codex}" alt="Codex" />
          <h3>Codex</h3>
        </div>
        ${badge}
      </header>
      ${body}
    </section>
  `;
}

function renderClaudeCard(claude: ClaudeQuota | undefined, defaults: Record<string, string>): string {
  const status = claude?.status ?? 'loading';
  const ok = status === 'ok';
  const badge = ok
    ? `<span class="badge badge-claude">${escapeHtml(claude?.plan_type || tr('Connected'))}</span>`
    : status === 'local_only'
      ? `<span class="badge badge-warn">${tr('Local stats')}</span>`
      : `<span class="badge badge-warn">${escapeHtml(providerStatus(status))}</span>`;

  let body = '';
  if (ok) {
    const subPills: string[] = [];
    if (claude?.weekly_sonnet) {
      subPills.push(`Sonnet 7d ${(100 - claude.weekly_sonnet.used_percent).toFixed(0)}% ${tr('left')}`);
    }
    if (claude?.weekly_opus) {
      subPills.push(`Opus 7d ${(100 - claude.weekly_opus.used_percent).toFixed(0)}% ${tr('left')}`);
    }
    body = `
      ${renderWindowRow(tr('5h session'), claude?.five_hour, 'claude', 300)}
      ${renderWindowRow(tr('7d quota'), claude?.weekly, 'claude', 10080)}
      ${subPills.length ? `<div class="sub-pills">${subPills.map((p) => `<span class="pill pill-claude">${escapeHtml(p)}</span>`).join('')}</div>` : ''}
      ${claude?.stale_note ? `<div class="card-note">${escapeHtml(quotaNotice(claude.stale_note))}</div>` : ''}
    `;
  } else {
    const loc = claude?.local_usage;
    body = `
      <div class="local-stat-grid">
        <div class="stat-box">
          <div class="stat-k">${tr('Local tokens, 5h')}</div>
          <div class="stat-v accent-claude">${formatTokens(loc?.five_hour_tokens)}</div>
        </div>
        <div class="stat-box">
          <div class="stat-k">${tr('Local tokens, 7d')}</div>
          <div class="stat-v accent-claude">${formatTokens(loc?.weekly_tokens)}</div>
        </div>
      </div>
      <div class="card-note">${escapeHtml(claude?.error || claude?.note || tr('Reading Claude usage...'))}</div>
    `;
  }

  return `
    <section class="card card-claude">
      <header class="card-head">
        <div class="card-title-wrap">
          <img class="avatar avatar-claude" src="${AVATARS.claude}" alt="Claude" />
          <h3>Claude</h3>
        </div>
        ${badge}
      </header>
      ${body}
    </section>
  `;
}

function renderDeepSeekCard(ds: DeepSeekQuota | undefined, defaults: Record<string, string>): string {
  const status = ds?.status ?? 'loading';
  const ok = status === 'ok';
  const badge = ok
    ? ds?.is_available
      ? `<span class="badge badge-deepseek">${tr('Funded')}</span>`
      : `<span class="badge badge-danger">${tr('Low balance')}</span>`
    : `<span class="badge badge-warn">${escapeHtml(providerStatus(status))}</span>`;

  let body = '';
  if (ok) {
    const balances = [...(ds?.balances || [])].sort(
      (a, b) => Number(b.total_balance || 0) - Number(a.total_balance || 0),
    );
    if (balances.length === 0) {
      body = `<div class="card-note">${tr('Account connected; no balance details yet.')}</div>`;
    } else {
      body = balances
        .map((b, idx) => {
          const symbol = b.currency === 'CNY' ? '¥' : b.currency === 'USD' ? '$' : '';
          return `
            <div class="balance-hero ${idx === 0 ? 'balance-primary' : 'balance-secondary'}">
              <div class="balance-main ${idx === 0 ? 'accent-deepseek' : ''}">${symbol}${escapeHtml(b.total_balance)} <span class="balance-cur">${escapeHtml(b.currency)}</span></div>
              <div class="balance-split">
                <span>${tr('Topped up')}: ${symbol}${escapeHtml(b.topped_up_balance ?? '0')}</span>
                <span>${tr('Granted')}: ${symbol}${escapeHtml(b.granted_balance ?? '0')}</span>
              </div>
            </div>
          `;
        })
        .join('');
    }
  } else {
    body = `<div class="card-err">${escapeHtml(ds?.error || tr('Reading DeepSeek balance...'))}</div>`;
  }

  return `
    <section class="card card-deepseek">
      <header class="card-head">
        <div class="card-title-wrap">
          <img class="avatar avatar-deepseek" src="${AVATARS.deepseek}" alt="DeepSeek" />
          <h3>DeepSeek</h3>
        </div>
        ${badge}
      </header>
      ${body}
    </section>
  `;
}

function renderColabRow(colab: ColabUsage | undefined): string {
  if (!colab || isProviderHidden(colab)) return '';
  const ok = colab.status === 'ok';
  const burning = ok && !!colab.burning;
  const flag = burning ? `<span class="quota-flag quota-flag-danger">${tr('Burning')}</span>` : '';
  const value = !ok
    ? '<span class="mini-muted">—</span>'
    : burning
      ? `<strong class="quota-flag-danger">${Number(colab.balance).toFixed(2)} CU</strong><span class="mini-reset">${Number(colab.usage_rate_per_hr).toFixed(2)}/hr</span>`
      : `<strong class="accent-gemini">${Number(colab.balance).toFixed(2)} CU</strong>`;
  const tip = !ok
    ? colab.error || tr('Failed to read colab usage')
    : burning
      ? tr('Consuming CU (active sessions: {n}); stop the session when done', { n: Number(colab.active_assignments) })
      : tr('Colab CU balance');
  return `
    <div class="mini-head" title="${escapeHtml(tip)}"${burning ? ' role="alert"' : ''}>
      <span class="mini-name">Colab${flag}</span>
      <span class="mini-val">${value}</span>
    </div>
  `;
}

function renderPanelTabSwitch(taskCount: number, benchCount: number, compact: boolean): string {
  const cls = compact ? 'tab-btn tab-btn-xs' : 'tab-btn';
  return `
    <div class="panel-tabs">
      <button class="${cls} ${panelTab === 'tasks' ? 'active' : ''}" data-panel-tab="tasks">${tr('Tasks')} (${taskCount})</button>
      <button class="${cls} ${panelTab === 'benchmarks' ? 'active' : ''}" data-panel-tab="benchmarks">${tr('Benchmarks')} (${benchCount})</button>
    </div>
  `;
}

function renderBenchmarksPanel(
  benchmarks: BenchmarkSummary[],
  leaderboard: MonitorSnapshot['leaderboard'],
  compact: boolean,
): string {
  const categories = leaderboard?.categories || {};
  const catNames = Object.keys(categories);

  const matrixHtml = catNames.length
    ? catNames
        .map((cat) => {
          const info = categories[cat];
          const ranking = info.ranking || [];
          const bestDims = Object.entries(info.best_by_dimension || {});
          return `
            <div class="bench-cat-card">
              <div class="bench-cat-head">
                <span class="bench-cat-name">${escapeHtml(cat)}</span>
                <span class="mini-muted">${tr('Rounds')}: ${info.rounds} · ${tr('Top')}:<strong>${escapeHtml(info.top_profile || '-')}</strong></span>
              </div>
              <div class="bench-rank-list">
                ${ranking
                  .map(
                    (r, idx) => `
                    <div class="bench-rank-row">
                      <span class="bench-rank-pos">${idx === 0 ? '🏆' : `#${idx + 1}`}</span>
                      <span class="bench-rank-prof">${escapeHtml(r.profile)}</span>
                      <span class="bench-rank-stat"><strong>${r.avg_score.toFixed(1)}</strong> ${tr('pts · Win')} ${r.win_rate_percent.toFixed(0)}% (${r.wins}/${r.rounds})</span>
                    </div>`,
                  )
                  .join('')}
              </div>
              ${
                bestDims.length
                  ? `<div class="bench-dim-pills">
                      ${bestDims
                        .map(
                          ([dim, best]) =>
                            `<span class="pill" title="${tr('Best at')} ${escapeHtml(dim)}">${escapeHtml(dim)}: <strong>${escapeHtml(best.profile)}</strong> (${best.avg_score.toFixed(1)})</span>`,
                        )
                        .join('')}
                    </div>`
                  : ''
              }
            </div>
          `;
        })
        .join('')
    : `<div class="empty-tasks ${compact ? 'empty-tasks-sm' : ''}">${tr('No benchmark stats yet. Run blind_benchmark on real tasks to compare performance by scenario.')}</div>`;

  const listHtml = benchmarks.length
    ? benchmarks
        .map((b) => {
          const parsed = parseTaskLabel(b.title || b.benchmark_id);
          const statusBadge = renderStatusBadge(b.status, compact);
          const metaParts: string[] = [];
          if (parsed.date) metaParts.push(parsed.date);
          const rel = formatRelativeTime(b.updated_at);
          if (rel) metaParts.push(rel);
          if (b.candidate_count) metaParts.push(`${tr('Candidates')}: ${b.candidate_count}`);
          if (b.elapsed_seconds != null) metaParts.push(`${Math.round(b.elapsed_seconds)}s`);
          const summaryLine = b.error
            ? b.error
            : b.judge_summary
              ? b.judge_summary
              : b.winner_profile
                ? `${tr('Winner')}: ${b.winner_profile}`
                : b.status === 'judging'
                  ? tr('Anonymous blind scoring...')
                  : tr('Candidates running...');
          const fullTitleTip = b.title ? `${b.title} (${b.benchmark_id})` : b.benchmark_id;
          const catBadge = b.category
            ? `<span class="type-pill">${escapeHtml(b.category)}</span>`
            : parsed.type
              ? `<span class="type-pill">${escapeHtml(parsed.type)}</span>`
              : '';

          return `
            <div class="task-row task-clickable" data-open-bench="${escapeHtml(b.benchmark_id)}" role="button" tabindex="0" title="${escapeHtml(fullTitleTip)}">
              <div class="task-top" style="flex-direction:column;align-items:stretch;gap:4px">
                <div class="task-left" style="align-items:flex-start">
                  <span class="task-title-2">${escapeHtml(parsed.topic || b.benchmark_id)}</span>
                </div>
                <div class="task-right" style="flex-wrap:wrap">
                  ${catBadge}
                  ${b.winner_profile ? `<span class="badge badge-ok${compact ? ' badge-xs' : ''}" title="${tr('Round winner')}">🏆 ${escapeHtml(b.winner_profile)}</span>` : ''}
                  ${statusBadge}
                </div>
              </div>
              ${metaParts.length ? `<div class="task-meta task-meta-1" title="${escapeHtml(metaParts.join(' · '))}">${escapeHtml(metaParts.join(' · '))}</div>` : ''}
              <div class="${b.error ? 'task-err' : 'task-preview task-preview-out task-preview-2'}">${escapeHtml(summaryLine)}</div>
            </div>
          `;
        })
        .join('')
    : '';

  const matrixSection = catNames.length
    ? `
      <details open style="margin-bottom:8px">
        <summary class="detail-sec-head" style="cursor:pointer;list-style:none;margin-bottom:6px">
          <h4>${tr('Capability matrix')}</h4>
          <span class="pill">${escapeHtml(catNames.length)}</span>
        </summary>
        <div style="${compact ? 'display:flex;flex-direction:column;gap:8px' : 'display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px;align-items:start'}">${matrixHtml}</div>
      </details>
    `
    : matrixHtml;

  const listSection = listHtml
    ? `
      <details open>
        <summary class="detail-sec-head" style="cursor:pointer;list-style:none;margin-bottom:6px">
          <h4>${tr('Benchmark history')}</h4>
          <span class="pill">${escapeHtml(benchmarks.length)}</span>
        </summary>
        <div class="task-list" style="${compact ? '' : 'display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px;align-items:start'}">${listHtml}</div>
      </details>
    `
    : '';

  return `
    <div class="bench-panel-body">
      ${matrixSection}
      ${listSection}
    </div>
  `;
}

function renderBenchmarkDetailOverlay(): string {
  if (!selectedBenchmarkId) return '';
  const fallback = (latestSnapshot?.benchmarks || []).find((b) => b.benchmark_id === selectedBenchmarkId);
  const b: Partial<BenchmarkDetail> = selectedBenchmarkDetail || fallback || { benchmark_id: selectedBenchmarkId };
  const status = b.status || 'unknown';
  const statusBadge = renderStatusBadge(status, false);
  const rubric = b.rubric || [];
  const results = b.results || [];
  const candidates = b.candidates || [];

  const scoreTableHtml =
    results.length > 0
      ? `
        <div class="md-table-wrap">
          <table class="md-table">
            <thead>
              <tr>
                <th>${tr('Identity')}</th>
                <th>${tr('Alias')}</th>
                <th>${tr('Overall')}</th>
                ${rubric.map((dim) => `<th>${escapeHtml(dim)}</th>`).join('')}
                <th>${tr('Time')}</th>
              </tr>
            </thead>
            <tbody>
              ${results
                .map((r) => {
                  const isWin = b.winner_profile && r.profile === b.winner_profile;
                  return `
                    <tr>
                      <td><strong>${isWin ? '🏆 ' : ''}${escapeHtml(r.profile)}</strong></td>
                      <td><code>${escapeHtml(r.blind_label)}</code></td>
                      <td><strong>${r.overall_score.toFixed(1)}</strong></td>
                      ${rubric
                        .map((dim) => {
                          const v = r.dimension_scores?.[dim];
                          return `<td>${typeof v === 'number' ? v.toFixed(1) : '-'}</td>`;
                        })
                        .join('')}
                      <td>${r.elapsed_seconds != null ? `${r.elapsed_seconds}s` : '-'}</td>
                    </tr>
                  `;
                })
                .join('')}
            </tbody>
          </table>
        </div>
      `
      : `<div class="detail-empty">${benchDetailLoading ? tr('Loading scores...') : tr('No blind review results yet.')}</div>`;

  const prosConsHtml = results.length
    ? results
        .map(
          (r) => `
          <div class="bench-eval-card">
            <div class="bench-eval-head">
              <strong>${b.winner_profile === r.profile ? '🏆 ' : ''}${escapeHtml(r.profile)}</strong>
              <span class="pill">${escapeHtml(r.blind_label)} · ${r.overall_score.toFixed(1)} pts</span>
            </div>
            ${
              r.strengths && r.strengths.length
                ? `<div class="bench-pros">✅ ${tr('Strengths')}: ${escapeHtml(r.strengths.join('; '))}</div>`
                : ''
            }
            ${
              r.weaknesses && r.weaknesses.length
                ? `<div class="bench-cons">⚠️ ${tr('Weaknesses')}: ${escapeHtml(r.weaknesses.join('; '))}</div>`
                : ''
            }
          </div>
        `,
        )
        .join('')
    : '';

  const candOutputsHtml = candidates.length
    ? candidates
        .map(
          (c) => `
          <details class="detail-fold">
            <summary>
              ${escapeHtml(c.profile)}${c.blind_label ? ` (${tr('Alias')} ${escapeHtml(c.blind_label)})` : ''} · ${escapeHtml(formatStatusLabel(c.status || '', false))}${c.elapsed_seconds != null ? ` · ${c.elapsed_seconds}s` : ''}
            </summary>
            ${
              c.error
                ? `<pre class="detail-pre detail-pre-err">${escapeHtml(c.error)}</pre>`
                : c.output
                  ? `<div class="detail-md">${renderMarkdown(c.output)}</div>`
                  : `<div class="detail-empty">${tr('No output')}</div>`
            }
          </details>
        `,
        )
        .join('')
    : '';

  return `
    <div class="detail-backdrop" id="bench-backdrop">
      <div class="detail-drawer" role="dialog" aria-modal="true">
        <header class="detail-head">
          <div class="detail-head-left">
            <button id="btn-bench-close" class="btn-ghost btn-sm">${tr('← Back')}</button>
            <div class="detail-title-wrap">
              <h2 class="detail-title">${escapeHtml(b.title || selectedBenchmarkId)}</h2>
              <div class="detail-sub">${escapeHtml(b.category || 'general')} · ${escapeHtml(selectedBenchmarkId)}</div>
            </div>
          </div>
          <div class="detail-head-right">
            ${statusBadge}
            ${languageSelector()}
            <button aria-label="${tr('Refresh details')}" id="btn-bench-refresh" class="btn-ghost btn-sm" ${benchDetailLoading ? 'disabled' : ''}>${benchDetailLoading ? '…' : '↻'}</button>
          </div>
        </header>
        <div class="detail-body">
          ${benchDetailError ? `<div class="banner banner-sm">${escapeHtml(benchDetailError())}</div>` : ''}
          ${b.error ? `<div class="banner banner-sm banner-danger">${escapeHtml(b.error)}</div>` : ''}
          ${
            b.winner_profile
              ? `<div class="bench-winner-box">🏆 <strong>${tr('Winner')}: ${escapeHtml(b.winner_profile)}</strong>${b.winner_blind_label ? ` (${tr('Alias')} ${escapeHtml(b.winner_blind_label)})` : ''}${b.judge_summary ? `<div class="bench-winner-sum">${escapeHtml(b.judge_summary)}</div>` : ''}</div>`
              : ''
          }
          <section class="detail-section">
            <div class="detail-sec-head">
              <h4>${tr('Blind review scores')}</h4>
              ${b.judge?.worker ? `<span class="mini-muted">${tr('Judge')}: ${escapeHtml(b.judge.worker)} (${escapeHtml(b.judge.reasoning_effort || 'high')})</span>` : ''}
            </div>
            ${scoreTableHtml}
            ${prosConsHtml ? `<div class="bench-eval-list">${prosConsHtml}</div>` : ''}
          </section>
          ${candOutputsHtml ? `<section class="detail-section"><div class="detail-sec-head"><h4>${tr('Full candidate answers')}</h4></div>${candOutputsHtml}</section>` : ''}
          ${
            b.prompt
              ? `<details class="detail-fold"><summary>${tr('View benchmark prompt')}</summary><pre class="detail-pre detail-prompt">${escapeHtml(b.prompt)}</pre></details>`
              : ''
          }
        </div>
      </div>
    </div>
  `;
}


// Legacy read compatibility only for saved titles with a type prefix.
const LABEL_TYPES = '功能|设计|修复|优化|发布|探索|研究|文档';
const FULL_LABEL_RE = new RegExp(`^(\\d{2})(\\d{2})\\s*[｜|]\\s*(${LABEL_TYPES})\\s*[｜|]\\s*(.+)$`);
const SHORT_LABEL_RE = new RegExp(`^(${LABEL_TYPES})\\s*[｜|]\\s*(.+)$`);

function parseTaskLabel(raw?: string | null): { date: string; type: string; topic: string } {
  const text = (raw || '').trim();
  if (!text) return { date: '', type: '', topic: '' };
  const full = text.match(FULL_LABEL_RE);
  if (full) return { date: `${full[1]}/${full[2]}`, type: full[3], topic: full[4].trim() };
  const short = text.match(SHORT_LABEL_RE);
  if (short) return { date: '', type: short[1], topic: short[2].trim() };
  return { date: '', type: '', topic: text };
}

function renderAckNote(task: TaskItem): string {
  return task.acked && task.ack_note
    ? `<div class="mini-muted" style="overflow-wrap:anywhere">${tr('Cleared')}: ${escapeHtml(task.ack_note)}</div>` : '';
}

function renderCompactDecision(task: TaskItem): string {
  if (taskBoardColumn(task) !== 'needs_decision') {
    return task.acked && task.ack_note
      ? `<div class="mini-muted task-meta-1" title="${tr('Cleared')}: ${escapeHtml(task.ack_note)}">${tr('Cleared')}: ${escapeHtml(task.ack_note)}</div>`
      : '';
  }
  const pending = task.report?.pending?.trim();
  if (!pending) return '';
  return `<div class="mini-muted task-meta-1" style="color:var(--warn,#f59e0b)" title="${tr('Needs Decision')}:${escapeHtml(pending)}"><strong>${tr('Needs Decision')}: </strong>${escapeHtml(pending)}</div>`;
}

const auditBadgeClass = { clean: 'badge-ok', changed: 'badge-danger', unverified: 'badge-warn' } as const;

// The AC gate only checks that the report cites each check, so it never renders as a success.
function renderAuditBadges(t: Pick<TaskItem, 'ac_gate' | 'read_only_audit'>, compact: boolean): string {
  const size = compact ? ' badge-xs' : '';
  const badges: string[] = [];
  const gate = t.ac_gate;
  if (gate) {
    const gaps = gate.missing.length + gate.unexecuted.length;
    const tip = tr('Report citations (self-reported, not verification): {count} cited, {missing} missing, {skipped} not run', {
      count: `${gate.cited.length}/${gate.declared}`, missing: gate.missing.length, skipped: gate.unexecuted.length,
    });
    badges.push(`<span class="badge ${gaps ? 'badge-warn' : 'badge-info'}${size}" title="${escapeHtml(tip)}">${tr('AC cited')} ${gate.cited.length}/${gate.declared}</span>`);
  }
  const audit = t.read_only_audit;
  if (audit) {
    badges.push(`<span class="badge ${auditBadgeClass[audit.status] ?? 'badge-warn'}${size}" title="${tr('Read-only audit')}: ${escapeHtml(tr(audit.status))}">${tr('RO')} ${escapeHtml(tr(audit.status))}</span>`);
  }
  return badges.join('');
}

function renderAuditSection(d: Partial<TaskDetail>): string {
  const gate = d.ac_gate;
  const audit = d.read_only_audit;
  if (!gate && !audit) return '';
  const checks = gate
    ? Array.from({ length: gate.declared }, (_, i) => {
        const n = i + 1;
        const state = gate.missing.includes(n) ? tr('Missing') : gate.unexecuted.includes(n) ? tr('Not run') : tr('Cited');
        return `<li><code>[AC-${n}] ${state}</code> ${escapeHtml(d.acceptance?.[i] ?? '')}</li>`;
      }).join('')
    : '';
  const violations = (audit?.violations ?? []).map((path) => `<li><code>${escapeHtml(path)}</code></li>`).join('');
  return `
    <section class="detail-section">
      ${checks ? `<ul class="detail-file-list">${checks}</ul><div class="mini-muted">${tr('Citations are self-reported and do not prove the checks passed.')}</div>` : ''}
      ${audit?.note ? `<div class="mini-muted">${escapeHtml(audit.note)}</div>` : ''}
      ${violations ? `<ul class="detail-file-list">${violations}</ul>` : ''}
    </section>
  `;
}

function renderBoardTaskCard(t: TaskItem, compact: boolean): string {
  const isRunning = t.status === 'running';
  const parsed = parseTaskLabel(t.label || t.task_id);
  const statusBadge = renderStatusBadge(t.status, compact);
  const runtimeBadge = isRunning && t.runtime_state === 'blocked'
    ? `<span class="badge badge-xs badge-warn">${tr('blocked')}</span>`
    : isRunning && t.runtime_state === 'idle'
      ? `<span class="badge badge-xs mini-muted">${tr('idle')} ${Math.floor((t.stall_seconds ?? 0) / 60)}m</span>`
      : '';
  const metaHtmlParts: string[] = [];
  const metaTitleParts: string[] = [];
  if (parsed.date) {
    metaHtmlParts.push(escapeHtml(parsed.date));
    metaTitleParts.push(parsed.date);
  }
  if (isRunning && t.created_at) {
    const elapsedText = formatElapsedDuration(t.created_at);
    metaHtmlParts.push(`<span data-live-elapsed="${escapeHtml(String(t.created_at))}">${escapeHtml(elapsedText)}</span>`);
    metaTitleParts.push(elapsedText);
  } else {
    const rel = formatRelativeTime(t.updated_at);
    if (rel) {
      metaHtmlParts.push(escapeHtml(rel));
      metaTitleParts.push(rel);
    }
  }
  const addMeta = (value: string) => {
    metaHtmlParts.push(escapeHtml(value));
    metaTitleParts.push(value);
  };
  if ((t.rounds || 1) >= 2) addMeta(`R${t.rounds}`);
  if (t.model) addMeta(t.model);
  if (t.reasoning_effort) addMeta(t.reasoning_effort);
  if (t.elapsed_seconds != null) addMeta(`${Math.round(t.elapsed_seconds)}s`);
  if (t.cost_summary?.cost_usd != null) addMeta(`$${t.cost_summary.cost_usd.toFixed(2)}`);
  else if (t.cost_summary?.estimated_cny != null) addMeta(`~¥${t.cost_summary.estimated_cny.toFixed(2)}`);
  if (t.files_touched && t.files_touched.length > 0) addMeta(`${tr('files')}: ${t.files_touched.length}`);

  const guardBadge = t.quota_guard?.auto_downgraded
    ? `<span class="badge badge-warn${compact ? ' badge-xs' : ''}" title="${escapeHtml(t.quota_guard.message || '')}">${compact ? tr('Down') : tr('Downgraded')}</span>`
    : t.quota_guard?.level === 'warning' || t.quota_guard?.level === 'critical'
      ? `<span class="badge badge-warn${compact ? ' badge-xs' : ''}" title="${escapeHtml(t.quota_guard.message || '')}">${compact ? tr('Low') : tr('Low quota')}</span>`
      : '';

  const avatarHtml = AVATARS[t.worker]
    ? `<img class="avatar-mini avatar-${escapeHtml(t.worker)}" style="margin-top:2px" src="${AVATARS[t.worker]}" alt="${escapeHtml(t.worker)}" title="${escapeHtml(t.worker)}" />`
    : `<span class="worker-tag worker-${escapeHtml(t.worker)}">${escapeHtml(t.worker)}</span>`;

  const report = t.report;
  const conclusion = report?.conclusion?.trim();
  const conform = t.report_conform ?? report?.conform;
  const reportBadge = t.status === 'completed' && !t.benchmark_id && conform === false
    ? `<span class="badge badge-xs badge-info" title="${tr('Missing or invalid report conclusion or status')}">${tr('Report format')}</span>`
    : '';
  const previewParts: string[] = [];
  if (conclusion && conform !== false) {
    const statusIcon = report?.status ? `${report.status} ` : '';
    previewParts.push(`<div class="task-preview task-preview-out task-preview-2">${escapeHtml(statusIcon + conclusion)}</div>`);
  } else if (!t.error) {
    const preview = getTaskPreviewText(t);
    if (preview.text) {
      previewParts.push(`<div class="task-preview task-preview-2 ${preview.isOutput ? 'task-preview-out' : ''}">${escapeHtml(preview.text)}</div>`);
    }
  }
  const decisionLine = renderCompactDecision(t);
  if (decisionLine) previewParts.push(decisionLine);
  if (t.error) previewParts.push(`<div class="task-err">${escapeHtml(t.error)}</div>`);

  const fullTitleTip = t.label ? `${t.label} (${t.task_id})` : t.task_id;
  const metaHtml = metaHtmlParts.join(' · ');
  const metaTitle = metaTitleParts.join(' · ');

  const column = taskBoardColumn(t);
  const needsDecision = column === 'needs_decision';
  const ackable = needsDecision || column === 'to_review';
  const todoBadge = compact && ackable
    ? `<span class="badge badge-xs ${needsDecision ? 'badge-warn' : 'badge-info'}">${needsDecision ? tr('Decide') : tr('Review')}</span>`
    : '';

  return `
    <div class="task-row task-clickable" data-open-task="${escapeHtml(t.task_id)}" role="button" tabindex="0" title="${escapeHtml(fullTitleTip)}">
      <div class="task-top" style="flex-direction:column;align-items:stretch;gap:4px">
        <div class="task-left" style="align-items:flex-start">
          <input type="checkbox" class="task-select" data-select-id="${escapeHtml(t.task_id)}" aria-label="${tr('Select task')}" ${selectedIds.has(t.task_id) ? 'checked' : ''} />
          ${avatarHtml}
          <span class="task-title-2">${escapeHtml(parsed.topic || t.task_id)}</span>
        </div>
        <div class="task-right" style="flex-wrap:wrap">
          ${parsed.type ? `<span class="type-pill">${escapeHtml(parsed.type)}</span>` : ''}
          ${todoBadge}
          ${reportBadge}
          ${guardBadge}
          ${renderAuditBadges(t, compact)}
          ${runtimeBadge}
          ${statusBadge}
          ${
            ackable
              ? `<button class="btn-ghost btn-xs" data-ack-id="${escapeHtml(t.task_id)}" title="${needsDecision ? tr('Resolve & sign off') : tr('Sign off')}" ${ackInFlight.has(t.task_id) ? 'disabled' : ''}>${needsDecision ? tr('Clear') : tr('Sign off')}</button>`
              : ''
          }
          ${isRunning ? `<button class="btn-cancel btn-cancel-xs" data-cancel-id="${escapeHtml(t.task_id)}">${compact ? tr('Stop') : tr('Terminate')}</button>` : ''}
        </div>
      </div>
      ${metaHtml ? `<div class="task-meta task-meta-1" title="${escapeHtml(metaTitle)}">${metaHtml}</div>` : ''}
      ${previewParts.join('')}
    </div>
  `;
}

const boardColumns = {
  get running() { return tr('Running'); },
  get needs_decision() { return tr('Needs Decision'); },
  get to_review() { return tr('To Review'); },
  get done() { return tr('Done'); },
} as const;

function taskBoardColumn(task: TaskItem): keyof typeof boardColumns {
  if (task.status === 'running') return 'running';
  if (task.acked === true) return 'done';
  if (task.report?.pending?.trim() || /⚠|❌/.test(task.report?.status ?? '') ||
      ['failed', 'interrupted', 'cancelled'].includes(task.status)) {
    return 'needs_decision';
  }
  return 'to_review';
}

function renderTasksSection(
  tasks: TaskItem[],
  benchmarks: BenchmarkSummary[],
  leaderboard: MonitorSnapshot['leaderboard'],
): string {
  const renderRows = (items: TaskItem[]) => items.length
    ? items.map((t) => renderBoardTaskCard(t, false)).join('')
    : `<div class="empty-tasks">${tr('No tasks')}</div>`;

  const rows = `<div id="task-board" style="display:grid;grid-template-columns:repeat(4,minmax(230px,1fr));gap:10px;overflow-x:auto;align-items:start">
      ${Object.entries(boardColumns).map(([key, title]) => {
        const items = tasks.filter((task) => taskBoardColumn(task) === key);
        return `<section class="task-list" style="min-width:0;overflow-wrap:anywhere">
          <div class="detail-sec-head"><h4>${escapeHtml(title)}</h4><span class="pill">${escapeHtml(items.length)}</span></div>
          ${renderRows(items)}
        </section>`;
      }).join('')}
    </div>`;

  return `
    <section class="tasks-panel">
      <header class="tasks-head">
        ${renderPanelTabSwitch(tasks.length, benchmarks.length, false)}
      </header>
      ${
        panelTab === 'tasks'
          ? `<div class="task-list">${rows}</div>`
          : renderBenchmarksPanel(benchmarks, leaderboard, false)
      }
    </section>
  `;
}

function renderCompactRow(
  theme: 'gemini' | 'codex' | 'claude',
  name: string,
  status: string | undefined,
  fiveHour: QuotaWindow | null | undefined,
  weekly: QuotaWindow | null | undefined,
  fallbackText?: string,
  extraHtml = '',
): string {
  const now = Date.now();
  function renderWindow(label: '5h' | '7d', win: QuotaWindow | null | undefined) {
    const rem = win ? Math.max(0, Math.min(100, Number(win.remaining_percent ?? 0))) : 0;
    const progress = computeWindowTimeProgress(win, label === '5h' ? 300 : 10080, now);
    const tone = !win ? 'muted' : rem <= 10 ? 'danger' : rem < 20 ? 'warn' : '';
    const fillClass = tone ? `tone-${tone}` : `bar-${theme}`;
    const warnFlag = tone === 'danger' || tone === 'warn'
      ? `<span class="quota-flag quota-flag-${tone}">${tone === 'danger' ? tr('Critical') : tr('Low')}</span>`
      : '';
    const rightMeta = win
      ? `<strong class="accent-${theme}">${rem.toFixed(0)}%</strong><span class="mini-reset">${escapeHtml(formatShortCountdown(win.resets_at))}</span>`
      : `<span class="mini-muted">${escapeHtml(providerStatus(fallbackText || status || '...'))}</span>`;
    const tip = win ? `${name} ${label} ${rem.toFixed(0)}% ${tr('left')}${progress ? ' · ' + windowTimeHint(progress) : ''}` : '';
    const html = `
      <div class="mini-window">
        <div class="mini-head">
          <span class="mini-name">${label === '5h' ? escapeHtml(name) + ' ' : ''}<span class="mini-period">${label}</span>${warnFlag}</span>
          <span class="mini-val">${rightMeta}</span>
        </div>
        <div class="bar-wrap">
          <div class="bar-track mini-track">
            <div class="bar-fill ${fillClass}" style="width:${rem}%"></div>
          </div>
          ${renderTimeMarker(theme, progress)}
        </div>
      </div>`;
    return { html, tip };
  }

  const short = renderWindow('5h', status === 'ok' ? fiveHour : null);
  const week = status === 'ok' && weekly ? renderWindow('7d', weekly) : null;
  const rowTip = [short.tip, week?.tip].filter(Boolean).join('\n');
  return `
    <div class="mini-row mini-row-${theme}" title="${escapeHtml(rowTip || name)}">
      <img class="mini-avatar avatar-${theme}" src="${AVATARS[theme]}" alt="${escapeHtml(name)}" />
      <div class="mini-mid">${short.html}${week?.html ?? ''}${extraHtml}</div>
    </div>
  `;
}

function renderCompactDeepSeekRow(ds: DeepSeekQuota | undefined): string {
  const ok = ds?.status === 'ok';
  const balances = [...(ds?.balances || [])].sort(
    (a, b) => Number(b.total_balance || 0) - Number(a.total_balance || 0),
  );
  const top = balances[0];
  let valHtml = `<span class="mini-muted">${escapeHtml(providerStatus(ds?.status || '...'))}</span>`;
  let tip = tr('DeepSeek API balance');
  if (ok && top) {
    const symbol = top.currency === 'CNY' ? '¥' : top.currency === 'USD' ? '$' : '';
    valHtml = `<strong class="accent-deepseek">${symbol}${escapeHtml(top.total_balance)}</strong><span class="mini-reset">${escapeHtml(top.currency)}</span>`;
    tip = `${tr('Total')} ${symbol}${top.total_balance} ${top.currency} (${tr('Topped up')} ${symbol}${top.topped_up_balance ?? '0'} / ${tr('Granted')} ${symbol}${top.granted_balance ?? '0'})`;
  }

  return `
    <div class="mini-row mini-row-deepseek" title="${escapeHtml(tip)}">
      <img class="mini-avatar avatar-deepseek" src="${AVATARS.deepseek}" alt="DeepSeek" />
      <div class="mini-mid">
        <div class="mini-head">
          <span class="mini-name">DeepSeek</span>
          <span class="mini-val">${valHtml}</span>
        </div>
      </div>
    </div>
  `;
}

function renderCompactTasks(
  tasks: TaskItem[],
  benchmarks: BenchmarkSummary[],
  leaderboard: MonitorSnapshot['leaderboard'],
): string {
  const renderCompactBoardCard = (t: TaskItem): string => renderBoardTaskCard(t, true);

  const grouped: Record<keyof typeof boardColumns, TaskItem[]> = {
    running: [],
    needs_decision: [],
    to_review: [],
    done: [],
  };
  for (const task of tasks) grouped[taskBoardColumn(task)].push(task);

  const filters = [
    { key: 'running', label: tr('Run'), title: boardColumns.running, items: grouped.running },
    {
      key: 'todo',
      label: tr('Todo'),
      title: `${boardColumns.needs_decision} + ${boardColumns.to_review}`,
      items: [...grouped.needs_decision, ...grouped.to_review],
    },
    { key: 'done', label: tr('Done'), title: boardColumns.done, items: grouped.done },
  ] as const;

  let rows: string;
  if (compactBoardFilter === 'all') {
    rows = !tasks.length
      ? `<div class="empty-tasks empty-tasks-sm">${tr('No tasks yet')}</div>`
      : (Object.entries(boardColumns) as [keyof typeof boardColumns, string][])
          .map(([key, title]) => {
            const items = grouped[key];
            if (!items.length) return '';
            return `
              <details open style="margin-bottom:6px">
                <summary class="detail-sec-head" style="cursor:pointer;list-style:none;margin-bottom:6px">
                  <h4>${escapeHtml(title)}</h4>
                  <span class="pill">${escapeHtml(items.length)}</span>
                </summary>
                <div class="task-list">${items.map(renderCompactBoardCard).join('')}</div>
              </details>
            `;
          })
          .filter(Boolean)
          .join('');
  } else {
    const active = filters.find((f) => f.key === compactBoardFilter)!;
    rows = active.items.length
      ? `<div class="task-list">${active.items.map(renderCompactBoardCard).join('')}</div>`
      : `<div class="empty-tasks empty-tasks-sm">${escapeHtml(tr('No {filter} tasks', { filter: active.title }))}</div>`;
  }

  return `
    <section class="mini-tasks-panel">
      <header class="mini-tasks-head" style="flex-wrap:wrap;gap:6px">
        ${renderPanelTabSwitch(tasks.length, benchmarks.length, true)}
        ${
          panelTab === 'tasks'
            ? `<div class="filter-group">
                <button class="filter-btn filter-btn-xs ${compactBoardFilter === 'all' ? 'active' : ''}" data-compact-board="all" title="${tr('All')}">${tr('All')} <span class="filter-count">${tasks.length}</span></button>
                ${filters
                  .map(
                    ({ key, label, title, items }) =>
                      `<button class="filter-btn filter-btn-xs ${compactBoardFilter === key ? 'active' : ''}" data-compact-board="${key}" title="${escapeHtml(title)}">${label} <span class="filter-count">${items.length}</span></button>`,
                  )
                  .join('')}
              </div>`
            : ''
        }
      </header>
      ${
        panelTab === 'tasks'
          ? `<div class="mini-task-list">${rows}</div>`
          : renderBenchmarksPanel(benchmarks, leaderboard, true)
      }
    </section>
  `;
}

function isProviderHidden(info: { status?: string } | undefined): boolean {
  return info?.status === 'unavailable' || info?.status === 'unauthenticated';
}

function renderProviderList(entries: [{ status?: string } | undefined, () => string][]): string {
  const visible = entries.filter(([info]) => !isProviderHidden(info));
  return visible.length
    ? visible.map(([, renderEntry]) => renderEntry()).join('')
    : `<div class="card-note">${tr('No signed-in CLI or API key detected. Sign in, then click Refresh.')}</div>`;
}

function renderCompactBody(
  quotas: NonNullable<MonitorSnapshot['quotas']>,
  tasks: TaskItem[],
  benchmarks: BenchmarkSummary[],
  leaderboard: MonitorSnapshot['leaderboard'],
): string {
  const claudeFallback =
    quotas.claude?.status === 'local_only'
      ? `${formatTokens(quotas.claude.local_usage?.five_hour_tokens)} tok`
      : quotas.claude?.status;

  return `
    <div class="mini-stack">
      ${renderProviderList([
        [quotas.gemini, () => renderCompactRow('gemini', 'Gemini', quotas.gemini?.status, quotas.gemini?.five_hour, quotas.gemini?.weekly, undefined, renderColabRow(quotas.colab))],
        [quotas.codex, () => renderCompactRow('codex', 'Codex', quotas.codex?.status, quotas.codex?.five_hour, quotas.codex?.weekly)],
        [quotas.claude, () => renderCompactRow('claude', 'Claude', quotas.claude?.status, quotas.claude?.five_hour, quotas.claude?.weekly, claudeFallback)],
        [quotas.deepseek, () => renderCompactDeepSeekRow(quotas.deepseek)],
      ])}
    </div>
    ${renderCompactTasks(tasks, benchmarks, leaderboard)}
  `;
}

function renderTaskFooter(task?: TaskItem): string {
  if (!task || task.status === 'running') return '';
  const saving = ackInFlight.has(task.task_id);
  const label = task.acked ? tr('✓ Signed off · Undo') : taskBoardColumn(task) === 'needs_decision' ? tr('Resolve & sign off') : tr('Sign off');
  return `
    <footer class="detail-sticky-footer">
      ${renderAckNote(task)}
      ${ackError ? `<div class="banner banner-danger" role="alert">${escapeHtml(ackError())}</div>` : ''}
      <button id="btn-task-ack" class="${task.acked ? 'btn-ghost' : 'btn-primary'} btn-sm" ${saving ? 'disabled' : ''}>${saving ? tr('Saving…') : label}</button>
    </footer>`;
}

function renderDiffStat(): string {
  const diff = diffState.result;
  return `
    <button id="btn-task-diff" class="btn-ghost btn-sm" ${diffState.loading ? 'disabled' : ''}>${diffState.loading ? tr('Loading diff…') : tr('Diff stat')}</button>
    ${diffState.error ? `<div class="banner" role="alert">${escapeHtml(diffState.error())}</div>` : ''}
    ${diff ? `<section class="detail-section">
      <div class="detail-sec-head"><h4>${tr('Workspace changes · files')}: ${escapeHtml(diff.changed_file_count)} (${tr('untracked')}: ${escapeHtml(diff.untracked_count)})</h4></div>
      <div class="mini-muted">${diff.base_commit ? `${tr('Compared with dispatch baseline')} ${escapeHtml(diff.base_commit.slice(0, 7))}` : tr('Compared with HEAD (no dispatch baseline)')}</div>
      ${diff.preexisting_dirty_count ? `<div class="mini-muted">${tr('Already dirty at dispatch')} (${escapeHtml(diff.preexisting_dirty_count)}): ${escapeHtml((diff.preexisting_dirty_paths ?? []).join(', '))}</div>` : ''}
      <pre class="detail-pre">${escapeHtml(diff.diff_stat || tr('No diff stats'))}</pre>
    </section>` : ''}
  `;
}

function renderTaskDetailOverlay(): string {
  if (!selectedTaskId) return '';

  const fallbackSummary = (latestSnapshot?.tasks || []).find((t) => t.task_id === selectedTaskId);
  if (selectedTaskDetail && fallbackSummary && selectedTaskDetail.rounds !== fallbackSummary.rounds) {
    selectedTaskDetail = null;
  }
  const d: Partial<TaskDetail> = selectedTaskDetail || fallbackSummary || { task_id: selectedTaskId };
  const worker = d.worker || '';
  const status = d.status || 'unknown';
  const isRunning = status === 'running';
  const cs = d.cost_summary;
  const guard = d.quota_guard;
  const modelFrom = guard?.model_downgraded_from;
  const effortFrom = guard?.downgraded_from;
  const duration = d.elapsed_seconds != null ? `${d.elapsed_seconds}s` : '';
  const cost = cs?.cost_usd != null ? `$${cs.cost_usd.toFixed(3)}`
    : cs?.estimated_cny != null ? `~¥${cs.estimated_cny.toFixed(3)}` : '';
  const summary = [worker.charAt(0).toUpperCase() + worker.slice(1), d.model, d.reasoning_effort,
    d.sandbox_mode, `R${d.rounds || 1}`, duration, cost].filter(Boolean).join(' · ');
  const rows = [
    selectedTaskId,
    `${tr('Duration')} ${duration || '—'} · ${tr('Turns/steps')} ${cs?.turns_or_steps ?? '—'}`,
    cs && `${tr('Input')} ${formatTokens(cs.input_tokens)} · ${tr('Cache hit')} ${cs.cache_hit_percent ?? 0}%`,
    cs && `${tr('Output')} ${formatTokens(cs.output_tokens)} · ${tr('Thinking')} ${formatTokens(cs.thinking_tokens)}`,
    `${tr('Cost')} ${cost || '—'}${cs?.five_hour_delta_percent != null ? ` · ${tr('5h quota used')} ${cs.five_hour_delta_percent}%` : ''}`,
    modelFrom && `${tr('Model')} ${d.model || '—'} (${tr('from')} ${modelFrom})`,
    effortFrom && `${tr('Effort')} ${d.reasoning_effort || '—'} (${tr('from')} ${effortFrom})`,
    d.depends_on?.length && `${tr('Depends on')} ${d.depends_on.join(', ')}`,
    d.runtime_state && `${providerStatus(d.runtime_state)} · ${d.stall_seconds ?? 0}s ${tr('since update')}`,
  ].filter(Boolean);
  const report = fallbackSummary?.report;
  const gate = d.ac_gate;
  const audit = d.read_only_audit;
  const auditIssue = audit && audit.status !== 'clean';
  const expandReview = gate?.missing.length || gate?.unexecuted.length || auditIssue;
  const alerts = [
    detailError?.(), d.error,
    /⚠|❌/.test(report?.status ?? '') && `${tr('Report')} ${report?.status}`,
    !fallbackSummary?.acked && report?.pending && `${tr('Decision pending')} · ${report.pending}`,
    gate?.missing.length && `${tr('AC missing')} ${gate.missing.join(', ')}`,
    gate?.unexecuted.length && `${tr('AC not run')} ${gate.unexecuted.join(', ')}`,
    auditIssue && `${tr('RO')} ${tr(audit.status)}`,
    (modelFrom || effortFrom || guard?.auto_downgraded || guard?.model_downgraded || guard?.level === 'critical' || guard?.level === 'warning')
      && (guard?.message || tr('Quota downgrade')),
  ].filter(Boolean).join(' · ');
  const ctx = d.context_estimate;
  const contextBar = ctx ? `
    <div class="cost-box">
      <div class="cost-k">${tr('Estimated context')} ~${Math.round(ctx.percent)}% · ${formatTokens(ctx.tokens)} / ${formatTokens(ctx.window_tokens)}</div>
      <div class="bar-track"><div class="bar-fill ${ctx.percent >= 75 ? 'tone-warn' : 'bar-codex'}" style="width:${Math.min(100, ctx.percent)}%"></div></div>
      ${ctx.percent >= 75 ? `<div class="cost-sub">${tr('Consider manually compacting the session before the next round.')}</div>` : ''}
    </div>` : '';

  const outputText = (d.output || '').trim();
  const files = (d.files_touched && d.files_touched.length > 0 ? d.files_touched : d.git_status) || [];
  const rawLogs = d.raw_logs || fallbackSummary?.recent_logs || [];
  const formattedLogs =
    d.formatted_logs && d.formatted_logs.length > 0
      ? d.formatted_logs
      : rawLogs.map((l) => humanizeLogLine(l)).filter(Boolean);
  const logsToDisplay = showRawLogs ? rawLogs : formattedLogs;

  return `
    <div class="detail-backdrop" id="detail-backdrop">
      <div class="detail-drawer" role="dialog" aria-modal="true">
        <header class="detail-head">
          <button id="btn-detail-close" class="btn-ghost btn-sm" aria-label="${tr('Back')}">←</button>
          <h2 class="detail-title" title="${escapeHtml(d.label || selectedTaskId)}">${escapeHtml(d.label || selectedTaskId)}</h2>
          ${renderStatusBadge(status, true)}
          ${languageSelector()}
          <button id="btn-detail-refresh" class="btn-ghost btn-sm" ${detailLoading ? 'disabled' : ''} aria-label="${tr('Refresh details')}">
            ${detailLoading ? '…' : '↻'}
          </button>
        </header>

        <div class="detail-body">
          <details class="detail-fold detail-meta" data-detail-key="metadata">
            <summary>${escapeHtml(summary)}</summary>
            ${rows.map(row => `<div>${escapeHtml(row)}</div>`).join('')}
            ${contextBar}
            ${isRunning ? `<button class="btn-cancel" data-cancel-id="${escapeHtml(selectedTaskId)}">${tr('Terminate')}</button>` : ''}
          </details>
          ${alerts ? `<div class="banner banner-sm detail-alert" role="alert">${escapeHtml(alerts)}</div>` : ''}

          <section class="detail-section">
            <div class="detail-sec-head">
              <h4>${tr('Final output')}</h4>
              ${
                outputText
                  ? `<div class="detail-sec-actions">
                      <button id="btn-toggle-raw-out" class="btn-ghost btn-xs">${showRawOutput ? tr('Rich view') : tr('View source')}</button>
                      <button id="btn-copy-output" class="btn-ghost btn-xs">${escapeHtml(tr(copyFeedback || 'Copy result'))}</button>
                    </div>`
                  : ''
              }
            </div>
            ${
              detailLoading && !selectedTaskDetail
                ? `<div class="detail-empty">${tr('Loading full output...')}</div>`
                : outputText
                  ? showRawOutput
                    ? `<pre class="detail-pre detail-output">${escapeHtml(outputText)}</pre>`
                    : `<div class="detail-md">${renderMarkdown(outputText)}</div>`
                  : `<div class="detail-empty">${isRunning ? tr('Task is running. The final summary and output appear here when it finishes; the live trace is below.') : tr('This task returned no text output.')}</div>`
            }
          </section>

          <details class="detail-fold" data-detail-key="acceptance" ${expandReview ? 'open' : ''}>
            <summary>${tr('Acceptance & changes · changed {n} files', { n: diffState.result?.changed_file_count ?? files.length })} ${renderAuditBadges(d, true)}</summary>
            ${renderDiffStat()}
            ${renderAuditSection(d)}
            ${files.length ? `<ul class="detail-file-list">
              ${files.map((f) => `<li><code>${escapeHtml(f)}</code></li>`).join('')}
            </ul>` : ''}
          </details>

          <details class="detail-fold" data-detail-key="trace">
            <summary>${tr('Execution trace')} (${logsToDisplay.length})</summary>
            <div class="detail-sec-head">
              <button id="btn-toggle-raw" class="btn-ghost btn-xs">${showRawLogs ? tr('Readable view') : tr('Raw JSON')}</button>
            </div>
            ${
              logsToDisplay.length > 0
                ? `<div class="detail-log-list ${showRawLogs ? 'detail-log-raw' : ''}">
                    ${logsToDisplay
                      .map(
                        (line, idx) =>
                          `<div class="detail-log-item"><span class="log-idx">${idx + 1}</span><span class="log-txt">${escapeHtml(line)}</span></div>`,
                      )
                      .join('')}
                  </div>`
                : `<div class="detail-empty">${tr('No execution logs')}</div>`
            }
          </details>

          ${d.working_dir ? `<details class="detail-fold" data-detail-key="directory">
            <summary>${tr('Working dir')}</summary><code class="detail-v">${escapeHtml(d.working_dir)}</code>
          </details>` : ''}

          ${
            d.prompt
              ? `
                <details class="detail-fold" data-detail-key="prompt">
                  <summary>${tr('Prompt')}</summary>
                  <pre class="detail-pre detail-prompt">${escapeHtml(d.prompt)}</pre>
                </details>
              `
              : ''
          }

          ${
            d.last_feedback
              ? `
                <details class="detail-fold" data-detail-key="feedback">
                  <summary>${tr('Feedback')}</summary>
                  <pre class="detail-pre detail-prompt">${escapeHtml(d.last_feedback)}</pre>
                </details>
              `
              : ''
          }
        </div>
        ${renderTaskFooter(fallbackSummary)}
      </div>
    </div>
  `;
}

const drawerStates = new Map<string, { scrollTop: number; choices: Map<string, boolean> }>();

function bindDrawerState(): void {
  const body = document.querySelector<HTMLElement>('#detail-backdrop .detail-body');
  if (!body || !selectedTaskId) return;
  const state = drawerStates.get(selectedTaskId) ?? { scrollTop: 0, choices: new Map<string, boolean>() };
  drawerStates.set(selectedTaskId, state);
  body.querySelectorAll<HTMLDetailsElement>('details[data-detail-key]').forEach((fold) => {
    const key = fold.dataset.detailKey!;
    fold.open = state.choices.get(key) ?? fold.open;
    let previous = fold.open;
    const remember = () => {
      if (fold.open !== previous) {
        previous = fold.open;
        state.choices.set(key, previous);
      }
    };
    fold.addEventListener('toggle', remember);
    // Capture changes even if render runs before the queued toggle event.
    body.addEventListener('before-replace', remember);
  });
  if (selectedTaskDetail) {
    body.scrollTop = state.scrollTop;
    body.addEventListener('before-replace', () => { state.scrollTop = body.scrollTop; });
  }
}

function languageSelector(): string {
  const current = document.documentElement.lang;
  return `<select class="btn-ghost btn-sm" data-locale aria-label="${tr('Language')}">
    ${Object.entries({ en: 'EN', zh: '中文', ja: '日本語' }).map(([id, name]) =>
      `<option value="${id}" lang="${id}" ${current === id ? 'selected' : ''}>${name}</option>`).join('')}
  </select>`;
}

function renderDock(tasks: TaskItem[]): string {
  const count = tasks.filter((t) => selectedIds.has(t.task_id)).length;
  if (!count || panelTab !== 'tasks') return '';
  const disabled = dockBusy ? 'disabled' : '';
  return `
    <div class="agent-dock" role="toolbar" aria-label="${tr('Agent Dock')}">
      <span class="dock-count">${tr('{n} selected', { n: count })}</span>
      <button id="btn-dock-clear" class="btn-ghost btn-sm">${tr('Clear selection')}</button>
      <button id="btn-dock-attach" class="btn-ghost btn-sm" ${disabled}>${tr('Attach')}</button>
      <button id="btn-dock-send" class="btn-primary btn-sm" ${disabled}>${tr('Send')}</button>
      ${dockResult ? `<div class="dock-note" role="status">${escapeHtml(deliveryMessage(dockResult.delivery))}</div>` : ''}
      ${dockResult?.delivery === 'failed' ? `<pre class="dock-manual">${escapeHtml(dockResult.text)}</pre>` : ''}
    </div>`;
}

async function sendSelection(mode: 'attach' | 'send'): Promise<void> {
  const picked = (latestSnapshot?.tasks || []).filter((t) => selectedIds.has(t.task_id));
  if (dockBusy || !picked.length) return;
  dockBusy = true;
  dockResult = undefined;
  render();
  const text = formatTaskBundle(picked);
  dockResult = { delivery: await deliver(app, mode, text), text };
  dockBusy = false;
  render();
}

function render(): void {
  const root = document.getElementById('app');
  if (!root) return;

  const snap = latestSnapshot || {};
  document.documentElement.lang = selectLocale(snap.locale);
  document.title = tr('Multi-Agent Monitor');
  const quotas = snap.quotas || {};
  const tasks = snap.tasks || [];
  const benchmarks = snap.benchmarks || [];
  const leaderboard = snap.leaderboard;
  const defaults = snap.defaults || {};
  const compact = isCompactActive();

  const hasActiveTasks = tasks.some((t) => t.status === 'running');
  const updateLabel = hasActiveTasks ? tr('Live') : '';
  const note = bannerNote?.() || quotaNotice(quotas.cooldown_note || '');
  const toggleLabel = compact ? tr('Full view') : tr('Compact');

  const mainHtml = compact
    ? `
      <div class="shell shell-compact">
        <header class="topbar topbar-compact">
          <div class="compact-title-wrap">
            <h1>${tr('5h Quota Left')}</h1>
            ${updateLabel ? `<span class="subtitle">${escapeHtml(updateLabel)}</span>` : ''}
          </div>
          <div class="top-actions">
            ${languageSelector()}
            <button id="btn-mode" class="btn-ghost">${toggleLabel}</button>
            <button id="btn-refresh" class="btn-primary btn-sm" ${isRefreshing ? 'disabled' : ''} title="${tr('Force quota refresh')}">
              ${isRefreshing ? '…' : '↻'}
            </button>
          </div>
        </header>
        ${note ? `<div class="banner banner-sm">${escapeHtml(note)}</div>` : ''}
        ${renderCompactBody(quotas, tasks, benchmarks, leaderboard)}
        ${renderDock(tasks)}
      </div>
    `
    : `
      <div class="shell">
        <header class="topbar">
          <div>
            <h1>${tr('Multi-Agent Monitor')}</h1>
            ${updateLabel ? `<div class="subtitle">${escapeHtml(updateLabel)}</div>` : ''}
          </div>
          <div class="top-actions">
            ${languageSelector()}
            <button id="btn-mode" class="btn-ghost">${toggleLabel}</button>
            <button id="btn-refresh" class="btn-primary" ${isRefreshing ? 'disabled' : ''}>
              ${isRefreshing ? tr('Refreshing...') : tr('↻ Refresh quota')}
            </button>
          </div>
        </header>
        ${note ? `<div class="banner">${escapeHtml(note)}</div>` : ''}
        <div class="quota-grid">
          ${renderProviderList([
            [quotas.gemini, () => renderGeminiCard(quotas.gemini, !!snap.gemini_worker?.enabled, defaults, quotas.colab)],
            [quotas.codex, () => renderCodexCard(quotas.codex, defaults)],
            [quotas.claude, () => renderClaudeCard(quotas.claude, defaults)],
            [quotas.deepseek, () => renderDeepSeekCard(quotas.deepseek, defaults)],
          ])}
        </div>
        ${renderTasksSection(tasks, benchmarks, leaderboard)}
        ${renderDock(tasks)}
      </div>
    `;

  const boardScroll = document.getElementById('task-board')?.scrollLeft ?? 0;
  root.querySelector('#detail-backdrop .detail-body')?.dispatchEvent(new Event('before-replace'));
  root.innerHTML = mainHtml + renderTaskDetailOverlay() + renderBenchmarkDetailOverlay();
  bindDrawerState();
  root.querySelectorAll<HTMLSelectElement>('[data-locale]').forEach((select) => {
    select.addEventListener('change', () => {
      const body = root.querySelector<HTMLElement>('#bench-backdrop .detail-body');
      const scroll = body?.scrollTop ?? 0;
      const folds = Array.from(body?.querySelectorAll('details') ?? [], fold => fold.open);
      saveLocale(select.value);
      render();
      const restored = root.querySelector<HTMLElement>('#bench-backdrop .detail-body');
      if (restored) {
        restored.querySelectorAll('details').forEach((fold, i) => { fold.open = folds[i]; });
        restored.scrollTop = scroll;
      }
    });
  });
  const boardElement = document.getElementById('task-board');
  if (boardElement) boardElement.scrollLeft = boardScroll;

  document.getElementById('btn-task-diff')?.addEventListener('click', () => {
    if (selectedTaskId) void loadTaskDiff(selectedTaskId);
  });
  document.getElementById('btn-task-ack')?.addEventListener('click', () => {
    const task = tasks.find((t) => t.task_id === selectedTaskId);
    if (task) void toggleTaskAck(task);
  });

  const modeBtn = document.getElementById('btn-mode');
  if (modeBtn) {
    modeBtn.addEventListener('click', () => {
      userToggledMode = true;
      viewMode = compact ? 'full' : 'compact';
      render();
    });
  }

  const refreshBtn = document.getElementById('btn-refresh');
  if (refreshBtn) {
    refreshBtn.addEventListener('click', () => {
      void fetchSnapshot(true);
    });
  }

  root.querySelectorAll<HTMLButtonElement>('[data-panel-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const tab = btn.dataset.panelTab as typeof panelTab | undefined;
      if (tab && tab !== panelTab) {
        panelTab = tab;
        render();
      }
    });
  });

  root.querySelectorAll<HTMLButtonElement>('[data-compact-board]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const f = btn.dataset.compactBoard as typeof compactBoardFilter | undefined;
      if (f) {
        compactBoardFilter = f;
        render();
      }
    });
  });

  root.querySelectorAll<HTMLButtonElement>('[data-ack-id]').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const task = tasks.find((t) => t.task_id === btn.dataset.ackId);
      if (task && !task.acked) void toggleTaskAck(task);
    });
  });

  root.querySelectorAll<HTMLInputElement>('[data-select-id]').forEach((box) => {
    // Keep the card's click-to-open behavior from firing.
    box.addEventListener('click', (e) => e.stopPropagation());
    box.addEventListener('change', () => {
      const id = box.dataset.selectId!;
      if (box.checked) selectedIds.add(id);
      else selectedIds.delete(id);
      dockResult = undefined;
      render();
    });
  });
  document.getElementById('btn-dock-clear')?.addEventListener('click', () => {
    selectedIds.clear();
    dockResult = undefined;
    render();
  });
  document.getElementById('btn-dock-attach')?.addEventListener('click', () => void sendSelection('attach'));
  document.getElementById('btn-dock-send')?.addEventListener('click', () => void sendSelection('send'));

  root.querySelectorAll<HTMLElement>('[data-open-task]').forEach((card) => {
    const open = () => {
      const tid = card.dataset.openTask;
      if (tid) void openTaskDetail(tid);
    };
    card.addEventListener('click', open);
    card.addEventListener('keydown', (e) => {
      if (e.target !== card) return;
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        open();
      }
    });
  });

  root.querySelectorAll<HTMLButtonElement>('[data-cancel-id]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const tid = btn.dataset.cancelId;
      if (!tid) return;
      btn.disabled = true;
      btn.textContent = tr('Stopping...');
      try {
        await app.callServerTool({ name: 'monitor_cancel_task', arguments: { task_id: tid } });
        await fetchSnapshot(false);
      } catch (err) {
        bannerNote = () => `${tr('Failed to cancel task')}:${String(err)}`;
        render();
      }
    });
  });

  root.querySelectorAll<HTMLElement>('[data-open-bench]').forEach((card) => {
    const open = () => {
      const bid = card.dataset.openBench;
      if (bid) void openBenchmarkDetail(bid);
    };
    card.addEventListener('click', open);
    card.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        open();
      }
    });
  });

  const benchCloseBtn = document.getElementById('btn-bench-close');
  if (benchCloseBtn) {
    benchCloseBtn.addEventListener('click', closeBenchmarkDetail);
  }
  const benchBackdrop = document.getElementById('bench-backdrop');
  if (benchBackdrop) {
    benchBackdrop.addEventListener('click', (e) => {
      if (e.target === benchBackdrop) closeBenchmarkDetail();
    });
  }
  const benchRefreshBtn = document.getElementById('btn-bench-refresh');
  if (benchRefreshBtn && selectedBenchmarkId) {
    const bid = selectedBenchmarkId;
    benchRefreshBtn.addEventListener('click', () => {
      void loadBenchmarkDetail(bid);
    });
  }

  const closeBtn = document.getElementById('btn-detail-close');
  if (closeBtn) {
    closeBtn.addEventListener('click', closeTaskDetail);
  }
  const backdrop = document.getElementById('detail-backdrop');
  if (backdrop) {
    backdrop.addEventListener('click', (e) => {
      if (e.target === backdrop) closeTaskDetail();
    });
  }
  const detailRefreshBtn = document.getElementById('btn-detail-refresh');
  if (detailRefreshBtn && selectedTaskId) {
    const tid = selectedTaskId;
    detailRefreshBtn.addEventListener('click', () => {
      void loadTaskDetail(tid);
    });
  }
  const toggleRawOutBtn = document.getElementById('btn-toggle-raw-out');
  if (toggleRawOutBtn) {
    toggleRawOutBtn.addEventListener('click', () => {
      showRawOutput = !showRawOutput;
      render();
    });
  }
  const toggleRawBtn = document.getElementById('btn-toggle-raw');
  if (toggleRawBtn) {
    toggleRawBtn.addEventListener('click', () => {
      showRawLogs = !showRawLogs;
      render();
    });
  }
  const copyBtn = document.getElementById('btn-copy-output');
  if (copyBtn && selectedTaskDetail?.output) {
    const text = selectedTaskDetail.output;
    copyBtn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(text);
        copyFeedback = 'Copied';
      } catch {
        copyFeedback = 'Copy failed';
      }
      render();
      window.setTimeout(() => {
        if (copyFeedback) {
          copyFeedback = '';
          render();
        }
      }, 1500);
    });
  }
}

async function loadTaskDiff(taskId: string): Promise<void> {
  if (diffState.loading) return;
  const request = { loading: true };
  diffState = request;
  render();
  try {
    const res = await app.callServerTool({ name: 'monitor_task_diff', arguments: { task_id: taskId } });
    if (diffState !== request) return;
    const diff = res.structuredContent as unknown as TaskDiff | undefined;
    const message = res.content?.find((item) => item.type === 'text')?.text;
    if (diff?.timed_out) {
      diffState = { error: () => `${tr('Diff read timed out. Please retry.')} ${diff.error || ''}` };
    } else if (res.isError || diff?.error || !diff || diff.task_id !== taskId) {
      diffState = { error: () => diff?.error || message || tr('Could not read the diff.') };
    } else {
      diffState = { result: diff };
    }
  } catch (err) {
    if (diffState !== request) return;
    diffState = { error: () => `${tr('Failed to read diff')}:${String(err)}` };
  }
  render();
}

async function toggleTaskAck(task: TaskItem): Promise<void> {
  const taskId = task.task_id;
  if (ackInFlight.has(taskId) || task.status === 'running') return;
  ackInFlight.add(taskId);
  ackError = undefined;
  render();
  try {
    const acked = !task.acked;
    const res = await app.callServerTool({ name: 'monitor_ack_task', arguments: { task_id: taskId, round: task.rounds || 1, acked } });
    const result = res.structuredContent;
    if (res.isError || result?.task_id !== taskId || result.acked !== acked) {
      throw new Error(res.content?.find((item) => item.type === 'text')?.text || tr('No sign-off confirmation received'));
    }
    const current = latestSnapshot?.tasks?.find((t) => t.task_id === taskId);
    const fields = { acked, acked_round: result.acked_round, ack_note: result.ack_note };
    for (const item of [current, selectedTaskDetail]) {
      if (item?.task_id === taskId && (item.rounds || 1) === (task.rounds || 1)) Object.assign(item, fields);
    }
    if (acked && selectedTaskId === taskId) {
      closeTaskDetail();
      return;
    }
  } catch (err) {
    const message = () => `${tr('Failed to update sign-off')}:${String(err)}`;
    if (selectedTaskId === taskId) ackError = message;
    else bannerNote = message;
  } finally {
    ackInFlight.delete(taskId);
    render();
  }
}

function closeTaskDetail(): void {
  diffState = {};
  ackError = undefined;
  selectedTaskId = null;
  selectedTaskDetail = null;
  detailError = undefined;
  detailLoading = false;
  showRawLogs = false;
  showRawOutput = false;
  copyFeedback = '';
  render();
}

async function openTaskDetail(taskId: string): Promise<void> {
  diffState = {};
  ackError = undefined;
  selectedTaskId = taskId;
  selectedTaskDetail = null;
  detailError = undefined;
  showRawLogs = false;
  showRawOutput = false;
  copyFeedback = '';
  await loadTaskDetail(taskId);
}

async function loadTaskDetail(taskId: string): Promise<void> {
  // A finishing snapshot can supersede an in-flight request for running output.
  const request = ++detailRequest;
  detailLoading = true;
  detailError = undefined;
  render();
  try {
    const res = await app.callServerTool({
      name: 'monitor_task_detail',
      arguments: { task_id: taskId },
    });
    if (request !== detailRequest || selectedTaskId !== taskId) return;
    const sc = (res as { structuredContent?: TaskDetail }).structuredContent;
    if (sc) {
      selectedTaskDetail = sc;
    } else if ((res as { isError?: boolean }).isError) {
      detailError = () => tr('Could not read the task record.');
    }
  } catch (err) {
    if (request !== detailRequest || selectedTaskId !== taskId) return;
    const msg = String(err);
    if (msg.includes('Unknown tool') || msg.includes('-32602')) {
      detailError = () => tr('The MCP process has not restarted yet, so only a summary is shown. Restart multi-agent-dispatcher in MCP Servers to see the full output and all logs.');
    } else {
      detailError = () => `${tr('Failed to load details')}:${msg}`;
    }
  } finally {
    if (request === detailRequest && selectedTaskId === taskId) {
      detailLoading = false;
      render();
    }
  }
}

function closeBenchmarkDetail(): void {
  selectedBenchmarkId = null;
  selectedBenchmarkDetail = null;
  benchDetailError = undefined;
  benchDetailLoading = false;
  render();
}

async function openBenchmarkDetail(benchmarkId: string): Promise<void> {
  selectedBenchmarkId = benchmarkId;
  selectedBenchmarkDetail = null;
  benchDetailError = undefined;
  await loadBenchmarkDetail(benchmarkId);
}

async function loadBenchmarkDetail(benchmarkId: string): Promise<void> {
  if (benchDetailLoading) return;
  benchDetailLoading = true;
  benchDetailError = undefined;
  render();
  try {
    const res = await app.callServerTool({
      name: 'monitor_benchmark_detail',
      arguments: { benchmark_id: benchmarkId },
    });
    if (selectedBenchmarkId !== benchmarkId) return;
    const sc = (res as { structuredContent?: BenchmarkDetail }).structuredContent;
    if (sc) {
      selectedBenchmarkDetail = sc;
    } else if ((res as { isError?: boolean }).isError) {
      benchDetailError = () => tr('Could not read the benchmark record.');
    }
  } catch (err) {
    if (selectedBenchmarkId !== benchmarkId) return;
    benchDetailError = () => `${tr('Failed to load benchmark details')}:${String(err)}`;
  } finally {
    benchDetailLoading = false;
    render();
  }
}

let pollTimer: number | undefined;
let pollIntervalMs: number | undefined;
let elapsedTimer: number | undefined;
let snapshotTime: Date | undefined;

const ACTIVE_POLL_MS = 10_000;
const IDLE_POLL_MS = 15_000;

function updateLiveElapsedDom(): void {
  document.querySelectorAll<HTMLElement>('[data-live-elapsed]').forEach((el) => {
    const start = Number(el.getAttribute('data-live-elapsed'));
    if (Number.isFinite(start) && start > 0) {
      el.textContent = formatElapsedDuration(start);
    }
  });
}

function syncTimers(active: boolean): void {
  const desiredMs = active ? ACTIVE_POLL_MS : IDLE_POLL_MS;
  if (document.hidden) {
    if (pollTimer != null) {
      window.clearInterval(pollTimer);
      pollTimer = undefined;
      pollIntervalMs = undefined;
    }
  } else if (pollTimer == null || pollIntervalMs !== desiredMs) {
    if (pollTimer != null) window.clearInterval(pollTimer);
    pollIntervalMs = desiredMs;
    pollTimer = window.setInterval(() => void fetchSnapshot(false), desiredMs);
  }

  if (active && !document.hidden && elapsedTimer == null) {
    elapsedTimer = window.setInterval(updateLiveElapsedDom, 1000);
  } else if ((!active || document.hidden) && elapsedTimer != null) {
    window.clearInterval(elapsedTimer);
    elapsedTimer = undefined;
  }
}

document.addEventListener('visibilitychange', () => {
  const active = Boolean(latestSnapshot?.tasks?.some((task) => task.status === 'running'));
  syncTimers(active);
  if (!document.hidden && latestSnapshot) void fetchSnapshot(false);
});

function applySnapshot(snapshot: MonitorSnapshot): void {
  latestSnapshot = snapshot;
  snapshotTime = new Date();
  bannerNote = undefined;
  // Drop selections for tasks that left the snapshot window.
  const listed = new Set(snapshot.tasks?.map((t) => t.task_id));
  for (const id of selectedIds) if (!listed.has(id)) selectedIds.delete(id);
  const active = Boolean(snapshot.tasks?.some((task) => task.status === 'running'));
  syncTimers(active);

  // Refresh after the snapshot so the last poll also fetches the final output.
  const current = snapshot.tasks?.find(t => t.task_id === selectedTaskId);
  if (selectedTaskId && (!selectedTaskDetail || selectedTaskDetail.status === 'running' ||
      (current && (current.rounds !== selectedTaskDetail.rounds || current.status !== selectedTaskDetail.status)))) {
    void loadTaskDetail(selectedTaskId);
  }
  if (selectedBenchmarkId && (!selectedBenchmarkDetail || ['running', 'judging'].includes(selectedBenchmarkDetail.status))) {
    void loadBenchmarkDetail(selectedBenchmarkId);
  }
}

async function fetchSnapshot(forceRefresh: boolean): Promise<void> {
  if (isRefreshing) return;
  isRefreshing = true;
  if (forceRefresh) bannerNote = undefined;
  render();
  try {
    const res = await app.callServerTool({
      name: 'monitor_snapshot',
      arguments: { force_refresh: forceRefresh },
    });
    const sc = (res as { structuredContent?: MonitorSnapshot }).structuredContent;
    if (sc) applySnapshot(sc);
  } catch (err) {
    bannerNote = () => `${tr('Refresh failed')}:${String(err)}`;
  } finally {
    isRefreshing = false;
    render();
  }
}

// Register MCP App handlers BEFORE connect() so no host notification is missed.
app.ontoolinput = (params) => {
  const args = (params as { arguments?: { view_mode?: string } })?.arguments;
  const vm = args?.view_mode;
  if (!userToggledMode && (vm === 'compact' || vm === 'full' || vm === 'auto')) {
    viewMode = vm;
  }
  if (!latestSnapshot) render();
};

app.ontoolresult = (result) => {
  const sc = (result as { structuredContent?: MonitorSnapshot }).structuredContent;
  if (sc) {
    if (
      !userToggledMode &&
      (sc.preferred_view_mode === 'compact' || sc.preferred_view_mode === 'full' || sc.preferred_view_mode === 'auto')
    ) {
      viewMode = sc.preferred_view_mode;
    }
    // The open_monitor shell has no timestamp and carries an empty task list.
    if (sc.tasks && sc.quotas?.updated_at) applySnapshot(sc);
    render();
  }
  if (!sc?.tasks || !sc.quotas?.updated_at) void fetchSnapshot(false);
};

app.onhostcontextchanged = (ctx) => {
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

async function boot(): Promise<void> {
  render();
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);

  // If opened directly from sidebar/global entrypoint before ontoolresult fires, load immediately.
  if (!latestSnapshot) {
    await fetchSnapshot(false);
  }

  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (selectedBenchmarkId) closeBenchmarkDetail();
      else if (selectedTaskId) closeTaskDetail();
    }
  });

  // Auto-switch between compact side-pane HUD and full dashboard on resize.
  let lastCompact = isCompactActive();
  window.addEventListener('resize', () => {
    if (viewMode !== 'auto') return;
    const nowCompact = isCompactActive();
    if (nowCompact !== lastCompact) {
      lastCompact = nowCompact;
      render();
    }
  });
}

void boot();
