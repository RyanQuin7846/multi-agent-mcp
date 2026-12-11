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
  recent_logs?: string[];
}

interface MonitorSnapshot {
  quotas?: {
    gemini?: GeminiQuota;
    codex?: CodexQuota;
    claude?: ClaudeQuota;
    deepseek?: DeepSeekQuota;
    updated_at?: string;
    cached?: boolean;
    cache_age_seconds?: number;
    cooldown_note?: string;
  };
  tasks?: TaskItem[];
  defaults?: Record<string, string>;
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
let taskFilter: 'all' | 'running' | 'completed' | 'failed' = 'all';
let viewMode: 'auto' | 'compact' | 'full' = 'auto';
let isRefreshing = false;
let bannerNote = '';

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

function escapeHtml(text: unknown): string {
  return String(text ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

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

function formatRelativeTime(epochSec: number | null | undefined): string {
  if (!epochSec) return '';
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - epochSec));
  if (diff < 60) return `${diff}s 前`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m 前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h 前`;
  return `${Math.floor(diff / 86400)}d 前`;
}

function renderWindowRow(
  label: string,
  win: QuotaWindow | null | undefined,
  theme: 'gemini' | 'codex' | 'claude',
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
  const used = Math.max(0, Math.min(100, Number(win.used_percent ?? 0)));
  const rem = Math.max(0, Math.min(100, Number(win.remaining_percent ?? (100 - used))));
  const fillClass = rem <= 15 ? 'tone-danger' : `bar-${theme}`;
  return `
    <div class="quota-row">
      <div class="quota-row-head">
        <span class="quota-label">${escapeHtml(label)}</span>
        <span class="quota-val">
          <strong class="accent-${theme}">剩 ${rem.toFixed(0)}%</strong>
          <span class="quota-sub">（已用 ${used.toFixed(0)}%）</span>
        </span>
      </div>
      <div class="bar-track bar-track-${theme}">
        <div class="bar-fill ${fillClass}" style="width:${rem}%"></div>
      </div>
      <div class="quota-reset">${escapeHtml(formatResetCountdown(win.resets_at))}</div>
    </div>
  `;
}

function renderGeminiCard(gemini: GeminiQuota | undefined): string {
  const status = gemini?.status ?? 'loading';
  const ok = status === 'ok';
  const badge = ok
    ? `<span class="badge badge-gemini">总控</span>`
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
      ${renderWindowRow('5 小时窗口', gemini?.five_hour, 'gemini')}
      ${renderWindowRow('7 天周额度', gemini?.weekly, 'gemini')}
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
      <footer class="card-foot">角色: <code>Orchestrator</code> · 数据源 <code>agy usage</code></footer>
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
      ${renderWindowRow('5 小时窗口', codex?.five_hour, 'codex')}
      ${renderWindowRow('7 天周额度', codex?.weekly, 'codex')}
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
      ${renderWindowRow('5 小时会话', claude?.five_hour, 'claude')}
      ${renderWindowRow('7 天周额度', claude?.weekly, 'claude')}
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

function renderTasksSection(tasks: TaskItem[]): string {
  const runningCount = tasks.filter((t) => t.status === 'running').length;
  const completedCount = tasks.filter((t) => t.status === 'completed').length;
  const failedCount = tasks.filter((t) => t.status === 'failed' || t.status === 'cancelled' || t.status === 'interrupted').length;

  const filtered = tasks.filter((t) => {
    if (taskFilter === 'all') return true;
    if (taskFilter === 'running') return t.status === 'running';
    if (taskFilter === 'completed') return t.status === 'completed';
    return t.status === 'failed' || t.status === 'cancelled' || t.status === 'interrupted';
  });

  const rows = filtered.length
    ? filtered
        .map((t) => {
          const isRunning = t.status === 'running';
          const statusBadge =
            t.status === 'running'
              ? '<span class="badge badge-info">运行中</span>'
              : t.status === 'completed'
                ? '<span class="badge badge-ok">已完成</span>'
                : `<span class="badge badge-danger">${escapeHtml(t.status)}</span>`;

          const metaParts: string[] = [];
          metaParts.push(`R${t.rounds || 1}`);
          if (t.model) metaParts.push(t.model);
          if (t.reasoning_effort) metaParts.push(`effort:${t.reasoning_effort}`);
          if (t.elapsed_seconds != null) metaParts.push(`${t.elapsed_seconds}s`);
          if (t.files_touched && t.files_touched.length > 0) metaParts.push(`${t.files_touched.length} 文件`);
          const rel = formatRelativeTime(t.updated_at);
          if (rel) metaParts.push(rel);

          const lastLog = t.recent_logs && t.recent_logs.length > 0 ? t.recent_logs[t.recent_logs.length - 1] : '';

          const workerAvatar = AVATARS[t.worker]
            ? `<img class="avatar-mini avatar-${escapeHtml(t.worker)}" src="${AVATARS[t.worker]}" alt="" />`
            : '';

          return `
            <div class="task-row">
              <div class="task-top">
                <div class="task-left">
                  ${workerAvatar}
                  <span class="worker-tag worker-${escapeHtml(t.worker)}">${escapeHtml(t.worker)}</span>
                  <span class="task-label" title="${escapeHtml(t.task_id)}">${escapeHtml(t.label || t.task_id)}</span>
                </div>
                <div class="task-right">
                  ${statusBadge}
                  ${isRunning ? `<button class="btn-cancel" data-cancel-id="${escapeHtml(t.task_id)}">终止</button>` : ''}
                </div>
              </div>
              <div class="task-meta">${escapeHtml(metaParts.join(' · '))}</div>
              ${t.error ? `<div class="task-err">${escapeHtml(t.error)}</div>` : lastLog ? `<div class="task-log">${escapeHtml(lastLog)}</div>` : ''}
            </div>
          `;
        })
        .join('')
    : `<div class="empty-tasks">当前筛选下暂无派单任务。在对话里让 Gemini 调用 <code>dispatch_task</code> 即可在此实时查看。</div>`;

  return `
    <section class="tasks-panel">
      <header class="tasks-head">
        <h3>派单任务看板</h3>
        <div class="filter-group">
          <button class="filter-btn ${taskFilter === 'all' ? 'active' : ''}" data-filter="all">全部 (${tasks.length})</button>
          <button class="filter-btn ${taskFilter === 'running' ? 'active' : ''}" data-filter="running">运行中 (${runningCount})</button>
          <button class="filter-btn ${taskFilter === 'completed' ? 'active' : ''}" data-filter="completed">完成 (${completedCount})</button>
          <button class="filter-btn ${taskFilter === 'failed' ? 'active' : ''}" data-filter="failed">异常 (${failedCount})</button>
        </div>
      </header>
      <div class="task-list">${rows}</div>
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
): string {
  const ok = status === 'ok' && fiveHour;
  const rem = ok ? Math.max(0, Math.min(100, Number(fiveHour.remaining_percent ?? 0))) : 0;
  const fillClass = ok ? (rem <= 15 ? 'tone-danger' : `bar-${theme}`) : 'tone-muted';
  const wkTip = weekly ? `7天剩 ${weekly.remaining_percent.toFixed(0)}% (${formatResetCountdown(weekly.resets_at)})` : '';
  const rightMeta = ok
    ? `<strong class="accent-${theme}">${rem.toFixed(0)}%</strong><span class="mini-reset">${escapeHtml(formatShortCountdown(fiveHour.resets_at))}</span>`
    : `<span class="mini-muted">${escapeHtml(fallbackText || status || '...')}</span>`;

  return `
    <div class="mini-row mini-row-${theme}" title="${escapeHtml(wkTip || `${name} 5h 剩余`)}">
      <img class="mini-avatar avatar-${theme}" src="${AVATARS[theme]}" alt="${escapeHtml(name)}" />
      <div class="mini-mid">
        <div class="mini-head">
          <span class="mini-name">${escapeHtml(name)}</span>
          <span class="mini-val">${rightMeta}</span>
        </div>
        <div class="bar-track mini-track">
          <div class="bar-fill ${fillClass}" style="width:${ok ? rem : 0}%"></div>
        </div>
      </div>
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
        <div class="bar-track mini-track">
          <div class="bar-fill ${ok && ds?.is_available ? 'bar-deepseek' : 'tone-danger'}" style="width:${ok && ds?.is_available ? 100 : 0}%"></div>
        </div>
      </div>
    </div>
  `;
}

function renderCompactTasks(tasks: TaskItem[]): string {
  const runningCount = tasks.filter((t) => t.status === 'running').length;
  const completedCount = tasks.filter((t) => t.status === 'completed').length;
  const failedCount = tasks.filter(
    (t) => t.status === 'failed' || t.status === 'cancelled' || t.status === 'interrupted',
  ).length;

  const filtered = tasks.filter((t) => {
    if (taskFilter === 'all') return true;
    if (taskFilter === 'running') return t.status === 'running';
    if (taskFilter === 'completed') return t.status === 'completed';
    return t.status === 'failed' || t.status === 'cancelled' || t.status === 'interrupted';
  });

  const rows = filtered.length
    ? filtered
        .map((t) => {
          const isRunning = t.status === 'running';
          const statusBadge = isRunning
            ? '<span class="badge badge-info badge-xs">运行中</span>'
            : t.status === 'completed'
              ? '<span class="badge badge-ok badge-xs">完成</span>'
              : `<span class="badge badge-danger badge-xs">${escapeHtml(t.status)}</span>`;

          const metaParts: string[] = [`R${t.rounds || 1}`];
          if (t.reasoning_effort) metaParts.push(t.reasoning_effort);
          if (t.elapsed_seconds != null) metaParts.push(`${t.elapsed_seconds}s`);
          if (t.files_touched && t.files_touched.length > 0) metaParts.push(`${t.files_touched.length}文件`);
          const rel = formatRelativeTime(t.updated_at);
          if (rel) metaParts.push(rel);

          const lastLog =
            t.recent_logs && t.recent_logs.length > 0 ? t.recent_logs[t.recent_logs.length - 1] : '';
          const avatarHtml = AVATARS[t.worker]
            ? `<img class="avatar-mini avatar-${escapeHtml(t.worker)}" src="${AVATARS[t.worker]}" alt="" />`
            : '';

          return `
            <div class="mini-task-card">
              <div class="mini-task-top">
                <div class="mini-task-left">
                  ${avatarHtml}
                  <span class="mini-task-name" title="${escapeHtml(t.task_id)}">${escapeHtml(t.label || t.task_id)}</span>
                </div>
                <div class="mini-task-right">
                  ${statusBadge}
                  ${isRunning ? `<button class="btn-cancel" data-cancel-id="${escapeHtml(t.task_id)}">停</button>` : ''}
                </div>
              </div>
              <div class="mini-task-meta">${escapeHtml(metaParts.join(' · '))}</div>
              ${t.error ? `<div class="task-err">${escapeHtml(t.error)}</div>` : lastLog ? `<div class="task-log">${escapeHtml(lastLog)}</div>` : ''}
            </div>
          `;
        })
        .join('')
    : `<div class="empty-tasks empty-tasks-sm">暂无符合条件的派单任务</div>`;

  return `
    <section class="mini-tasks-panel">
      <header class="mini-tasks-head">
        <h3>派单任务</h3>
        <div class="filter-group">
          <button class="filter-btn filter-btn-xs ${taskFilter === 'all' ? 'active' : ''}" data-filter="all">全 ${tasks.length}</button>
          <button class="filter-btn filter-btn-xs ${taskFilter === 'running' ? 'active' : ''}" data-filter="running">跑 ${runningCount}</button>
          <button class="filter-btn filter-btn-xs ${taskFilter === 'completed' ? 'active' : ''}" data-filter="completed">完 ${completedCount}</button>
          <button class="filter-btn filter-btn-xs ${taskFilter === 'failed' ? 'active' : ''}" data-filter="failed">错 ${failedCount}</button>
        </div>
      </header>
      <div class="mini-task-list">${rows}</div>
    </section>
  `;
}

function renderCompactBody(
  quotas: NonNullable<MonitorSnapshot['quotas']>,
  tasks: TaskItem[],
): string {
  const claudeFallback =
    quotas.claude?.status === 'local_only'
      ? `${formatTokens(quotas.claude.local_usage?.five_hour_tokens)} tok`
      : quotas.claude?.status;

  return `
    <div class="mini-stack">
      ${renderCompactRow('gemini', 'Gemini', quotas.gemini?.status, quotas.gemini?.five_hour, quotas.gemini?.weekly)}
      ${renderCompactRow('codex', 'Codex', quotas.codex?.status, quotas.codex?.five_hour, quotas.codex?.weekly)}
      ${renderCompactRow('claude', 'Claude', quotas.claude?.status, quotas.claude?.five_hour, quotas.claude?.weekly, claudeFallback)}
      ${renderCompactDeepSeekRow(quotas.deepseek)}
    </div>
    ${renderCompactTasks(tasks)}
  `;
}

function render(): void {
  const root = document.getElementById('app');
  if (!root) return;

  const snap = latestSnapshot || {};
  const quotas = snap.quotas || {};
  const tasks = snap.tasks || [];
  const defaults = snap.defaults || {};
  const compact = isCompactActive();

  const updatedText = quotas.updated_at
    ? new Date(quotas.updated_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    : '--:--:--';
  const cacheTag = quotas.cached ? `（缓存 ${Math.round(quotas.cache_age_seconds || 0)}s）` : '（实时）';
  const note = bannerNote || quotas.cooldown_note || '';
  const toggleLabel = compact ? '展开完整' : '极简模式';

  root.innerHTML = compact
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
        ${renderCompactBody(quotas, tasks)}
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
          ${renderGeminiCard(quotas.gemini)}
          ${renderCodexCard(quotas.codex, defaults)}
          ${renderClaudeCard(quotas.claude, defaults)}
          ${renderDeepSeekCard(quotas.deepseek, defaults)}
        </div>
        ${renderTasksSection(tasks)}
      </div>
    `;

  const modeBtn = document.getElementById('btn-mode');
  if (modeBtn) {
    modeBtn.addEventListener('click', () => {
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

  root.querySelectorAll<HTMLButtonElement>('[data-filter]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const f = btn.dataset.filter as typeof taskFilter | undefined;
      if (f) {
        taskFilter = f;
        render();
      }
    });
  });

  root.querySelectorAll<HTMLButtonElement>('[data-cancel-id]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const tid = btn.dataset.cancelId;
      if (!tid) return;
      btn.disabled = true;
      btn.textContent = '终止中...';
      try {
        await app.callServerTool({ name: 'monitor_cancel_task', arguments: { task_id: tid } });
        await fetchSnapshot(false);
      } catch (err) {
        bannerNote = `取消任务失败: ${String(err)}`;
        render();
      }
    });
  });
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
app.ontoolinput = () => {
  if (!latestSnapshot) render();
};

app.ontoolresult = (result) => {
  const sc = (result as { structuredContent?: MonitorSnapshot }).structuredContent;
  if (sc) {
    latestSnapshot = sc;
    bannerNote = sc.quotas?.cooldown_note || '';
    render();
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
  }, 15_000);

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
