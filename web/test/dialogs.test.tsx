import { act } from 'react';
import { createRoot } from 'react-dom/client';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { titleOf } from '../src/builtins';
import { Dialogs } from '../src/Dialogs';
import { WorldProvider } from '../src/room';
import type { Dialog, World } from '../src/room';
import type { Item, Station } from '../src/types';
import { translator } from '../src/words';

const at = '2026-12-22T10:00:00Z';
const comment = { id: 'c1', author: 'user' as const, by: 'user', body: 'Which day?', created_at: at };
const item: Item = { id: 'a', scope: 'session', author: 'agent', by: 'kai-cto', kind: 'sticky', frame: 'paper', title: 'Plan', body: 'text', checklist: null, color: 'butter', hidden_from_peers: false, comments: [comment], reactions: [], created_at: at, updated_at: at, expires_at: null };
const station = { project_id: 'p', advisor: 'kai-cto', name: 'Kai', items: [item], positions: {}, counts: { expired_unread: 0 }, state: { effective_state: 'idle' }, theme: {}, error: null } as unknown as Station;
const world: World = { t: translator('en'), now: Date.parse(at), room: { state_colors: {}, teams: [], stations: [station] }, only: false, present: false, still: false, open() {}, go() {}, reload: async () => {}, complain() {} };

let host: HTMLElement, root: Root, asked: string[];
beforeEach(() => {
  asked = [];
  HTMLDialogElement.prototype.showModal ??= function () {};
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => { asked.push((init?.method ?? 'GET') + ' ' + path); return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }); });
  host = document.body.appendChild(document.createElement('div'));
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals(); });
const open = (dialog: Dialog | null) => act(() => root.render(<WorldProvider value={world}><Dialogs dialog={dialog} onClose={() => {}} /></WorldProvider>));
const type = (field: HTMLTextAreaElement, text: string) => act(() => {
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field, text);
  field.dispatchEvent(new Event('input', { bubbles: true }));
});
const press = (name: string) => act(async () => [...host.querySelectorAll('button')].find((b) => b.textContent === name)!.click());
const note: Dialog = { kind: 'item', key: 'p/kai-cto', id: 'a' };

it('keeps a comment that was typed and not sent when the sheet closes', () => {
  open(note);
  type(host.querySelector('.reply textarea')!, 'Half a thought');
  open(null);
  open(note);
  expect(host.querySelector<HTMLTextAreaElement>('.reply textarea')!.value).toBe('Half a thought');
});
it('asks before a comment is deleted', async () => {
  open(note);
  await press('Remove');
  expect(asked).toEqual([]);
  expect(host.querySelector('.thread')!.textContent).toContain('Remove this comment?');
  await press('Cancel');
  expect(host.querySelector('.thread')!.textContent).not.toContain('Remove this comment?');
  await press('Remove');
  await press('Remove');
  expect(asked.some((a) => a.startsWith('DELETE ') && a.endsWith('/items/a/comments/c1'))).toBe(true);
});
it('a new note says who will read it, and its heading stays one line of text', () => {
  open({ kind: 'new', key: 'p/kai-cto' });
  expect(host.querySelector('form .dim')!.textContent).toContain('Kai reads it');
  const head = host.querySelector<HTMLTextAreaElement>('.fields .head')!;
  type(head, 'Two\nlines');
  expect(head.value).toBe('Two lines');
});
it('says the title a built-in came with in the language of the page, and leaves any other alone', () => {
  const ru = translator('ru'), queue = { ...item, title: 'Queue', source: { type: 'builtin', name: 'queue' } };
  expect(titleOf(ru, queue)).toBe('Очередь');
  expect(titleOf(ru, { ...queue, title: 'My queue' })).toBe('My queue');
  expect(titleOf(ru, { ...queue, source: undefined })).toBe('Queue');
});
