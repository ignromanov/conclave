import { act } from 'react';
import { createRoot } from 'react-dom/client';
import type { Root } from 'react-dom/client';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Note } from '../src/Board';
import { Dialogs } from '../src/Dialogs';
import type { ScriptInfo } from '../src/Access';
import { ageWord, LiveFace, LiveOpen } from '../src/Live';
import { LOCALES } from '../src/locales.js';
import { announce, patchLive, sharedOwner, stationOwner, WorldProvider } from '../src/room';
import type { World } from '../src/room';
import type { Item, LiveEvent, LiveResult, LiveView, ProjectBoard, Room, Station } from '../src/types';
import { translator } from '../src/words';

const at = '2026-12-22T10:00:00Z', now = Date.parse(at) + 4 * 60000;
const view = (result: Partial<LiveResult> | null, part: Partial<LiveView> = {}): LiveView => ({
  status: 'ok', result: result && ({ note: '', level: 'ok', as_of: null, ...result } as LiveResult), as_of: result && at, tried_at: at, every_s: 900, reason: null, points: [], ...part,
});
const world = (part: Partial<World> = {}): World => ({ t: translator('en'), now, room: { state_colors: {}, teams: [], stations: [] }, only: false, present: false, still: false, open() {}, go() {}, reload: async () => {}, complain() {}, ...part });
const show = (v: LiveView, part: Partial<World> = {}) => renderToStaticMarkup(<WorldProvider value={world(part)}><LiveFace view={v} /></WorldProvider>);
const number = (value: number, part: object = {}) => ({ show: 'number' as const, value, unit: 'open', was: null, ...part });

describe('the face of a data sticker', () => {
  it('shows a number with its unit, note and age', () => {
    const html = show(view(number(74, { note: '2 p0' })));
    for (const text of ['74', 'open', '2 p0', '4 min ago']) expect(html).toContain(text);
    expect(html).not.toContain('out of date');
    expect(html).not.toMatch(/✗|⚠/);
  });
  it('marks a level with a glyph and a word', () => {
    expect(show(view(number(3, { level: 'bad' })))).toMatch(/✗(<[^>]*>|\s)*bad/);
    expect(show(view(number(3, { level: 'warn' })))).toMatch(/⚠(<[^>]*>|\s)*warning/);
  });
  it('shows zero as zero', () => expect(show(view(number(0)))).toMatch(/>0</));
  it('cuts a list to three rows and counts the rest', () => {
    const items = Array.from({ length: 20 }, (_, i) => ({ text: 'row-' + i, note: '', level: i ? 'ok' as const : 'bad' as const }));
    const html = show(view({ show: 'list', items }));
    for (const text of ['row-0', 'row-2', '17 more', '✗']) expect(html).toContain(text);
    expect(html).not.toContain('row-3');
    expect(show(view({ show: 'list', items: [] }))).toContain('nothing listed');
  });
  it('cuts a table to three rows', () => {
    const html = show(view({ show: 'table', columns: ['status', 'count'], rows: [['a0', '1'], ['a1', '2'], ['a2', '3'], ['a3', '4']] }));
    for (const text of ['status', 'a2', '1 more']) expect(html).toContain(text);
    expect(html).not.toContain('a3');
  });
  it('shows progress as done of total', () => expect(show(view({ show: 'progress', done: 3, total: 8, unit: 'resolved' }))).toContain('3 of 8'));
  it('draws a series and says its last value', () => {
    const points = [2, 9, 5].map((value, i) => ({ at: '2026-12-0' + (i + 1), value }));
    const html = show(view({ show: 'series', points, unit: 'sessions' }));
    expect(html).toMatch(/<svg[^>]*aria-label="[^"]*5 sessions/);
    expect(html).toContain('<path');
    expect(show(view({ show: 'series', points: [], unit: '' }))).toContain('no points');
  });
  it('shows why there is nothing, never a zero', () => {
    const html = show(view({ show: 'absent', reason: 'no transcript on this machine' }));
    expect(html).toContain('not measured');
    expect(html).toContain('no transcript on this machine');
    expect(html).not.toMatch(/>0</);
  });
  it('says when a value is out of date', () => {
    const late = { now: Date.parse(at) + 31 * 60000 };
    expect(show(view(number(74)), late)).toContain('out of date');
    expect(show(view(number(74), { every_s: null }), late)).not.toContain('out of date');
    expect(show(view(number(74)), { ...late, t: translator('ru') })).toContain('устарело');
  });
  it('keeps the old value after a failed run and says why', () => {
    const html = show(view(number(74), { status: 'failed', reason: { code: 'error', detail: 'exit 1' } }));
    for (const text of ['74', '✗', 'the run failed: exit 1']) expect(html).toContain(text);
  });
  it('says why it is blocked, with the detail for a code it does not know', () => {
    const blocked = (code: string) => show(view(null, { status: 'blocked', every_s: null, tried_at: null, reason: { code, detail: 'the-detail' } }));
    expect(blocked('needs_grant')).toContain('needs access');
    expect(blocked('needs_grant')).not.toContain('the-detail');
    expect(blocked('something_new')).toContain('the-detail');
  });
  it('says that it has not run yet', () => expect(show(view(null, { status: 'pending', tried_at: null }))).toContain('not run yet'));
  it('escapes text', () => expect(show(view(number(1, { note: '<b>x</b>' })))).toContain('&lt;b&gt;x&lt;/b&gt;'));
});

describe('the age of a value', () => {
  const age = (lang: string, min: number) => ageWord(translator(lang), view(number(1), { every_s: null }), Date.parse(at) + min * 60000).text;
  it('takes the plural forms of the language', () => {
    expect([0, 1, 4, 5, 21, 120, 5 * 24 * 60].map((m) => age('ru', m))).toEqual(['только что', '1 минуту назад', '4 минуты назад', '5 минут назад', '21 минуту назад', '2 часа назад', '5 дней назад']);
    expect([1, 180, 72 * 60].map((m) => age('en', m))).toEqual(['1 min ago', '3 h ago', '3 days ago']);
  });
  it('does not run into the future', () => expect(age('en', -30)).toBe('just now'));
  it('is stale only past two intervals', () => {
    const stale = (s: number) => ageWord(translator('en'), view(number(1)), Date.parse(at) + s * 1000).stale;
    expect([stale(1800), stale(1801)]).toEqual([false, true]);
  });
});

const card: Item = { id: 'a', scope: 'permanent', author: 'agent', by: 'kai-cto', kind: 'card', frame: 'paper', title: 'Queue', body: 'fallback body', checklist: null, color: 'butter', hidden_from_peers: false, comments: [], reactions: [], created_at: at, updated_at: at, expires_at: null, source: { type: 'builtin', name: 'queue' } };
const station = { project_id: 'p', advisor: 'kai-cto', name: 'Kai', items: [card], positions: {}, live: { a: view(number(74)) } } as unknown as Station;
const board = { project_id: 'p', items: [card], positions: {}, live: { a: view(number(74)) } } as unknown as ProjectBoard;

describe('a data sticker on the board', () => {
  const note = (s: Station) => renderToStaticMarkup(<WorldProvider value={world()}><Note owner={stationOwner(s)} item={s.items[0]} live /></WorldProvider>);
  it('shows the value in place of the body', () => {
    expect(note(station)).toContain('74');
    expect(note(station)).not.toContain('fallback body');
  });
  it('shows the body when the server sends no value', () => expect(note({ ...station, live: undefined })).toContain('fallback body'));
});

describe('a pushed value', () => {
  const room: Room = { state_colors: {}, stations: [station], teams: [{ project_id: 'p', name: 'P', data_root: '', available: true, project_board: board }] };
  const event = (part: Partial<LiveEvent> = {}): LiveEvent => ({ project_id: 'p', board: 'kai-cto', item_id: 'a', live: view(number(75)), ...part });
  const value = (owner: { live?: Record<string, LiveView> }) => (owner.live!.a.result as { value: number }).value;
  it('patches that one view of an advisor board', () => {
    const next = patchLive(room, event());
    expect(value(next.stations[0] as Station)).toBe(75);
    expect(value(next.teams[0].project_board as ProjectBoard)).toBe(74);
    expect((next.stations[0] as Station).items).toBe(station.items);
  });
  it('patches the shared board', () => {
    const next = patchLive(room, event({ board: 'p' }));
    expect(value(sharedOwner(next.teams[0].project_board as ProjectBoard).data)).toBe(75);
    expect(next.stations[0]).toBe(station);
  });
  it('ignores what it does not know', () => {
    for (const part of [{ project_id: 'q' }, { board: 'nobody' }, { item_id: 'z' }]) expect(patchLive(room, event(part))).toBe(room);
  });
});

describe('the face, in the shapes nobody tried', () => {
  it('draws no share of a zero total', () => {
    const html = show(view({ show: 'progress', done: 0, total: 0, unit: 'resolved' }));
    expect(html).toContain('0 of 0');
    expect(html).toContain('width:0%');
    expect(html).not.toContain('NaN');
  });
  it('draws a series of one point', () => {
    const html = show(view({ show: 'series', points: [{ at: '2026-12-01', value: 4 }], unit: 'runs' }));
    expect(html).toContain('<circle');
    expect(html).not.toContain('NaN');
  });
  it('keeps the note and the age of a shape from a newer server', () => {
    const html = show(view({ show: 'gauge', note: 'from the future' } as never));
    expect(html).toContain('from the future');
    expect(html).toContain('4 min ago');
  });
  it('gives no age for a time it cannot read', () => {
    expect(show(view(number(1), { as_of: '2026-W52-6' }))).not.toMatch(/NaN|ago/);
  });
  it('says that nobody is named to run a shared sticker', () => {
    const html = show(view(null, { status: 'blocked', reason: { code: 'no_advisor', detail: 'x' } }));
    expect(html).toContain('no advisor');
    expect(html).not.toContain('written wrong');
  });
});

describe('the opened data sticker', () => {
  let root: Root | null = null, host: HTMLDivElement;
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  afterEach(() => { act(() => root?.unmount()); root = null; host?.remove(); vi.useRealTimers(); vi.unstubAllGlobals(); });
  const owner = stationOwner(station);
  const sheet = (v: LiveView, item: Item = card) => {
    if (!root) root = createRoot(host = document.body.appendChild(document.createElement('div')));
    act(() => root!.render(<WorldProvider value={world()}><LiveOpen owner={owner} item={item} view={v} /></WorldProvider>));
    return host;
  };
  const press = (name: string) => act(() => void [...host.querySelectorAll('button')].find((b) => b.textContent === name)!.click());
  const type = (text: string) => act(() => {
    const input = host.querySelector('input')!;
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, text);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  const list = (n: number) => view({ show: 'list', items: Array.from({ length: n }, (_, i) => ({ text: i % 4 ? 'row-' + i : 'Billing ' + i, note: '', level: 'ok' as const })) });

  it('shows all rows and how the sticker is made', () => {
    const el = sheet({ ...list(20), status: 'failed', reason: { code: 'error', detail: 'exit 1' }, tried_at: at });
    expect(el.querySelectorAll('li')).toHaveLength(20);
    for (const text of ['queue', 'every 15 minutes', '4 min ago', 'the run failed: exit 1', 'Refresh']) expect(el.textContent).toContain(text);
  });
  it('says an interval in hours, and in Russian', () => {
    const html = (lang: string, every_s: number) => renderToStaticMarkup(<WorldProvider value={world({ t: translator(lang) })}><LiveOpen owner={owner} item={card} view={view(number(1), { every_s })} /></WorldProvider>);
    expect(html('en', 7200)).toContain('every 2 hours');
    expect(html('ru', 60)).toContain('раз в 1 минуту');
    expect(html('ru', 300)).toContain('раз в 5 минут');
  });
  it('gives the figure in full', () => {
    const el = sheet(view(number(143217)));
    expect(el.textContent).toContain('143,217');
    expect(el.textContent).not.toContain('143.2K');
  });
  it('filters a list without case and says how many match', () => {
    const el = sheet(list(20));
    type('bILLing');
    expect(el.querySelectorAll('li')).toHaveLength(5);
    expect(el.textContent).toContain('5 of 20 rows match');
    type('(.*');
    expect(el.querySelectorAll('li')).toHaveLength(0);
    expect(el.textContent).toContain('0 of 20 rows match');
  });
  it('filters a table by any cell', () => {
    const rows = Array.from({ length: 6 }, (_, i) => ['name-' + i, i < 2 ? 'Open' : 'done']);
    const el = sheet(view({ show: 'table', columns: ['name', 'status'], rows }));
    type('open');
    expect(el.querySelectorAll('tbody tr')).toHaveLength(2);
  });
  it('offers no filter for five rows', () => expect(sheet(list(5)).querySelector('input')).toBeNull());
  it('offers history only from two points on', () => {
    const points = (n: number) => Array.from({ length: n }, (_, i) => ({ at, value: 70 + i }));
    expect(sheet(view(number(70), { points: points(1) })).textContent).not.toContain('History');
    sheet(view(number(71), { points: points(2) }));
    press('History');
    const chart = host.querySelector('.lf-chart')!;
    expect(chart.innerHTML).not.toContain('NaN');
    expect([...host.querySelectorAll('table td')].map((td) => td.textContent)).toContain('71 open');
  });
  it('draws equal values at one time, and reads them by keyboard', () => {
    sheet(view(number(5), { points: [{ at, value: 5 }, { at, value: 5 }] }));
    press('History');
    const plot = host.querySelector<HTMLElement>('.lf-plot')!;
    expect(plot.tabIndex).toBe(0);
    expect(host.innerHTML).not.toContain('NaN');
    act(() => void plot.dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true })));
    expect(host.querySelector('.lf-read')!.textContent).toContain('5 open');
  });

  it('counts one point as one point', () => {
    const t = translator('en');
    expect(t('live.chart', { n: 1, low: '4', high: '4' })).toContain('1 point,');
    expect(t('live.series', { n: 1, value: '4' })).toContain('1 point');
    expect(t('live.series', { n: 1, value: '4' })).not.toContain('points');
  });
  it('announces a point only when the keyboard moved to it', () => {
    sheet(view(number(5), { points: [{ at, value: 4 }, { at: '2026-12-23T10:00:00Z', value: 5 }] }));
    press('History');
    const plot = host.querySelector<HTMLElement>('.lf-plot')!, said = () => host.querySelector('[aria-live]')!;
    expect([said().textContent, host.querySelector('.lf-read')!.getAttribute('aria-live')]).toEqual(['', null]);
    plot.getBoundingClientRect = () => ({ left: 0, width: 100 } as DOMRect);
    act(() => void plot.dispatchEvent(new MouseEvent('pointermove', { clientX: 1, bubbles: true })));
    expect(said().textContent).toBe('');
    act(() => void plot.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true })));
    expect(said().textContent).toContain('5 open');
    act(() => void plot.dispatchEvent(new MouseEvent('pointermove', { clientX: 1, bubbles: true })));
    expect(said().textContent).toBe('');
  });
  it('writes the ends of the scale in full when shortened they look alike', () => {
    sheet(view(number(5), { points: [{ at, value: 12310 }, { at, value: 12340 }] }));
    press('History');
    expect([...host.querySelectorAll('.lf-scale span')].map((s) => s.textContent)).toEqual(['12,340', '12,310']);
  });

  const answer = (ok: boolean, body: object) => vi.fn(async () => ({ ok, status: ok ? 202 : 404, json: async () => body }));
  const button = () => host.querySelector<HTMLButtonElement>('.lf-refresh')!;
  const pushed = (item_id: string) => act(() => announce({ project_id: 'p', board: 'kai-cto', item_id, live: view(number(75)) }));
  it('waits for the pushed value, then lets go', async () => {
    const fetch = answer(true, { queued: true });
    vi.stubGlobal('fetch', fetch);
    sheet(view(number(74)));
    await act(async () => button().click());
    expect(fetch).toHaveBeenCalledWith('/api/projects/p/boards/kai-cto/items/a/refresh', expect.objectContaining({ method: 'POST' }));
    expect([button().disabled, button().textContent]).toEqual([true, 'Refreshing…']);
    pushed('z');
    expect(button().disabled).toBe(true);
    pushed('a');
    expect([button().disabled, button().textContent]).toEqual([false, 'Refresh']);
  });
  it('stops waiting after 15 seconds', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('fetch', answer(true, { queued: true }));
    sheet(view(number(74)));
    await act(async () => button().click());
    act(() => vi.advanceTimersByTime(14000));
    expect(button().disabled).toBe(true);
    act(() => vi.advanceTimersByTime(1000));
    expect(button().disabled).toBe(false);
  });
  it('says why a refresh was refused', async () => {
    vi.stubGlobal('fetch', answer(false, { error: { code: 'not_found', detail: 'data sticker not found' } }));
    sheet(view(number(74)));
    await act(async () => button().click());
    expect(host.querySelector('[role=alert]')!.textContent).toContain('no longer on the board');
    expect(button().disabled).toBe(false);
  });
  it('shows what each comment was about, as plain text', () => {
    const talked: Item = { ...card, comments: [
      { id: 'c1', author: 'user', by: 'user', body: 'why?', created_at: at, about: '<i>74</i> tasks, 2026-12-26T04:41Z' },
      { id: 'c2', author: 'user', by: 'user', body: 'old', created_at: at },
      { id: 'c3', author: 'user', by: 'user', body: 'odd', created_at: at, about: '3, soon' },
    ] };
    const s = { ...station, items: [talked] } as Station;
    HTMLDialogElement.prototype.showModal ??= function () {};
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
    const html = document.body.appendChild(document.createElement('div'));
    host = html;
    root = createRoot(html);
    act(() => root!.render(<WorldProvider value={world({ room: { state_colors: {}, teams: [], stations: [s] } })}><Dialogs dialog={{ kind: 'item', key: 'p/kai-cto', id: 'a' }} onClose={() => {}} /></WorldProvider>));
    const about = [...html.querySelectorAll('.thread .about')];
    const when = new Intl.DateTimeFormat('en', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(Date.parse('2026-12-26T04:41Z'));
    expect(about.map((p) => p.textContent)).toEqual(['About: <i>74</i> tasks, ' + when, 'About: 3, soon']);
    expect(html.querySelector('dialog .lf-refresh')).not.toBeNull();
    expect(html.textContent).not.toContain('fallback body');
  });
});

describe('the words of a built-in in the language of the page', () => {
  const ru = (name: string | undefined, result: Partial<LiveResult>, part: Partial<World> = {}) =>
    renderToStaticMarkup(<WorldProvider value={world({ t: translator('ru'), ...part })}><LiveFace view={view(result)} from={name} /></WorldProvider>)
      .replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
  const list = (items: { text: string; note?: string }[], note = '') => ({ show: 'list' as const, note, items: items.map((i) => ({ note: '', level: 'ok' as const, ...i })) });

  it('takes the plural form of each unit', () => {
    expect(ru('queue', number(74, { unit: 'open' }))).toContain('74 открыто');
    expect(ru('context', number(21, { unit: 'tokens' }))).toContain('21 токен ');
    expect(ru('context', number(297000, { unit: 'tokens' }))).toContain('токенов');
    expect(ru('context', number(21001, { unit: 'tokens' }))).toContain('токенов');
    expect(ru('rhythm', { show: 'series', unit: 'sessions', points: [{ at: '2026-12-01', value: 3 }] })).toContain('3 сессии');
    expect(ru('feedback', { show: 'progress', done: 3, total: 8, unit: 'resolved' })).toContain('3 из 8 решено');
  });
  it('translates the whole phrases of the notes', () => {
    expect(ru('queue', number(4, { note: '1 p0, 2 without a priority, snapshot truncated' }))).toContain('1 p0, 2 без приоритета, снимок обрезан');
    expect(ru('context', number(4, { unit: 'tokens', note: 'briefing 3 KB' }))).toContain('брифинг 3 КБ');
    expect(ru('unfinished', list([{ text: 'x', note: '3d' }, { text: 'y', note: '21d' }], '4 more not shown'))).toMatch(/x 3 дня.*y 21 день.*ещё 4 не показано/);
    expect(ru('audits', list([{ text: 'all 19 checks pass' }]))).toContain('все 19 проверок проходят');
    expect(ru('audits', list([{ text: 'bloat', note: 'not measured' }, { text: 'a', note: 'not measured: timed out after 10 s' }, { text: 'b', note: '2 warnings' }])))
      .toMatch(/bloat не измерено.*a не измерено: не уложилось в 10 с.*b 2 предупреждения/);
    expect(ru('ci', list([{ text: 'tests #3: success' }, { text: 'tests #2: failure' }]))).toMatch(/tests #3: успешно.*tests #2: сбой/);
  });
  it('writes the newest stamp as the reader writes a time', () => {
    const html = ru('hot', list([{ text: 'a' }], 'newest 2026-12-23T13:00:00Z'));
    expect(html).toContain('свежая запись: ');
    expect(html).not.toContain('2026-12-23T13:00:00Z');
  });
  it('translates the headings and the fixed cells of a table', () => {
    const html = ru('specs', { show: 'table', columns: ['status', 'count'], rows: [['no status', '1'], ['done', '2'], ['other', '3']] });
    expect(html).toMatch(/статус.*число.*без статуса 1.*done 2.*прочие 3/);
  });
  it('translates the fixed reasons for an absent value', () => {
    const why = (reason: string) => ru('context', { show: 'absent', reason });
    expect(why('no transcript on this machine')).toContain('на этой машине нет записи разговора');
    expect(why('the code folder of this project is not known')).toContain('неизвестна папка с кодом');
    expect(why('no CI runs on main')).toContain('на ветке main не было запусков CI');
    expect(why('something new')).toContain('something new');
  });
  it('leaves free text, unknown words and other sources as they are', () => {
    expect(ru('unfinished', list([{ text: 'open sessions 3d', note: 'fresh' }]))).toContain('open sessions 3d fresh');
    expect(ru('audits', list([{ text: 'x', note: '1 CRIT, 2 WARN' }]))).toContain('1 CRIT, 2 WARN');
    expect(ru('queue', number(2, { unit: 'bananas' }))).toContain('2 bananas');
    expect(ru(undefined, number(2, { unit: 'open', note: 'snapshot truncated' }))).toMatch(/2 open snapshot truncated/);
  });
  it('is the same words in English', () => {
    const html = show(view(number(74, { note: '2 without a priority' })));
    expect(html).toContain('2 without a priority');
  });
});

describe('the old value of a run that failed', () => {
  const failed = { status: 'failed' as const, reason: { code: 'error', detail: 'boom' } };
  it('is dimmed', () => {
    expect(show(view(number(74), failed))).toContain('lf-old');
    expect(show(view(number(74)))).not.toContain('lf-old');
  });
});

describe('the dialog that gives a script its access', () => {
  let root: Root | null = null, host: HTMLDivElement;
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  afterEach(() => { act(() => root?.unmount()); root = null; host?.remove(); vi.unstubAllGlobals(); });

  const needs = { network: ['api.example.com'], secrets: ['EXAMPLE_TOKEN'], read: ['notes'] };
  const script: Item = { ...card, source: { type: 'script', file: 'kai-cto/ci.py', needs, every: '15m' } };
  const info = (part: Partial<ScriptInfo> = {}): ScriptInfo => ({
    file: 'kai-cto/ci.py', advisor: 'kai-cto', text: 'print(1)\n', sha256: 'a'.repeat(64), needs,
    reads: [{ said: 'notes', leads: '/home/someone/proj/notes' }], granted: false, had_grant: false, compared: null, changed: null, before: null, ...part,
  });
  type Call = { method: string; path: string; body?: unknown };
  /** A server that answers each request from the queue for its method; the last answer stays. */
  const server = (answers: Record<string, [number, object][]>) => {
    const calls: Call[] = [];
    vi.stubGlobal('fetch', vi.fn(async (path: string, init: { method: string; body?: string }) => {
      calls.push({ method: init.method, path, body: init.body && JSON.parse(init.body) });
      const queue = answers[init.method], [status, body] = queue.length > 1 ? queue.shift()! : queue[0];
      return { ok: status < 400, status, json: async () => body };
    }));
    return calls;
  };
  const open = async (item: Item = script, part: Partial<World> = {}, onClose = () => {}) => {
    HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
    HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false; this.dispatchEvent(new Event('close')); };
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
    const s = { ...station, items: [item] } as Station;
    root = createRoot(host = document.body.appendChild(document.createElement('div')));
    await act(async () => root!.render(<WorldProvider value={world({ room: { state_colors: {}, teams: [], stations: [s] }, ...part })}><Dialogs dialog={{ kind: 'access', key: 'p/kai-cto', id: 'a' }} onClose={onClose} /></WorldProvider>));
    return host;
  };
  const button = (name: string) => [...host.querySelectorAll('button')].find((b) => b.textContent === name);
  const click = (name: string) => act(async () => button(name)!.click());
  const text = () => host.textContent!;

  it('lists what is asked in words, the source as text, and warns where it can be sent', async () => {
    server({ GET: [[200, info({ text: '<img src=x onerror=alert(1)>\n' })]] });
    await open();
    for (const said of ['Kai', 'kai-cto/ci.py', 'api.example.com', 'EXAMPLE_TOKEN', 'notes', '/home/someone/proj/notes', 'can send what it reads', '<img src=x onerror=alert(1)>']) expect(text()).toContain(said);
    expect(host.querySelector('img')).toBeNull();
    expect(host.querySelector('a')).toBeNull();
  });
  it('says so when it asks for no network, secrets or files', async () => {
    server({ GET: [[200, info({ needs: { network: [], secrets: [], read: ['notes'] } })]] });
    await open();
    expect(text()).toContain('no network');
    expect(text()).not.toContain('can send what it reads');
  });
  it('shows a path once when it leads where it says', async () => {
    server({ GET: [[200, info({ needs: { ...needs, read: ['/srv/data'] }, reads: [{ said: '/srv/data', leads: '/srv/data' }] })]] });
    await open();
    expect(text().split('/srv/data')).toHaveLength(2);
  });
  it('makes hidden characters visible and says there are some', async () => {
    server({ GET: [[200, info({ text: 'a\u202Eb\u200Bc\u3164d\re\n\tok\n' })]] });
    await open();
    expect([...host.querySelectorAll('.code mark')].map((m) => m.textContent)).toEqual(['U+202E', 'U+200B', 'U+3164', 'U+000D']);
    expect(text()).toContain('hidden characters');
    expect(host.querySelector('.code')!.textContent).not.toMatch(/[\u202E\u200B\u3164\r]/);
  });
  it('marks every space that is not the plain one, since a shell takes it for part of a word', async () => {
    server({ GET: [[200, info({ text: 'true\u00A0# ; rm x\na\u3000b\u2800c d\n' })]] });
    await open();
    expect([...host.querySelectorAll('.code mark')].map((m) => m.textContent)).toEqual(['U+00A0', 'U+3000', 'U+2800']);
    expect(text()).toContain('hidden characters');
  });
  it('marks what is not a letter, mark, number, punctuation or symbol that draws', async () => {
    // Private use, unassigned, two that are blank by design, a variation selector, a tag character, a lone surrogate.
    server({ GET: [[200, info({ text: 'a\uE000b\u0378c\u{1D159}d\u2800e\uFE0Ff\u{E0041}g\uD800h\u{F0000}\n' })]] });
    await open();
    expect([...host.querySelectorAll('.code mark')].map((m) => m.textContent)).toEqual(['U+E000', 'U+0378', 'U+1D159', 'U+2800', 'U+FE0F', 'U+E0041', 'U+D800', 'U+F0000']);
    expect(text()).toContain('hidden characters');
  });
  it('marks the three blank signs that are letters or marks', async () => {
    server({ GET: [[200, info({ text: 'a\u{16FE4}b\u{13441}c\u{13442}d\n' })]] });
    await open();
    expect([...host.querySelectorAll('.code mark')].map((m) => m.textContent)).toEqual(['U+16FE4', 'U+13441', 'U+13442']);
  });
  it('leaves what draws unmarked, in any script', async () => {
    const plain = ' !"#$%&\'()*+,-./09:;<=>?@AZ[\\]^_`az{|}~\n\tЖё é e\u0301 中文 عربى ½ « » — → ∑ € © 🙂\n';
    server({ GET: [[200, info({ text: plain })]] });
    await open();
    expect(host.querySelectorAll('.code mark')).toHaveLength(0);
    expect(text()).not.toContain('hidden characters');
  });
  it.each([
    ['a host', info({ needs: { ...needs, network: ['api\u200b.example.com'] } })],
    ['a secret name', info({ needs: { ...needs, secrets: ['EXAMPLE\uE000'] } })],
    ['a path', info({ reads: [{ said: 'notes', leads: '/home/someone/no\u2800tes' }] })],
    ['a name no longer asked', info({ had_grant: true, compared: 'grant', before: { ...needs, network: ['old\u200b.example.com', ...needs.network] } })],
  ])('puts the one note above the lists when %s holds a hidden character', async (_, answer) => {
    server({ GET: [[200, { ...answer, text: 'x\u200b\n' }]] });
    await open();
    const note = [...host.querySelectorAll('.warn')].filter((n) => n.textContent!.includes('hidden characters'));
    expect(note).toHaveLength(1);
    expect(note[0].compareDocumentPosition(host.querySelector('h3')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
  it('puts the note above the file name when that holds one', async () => {
    server({ GET: [[200, info({ file: 'kai-cto/c\u200bi.py' })]] });
    await open();
    const note = [...host.querySelectorAll('.warn')].find((n) => n.textContent!.includes('hidden characters'))!;
    expect(note.compareDocumentPosition(host.querySelector('dl')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
  it('names the file it showed when it withdraws', async () => {
    const calls = server({ GET: [[200, info({ had_grant: true, granted: true })]], DELETE: [[200, { granted: false }]] });
    await open();
    await click('Withdraw access');
    expect(calls.at(-1)).toMatchObject({ method: 'DELETE', body: { file: 'kai-cto/ci.py' } });
  });
  it('reloads and says nothing was withdrawn when the sticker runs another script by now', async () => {
    const calls = server({
      GET: [[200, info({ had_grant: true, granted: true })], [200, info({ file: 'kai-cto/other.py', sha256: 'b'.repeat(64) })]],
      DELETE: [[409, { error: { code: 'source_changed', detail: 'the sticker now runs another script' } }]],
    });
    const closed = vi.fn();
    await open(script, {}, closed);
    await click('Withdraw access');
    expect(calls.at(-1)).toMatchObject({ method: 'GET', path: expect.stringContaining('?since=' + 'a'.repeat(64)) });
    expect(host.querySelector('dd.file')!.textContent).toBe('kai-cto/other.py');
    expect(text()).toContain('Nothing was withdrawn');
    expect(closed).not.toHaveBeenCalled();
  });
  it('says nothing of hidden characters where there are none', async () => {
    server({ GET: [[200, info()]] });
    await open();
    expect(text()).not.toContain('hidden characters');
  });
  const lines = () => [...host.querySelectorAll('.code.source .line')];
  it('counts the lines and numbers them outside the text', async () => {
    server({ GET: [[200, info({ text: 'a = 1\n\n\nb = 2\n' })]] });
    await open();
    expect(text()).toContain('4 lines');
    expect(lines().map((l) => l.getAttribute('data-n'))).toEqual(['1', '2', '3', '4']);
    expect(host.querySelector('.code.source')!.textContent).toBe('a = 1\n\n\nb = 2\n');
  });
  it('breaks the line after the mark of a lone return and of a line separator', async () => {
    server({ GET: [[200, info({ text: '# a\rb()\n# c\u2028d()\u2029e()' })]] });
    await open();
    expect(lines().map((l) => l.textContent)).toEqual(['# aU+000D\n', 'b()\n', '# cU+2028\n', 'd()U+2029\n', 'e()']);
    expect(text()).toContain('5 lines');
  });
  it('says once that the lines end in CR LF, and draws no mark for each', async () => {
    server({ GET: [[200, info({ text: 'a\r\nb\r\n' })]] });
    await open();
    expect(host.querySelectorAll('.code mark')).toHaveLength(0);
    expect(text().split('CR LF')).toHaveLength(2);
    expect(text()).not.toContain('hidden characters');
    expect(lines().map((l) => l.textContent)).toEqual(['a\n', 'b\n']);
  });
  it('marks the returns where only some lines have them', async () => {
    server({ GET: [[200, info({ text: 'a\r\nb\n' })]] });
    await open();
    expect([...host.querySelectorAll('.code mark')].map((m) => m.textContent)).toEqual(['U+000D']);
    expect(lines()).toHaveLength(2);
  });
  it('keeps the returns of a diff that changes only the line ends', async () => {
    server({ GET: [[200, info({ text: 'a\r\n', had_grant: true, compared: 'grant', before: needs, changed: '--- before\n+++ now\n@@ -1,2 +1,2 @@\n-a\n+a\r\n ' })]] });
    await open();
    expect(host.querySelector('.code .add mark')!.textContent).toBe('U+000D');
  });
  it('puts the note on hidden characters above the first block that holds any, removed lines too', async () => {
    server({ GET: [[200, info({ had_grant: true, compared: 'grant', before: needs, changed: '--- before\n+++ now\n-x\u200b\n+x' })]] });
    await open();
    const note = [...host.querySelectorAll('.warn')].find((n) => n.textContent!.includes('hidden characters'))!;
    const [diff] = host.querySelectorAll('.code');
    expect(note.compareDocumentPosition(diff) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(text().split('hidden characters')).toHaveLength(2);
  });
  it('gives the file its own line and shows the title as a quoted piece of data', async () => {
    server({ GET: [[200, info()]] });
    await open({ ...script, title: 'CI”, which runs the script safe.py' });
    expect(host.querySelector('dd.file')!.textContent).toBe('kai-cto/ci.py');
    expect(host.querySelector('dd q')!.textContent).toBe('CI”, which runs the script safe.py');
  });
  it.each(['not_found', 'not_text', 'not_as_shown', 'no_needs', 'bad_needs', 'bad_source'])('offers only to withdraw when the script cannot be shown: %s', async (code) => {
    const calls = server({ GET: [[200, { file: 'kai-cto/ci.py', had_grant: true, unshown: { code, detail: 'the-detail' } }]], DELETE: [[200, { granted: false }]] });
    await open();
    expect(host.querySelector('dd.file')!.textContent).toBe('kai-cto/ci.py');
    expect(host.querySelector('[role=alert]')!.textContent!.length).toBeGreaterThan(10);
    expect(host.querySelector('.code')).toBeNull();
    expect(button('Allow this access')).toBeUndefined();
    await click('Withdraw access');
    expect(calls.at(-1)!.method).toBe('DELETE');
  });
  it('keeps the whole of a long script', async () => {
    const long = Array.from({ length: 3000 }, (_, i) => 'line ' + i).join('\n');
    server({ GET: [[200, info({ text: long })]] });
    await open();
    expect(host.querySelector('.code')!.textContent).toBe(long);
  });
  it('shows what changed since the last grant, and what it newly asks', async () => {
    server({ GET: [[200, info({ had_grant: true, compared: 'grant', changed: '--- before\n+++ now\n-print(0)\n+print(1)', before: { network: ['old.example.com'], secrets: ['EXAMPLE_TOKEN'], read: ['notes'] } })]] });
    await open();
    expect([...host.querySelectorAll('.code .add, .code .del')].map((l) => l.textContent)).toEqual(['-print(0)\n', '+print(1)']);
    for (const said of ['since you allowed it', 'new', 'No longer asked', 'old.example.com']) expect(text()).toContain(said);
    expect(button('Withdraw access')).toBeDefined();
  });
  it('does not focus the button that allows, and Enter alone does not press it', async () => {
    const calls = server({ GET: [[200, info()]], POST: [[200, { granted: true }]] });
    await open();
    const allow = button('Allow this access')!;
    expect(document.activeElement).not.toBe(allow);
    expect(allow.type).toBe('button');
    expect(allow.closest('form')).toBeNull();
    expect(allow.autofocus).toBe(false);
    expect(calls.map((c) => c.method)).toEqual(['GET']);
  });
  it('sends what it showed, once for two clicks, and closes', async () => {
    const closed = vi.fn(), reload = vi.fn(async () => {});
    const calls = server({ GET: [[200, info()]], POST: [[200, { granted: true }]] });
    await open(script, { reload }, closed);
    await act(async () => { const allow = button('Allow this access')!; allow.click(); allow.click(); });
    expect(calls.filter((c) => c.method === 'POST')).toEqual([{ method: 'POST', path: '/api/projects/p/boards/kai-cto/items/a/grant', body: { sha256: 'a'.repeat(64), needs } }]);
    expect(reload).toHaveBeenCalled();
    expect(closed).toHaveBeenCalled();
  });
  it('stays open when the script changed, shows the new one and asks again', async () => {
    const closed = vi.fn();
    const calls = server({
      GET: [[200, info()], [200, info({ sha256: 'b'.repeat(64), text: 'print(2)\n', compared: 'shown', changed: '-print(1)\n+print(2)', before: needs })]],
      POST: [[409, { error: { code: 'source_changed', detail: 'changed' } }], [200, { granted: true }]],
    });
    await open(script, {}, closed);
    await click('Allow this access');
    expect(closed).not.toHaveBeenCalled();
    expect(calls.at(-1)!.path).toBe('/api/projects/p/boards/kai-cto/items/a/source?since=' + 'a'.repeat(64));
    for (const said of ['Nothing was allowed', 'since what you were reading', 'print(2)']) expect(text()).toContain(said);
    await click('Allow this access');
    expect((calls.at(-1)!.body as { sha256: string }).sha256).toBe('b'.repeat(64));
    expect(closed).toHaveBeenCalled();
  });
  it('withdraws access that was given', async () => {
    const calls = server({ GET: [[200, info({ granted: true, had_grant: true, compared: 'grant', before: needs })]], DELETE: [[200, { granted: false }]] });
    await open();
    expect(button('Allow this access')).toBeUndefined();
    await click('Withdraw access');
    expect(calls.at(-1)).toMatchObject({ method: 'DELETE', path: '/api/projects/p/boards/kai-cto/items/a/grant' });
  });
  it('offers nothing to allow when the server will not show the script', async () => {
    server({ GET: [[400, { error: { code: 'not_text', detail: 'not UTF-8' } }]] });
    await open();
    expect(host.querySelector('[role=alert]')!.textContent).toContain('not UTF-8');
    expect(button('Allow this access')).toBeUndefined();
  });

  const blocked = (code: string, install?: string) => view(null, { status: 'blocked', tried_at: null, reason: { code, detail: 'the-detail', install } });
  const face = (v: LiveView, onAsk = () => {}) => renderToStaticMarkup(<WorldProvider value={world()}><LiveFace view={v} onAsk={onAsk} /></WorldProvider>);
  it('says on the sticker that it needs access, with a button', () => {
    expect(face(blocked('needs_grant'))).toContain('needs access');
    expect(face(blocked('needs_grant'))).toMatch(/<button[^>]*>Review access<\/button>/);
    for (const code of ['sandbox_missing', 'sandbox_version', 'sandbox_broken', 'secret_missing', 'bad_source', 'secret', 'registry']) {
      expect(face(blocked(code))).not.toContain('<button');
      expect(face(blocked(code))).not.toContain('the-detail');
    }
  });
  it('says in words that the registry of the room cannot be read', () => {
    expect(face(blocked('registry'))).toContain('cannot tell which folders to hide');
  });
  it('shows how to install the sandbox, and no button to allow', () => {
    const install = 'npm i -g example@1';
    for (const code of ['sandbox_missing', 'sandbox_version']) {
      const html = renderToStaticMarkup(<WorldProvider value={world()}><LiveOpen owner={stationOwner(station)} item={script} view={blocked(code, install)} onAsk={() => {}} /></WorldProvider>);
      expect(html).toContain(install);
      expect(html).not.toContain('Review access');
    }
  });
  it('keeps a quiet way to the same dialog, for a script that asks for something', () => {
    const opened = (item: Item) => renderToStaticMarkup(<WorldProvider value={world()}><LiveOpen owner={stationOwner(station)} item={item} view={view(number(1))} onAsk={() => {}} /></WorldProvider>);
    expect(opened(script)).toContain('Its access');
    expect(opened(card)).not.toContain('Its access');
    // A grant may be left from when it asked for something, or while its source cannot be read.
    expect(opened({ ...script, source: { type: 'script', file: 'kai-cto/ci.py', needs: {} } })).toContain('Its access');
    expect(renderToStaticMarkup(<WorldProvider value={world()}><LiveOpen owner={stationOwner(station)} item={script} view={blocked('bad_source')} onAsk={() => {}} /></WorldProvider>)).toContain('Its access');
  });
  it('has every word in every language', () => {
    for (const [key] of Object.entries(LOCALES.en)) expect(Object.keys(LOCALES.ru)).toContain(key);
  });
});

// Keys move a note at once and are saved a moment later. The board is read again meanwhile, so that a
// reload may bring a place older than the one on screen.
describe('a note moved by keys while the board is read again', () => {
  let root: Root | null = null, host: HTMLDivElement;
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  afterEach(() => { act(() => root?.unmount()); root = null; host?.remove(); vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

  const item: Item = { ...card, id: 'm', author: 'user', by: 'user' };
  const owner = (x: number) => stationOwner({ ...station, items: [item], positions: { m: { x, y: 300, w: 290, h: 180, rotation: 0, z: 1 } } } as Station);
  const show = (x: number) => act(async () => root!.render(<WorldProvider value={world()}><div className="scene"><Note owner={owner(x)} item={item} live /></div></WorldProvider>));
  const left = () => act(async () => { host.querySelector('.at')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true })); });
  const open = async () => {
    vi.useFakeTimers();
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    // One scene unit for one pixel.
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue({ width: 1600, height: 900, left: 0, top: 0 } as DOMRect);
    const sent: number[] = [];
    vi.stubGlobal('fetch', vi.fn(async (_: string, init: { body: string }) => {
      sent.push(JSON.parse(init.body).patches[0].x);
      return { ok: true, status: 200, json: async () => ({}) };
    }));
    root = createRoot(host = document.body.appendChild(document.createElement('div')));
    await show(500);
    return sent;
  };
  const rest = () => act(async () => { await vi.advanceTimersByTimeAsync(600); });

  it('keeps a step that is not saved yet', async () => {
    const sent = await open();
    await left();
    await show(520);   // the answer to an earlier save arrives
    await left();
    await rest();
    expect(sent).toEqual([480]);
  });
  it('keeps a step that is sent and not read back yet', async () => {
    const sent = await open();
    let answer = () => {};
    vi.mocked(fetch).mockImplementationOnce(async (_, init) => {
      sent.push(JSON.parse(init!.body as string).patches[0].x);
      await new Promise<void>((done) => { answer = done; });
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    });
    await left();
    await rest();      // sent: 490
    await show(520);
    await left();
    await rest();
    expect(sent).toEqual([490, 480]);
    await act(async () => answer());
  });
  it('applies another writer\'s place, seen while a save was unanswered, once it is answered', async () => {
    const sent = await open();
    let answer = () => {};
    vi.mocked(fetch).mockImplementationOnce(async (_, init) => {
      sent.push(JSON.parse(init!.body as string).patches[0].x);
      await new Promise<void>((done) => { answer = done; });
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    });
    await left();
    await rest();      // sent: 490
    await show(700);   // another writer's place, read after ours was written
    expect(host.querySelector<HTMLElement>('.at')!.style.getPropertyValue('--x')).toBe('490');
    await act(async () => answer());
    expect(host.querySelector<HTMLElement>('.at')!.style.getPropertyValue('--x')).toBe('700');
  });
  it('takes the place the board gives once nothing is under way', async () => {
    const sent = await open();
    await left();
    await rest();
    await show(700);
    await left();
    await rest();
    expect(sent).toEqual([490, 690]);
  });
});
