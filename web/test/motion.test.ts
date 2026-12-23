import { readFileSync } from 'node:fs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { actorClass, changes, gestures, look } from '../src/motion';
import { PARTS, safeSvg } from '../src/sanitize';
import type { Item, Station } from '../src/types';

const at = '2026-12-23T10:00:00Z';
const person = (advisor: string, effective_state: string, more = {}) => ({ advisor, items: [], state: { effective_state, is_active: true, is_quiet: false, state_updated_at: at, ...more } }) as unknown as Station;
const items = (...ids: string[]) => ids.map((id) => ({ id }) as Item);

describe('the names of moving parts', () => {
  it('are the ones the engine checks, and each has a rule', () => {
    const python = readFileSync('../engine/scripts/enginelib/board/motion.py', 'utf8'), css = readFileSync('src/motion.css', 'utf8');
    const listed = [...python.slice(0, python.indexOf('MOTION_PARTS =')).matchAll(/"([a-z -]+)"/g)].flatMap((m) => m[1].split(' ')).filter(Boolean);
    expect([...PARTS].sort()).toEqual(listed.sort());
    for (const part of PARTS) expect(css).toMatch(new RegExp('\\[data-do=' + part + '\\][^{,]*\\{[^}]*animation:'));
  });
  it('are matched whole, and a drawing cannot claim one by an attribute', () => {
    const out = safeSvg('<svg viewBox="0 0 9 9"><g id="do-snipback-b"/><g id="do-snipper"/><g id="undo-wave"/><g id="thing-gull"/><g id="alert"/><g data-do="wave"/></svg>', 'p-');
    expect([...out.matchAll(/data-do="([^"]*)"/g)].map((m) => m[1])).toEqual(['snipback', 'alert']);
    expect(out).toContain('data-thing="gull"');
  });
});

describe('what a change moves', () => {
  it('moves nothing when nothing changed, and nobody who has only just appeared', () => {
    const before = look([person('kai', 'working')], items('a'));
    expect(changes(before, before)).toEqual({ hop: [], begin: [], calls: false, done: false, hung: [] });
    expect(changes(before, look([person('kai', 'working'), person('sage', 'waiting')], items('a')))).toMatchObject({ hop: [], calls: false });
  });
  it('tells a question, a start, an end and a new note apart', () => {
    const was = look([person('kai', 'working'), person('sage', 'idle'), person('helm', 'working')], items('a'));
    const now = look([person('kai', 'waiting'), person('sage', 'working'), person('helm', 'done')], items('a', 'b'));
    expect(changes(was, now)).toEqual({ hop: ['kai', 'sage', 'helm'], begin: ['sage'], calls: true, done: true, hung: ['b'] });
  });
  it('shows as alive only those who are at work or wait, and are heard from', () => {
    expect(actorClass(person('kai', 'working'))).toBe(' actor busy');
    expect(actorClass(person('kai', 'waiting'))).toBe(' actor waits');
    for (const s of [person('kai', 'idle'), person('kai', 'offline', { is_active: false }), person('kai', 'working', { is_quiet: true })]) expect(actorClass(s)).toBe(' actor');
  });
});

describe('gestures', () => {
  let stage: HTMLElement, quiet: boolean, player: ReturnType<typeof gestures>;
  const crew = (n: number, state = 'busy') => Array.from({ length: n }, () => '<div class="actor ' + state + '"><i data-do="nod"></i><i data-do="wave"></i></div>').join('');
  const set = (html: string) => { stage = document.createElement('div'); stage.innerHTML = html; player = gestures(stage, () => quiet); };
  /** Runs the clock and reports every gesture with the second it began. */
  const watch = (seconds: number) => {
    const seen: { at: number; name: string; who: Element }[] = [], on = new Set<Element>();
    let most = 0;
    for (let i = 0; i < seconds * 4; i++) {
      vi.advanceTimersByTime(250);
      const moving = [...stage.querySelectorAll('[class*=mv-]')];
      most = Math.max(most, moving.length);
      for (const el of moving) if (!on.has(el)) seen.push({ at: i / 4, name: el.className.match(/mv-(\w+)/)![1], who: el });
      on.clear(); moving.forEach((el) => on.add(el));
    }
    return { seen, most };
  };
  beforeEach(() => { vi.useFakeTimers(); quiet = false; });
  afterEach(() => { player.end(); vi.useRealTimers(); });

  it('play one at a time, and the big ones rarely, however many are at work', () => {
    set(crew(9));
    const { seen, most } = watch(300), big = seen.filter((g) => g.name === 'work');
    expect(most).toBe(1);
    expect(big.length).toBeGreaterThan(3);
    expect(Math.min(...big.slice(1).map((g, i) => g.at - big[i].at))).toBeGreaterThanOrEqual(20);
    expect(Math.min(...seen.slice(1).map((g, i) => g.at - seen[i].at))).toBeGreaterThanOrEqual(4);
  });
  it('do not play for those who only wait, nor in an empty hall', () => {
    set(crew(3, 'waits') + '<div class="backdrop"><g data-thing="gull"><i data-do="flap"></i></g></div>');
    expect(watch(400).seen).toEqual([]);
  });
  it('stop at once when the board goes still, and come back', () => {
    set(crew(4));
    while (!stage.querySelector('[class*=mv-]')) vi.advanceTimersByTime(250);
    quiet = true;
    vi.advanceTimersByTime(250);
    expect(stage.querySelector('[class*=mv-]')).toBeNull();
    expect(watch(120).seen).toEqual([]);
    quiet = false;
    expect(watch(120).seen.length).toBeGreaterThan(0);
  });
  it('show work soon after it begins', () => {
    set(crew(1));
    player.begin(stage.firstElementChild!);
    expect(watch(3).seen[0]).toMatchObject({ name: 'work' });
  });
});
