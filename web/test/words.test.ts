import { readdirSync, readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { LOCALES } from '../src/locales.js';
import type { Comment, Item, StationState } from '../src/types';
import { answered, needsYou, nextStep, dates, fold, isQuiet, knownLang, since, stateWord, stamp, translator, shortRole } from '../src/words';

const en = translator('en'), ru = translator('ru');
const NOW = Date.parse('2026-12-22T18:00:00Z');
const before = (min: number) => new Date(NOW - min * 60000).toISOString();
const state = (part: Partial<StationState>): StationState => ({ effective_state: 'working', speech: '', is_active: true, is_quiet: false, session_count: 1, ended: null, last_heartbeat_at: before(2), state_updated_at: before(12), ...part });

describe('what a station says about itself', () => {
  it('tells how long the state has held', () => expect(since(en, state({}), NOW)).toBe('12 min'));
  it('counts parallel sessions', () => expect(since(ru, state({ session_count: 2 }), NOW)).toBe('12 мин, 2 сессии'));
  it('says who is waiting, also after the session has ended', () => {
    expect(since(en, state({ effective_state: 'waiting', state_updated_at: before(72) }), NOW)).toBe('waiting 1 h 12 min');
    expect(since(en, state({ effective_state: 'waiting', is_active: false, ended: 'closed', state_updated_at: before(72) }), NOW)).toBe('waiting 1 h 12 min, session closed');
    expect(since(en, state({ effective_state: 'waiting', is_active: false, ended: 'lost', state_updated_at: before(72) }), NOW)).toBe('waiting 1 h 12 min, signal lost');
  });
  it('admits silence instead of claiming work', () => {
    const silent = state({ is_quiet: true, last_heartbeat_at: before(47) });
    expect(since(en, silent, NOW)).toBe('no signal for 47 min');
    expect(isQuiet(silent)).toBe(true);
  });
  it('tells a closed session from a lost one and from one that never was', () => {
    const lost = state({ effective_state: 'offline', is_active: false, ended: 'lost', last_heartbeat_at: before(300) });
    expect(since(en, lost, NOW)).toBe('no signal for 5 h');
    expect(since(en, state({ effective_state: 'offline', is_active: false, last_heartbeat_at: null }), NOW)).toBe('');
  });
});

describe('who needs the operator', () => {
  const said = (author: 'agent' | 'user', min: number) => ({ author, created_at: before(min) }) as Comment;
  const board = (comments: Comment[], part: Partial<StationState> = {}, author: 'agent' | 'user' = 'agent', min = 90) => ({
    state: state({ effective_state: 'waiting', state_updated_at: before(60), ...part }), items: [{ author, created_at: before(min), comments } as Item],
  });
  it('is nobody who was answered on the board', () => {
    expect(needsYou(board([]))).toBe(true);
    expect(needsYou(board([said('user', 10)]))).toBe(false);
    expect(needsYou(board([], {}, 'user', 10))).toBe(false);
    expect(stateWord(ru, board([said('user', 10)]))).toBe('ТЫ ОТВЕТИЛ');
  });
  it('is still somebody whose question is newer than the answer, or whom only a colleague answered', () => {
    expect(needsYou(board([said('user', 70)]))).toBe(true);
    expect(needsYou(board([said('agent', 10)]))).toBe(true);
    expect(stateWord(ru, board([said('user', 70)]))).toBe('ЖДУ ТЕБЯ');
  });
  it('does not take a comment for a repair', () => expect(needsYou(board([said('user', 10)], { effective_state: 'error' }))).toBe(true));
  it('leaves a working advisor alone', () => {
    const s = board([said('user', 10)], { effective_state: 'working' });
    expect([needsYou(s), answered(s)]).toEqual([false, false]);
  });
  it('says the answer was not picked up, and still says the session has ended', () => {
    expect(since(en, state({ effective_state: 'waiting' }), NOW, true)).toBe('not picked up yet');
    expect(since(en, state({ effective_state: 'waiting', is_active: false, ended: 'closed' }), NOW, true)).toBe('not picked up yet, session closed');
  });
});

it('dates every note: created, changed, time left', () => {
  const item = { created_at: '2026-12-20T15:00:00Z', updated_at: '2026-12-22T15:00:00Z', expires_at: '2026-12-25T18:00:00Z' } as Item;
  expect(dates(en, item, NOW)).toBe('20 Dec, updated 22 Dec, 3 d left');
  expect(dates(en, { ...item, updated_at: item.created_at, expires_at: null }, NOW)).toBe('20 Dec, permanent');
  expect(dates(ru, item, NOW)).toBe('20 дек, изменено 22 дек, ещё 3 д');
  expect(dates(en, { ...item, created_at: '2025-12-20T15:00:00Z' }, NOW)).toBe('20 Dec 2025, updated 22 Dec, 3 d left');
});

it('folds a note to a heading and the rest', () => {
  const of = (title: string, body: string) => fold({ title, body, kind: 'sticky' } as Item);
  expect(of('Plan', 'Ship it')).toEqual({ title: 'Plan', text: 'Ship it' });
  expect(of('', 'Look here')).toEqual({ title: 'Look here', text: '' });
  expect(of('', 'Lists.\n\nA real case')).toEqual({ title: 'Lists.', text: 'A real case' });
  expect(of('', 'Make the start light. ' + 'word '.repeat(30))).toMatchObject({ title: 'Make the start light.' });
  const long = 'word '.repeat(40).trim(), cut = of('', long);
  expect(cut.title.length).toBeLessThanOrEqual(71);
  expect(cut.title.slice(0, -1) + ' ' + cut.text.slice(1)).toBe(long);
});
it('names the term of a folded note only when it is close', () => {
  const item = { updated_at: '2026-12-22T15:00:00Z', expires_at: '2026-12-23T08:00:00Z' } as Item;
  expect(stamp(en, item, NOW)).toBe('22 Dec, 14 h left');
  expect(stamp(en, { ...item, expires_at: '2027-01-05T15:00:00Z' }, NOW)).toBe('22 Dec');
});

describe('languages', () => {
  type Table = Record<string, string | Record<string, string>>;
  const tables = LOCALES as unknown as Record<string, Table>, base = tables.en;
  const holes = (v: Table[string]) => [...new Set((typeof v === 'object' ? Object.values(v).join(' ') : v).match(/\{\w+\}/g))].sort().join();
  for (const [id, table] of Object.entries(tables)) {
    it(id + ' has the same keys and placeholders as English', () => {
      expect(Object.keys(table).sort()).toEqual(Object.keys(base).sort());
      for (const key of Object.keys(base)) expect(key + holes(table[key])).toBe(key + holes(base[key]));
    });
    it(id + ' has every plural form its language needs', () => {
      const forms = new Intl.PluralRules(id).resolvedOptions().pluralCategories;
      for (const value of Object.values(table)) if (typeof value === 'object') expect(Object.keys(value).sort()).toEqual([...forms].sort());
    });
  }
  it('falls back to English for an unknown language', () => expect(knownLang('xx')).toBe('en'));

  const sources = readdirSync('src').filter((f) => f.endsWith('.tsx') || f === 'words.ts').map((f) => [f, readFileSync('src/' + f, 'utf8')]);
  it('uses only texts that exist', () => {
    for (const [name, code] of sources) for (const [, key] of code.matchAll(/\bt\('([^']+)'(?! \+)/g)) expect(base, name + ' ' + key).toHaveProperty([key]);
  });
  it('keeps interface texts out of the components', () => {
    for (const [name, code] of sources) {
      expect(code, name).not.toMatch(/[А-Яа-яЁё]/);
      const written = [...code.matchAll(/<\/?[a-z][a-z0-9]*(?: [^<>{}]*)?>\s*([A-Za-z][A-Za-z ,.]+)</g)].map((m) => m[1]).filter((s) => !s.startsWith('python3 '));
      expect(written, name).toEqual([]);
    }
  });
});

it('shows the name of a role, not its whole description', () => {
  expect(shortRole('Chief Experience Officer — the display contract for every human-facing surface')).toBe('Chief Experience Officer');
  expect(shortRole('COO of Conclave Self')).toBe('COO of Conclave Self');
  expect(shortRole('Full-stack engineer')).toBe('Full-stack engineer');
});

describe('the next step on the wall', () => {
  const list = (updated_at: string, author: string, ...lines: [string, boolean][]) =>
    ({ author, updated_at, checklist: lines.map(([text, done]) => ({ text, done })) }) as unknown as Parameters<typeof nextStep>[0][number];
  it('is the first open line of the checklist touched last', () => {
    expect(nextStep([list('2026-12-22', 'agent', ['Old', false]), list('2026-12-23', 'agent', ['Done', true], ['Ship', false], ['Rest', false])])).toBe('Ship');
  });
  it('skips finished lists and the notes of the operator', () => {
    expect(nextStep([list('2026-12-22', 'agent', ['Open', false]), list('2026-12-23', 'agent', ['Done', true]), list('2026-12-24', 'user', ['Mine', false])])).toBe('Open');
    expect(nextStep([])).toBe('');
  });
});
