// Inline chat mini-app: per-task review decisions, sent back to the host chat in one batch.
import { App, applyDocumentTheme, applyHostStyleVariables } from '@modelcontextprotocol/ext-apps';
import { selectLocale, t as tr } from './i18n';
import { deliver, deliveryMessage, type Delivery } from './bridge';

type Decision = 'approve' | 'reject' | 'discuss' | 'hold';

const NOTE_HINTS = {
  reject: 'Reason (optional)',
  discuss: 'Topic or question (optional)',
  hold: 'Hold reason (optional)',
} as const;

interface ReviewTask {
  task_id: string;
  title: string;
  worker: string;
  status: string;
  round: number;
  preview: string;
  needs_decision: boolean;
}

interface ReviewPayload {
  tasks?: ReviewTask[];
  total?: number;
  locale?: string;
}

const app = new App({ name: 'Multi-Agent Review', version: '1.0.0' }, {});

let payload: ReviewPayload | null = null;
const choices = new Map<string, Decision>();
const reasons = new Map<string, string>();
let busy = false;
let done = false;
let error = '';
let outcome: { delivery: Delivery; text: string } | undefined;

function el<K extends keyof HTMLElementTagNameMap>(tag: K, className = '', text = ''): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function statusLabel(status: string): string {
  switch (status) {
    case 'completed': return tr('Completed');
    case 'failed': return tr('Failed');
    case 'cancelled': return tr('Cancelled');
    case 'interrupted': return tr('Interrupted');
    case 'blocked': return tr('blocked');
    default: return status;
  }
}

function renderCard(task: ReviewTask): HTMLElement {
  const card = el('section', 'review-card');
  card.append(el('div', 'review-title', task.title || task.task_id));
  const meta = el('div', 'review-meta');
  meta.append(
    el('span', `badge ${task.status === 'completed' ? 'badge-ok' : task.status === 'blocked' ? 'badge-warn' : 'badge-danger'}`, statusLabel(task.status)),
    ` ${task.worker} · R${task.round} · ${task.task_id}`,
  );
  card.append(meta);
  if (task.preview) card.append(el('div', 'review-preview', task.preview));

  const pills = el('div', 'review-pills');
  const options: [Decision, string][] = [
    ['approve', tr('Approve')], ['reject', tr('Reject')], ['discuss', tr('Discuss')], ['hold', tr('Hold')],
  ];
  for (const [value, label] of options) {
    const pill = el('button', 'btn-ghost', label);
    pill.type = 'button';
    pill.setAttribute('aria-pressed', String(choices.get(task.task_id) === value));
    // A running (blocked) task cannot be signed off yet.
    pill.disabled = busy || done || (value === 'approve' && task.status === 'blocked');
    pill.addEventListener('click', () => {
      if (choices.get(task.task_id) === value) choices.delete(task.task_id);
      else choices.set(task.task_id, value);
      render();
    });
    pills.append(pill);
  }
  card.append(pills);

  const choice = choices.get(task.task_id);
  if (choice && choice !== 'approve') {
    const hint = tr(NOTE_HINTS[choice]);
    const input = el('input', 'review-reason');
    input.maxLength = 200;
    input.placeholder = hint;
    input.setAttribute('aria-label', hint);
    input.value = reasons.get(task.task_id) ?? '';
    input.disabled = busy || done;
    input.addEventListener('input', () => reasons.set(task.task_id, input.value));
    card.append(input);
  }
  return card;
}

function render(): void {
  const root = document.getElementById('app');
  if (!root) return;
  document.documentElement.lang = selectLocale(payload?.locale);
  const view = el('main', 'review');
  const tasks = payload?.tasks;
  if (!tasks) {
    view.append(el('div', 'review-note', tr('loading')));
  } else if (!tasks.length) {
    view.append(el('div', 'review-note', tr('No tasks need attention')));
  } else {
    view.append(el('h1', '', `${tr('Tasks to review')} (${tasks.length}/${payload?.total ?? tasks.length})`));
    view.append(...tasks.map(renderCard));
    const footer = el('footer', 'review-footer');
    const note = error || (outcome ? deliveryMessage(outcome.delivery) : tr('{n} selected', { n: choices.size }));
    const status = el('span', 'review-note', note);
    status.setAttribute('role', 'status');
    const send = el('button', 'btn-primary', busy ? tr('Sending...') : tr('Send decisions'));
    send.type = 'button';
    send.disabled = busy || done || !choices.size;
    send.addEventListener('click', () => void submit());
    footer.append(status, send);
    view.append(footer);
    if (outcome && (outcome.delivery === 'failed' || outcome.delivery === 'copied')) {
      view.append(el('pre', 'review-manual', outcome.text));
    }
  }
  root.replaceChildren(view);
}

async function submit(): Promise<void> {
  const decisions = (payload?.tasks ?? [])
    .filter((task) => choices.has(task.task_id))
    .map((task) => {
      const decision = choices.get(task.task_id)!;
      const reason = decision === 'approve' ? '' : reasons.get(task.task_id)?.trim();
      return { task_id: task.task_id, round: task.round, decision, ...(reason ? { reason } : {}) };
    });
  if (busy || !decisions.length) return;
  busy = true;
  error = '';
  render();
  try {
    const res = await app.callServerTool({ name: 'monitor_review_submit', arguments: { decisions } });
    const summary = res.structuredContent?.summary;
    if (res.isError || typeof summary !== 'string') {
      throw new Error(res.content?.find((item) => item.type === 'text')?.text || '');
    }
    outcome = { delivery: await deliver(app, 'send', summary), text: summary };
    // Sign-offs are saved; lock the cards so the batch is not submitted twice.
    done = true;
  } catch (err) {
    error = `${tr('Failed to submit decisions')}: ${String(err)}`;
  } finally {
    busy = false;
    render();
  }
}

app.ontoolresult = (result) => {
  const sc = result.structuredContent as ReviewPayload | undefined;
  if (!sc?.tasks) return;
  payload = sc;
  render();
};

function applyContext(ctx: ReturnType<App['getHostContext']>): void {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

app.onhostcontextchanged = applyContext;

async function boot(): Promise<void> {
  render();
  await app.connect();
  applyContext(app.getHostContext());
}

void boot();
