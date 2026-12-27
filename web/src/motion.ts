import { useLayoutEffect, useRef } from 'react';
import type { RefObject } from 'react';
import type { Item, Station } from './types';
import { isQuiet } from './words';

// When a gesture happens. Layer 1 is endless and lives in motion.css; layers 2 and 3 are played one at a time for the whole board.
const HABITS = ['look', 'nod', 'twitch', 'sway', 'swing'];   // layer 2: one of them, picked at random
const WORK = ['wave', 'snip', 'scan', 'fall', 'rock', 'level', 'write', 'lean', 'strike', 'draw', 'flap'];   // layer 3: all the figure has, together
type Layer = 2 | 3;
type Span = [number, number];
const EVERY: Record<Layer, Span> = { 2: [12, 20], 3: [45, 75] };      // seconds between two gestures of one figure
const THINGS: Record<Layer, Span> = { 2: [60, 100], 3: [150, 240] };  // and of one thing in the backdrop: people come first
const LASTS: Record<string, number> = { look: 2.8, nod: 2.8, twitch: 1.2, sway: 2.6, swing: 2.4, work: 3.5 };   // as in motion.css
const GAP = 3;                                                        // seconds of rest on the board after any gesture
const RARE = 20;                                                      // and between two of layer 3, however many are at work
const AGAIN = 5;                                                      // a pose that names no such part is looked at again: the next one may

export function gestures(stage: Element, quiet: () => boolean) {
  const plan = new WeakMap<Element, Record<Layer, number>>();
  const person = (m: Element) => m.matches('.actor'), rnd = ([a, b]: Span) => (a + Math.random() * (b - a)) * 1000;
  const has = (m: Element, name: string) => !!m.querySelector(name === 'twitch' ? '[data-do^=twitch-]' : '[data-do=' + name + ']');
  let ends = 0, free = 0, rare = 0, off = () => {};
  const next = (m: Element, now: number) => {
    const known = plan.get(m) ?? (person(m) ? { 2: now + rnd([3, 10]), 3: now + rnd([6, 20]) } : { 2: now + rnd([10, 80]), 3: now + rnd([40, 200]) });
    plan.set(m, known);
    return known;
  };
  const play = (m: Element, layer: Layer, now: number) => {
    const names = layer === 2 ? HABITS.filter((n) => has(m, n)) : WORK.some((n) => has(m, n)) ? ['work'] : [];
    if (!names.length) { next(m, now)[layer] = now + AGAIN * 1000; return false; }
    off();
    const name = names[Math.floor(Math.random() * names.length)], timer = setTimeout(() => off(), LASTS[name] * 1000);
    off = () => { clearTimeout(timer); m.classList.remove('mv-' + name); off = () => {}; };
    m.classList.add('mv-' + name);
    next(m, now)[layer] = now + rnd((person(m) ? EVERY : THINGS)[layer]);
    ends = now + LASTS[name] * 1000;
    free = ends + GAP * 1000;
    if (layer === 3) rare = now + RARE * 1000;
    return true;
  };
  const clock = setInterval(() => {
    const now = performance.now(), people = [...stage.querySelectorAll('.actor.busy')];
    if (quiet() || document.hidden) return off();
    if (now < free) return;
    // A thing is due so rarely that it goes in turn with everybody else; an empty hall is still.
    const all = people.length ? [...people, ...stage.querySelectorAll('.backdrop [data-thing]')] : [];
    for (const layer of (now < rare ? [2] : [3, 2]) as Layer[]) {
      const due = all.filter((m) => next(m, now)[layer] <= now).sort((a, b) => next(a, now)[layer] - next(b, now)[layer]);
      if (due.some((m) => play(m, layer, now))) return;
    }
  }, 250);
  return {
    /** Work has just begun: show it as soon as the gesture on the board is over. */
    begin(m: Element) { const now = performance.now(); next(m, now)[3] = 0; rare = 0; free = Math.max(ends, now + 800); },
    end() { clearInterval(clock); off(); },
  };
}

const AT_WORK = ['reading', 'thinking', 'sketching', 'working'];
export const isBusy = (s: Station) => AT_WORK.includes(s.state.effective_state) && !isQuiet(s.state);
/** The poses of somebody who has stopped: the figure taps, and the alert sweeps once. */
const HALTED = ['waiting', 'objecting', 'stuck', 'error'];
const isHalted = (s: Station) => HALTED.includes(s.state.effective_state);
/** The classes motion.css knows a figure by. */
export const actorClass = (s: Station) => ' actor' + (isBusy(s) ? ' busy' : isHalted(s) && !isQuiet(s.state) ? ' waits' : '');

interface Seen { crew: Map<string, { state: string; busy: boolean; halted: boolean }>; items: Set<string> }
export interface Change { hop: string[]; begin: string[]; calls: boolean; done: boolean; hung: string[] }
export const look = (crew: Station[], items: Item[]): Seen => ({
  crew: new Map(crew.map((s) => [s.advisor, { state: s.state.effective_state, busy: isBusy(s), halted: isHalted(s) }])), items: new Set(items.map((it) => it.id)),
});
/** What has happened between two looks at one board. Somebody who was not there before has changed nothing. */
export function changes(was: Seen, now: Seen): Change {
  const known = [...now.crew].flatMap(([id, s]) => { const old = was.crew.get(id); return old ? [{ id, s, old }] : []; });
  return {
    hop: known.filter(({ s, old }) => s.state !== old.state).map(({ id }) => id),
    begin: known.filter(({ s, old }) => s.busy && !old.busy).map(({ id }) => id),
    calls: known.some(({ s, old }) => s.halted && !old.halted),
    done: known.some(({ s, old }) => s.state === 'done' && old.state !== 'done'),
    hung: [...now.items].filter((id) => !was.items.has(id)),
  };
}

/** A class for the length of one animation. By the clock, not by animationend: with reduced motion nothing ever ends. */
function once(el: Element | null | undefined, name: string, ms: number) {
  if (!el) return;
  el.classList.add(name);
  setTimeout(() => el.classList.remove(name), ms);
}

/** Moves an open board: gestures by the clock, everything else as an answer to a change. The first look moves nothing. */
export function useMotion(stage: RefObject<HTMLElement | null>, crew: Station[], items: Item[], live: boolean, still: boolean) {
  const seen = useRef<Seen | null>(null), player = useRef<ReturnType<typeof gestures> | null>(null), stopped = useRef(still);
  stopped.current = still;
  useLayoutEffect(() => {
    if (!live) return;
    player.current = gestures(stage.current!, () => stopped.current || matchMedia('(prefers-reduced-motion:reduce)').matches);
    return () => player.current?.end();
  }, [live]);
  useLayoutEffect(() => {
    const was = seen.current, now = look(crew, items), root = stage.current;
    seen.current = now;
    if (!live || still || !was || !root) return;
    const change = changes(was, now), actor = (id: string) => root.querySelector('[data-actor="' + CSS.escape(id) + '"]');
    const thing = (part: string) => root.querySelector('.backdrop [data-do=' + part + ']')?.closest('[data-thing]');
    // Long enough for the hop and, after it, the tapping foot.
    for (const id of change.hop) once(actor(id)?.querySelector('.fig'), 'changed', 2200);
    for (const id of change.begin) { const m = actor(id); if (m) player.current?.begin(m); }
    for (const id of change.hung) once(root.querySelector('[data-item="' + CSS.escape(id) + '"]'), 'new', 400);
    if (change.calls) once(root, 'calls', 1400);
    if (change.done) once(thing('smoke'), 'mv-smoke', 4400);
    if (change.hung.length) once(thing('cast'), 'mv-cast', 1200);
  });
}
