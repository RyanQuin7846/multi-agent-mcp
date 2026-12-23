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

interface TaskItem {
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

interface TaskDetail extends Pick<TaskItem, 'acked' | 'acked_round' | 'ack_note'> {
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
let compactBoardFilter: 'all' | keyof typeof boardColumns = 'all';
let viewMode: 'auto' | 'compact' | 'full' = 'auto';
let userToggledMode = false;
let isRefreshing = false;
let bannerNote = '';

let selectedTaskId: string | null = null;
let selectedTaskDetail: TaskDetail | null = null;
let detailLoading = false;
let detailError = '';
interface TaskDiff {
  task_id: string;
  changed_file_count: number;
  untracked_count: number;
  diff_stat: string;
  timed_out?: boolean;
  error?: string | null;
}
let diffState: { loading?: boolean; result?: TaskDiff; error?: string } = {};
const ackInFlight = new Set<string>();
let ackError = '';
let showRawLogs = false;
let showRawOutput = false;
let copyFeedback = '';

let selectedBenchmarkId: string | null = null;
let selectedBenchmarkDetail: BenchmarkDetail | null = null;
let benchDetailLoading = false;
let benchDetailError = '';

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
  if (diffMs <= 0) return '即将重置';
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
  if (!iso) return '重置时间未知';
  const target = Date.parse(iso);
  if (Number.isNaN(target)) return iso;
  const diffMs = target - Date.now();
  if (diffMs <= 0) return '即将重置';
  const totalMin = Math.floor(diffMs / 60_000);
  const days = Math.floor(totalMin / 1440);
  const hours = Math.floor((totalMin % 1440) / 60);
  const mins = totalMin % 60;
  if (days > 0) return `${days}天 ${hours}小时 后重置`;
  if (hours > 0) return `${hours}小时 ${mins}分 后重置`;
  return `${Math.max(1, mins)}分钟 后重置`;
}

function formatStatusLabel(status: string, compact: boolean): string {
  switch (status) {
    case 'running':
      return '运行中';
    case 'judging':
      return '盲评中';
    case 'completed':
      return compact ? '完成' : '已完成';
    case 'failed':
      return '失败';
    case 'cancelled':
      return compact ? '取消' : '已取消';
    case 'interrupted':
      return compact ? '中断' : '已中断';
    default:
      return status || '未知';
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
  if (diff < 60) return `${diff}s 前`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m 前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h 前`;
  return `${Math.floor(diff / 86400)}d 前`;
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
        if (evType === 'thread.started') return '会话已建立';
        if (evType === 'turn.started') return '开始思考与执行';
        if (evType === 'turn.completed') {
          const u = (obj.usage || {}) as Record<string, number>;
          const parts: string[] = [];
          if (u.input_tokens != null) parts.push(`输入 ${formatTokens(u.input_tokens)}`);
          if (u.output_tokens != null) parts.push(`输出 ${formatTokens(u.output_tokens)}`);
          return parts.length ? `本轮完成（${parts.join(' · ')} tok）` : '本轮完成';
        }
        if (evType === 'item.completed' || evType === 'item.started') {
          const item = (obj.item || {}) as Record<string, unknown>;
          const itype = String(item.type ?? '');
          if (itype === 'agent_message' && item.text) {
            return `💬 ${String(item.text).replace(/\s+/g, ' ').trim().slice(0, 160)}`;
          }
          if (itype === 'command_execution' && item.command) {
            return `⚙️ 执行命令: ${String(item.command).replace(/\s+/g, ' ').trim().slice(0, 140)}`;
          }
          if (itype === 'reasoning') return '💭 推理分析中...';
          if (itype === 'file_change') return '📝 修改文件';
        }
        if ('duration_api_ms' in obj || 'total_cost_usd' in obj) {
          const parts: string[] = [];
          if (typeof obj.duration_api_ms === 'number') {
            parts.push(`API ${(obj.duration_api_ms / 1000).toFixed(1)}s`);
          }
          const u = (obj.usage || {}) as Record<string, number>;
          if (u.output_tokens != null) parts.push(`输出 ${formatTokens(u.output_tokens)} tok`);
          if (typeof obj.total_cost_usd === 'number') parts.push(`$${obj.total_cost_usd.toFixed(2)}`);
          return parts.length ? `执行完成（${parts.join(' · ')}）` : '执行完成';
        }
      } catch {
        // Fallback for truncated JSON lines
        const mText = raw.match(/"type"\s*:\s*"agent_message".*?"text"\s*:\s*"((?:[^"\\]|\\.)*)/);
        if (mText) {
          return `💬 ${unescapeJsonFragment(mText[1]).replace(/\s+/g, ' ').trim().slice(0, 160)}`;
        }
        const mCmd = raw.match(/"type"\s*:\s*"command_execution".*?"command"\s*:\s*"((?:[^"\\]|\\.)*)/);
        if (mCmd) {
          return `⚙️ 执行命令: ${unescapeJsonFragment(mCmd[1]).replace(/\s+/g, ' ').trim().slice(0, 140)}`;
        }
        if (raw.includes('"duration_api_ms"') || raw.includes('"total_cost_usd"')) {
          const parts: string[] = [];
          const mMs = raw.match(/"duration_api_ms"\s*:\s*(\d+)/);
          if (mMs) parts.push(`API ${(Number(mMs[1]) / 1000).toFixed(1)}s`);
          const mOut = raw.match(/"output_tokens"\s*:\s*(\d+)/);
          if (mOut) parts.push(`输出 ${formatTokens(Number(mOut[1]))} tok`);
          const mCost = raw.match(/"total_cost_usd"\s*:\s*([0-9.]+)/);
          if (mCost) parts.push(`$${Number(mCost[1]).toFixed(2)}`);
          return parts.length ? `执行完成（${parts.join(' · ')}）` : '执行完成';
        }
        if (raw.includes('"turn.completed"')) return '本轮执行完成';
      }
    }
  }

  if (s.startsWith('[err]')) return `⚠️ ${s.slice(5).trim().slice(0, 160)}`;
  if (s.startsWith('[quota]')) return `⚡ 额度保护: ${s.slice(7).trim().slice(0, 180)}`;
  if (s.startsWith('[gemini]')) {
    const summary = s.slice(8).trim().replace(/^launching /, '启动 ').replace(/^done /, '结束 ');
    return `Gemini · ${summary.slice(0, 160)}`;
  }
  const mDsStep = s.match(/^\[deepseek\]\s+step\s+(\d+)\s+->\s+tool\s+(.+)$/);
  if (mDsStep) return `⚙️ 第 ${mDsStep[1]} 步 · 调用 ${mDsStep[2]}`;
  const mDsDone = s.match(/^\[deepseek\]\s+finished in (\d+) step\(s\), touched (\d+) file\(s\)/);
  if (mDsDone) return `执行完成（共 ${mDsDone[1]} 步 · 改动 ${mDsDone[2]} 个文件）`;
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

function formatUsageSummary(usage: Record<string, unknown> | undefined): string[] {
  if (!usage || typeof usage !== 'object') return [];
  const chips: string[] = [];
  const u = usage as Record<string, unknown>;
  const inTok = Number(u.input_tokens ?? u.prompt_tokens ?? 0);
  const outTok = Number(u.output_tokens ?? u.completion_tokens ?? 0);
  const cacheRead = Number(u.cached_input_tokens ?? u.cache_read_input_tokens ?? 0);
  const reasoning = Number(
    u.reasoning_output_tokens ??
      ((u.output_tokens_details as Record<string, unknown> | undefined)?.thinking_tokens ?? 0),
  );
  const cost = typeof u.total_cost_usd === 'number' ? u.total_cost_usd : null;
  if (inTok > 0) chips.push(`输入 ${formatTokens(inTok)}`);
  if (cacheRead > 0) chips.push(`缓存命中 ${formatTokens(cacheRead)}`);
  if (outTok > 0) chips.push(`输出 ${formatTokens(outTok)}`);
  if (reasoning > 0) chips.push(`思考 ${formatTokens(reasoning)}`);
  if (cost != null) chips.push(`$${cost.toFixed(3)}`);
  return chips;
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
    return `第 ${day} 天 / 共 ${totalDays} 天`;
  }
  function duration(ms: number): string {
    const minutes = Math.floor(ms / 60_000);
    if (!minutes) return '<1分钟';
    if (minutes < 60) return `${minutes}分钟`;
    return `${Math.floor(minutes / 60)}小时` + (minutes % 60 ? `${minutes % 60}分` : '');
  }
  return `已过 ${duration(elapsedMs)} / ${duration(windowMs)}`;
}

function windowTimeHint(progress: WindowProgress): string {
  return `时间参考线：剩余时间 ${progress.remainingTimePct.toFixed(0)}%（${formatWindowElapsedLabel(progress)}）`;
}
// @quota-time-end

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
          <span class="quota-muted">暂无数据</span>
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
      ? '<span class="quota-flag quota-flag-danger">紧张</span>'
      : rem < 20
        ? '<span class="quota-flag quota-flag-warn">偏低</span>'
        : '';
  return `
    <div class="quota-row">
      <div class="quota-row-head">
        <span class="quota-label">${escapeHtml(label)}${warnTag}</span>
        <span class="quota-val">
          <strong class="accent-${theme}">剩 ${rem.toFixed(0)}%</strong>
          <span class="quota-sub">（已用 ${used.toFixed(0)}%）</span>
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
    ? `<span class="badge badge-gemini">${enabled ? '总控/Worker 共享' : '总控'}</span>`
    : `<span class="badge badge-warn">${escapeHtml(status)}</span>`;

  let body = '';
  if (ok) {
    const subPills: string[] = [];
    if (gemini?.third_party_5h) {
      subPills.push(`站内3P 5h 剩 ${gemini.third_party_5h.remaining_percent.toFixed(0)}%`);
    }
    if (gemini?.third_party_weekly) {
      subPills.push(`站内3P 7d 剩 ${gemini.third_party_weekly.remaining_percent.toFixed(0)}%`);
    }
    body = `
      ${renderWindowRow('5 小时窗口', gemini?.five_hour, 'gemini', 300)}
      ${renderWindowRow('7 天周额度', gemini?.weekly, 'gemini', 10080)}
      ${subPills.length ? `<div class="sub-pills">${subPills.map((p) => `<span class="pill pill-gemini">${escapeHtml(p)}</span>`).join('')}</div>` : ''}
    `;
  } else {
    body = `<div class="card-err">${escapeHtml(gemini?.error || '正在读取 agy usage --json 额度...')}</div>`;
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
      <footer class="card-foot">${enabled ? `默认: <code>${escapeHtml(defaults.gemini_model || '')}</code>` : '角色: <code>Orchestrator</code>'} · 数据源 <code>agy usage</code></footer>
    </section>
  `;
}

function renderCodexCard(codex: CodexQuota | undefined, defaults: Record<string, string>): string {
  const status = codex?.status ?? 'loading';
  const ok = status === 'ok';
  const badge = ok
    ? `<span class="badge badge-codex">${escapeHtml(codex?.plan_type || '已连接')}</span>`
    : `<span class="badge badge-warn">${escapeHtml(status)}</span>`;

  let body = '';
  if (ok) {
    body = `
      ${renderWindowRow('5 小时窗口', codex?.five_hour, 'codex', 300)}
      ${renderWindowRow('7 天周额度', codex?.weekly, 'codex', 10080)}
    `;
  } else {
    body = `<div class="card-err">${escapeHtml(codex?.error || '正在读取 codex app-server 额度...')}</div>`;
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
      <footer class="card-foot">默认强度: <code>${escapeHtml(defaults.codex_effort || 'default')}</code></footer>
    </section>
  `;
}

function renderClaudeCard(claude: ClaudeQuota | undefined, defaults: Record<string, string>): string {
  const status = claude?.status ?? 'loading';
  const ok = status === 'ok';
  const badge = ok
    ? `<span class="badge badge-claude">${escapeHtml(claude?.plan_type || '已连接')}</span>`
    : status === 'local_only'
      ? `<span class="badge badge-warn">本地统计</span>`
      : `<span class="badge badge-warn">${escapeHtml(status)}</span>`;

  let body = '';
  if (ok) {
    const subPills: string[] = [];
    if (claude?.weekly_sonnet) {
      subPills.push(`Sonnet 7d 剩 ${(100 - claude.weekly_sonnet.used_percent).toFixed(0)}%`);
    }
    if (claude?.weekly_opus) {
      subPills.push(`Opus 7d 剩 ${(100 - claude.weekly_opus.used_percent).toFixed(0)}%`);
    }
    body = `
      ${renderWindowRow('5 小时会话', claude?.five_hour, 'claude', 300)}
      ${renderWindowRow('7 天周额度', claude?.weekly, 'claude', 10080)}
      ${subPills.length ? `<div class="sub-pills">${subPills.map((p) => `<span class="pill pill-claude">${escapeHtml(p)}</span>`).join('')}</div>` : ''}
      ${claude?.stale_note ? `<div class="card-note">${escapeHtml(claude.stale_note)}</div>` : ''}
    `;
  } else {
    const loc = claude?.local_usage;
    body = `
      <div class="local-stat-grid">
        <div class="stat-box">
          <div class="stat-k">近 5 小时本地 Token</div>
          <div class="stat-v accent-claude">${formatTokens(loc?.five_hour_tokens)}</div>
        </div>
        <div class="stat-box">
          <div class="stat-k">近 7 天本地 Token</div>
          <div class="stat-v accent-claude">${formatTokens(loc?.weekly_tokens)}</div>
        </div>
      </div>
      <div class="card-note">${escapeHtml(claude?.error || claude?.note || '正在读取 Claude 用量...')}</div>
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
      <footer class="card-foot">默认强度: <code>${escapeHtml(defaults.claude_effort || 'default')}</code></footer>
    </section>
  `;
}

function renderDeepSeekCard(ds: DeepSeekQuota | undefined, defaults: Record<string, string>): string {
  const status = ds?.status ?? 'loading';
  const ok = status === 'ok';
  const badge = ok
    ? ds?.is_available
      ? `<span class="badge badge-deepseek">余额充足</span>`
      : `<span class="badge badge-danger">余额不足</span>`
    : `<span class="badge badge-warn">${escapeHtml(status)}</span>`;

  let body = '';
  if (ok) {
    const balances = [...(ds?.balances || [])].sort(
      (a, b) => Number(b.total_balance || 0) - Number(a.total_balance || 0),
    );
    if (balances.length === 0) {
      body = `<div class="card-note">账户已连通，暂无余额明细。</div>`;
    } else {
      body = balances
        .map((b, idx) => {
          const symbol = b.currency === 'CNY' ? '¥' : b.currency === 'USD' ? '$' : '';
          return `
            <div class="balance-hero ${idx === 0 ? 'balance-primary' : 'balance-secondary'}">
              <div class="balance-main ${idx === 0 ? 'accent-deepseek' : ''}">${symbol}${escapeHtml(b.total_balance)} <span class="balance-cur">${escapeHtml(b.currency)}</span></div>
              <div class="balance-split">
                <span>充值: ${symbol}${escapeHtml(b.topped_up_balance ?? '0')}</span>
                <span>赠金: ${symbol}${escapeHtml(b.granted_balance ?? '0')}</span>
              </div>
            </div>
          `;
        })
        .join('');
    }
  } else {
    body = `<div class="card-err">${escapeHtml(ds?.error || '正在读取 DeepSeek 余额...')}</div>`;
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
      <footer class="card-foot">常规: <code>${escapeHtml(defaults.deepseek_model || 'deepseek-chat')}</code> · 高档自动切 <code>reasoner</code></footer>
    </section>
  `;
}

function renderColabRow(colab: ColabUsage | undefined): string {
  if (!colab || isProviderHidden(colab)) return '';
  const ok = colab.status === 'ok';
  const burning = ok && !!colab.burning;
  const flag = burning ? '<span class="quota-flag quota-flag-danger">燃烧中</span>' : '';
  const value = !ok
    ? '<span class="mini-muted">—</span>'
    : burning
      ? `<strong class="quota-flag-danger">${Number(colab.balance).toFixed(2)} CU</strong><span class="mini-reset">${Number(colab.usage_rate_per_hr).toFixed(2)}/hr</span>`
      : `<strong class="accent-gemini">${Number(colab.balance).toFixed(2)} CU</strong>`;
  const tip = !ok
    ? colab.error || 'colab usage 读取失败'
    : burning
      ? `正在消耗 CU（活跃会话 ${Number(colab.active_assignments)}），用完请停止会话`
      : 'Colab CU 余额';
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
      <button class="${cls} ${panelTab === 'tasks' ? 'active' : ''}" data-panel-tab="tasks">派单任务 (${taskCount})</button>
      <button class="${cls} ${panelTab === 'benchmarks' ? 'active' : ''}" data-panel-tab="benchmarks">盲测能力榜 (${benchCount})</button>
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
                <span class="mini-muted">共 ${info.rounds} 轮 · 领先 <strong>${escapeHtml(info.top_profile || '-')}</strong></span>
              </div>
              <div class="bench-rank-list">
                ${ranking
                  .map(
                    (r, idx) => `
                    <div class="bench-rank-row">
                      <span class="bench-rank-pos">${idx === 0 ? '🏆' : `#${idx + 1}`}</span>
                      <span class="bench-rank-prof">${escapeHtml(r.profile)}</span>
                      <span class="bench-rank-stat"><strong>${r.avg_score.toFixed(1)}</strong>分 · 胜率 ${r.win_rate_percent.toFixed(0)}% (${r.wins}/${r.rounds})</span>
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
                            `<span class="pill" title="${escapeHtml(dim)} 最强">${escapeHtml(dim)}: <strong>${escapeHtml(best.profile)}</strong> (${best.avg_score.toFixed(1)})</span>`,
                        )
                        .join('')}
                    </div>`
                  : ''
              }
            </div>
          `;
        })
        .join('')
    : `<div class="empty-tasks ${compact ? 'empty-tasks-sm' : ''}">暂无盲测统计。在对话里让 Gemini 调用 <code>blind_benchmark</code> 跑几轮真实任务盲测，这里会自动沉淀各场景能力矩阵。</div>`;

  const listHtml = benchmarks.length
    ? benchmarks
        .map((b) => {
          const parsed = parseTaskLabel(b.title || b.benchmark_id);
          const statusBadge = renderStatusBadge(b.status, compact);
          const metaParts: string[] = [];
          if (parsed.date) metaParts.push(parsed.date);
          const rel = formatRelativeTime(b.updated_at);
          if (rel) metaParts.push(rel);
          if (b.candidate_count) metaParts.push(`${b.candidate_count} 候选`);
          if (b.elapsed_seconds != null) metaParts.push(`${Math.round(b.elapsed_seconds)}s`);
          const summaryLine = b.error
            ? b.error
            : b.judge_summary
              ? b.judge_summary
              : b.winner_profile
                ? `胜出：${b.winner_profile}`
                : b.status === 'judging'
                  ? '正在匿名盲评打分...'
                  : '候选并发执行中...';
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
                  ${b.winner_profile ? `<span class="badge badge-ok${compact ? ' badge-xs' : ''}" title="本轮胜出">🏆 ${escapeHtml(b.winner_profile)}</span>` : ''}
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
          <h4>能力矩阵</h4>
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
          <h4>盲测记录</h4>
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
                <th>揭晓身份</th>
                <th>匿名代号</th>
                <th>综合分</th>
                ${rubric.map((dim) => `<th>${escapeHtml(dim)}</th>`).join('')}
                <th>耗时</th>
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
      : `<div class="detail-empty">${benchDetailLoading ? '正在加载评分详情...' : '尚未生成盲评结果。'}</div>`;

  const prosConsHtml = results.length
    ? results
        .map(
          (r) => `
          <div class="bench-eval-card">
            <div class="bench-eval-head">
              <strong>${b.winner_profile === r.profile ? '🏆 ' : ''}${escapeHtml(r.profile)}</strong>
              <span class="pill">${escapeHtml(r.blind_label)} · ${r.overall_score.toFixed(1)} 分</span>
            </div>
            ${
              r.strengths && r.strengths.length
                ? `<div class="bench-pros">✅ 优点：${escapeHtml(r.strengths.join('；'))}</div>`
                : ''
            }
            ${
              r.weaknesses && r.weaknesses.length
                ? `<div class="bench-cons">⚠️ 不足：${escapeHtml(r.weaknesses.join('；'))}</div>`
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
              ${escapeHtml(c.profile)}${c.blind_label ? `（原 ${escapeHtml(c.blind_label)}）` : ''} · ${escapeHtml(formatStatusLabel(c.status || '', false))}${c.elapsed_seconds != null ? ` · ${c.elapsed_seconds}s` : ''}
            </summary>
            ${
              c.error
                ? `<pre class="detail-pre detail-pre-err">${escapeHtml(c.error)}</pre>`
                : c.output
                  ? `<div class="detail-md">${renderMarkdown(c.output)}</div>`
                  : `<div class="detail-empty">暂无输出</div>`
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
            <button id="btn-bench-close" class="btn-ghost btn-sm">← 返回</button>
            <div class="detail-title-wrap">
              <h2 class="detail-title">${escapeHtml(b.title || selectedBenchmarkId)}</h2>
              <div class="detail-sub">${escapeHtml(b.category || 'general')} · ${escapeHtml(selectedBenchmarkId)}</div>
            </div>
          </div>
          <div class="detail-head-right">
            ${statusBadge}
            <button id="btn-bench-refresh" class="btn-ghost btn-sm" ${benchDetailLoading ? 'disabled' : ''}>${benchDetailLoading ? '…' : '↻'}</button>
          </div>
        </header>
        <div class="detail-body">
          ${benchDetailError ? `<div class="banner banner-sm">${escapeHtml(benchDetailError)}</div>` : ''}
          ${b.error ? `<div class="banner banner-sm banner-danger">${escapeHtml(b.error)}</div>` : ''}
          ${
            b.winner_profile
              ? `<div class="bench-winner-box">🏆 <strong>本轮胜出：${escapeHtml(b.winner_profile)}</strong>${b.winner_blind_label ? `（盲评代号 ${escapeHtml(b.winner_blind_label)}）` : ''}${b.judge_summary ? `<div class="bench-winner-sum">${escapeHtml(b.judge_summary)}</div>` : ''}</div>`
              : ''
          }
          <section class="detail-section">
            <div class="detail-sec-head">
              <h4>盲评多维得分</h4>
              ${b.judge?.worker ? `<span class="mini-muted">评委: ${escapeHtml(b.judge.worker)} (${escapeHtml(b.judge.reasoning_effort || 'high')})</span>` : ''}
            </div>
            ${scoreTableHtml}
            ${prosConsHtml ? `<div class="bench-eval-list">${prosConsHtml}</div>` : ''}
          </section>
          ${candOutputsHtml ? `<section class="detail-section"><div class="detail-sec-head"><h4>各候选完整回答对照</h4></div>${candOutputsHtml}</section>` : ''}
          ${
            b.prompt
              ? `<details class="detail-fold"><summary>查看评测任务提示词（Prompt）</summary><pre class="detail-pre detail-prompt">${escapeHtml(b.prompt)}</pre></details>`
              : ''
          }
        </div>
      </div>
    </div>
  `;
}

// Keep the shared label searchable in the ASCII-escaped monitor bundle.
const pendingLabel = String.raw`待裁决`;

const decisionAckLabel = String.raw`裁决完毕并签收`;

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
    ? `<div class="mini-muted" style="overflow-wrap:anywhere">已放行：${escapeHtml(task.ack_note)}</div>` : '';
}

function renderCompactDecision(task: TaskItem): string {
  if (taskBoardColumn(task) !== 'needs_decision') {
    return task.acked && task.ack_note
      ? `<div class="mini-muted task-meta-1" title="已放行：${escapeHtml(task.ack_note)}">已放行：${escapeHtml(task.ack_note)}</div>`
      : '';
  }
  const pending = task.report?.pending?.trim();
  if (!pending) return '';
  return `<div class="mini-muted task-meta-1" style="color:var(--warn,#f59e0b)" title="${pendingLabel}：${escapeHtml(pending)}"><strong>${pendingLabel}：</strong>${escapeHtml(pending)}</div>`;
}

function renderBoardTaskCard(t: TaskItem, compact: boolean): string {
  const isRunning = t.status === 'running';
  const parsed = parseTaskLabel(t.label || t.task_id);
  const statusBadge = renderStatusBadge(t.status, compact);
  const metaParts: string[] = [];
  if (parsed.date) metaParts.push(parsed.date);
  const rel = formatRelativeTime(t.updated_at);
  if (rel) metaParts.push(rel);
  if ((t.rounds || 1) >= 2) metaParts.push(`R${t.rounds}`);
  if (t.model) metaParts.push(t.model);
  if (t.reasoning_effort) metaParts.push(t.reasoning_effort);
  if (t.elapsed_seconds != null) metaParts.push(`${Math.round(t.elapsed_seconds)}s`);
  if (t.cost_summary?.cost_usd != null) metaParts.push(`$${t.cost_summary.cost_usd.toFixed(2)}`);
  else if (t.cost_summary?.estimated_cny != null) metaParts.push(`~¥${t.cost_summary.estimated_cny.toFixed(2)}`);
  if (t.files_touched && t.files_touched.length > 0) metaParts.push(`${t.files_touched.length}文件`);

  const guardBadge = t.quota_guard?.auto_downgraded
    ? `<span class="badge badge-warn${compact ? ' badge-xs' : ''}" title="${escapeHtml(t.quota_guard.message || '')}">${compact ? '降档' : '已降档'}</span>`
    : t.quota_guard?.level === 'warning' || t.quota_guard?.level === 'critical'
      ? `<span class="badge badge-warn${compact ? ' badge-xs' : ''}" title="${escapeHtml(t.quota_guard.message || '')}">${compact ? '低额' : '低额度'}</span>`
      : '';

  const avatarHtml = AVATARS[t.worker]
    ? `<img class="avatar-mini avatar-${escapeHtml(t.worker)}" style="margin-top:2px" src="${AVATARS[t.worker]}" alt="${escapeHtml(t.worker)}" title="${escapeHtml(t.worker)}" />`
    : `<span class="worker-tag worker-${escapeHtml(t.worker)}">${escapeHtml(t.worker)}</span>`;

  const report = t.report;
  const conclusion = report?.conclusion?.trim();
  const previewParts: string[] = [];
  if (conclusion && (t.report_conform ?? report?.conform ?? true)) {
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
  const metaText = metaParts.join(' · ');

  return `
    <div class="task-row task-clickable" data-open-task="${escapeHtml(t.task_id)}" role="button" tabindex="0" title="${escapeHtml(fullTitleTip)}">
      <div class="task-top" style="flex-direction:column;align-items:stretch;gap:4px">
        <div class="task-left" style="align-items:flex-start">
          ${avatarHtml}
          <span class="task-title-2">${escapeHtml(parsed.topic || t.task_id)}</span>
        </div>
        <div class="task-right" style="flex-wrap:wrap">
          ${parsed.type ? `<span class="type-pill">${escapeHtml(parsed.type)}</span>` : ''}
          ${guardBadge}
          ${statusBadge}
          ${
            taskBoardColumn(t) === 'needs_decision'
              ? `<button class="btn-ghost btn-xs" data-ack-id="${escapeHtml(t.task_id)}" title="${decisionAckLabel}" ${ackInFlight.has(t.task_id) ? 'disabled' : ''}>放行</button>`
              : ''
          }
          ${isRunning ? `<button class="btn-cancel btn-cancel-xs" data-cancel-id="${escapeHtml(t.task_id)}">${compact ? '停' : '终止'}</button>` : ''}
        </div>
      </div>
      ${metaText ? `<div class="task-meta task-meta-1" title="${escapeHtml(metaText)}">${escapeHtml(metaText)}</div>` : ''}
      ${previewParts.join('')}
    </div>
  `;
}

const boardColumns = {
  running: 'Running',
  needs_decision: 'Needs Decision',
  to_review: 'To Review',
  done: 'Done',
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
    : '<div class="empty-tasks">暂无任务</div>';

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
      ? `<span class="quota-flag quota-flag-${tone}">${tone === 'danger' ? '紧张' : '偏低'}</span>`
      : '';
    const rightMeta = win
      ? `<strong class="accent-${theme}">${rem.toFixed(0)}%</strong><span class="mini-reset">${escapeHtml(formatShortCountdown(win.resets_at))}</span>`
      : `<span class="mini-muted">${escapeHtml(fallbackText || status || '...')}</span>`;
    const tip = win ? `${name} ${label} 剩余 ${rem.toFixed(0)}%${progress ? ' · ' + windowTimeHint(progress) : ''}` : '';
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
  let valHtml = `<span class="mini-muted">${escapeHtml(ds?.status || '...')}</span>`;
  let tip = 'DeepSeek API 余额';
  if (ok && top) {
    const symbol = top.currency === 'CNY' ? '¥' : top.currency === 'USD' ? '$' : '';
    valHtml = `<strong class="accent-deepseek">${symbol}${escapeHtml(top.total_balance)}</strong><span class="mini-reset">${escapeHtml(top.currency)}</span>`;
    tip = `总额 ${symbol}${top.total_balance} ${top.currency}（充值 ${symbol}${top.topped_up_balance ?? '0'} / 赠金 ${symbol}${top.granted_balance ?? '0'}）`;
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

  let rows: string;
  if (compactBoardFilter === 'all') {
    rows = !tasks.length
      ? `<div class="empty-tasks empty-tasks-sm">暂无派单任务</div>`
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
    const items = grouped[compactBoardFilter];
    rows = items.length
      ? `<div class="task-list">${items.map(renderCompactBoardCard).join('')}</div>`
      : `<div class="empty-tasks empty-tasks-sm">暂无 ${escapeHtml(boardColumns[compactBoardFilter])} 任务</div>`;
  }

  const compactLabels: Record<keyof typeof boardColumns, string> = {
    running: '运行',
    needs_decision: '裁决',
    to_review: '待审',
    done: '已签',
  };

  return `
    <section class="mini-tasks-panel">
      <header class="mini-tasks-head" style="flex-wrap:wrap;gap:6px">
        ${renderPanelTabSwitch(tasks.length, benchmarks.length, true)}
        ${
          panelTab === 'tasks'
            ? `<div class="filter-group" style="flex-wrap:wrap">
                <button class="filter-btn filter-btn-xs ${compactBoardFilter === 'all' ? 'active' : ''}" data-compact-board="all" title="All">全 ${tasks.length}</button>
                ${(Object.entries(boardColumns) as [keyof typeof boardColumns, string][])
                  .map(
                    ([key, title]) =>
                      `<button class="filter-btn filter-btn-xs ${compactBoardFilter === key ? 'active' : ''}" data-compact-board="${key}" title="${escapeHtml(title)}">${compactLabels[key]} ${grouped[key].length}</button>`,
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
    : '<div class="card-note">未检测到已登录的 CLI 或 API Key，请先登录后点击刷新。</div>';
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

function renderCostReviewSection(d: Partial<TaskDetail>): string {
  const cs = d.cost_summary;
  const hasTokens = Boolean(cs && ((cs.input_tokens || 0) > 0 || (cs.output_tokens || 0) > 0));
  const hasCost = Boolean(
    cs && (cs.cost_usd != null || cs.estimated_cny != null || cs.five_hour_delta_percent != null),
  );
  if (!hasTokens && !hasCost && d.elapsed_seconds == null) return '';

  const boxes: string[] = [];
  if (d.elapsed_seconds != null) {
    const sub = cs?.turns_or_steps ? `共 ${cs.turns_or_steps} 步/轮` : `第 ${d.rounds || 1} 轮`;
    boxes.push(
      `<div class="cost-box"><div class="cost-k">执行耗时</div><div class="cost-v">${escapeHtml(String(d.elapsed_seconds))}s</div><div class="cost-sub">${escapeHtml(sub)}</div></div>`,
    );
  }
  if (cs && (cs.input_tokens || 0) > 0) {
    const sub =
      cs.cache_hit_percent != null
        ? `缓存命中 ${cs.cache_hit_percent.toFixed(1)}%`
        : cs.cache_read_tokens
          ? `缓存 ${formatTokens(cs.cache_read_tokens)}`
          : '无缓存命中';
    boxes.push(
      `<div class="cost-box"><div class="cost-k">输入 Token</div><div class="cost-v">${formatTokens(cs.input_tokens)}</div><div class="cost-sub">${escapeHtml(sub)}</div></div>`,
    );
  }
  if (cs && (cs.output_tokens || 0) > 0) {
    const sub = cs.thinking_tokens ? `含思考 ${formatTokens(cs.thinking_tokens)}` : '正文与工具输出';
    boxes.push(
      `<div class="cost-box"><div class="cost-k">输出 Token</div><div class="cost-v">${formatTokens(cs.output_tokens)}</div><div class="cost-sub">${escapeHtml(sub)}</div></div>`,
    );
  }
  if (cs?.cost_usd != null) {
    const sub =
      cs.five_hour_delta_percent != null ? `5h 窗口 -${cs.five_hour_delta_percent.toFixed(1)}%` : 'CLI 上报费用';
    boxes.push(
      `<div class="cost-box"><div class="cost-k">任务费用</div><div class="cost-v accent-claude">$${cs.cost_usd.toFixed(3)}</div><div class="cost-sub">${escapeHtml(sub)}</div></div>`,
    );
  } else if (cs?.estimated_cny != null) {
    boxes.push(
      `<div class="cost-box"><div class="cost-k">估算费用</div><div class="cost-v accent-deepseek">~¥${cs.estimated_cny.toFixed(3)}</div><div class="cost-sub">按官方标准价估算</div></div>`,
    );
  } else if (cs?.five_hour_delta_percent != null) {
    boxes.push(
      `<div class="cost-box"><div class="cost-k">5h 额度消耗</div><div class="cost-v">-${cs.five_hour_delta_percent.toFixed(1)}%</div><div class="cost-sub">任务前后差值</div></div>`,
    );
  }

  if (boxes.length === 0) return '';
  return `
    <section class="detail-section">
      <div class="detail-sec-head"><h4>消耗复盘</h4></div>
      <div class="cost-grid">${boxes.join('')}</div>
    </section>
  `;
}

function renderTaskActions(task?: TaskItem): string {
  const diff = diffState.result;
  const saving = task && ackInFlight.has(task.task_id);
  return `
    <div class="detail-chips">
      <button id="btn-task-diff" class="btn-ghost btn-sm" ${diffState.loading ? 'disabled' : ''}>${diffState.loading ? '正在读取 Diff…' : '查看 Diff'}</button>
      ${task && task.status !== 'running' ? `
        ${task.acked ? '<span class="badge badge-ok">已签收</span>' : ''}
        <button id="btn-task-ack" class="btn-ghost btn-sm" ${saving ? 'disabled' : ''}>${saving ? '保存中…' : task.acked ? '取消签收' : taskBoardColumn(task) === 'needs_decision' ? decisionAckLabel : '签收'}</button>
      ` : ''}
    </div>
    ${task ? renderAckNote(task) : ''}
    ${ackError ? `<div class="banner banner-danger" role="alert">${escapeHtml(ackError)}</div>` : ''}
    ${diffState.error ? `<div class="banner" role="alert">${escapeHtml(diffState.error)}</div>` : ''}
    ${diff ? `<section class="detail-section">
      <div class="detail-sec-head"><h4>工作区变更 · ${escapeHtml(diff.changed_file_count)} 个文件（含 ${escapeHtml(diff.untracked_count)} 个未跟踪）</h4></div>
      <pre class="detail-pre">${escapeHtml(diff.diff_stat || '暂无 Diff 统计')}</pre>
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
  const statusBadge = renderStatusBadge(status, false);

  const avatarHtml = AVATARS[worker]
    ? `<img class="avatar-mini avatar-${escapeHtml(worker)}" src="${AVATARS[worker]}" alt="" />`
    : '';

  const metaChips: string[] = [];
  if (worker) metaChips.push(worker.toUpperCase());
  metaChips.push(`第 ${d.rounds || 1} 轮`);
  if (d.model) {
    const mFrom = d.quota_guard?.model_downgraded_from;
    metaChips.push(mFrom && mFrom !== d.model ? `模型: ${d.model} (降自 ${mFrom})` : `模型: ${d.model}`);
  }
  if (d.reasoning_effort) {
    const eFrom = d.quota_guard?.downgraded_from;
    metaChips.push(eFrom && eFrom !== d.reasoning_effort ? `强度: ${d.reasoning_effort} (降自 ${eFrom})` : `强度: ${d.reasoning_effort}`);
  }
  if (d.sandbox_mode) metaChips.push(`权限: ${d.sandbox_mode}`);
  if (d.elapsed_seconds != null) metaChips.push(`耗时 ${d.elapsed_seconds}s`);
  const usageChips = formatUsageSummary(d.usage);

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
          <div class="detail-head-left">
            <button id="btn-detail-close" class="btn-ghost btn-sm" title="返回列表">← 返回</button>
            ${avatarHtml}
            <div class="detail-title-wrap">
              <h2 class="detail-title" title="${escapeHtml(d.label || selectedTaskId)}">${escapeHtml(d.label || selectedTaskId)}</h2>
              <div class="detail-sub">${escapeHtml(selectedTaskId)}${d.updated_at ? ` · ${escapeHtml(formatRelativeTime(d.updated_at))}` : ''}</div>
            </div>
          </div>
          <div class="detail-head-right">
            ${statusBadge}
            ${isRunning ? `<button class="btn-cancel" data-cancel-id="${escapeHtml(selectedTaskId)}">终止</button>` : ''}
            <button id="btn-detail-refresh" class="btn-ghost btn-sm" ${detailLoading ? 'disabled' : ''} title="刷新详情">
              ${detailLoading ? '…' : '↻'}
            </button>
          </div>
        </header>

        <div class="detail-body">
          ${detailError ? `<div class="banner banner-sm">${escapeHtml(detailError)}</div>` : ''}
          ${renderTaskActions(fallbackSummary)}

          ${
            d.quota_guard?.message
              ? `<div class="banner banner-sm ${d.quota_guard.level === 'critical' ? 'banner-danger' : ''}">⚡ ${escapeHtml(d.quota_guard.message)}</div>`
              : ''
          }

          <div class="detail-chips">
            ${metaChips.map((c) => `<span class="pill">${escapeHtml(c)}</span>`).join('')}
            ${usageChips.map((c) => `<span class="pill pill-usage">${escapeHtml(c)}</span>`).join('')}
          </div>

          ${renderCostReviewSection(d)}

          ${
            d.working_dir
              ? `<div class="detail-kv"><span class="detail-k">工作目录</span><code class="detail-v">${escapeHtml(d.working_dir)}</code></div>`
              : ''
          }

          ${
            d.error
              ? `
                <section class="detail-section detail-section-err">
                  <div class="detail-sec-head"><h4>报错信息</h4></div>
                  <pre class="detail-pre detail-pre-err">${escapeHtml(d.error)}</pre>
                </section>
              `
              : ''
          }

          <section class="detail-section">
            <div class="detail-sec-head">
              <h4>最终返回结果</h4>
              ${
                outputText
                  ? `<div class="detail-sec-actions">
                      <button id="btn-toggle-raw-out" class="btn-ghost btn-xs">${showRawOutput ? '富文本视图' : '查看原文'}</button>
                      <button id="btn-copy-output" class="btn-ghost btn-xs">${escapeHtml(copyFeedback || '复制结果')}</button>
                    </div>`
                  : ''
              }
            </div>
            ${
              detailLoading && !selectedTaskDetail
                ? `<div class="detail-empty">正在加载完整返回内容...</div>`
                : outputText
                  ? showRawOutput
                    ? `<pre class="detail-pre detail-output">${escapeHtml(outputText)}</pre>`
                    : `<div class="detail-md">${renderMarkdown(outputText)}</div>`
                  : `<div class="detail-empty">${isRunning ? '任务正在执行中，完成后会在此展示最终总结与返回结果。下方可查看实时执行轨迹。' : '该任务暂无文本返回内容。'}</div>`
            }
          </section>

          ${
            files.length > 0
              ? `
                <section class="detail-section">
                  <div class="detail-sec-head"><h4>涉及文件 (${files.length})</h4></div>
                  <ul class="detail-file-list">
                    ${files.map((f) => `<li><code>${escapeHtml(f)}</code></li>`).join('')}
                  </ul>
                </section>
              `
              : ''
          }

          <section class="detail-section">
            <div class="detail-sec-head">
              <h4>执行轨迹 (${logsToDisplay.length})</h4>
              <button id="btn-toggle-raw" class="btn-ghost btn-xs">${showRawLogs ? '切回易读视图' : '查看原始 JSON'}</button>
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
                : `<div class="detail-empty">暂无执行日志</div>`
            }
          </section>

          ${
            d.prompt
              ? `
                <details class="detail-fold">
                  <summary>查看派单提示词（Prompt）</summary>
                  <pre class="detail-pre detail-prompt">${escapeHtml(d.prompt)}</pre>
                </details>
              `
              : ''
          }

          ${
            d.last_feedback
              ? `
                <details class="detail-fold">
                  <summary>查看最近一轮返工意见（Feedback）</summary>
                  <pre class="detail-pre detail-prompt">${escapeHtml(d.last_feedback)}</pre>
                </details>
              `
              : ''
          }
        </div>
      </div>
    </div>
  `;
}

function render(): void {
  const root = document.getElementById('app');
  if (!root) return;

  const snap = latestSnapshot || {};
  const quotas = snap.quotas || {};
  const tasks = snap.tasks || [];
  const benchmarks = snap.benchmarks || [];
  const leaderboard = snap.leaderboard;
  const defaults = snap.defaults || {};
  const compact = isCompactActive();

  const updatedText = quotas.updated_at
    ? new Date(quotas.updated_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    : '--:--:--';
  const cacheTag = quotas.cached ? `（缓存 ${Math.round(quotas.cache_age_seconds || 0)}s）` : '（实时）';
  const note = bannerNote || quotas.cooldown_note || '';
  const toggleLabel = compact ? '展开完整' : '极简模式';

  const mainHtml = compact
    ? `
      <div class="shell shell-compact">
        <header class="topbar topbar-compact">
          <div class="compact-title-wrap">
            <h1>5h 剩余监控</h1>
            <span class="subtitle">${escapeHtml(updatedText)}</span>
          </div>
          <div class="top-actions">
            <button id="btn-mode" class="btn-ghost">${toggleLabel}</button>
            <button id="btn-refresh" class="btn-primary btn-sm" ${isRefreshing ? 'disabled' : ''} title="强制刷新额度">
              ${isRefreshing ? '…' : '↻'}
            </button>
          </div>
        </header>
        ${note ? `<div class="banner banner-sm">${escapeHtml(note)}</div>` : ''}
        ${renderCompactBody(quotas, tasks, benchmarks, leaderboard)}
      </div>
    `
    : `
      <div class="shell">
        <header class="topbar">
          <div>
            <h1>Multi-Agent Monitor</h1>
            <div class="subtitle">最后更新 ${escapeHtml(updatedText)} ${escapeHtml(cacheTag)} · 刷新不耗 Gemini Token</div>
          </div>
          <div class="top-actions">
            <button id="btn-mode" class="btn-ghost">${toggleLabel}</button>
            <button id="btn-refresh" class="btn-primary" ${isRefreshing ? 'disabled' : ''}>
              ${isRefreshing ? '刷新中...' : '↻ 刷新额度'}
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
      </div>
    `;

  const boardScroll = document.getElementById('task-board')?.scrollLeft ?? 0;
  root.innerHTML = mainHtml + renderTaskDetailOverlay() + renderBenchmarkDetailOverlay();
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
      btn.textContent = '终止中...';
      try {
        await app.callServerTool({ name: 'monitor_cancel_task', arguments: { task_id: tid } });
        await fetchSnapshot(false);
        if (selectedTaskId === tid) {
          await loadTaskDetail(tid);
        }
      } catch (err) {
        bannerNote = `取消任务失败: ${String(err)}`;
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
        copyFeedback = '已复制';
      } catch {
        copyFeedback = '复制失败';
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
      diffState = { error: `读取 Diff 超时，请重试。${diff.error || ''}` };
    } else if (res.isError || diff?.error || !diff || diff.task_id !== taskId) {
      diffState = { error: diff?.error || message || '未能读取 Diff。' };
    } else {
      diffState = { result: diff };
    }
  } catch (err) {
    if (diffState !== request) return;
    diffState = { error: `读取 Diff 失败：${String(err)}` };
  }
  render();
}

async function toggleTaskAck(task: TaskItem): Promise<void> {
  const taskId = task.task_id;
  if (ackInFlight.has(taskId) || task.status === 'running') return;
  ackInFlight.add(taskId);
  ackError = '';
  render();
  try {
    const acked = !task.acked;
    const res = await app.callServerTool({ name: 'monitor_ack_task', arguments: { task_id: taskId, round: task.rounds || 1, acked } });
    const result = res.structuredContent;
    if (res.isError || result?.task_id !== taskId || result.acked !== acked) {
      throw new Error(res.content?.find((item) => item.type === 'text')?.text || '未收到签收确认');
    }
    const current = latestSnapshot?.tasks?.find((t) => t.task_id === taskId);
    const fields = { acked, acked_round: result.acked_round, ack_note: result.ack_note };
    for (const item of [current, selectedTaskDetail]) {
      if (item?.task_id === taskId && (item.rounds || 1) === (task.rounds || 1)) Object.assign(item, fields);
    }
  } catch (err) {
    const message = `更新签收状态失败：${String(err)}`;
    if (selectedTaskId === taskId) ackError = message;
    else bannerNote = message;
  } finally {
    ackInFlight.delete(taskId);
    render();
  }
}

function closeTaskDetail(): void {
  diffState = {};
  ackError = '';
  selectedTaskId = null;
  selectedTaskDetail = null;
  detailError = '';
  detailLoading = false;
  showRawLogs = false;
  showRawOutput = false;
  copyFeedback = '';
  render();
}

async function openTaskDetail(taskId: string): Promise<void> {
  diffState = {};
  ackError = '';
  selectedTaskId = taskId;
  selectedTaskDetail = null;
  detailError = '';
  showRawLogs = false;
  showRawOutput = false;
  copyFeedback = '';
  await loadTaskDetail(taskId);
}

async function loadTaskDetail(taskId: string): Promise<void> {
  if (detailLoading) return;
  detailLoading = true;
  detailError = '';
  render();
  try {
    const res = await app.callServerTool({
      name: 'monitor_task_detail',
      arguments: { task_id: taskId },
    });
    if (selectedTaskId !== taskId) return;
    const sc = (res as { structuredContent?: TaskDetail }).structuredContent;
    if (sc) {
      selectedTaskDetail = sc;
    } else if ((res as { isError?: boolean }).isError) {
      detailError = '未能读取该任务的详细记录。';
    }
  } catch (err) {
    if (selectedTaskId !== taskId) return;
    const msg = String(err);
    if (msg.includes('Unknown tool') || msg.includes('-32602')) {
      detailError = '当前 MCP 进程尚未重启，暂显示摘要。请在 MCP Servers 中重启 multi-agent-dispatcher 后即可查看完整返回结果与全部日志。';
    } else {
      detailError = `加载详情失败: ${msg}`;
    }
  } finally {
    detailLoading = false;
    render();
  }
}

function closeBenchmarkDetail(): void {
  selectedBenchmarkId = null;
  selectedBenchmarkDetail = null;
  benchDetailError = '';
  benchDetailLoading = false;
  render();
}

async function openBenchmarkDetail(benchmarkId: string): Promise<void> {
  selectedBenchmarkId = benchmarkId;
  selectedBenchmarkDetail = null;
  benchDetailError = '';
  await loadBenchmarkDetail(benchmarkId);
}

async function loadBenchmarkDetail(benchmarkId: string): Promise<void> {
  if (benchDetailLoading) return;
  benchDetailLoading = true;
  benchDetailError = '';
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
      benchDetailError = '未能读取该盲测记录。';
    }
  } catch (err) {
    if (selectedBenchmarkId !== benchmarkId) return;
    benchDetailError = `加载盲测详情失败: ${String(err)}`;
  } finally {
    benchDetailLoading = false;
    render();
  }
}

async function fetchSnapshot(forceRefresh: boolean): Promise<void> {
  if (isRefreshing) return;
  isRefreshing = true;
  if (forceRefresh) bannerNote = '';
  render();
  try {
    const res = await app.callServerTool({
      name: 'monitor_snapshot',
      arguments: { force_refresh: forceRefresh },
    });
    const sc = (res as { structuredContent?: MonitorSnapshot }).structuredContent;
    if (sc) {
      latestSnapshot = sc;
      bannerNote = sc.quotas?.cooldown_note || '';
    }
  } catch (err) {
    bannerNote = `刷新失败: ${String(err)}`;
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
    latestSnapshot = sc;
    bannerNote = sc.quotas?.cooldown_note || '';
    render();
    // If open_monitor returned fast with an empty quota cache, fetch live quotas immediately in background.
    if (!sc.quotas?.updated_at) {
      void fetchSnapshot(false);
    }
  }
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

  // Zero-token periodic polling for tasks & cached quotas (every 15s).
  window.setInterval(() => {
    void fetchSnapshot(false);
    if (selectedTaskId && (selectedTaskDetail?.status === 'running' || !selectedTaskDetail)) {
      void loadTaskDetail(selectedTaskId);
    }
    if (
      selectedBenchmarkId &&
      (!selectedBenchmarkDetail || selectedBenchmarkDetail.status === 'running' || selectedBenchmarkDetail.status === 'judging')
    ) {
      void loadBenchmarkDetail(selectedBenchmarkId);
    }
  }, 15_000);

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
