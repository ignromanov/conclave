import { expect, it } from 'vitest';
import { piled, tidy } from '../src/tidy';

const note = (id: string, x: number, y: number) => ({ id, x, y, w: 290, h: 180 });
const card = { x: 400, y: 100, w: 300, h: 200 };

it('moves only the notes that cover something, to a free place inside the board', () => {
  const moved = tidy([note('clear', 900, 500), note('over', 420, 120), note('under', 430, 130)], [card], 900);
  expect(moved.map((m) => m.id)).toEqual(['over', 'under']);
  const all = [card, note('clear', 900, 500), ...moved];
  for (const [i, a] of all.entries()) for (const b of all.slice(i + 1))
    expect(a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y).toBe(true);
  for (const m of moved) { expect(m.x + m.w).toBeLessThanOrEqual(1600); expect(m.y + m.h).toBeLessThanOrEqual(900); }
});
it('leaves a tidy board alone', () => expect(tidy([note('a', 20, 20)], [card], 600)).toEqual([]));
it('calls it a pile only when a real part of something is hidden', () => {
  expect(piled([note('over', 420, 120)], [card])).toBe(true);
  expect(piled([note('a', 20, 20), note('b', 60, 60)], [])).toBe(true);
  expect(piled([note('corner', 690, 290)], [card])).toBe(false);
  expect(piled([note('clear', 900, 500)], [card])).toBe(false);
});
