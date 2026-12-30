/** Finds free places for the operator's own notes that cover something, by what is really on the screen. */
interface Box { x: number; y: number; w: number; h: number }
export interface Patch extends Box { id: string }

// The gap leaves room for the slip under a card.
const GAP = 28, STEP = 20;
const cover = (a: Box, b: Box, gap = 0) =>
  Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) + gap) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) + gap);

/** Whether a note of the operator hides, or is hidden by, a real part of something else; a touching corner is no pile. */
export const piled = (own: Box[], fixed: Box[]) => own.some((a, i) =>
  [...fixed, ...own.slice(i + 1)].some((b) => cover(a, b) > 0.15 * Math.min(a.w * a.h, b.w * b.h)));

export function tidy(own: Patch[], fixed: Box[], floor: number, width = 1600): Patch[] {
  const busy = [...fixed], moved: Patch[] = [];
  for (const note of own) {
    let best = note, cost = busy.reduce((sum, b) => sum + cover(note, b), 0);
    if (cost > 0) {
      cost = Infinity;
      for (let y = STEP; y <= floor - note.h && cost > 0; y += STEP) for (let x = STEP; x <= width - note.w - STEP && cost > 0; x += STEP) {
        const here = { ...note, x, y }, c = busy.reduce((sum, b) => sum + cover(here, b, GAP), 0);
        if (c < cost) { cost = c; best = here; }
      }
      moved.push(best);
    }
    busy.push(best);
  }
  return moved;
}

/** Everything on the open board, in the units of the scene, turned cards measured as if they hung straight. */
export function measure(scene: HTMLElement): { own: Patch[]; fixed: Box[] } {
  const unit = scene.offsetWidth / 1600, own: Patch[] = [], fixed: Box[] = [];
  for (const el of scene.querySelectorAll<HTMLElement>('.at')) {
    const box = { x: Math.round(el.offsetLeft / unit), y: Math.round(el.offsetTop / unit), w: Math.round(el.offsetWidth / unit), h: Math.ceil(el.offsetHeight / unit) };
    if (el.dataset.move !== undefined) own.push({ ...box, id: el.dataset.item! }); else if (!el.classList.contains('empty')) fixed.push(box);
  }
  return { own, fixed };
}
