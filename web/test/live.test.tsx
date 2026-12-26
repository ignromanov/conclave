import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { Note } from '../src/Board';
import { ageWord, LiveFace } from '../src/Live';
import { patchLive, sharedOwner, stationOwner, WorldProvider } from '../src/room';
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
    expect(blocked('needs_grant')).toContain('waiting for your permission');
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
