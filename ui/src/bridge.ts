// Host chat delivery shared by the Monitor and the inline review app.
import type { App } from '@modelcontextprotocol/ext-apps';
import { t as tr } from './i18n';

export type Delivery = 'sent' | 'attached' | 'copied' | 'failed';

export interface TaskRef {
  task_id: string;
  label?: string | null;
  worker: string;
  status: string;
  rounds?: number;
}

export function formatTaskBundle(tasks: TaskRef[]): string {
  // Titles are single-line and bounded so one task cannot pose as several.
  const clean = (value: string) => value.replace(/\s+/g, ' ').trim().slice(0, 120);
  return [
    `Selected agent tasks (${tasks.length}):`,
    ...tasks.map((t) => `- ${t.task_id} | ${clean(t.label || t.task_id)} | worker=${t.worker} | status=${t.status} | round=${t.rounds || 1}`),
  ].join('\n');
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // Sandboxed iframes often block the async clipboard API.
  }
  const area = document.createElement('textarea');
  area.value = text;
  document.body.append(area);
  area.select();
  let copied = false;
  try {
    copied = document.execCommand('copy');
  } catch {
    copied = false;
  }
  area.remove();
  return copied;
}

/** Send to chat or attach as model context when the host supports it, else copy. */
export async function deliver(app: App, mode: 'attach' | 'send', text: string): Promise<Delivery> {
  const host = app.getHostCapabilities();
  const content = [{ type: 'text' as const, text }];
  try {
    if (mode === 'send' && host?.message) {
      const res = await app.sendMessage({ role: 'user', content });
      if (!res.isError) return 'sent';
    } else if (mode === 'attach' && host?.updateModelContext) {
      await app.updateModelContext({ content });
      return 'attached';
    }
  } catch {
    // Fall through to the clipboard.
  }
  return (await copyText(text)) ? 'copied' : 'failed';
}

export function deliveryMessage(delivery: Delivery): string {
  return {
    sent: tr('Sent to chat'),
    attached: tr('Attached to chat context'),
    copied: tr('Host unsupported; copied to clipboard'),
    failed: tr('Could not deliver or copy. Select the text below.'),
  }[delivery];
}
