import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { Personal } from '../src/Board';
import { WorldProvider } from '../src/room';
import type { World } from '../src/room';
import type { Item, Station } from '../src/types';
import { translator } from '../src/words';

const stamp = '2026-12-22T10:00:00Z';
const note = (part: Partial<Item>): Item => ({ id: 'a', scope: 'session', author: 'agent', by: 'kai-cto', kind: 'sticky', frame: 'paper', title: '', body: 'text', checklist: null, color: 'butter', hidden_from_peers: false, comments: [], reactions: [], created_at: stamp, updated_at: stamp, expires_at: null, ...part });
const spot = { x: 500, y: 300, w: 290, h: 180, rotation: 0, z: 1 };
const station = (part: Partial<Station>): Station => ({
  project_id: 'p', advisor: 'kai-cto', name: 'Kai', role: 'CTO', positions: { a: spot, b: spot }, items: [], damaged: null, counts: { expired_unread: 0 }, last_board_update_at: null, error: null,
  theme: { surface: 'cork', tint: '', frame: 'walnut', fastener: 'pin', lettering: 'serif', accent: '#2f5d8c', motto: '', backdrop_svg: '', figure: { x: 40, y: 262, w: 400 }, speech: { x: 470, y: 78, w: 640 } },
  state: { effective_state: 'working', speech: 'Busy.', is_active: true, is_quiet: false, session_count: 1, ended: null, last_heartbeat_at: stamp, state_updated_at: stamp },
  avatar: { format: 'modular_svg', poses: null, recipe: null, custom_layers: [] }, avatar_error: null, ...part,
});
const show = (s: Station, world: Partial<World> = {}) => renderToStaticMarkup(
  <WorldProvider value={{ t: translator('en'), now: Date.parse(stamp), room: { state_colors: {}, teams: [], stations: [s] }, only: false, present: false, still: false, open() {}, go() {}, reload: async () => {}, complain() {}, ...world }}><Personal station={s} live /></WorldProvider>);

describe('an advisor board', () => {
  it('gives a handle only to the notes of the operator', () => {
    const html = show(station({ items: [note({ id: 'a' }), note({ id: 'b', author: 'user', by: 'user' })] }));
    expect(html).toMatch(/data-item="b" data-move=""/);
    expect(html).not.toMatch(/data-item="a" data-move/);
  });
  it('folds a checklist to its text, the next open lines and the count', () => {
    const rows = [['Past', true], ['First', false], ['Second', false], ['Third', false]] as const;
    const html = show(station({ items: [note({ kind: 'checklist', title: 'Now', body: 'On schedule', checklist: rows.map(([text, done]) => ({ text, done })) })] }));
    for (const text of ['On schedule', 'First', 'Second', '1 of 4 done']) expect(html).toContain(text);
    for (const text of ['Past', 'Third']) expect(html).not.toContain(text);
  });
  it('keeps comments folded: the board has their number, not their text', () => {
    const said = { id: 'c', author: 'agent' as const, by: 'kai-cto', body: 'A long answer', created_at: stamp };
    const html = show(station({ items: [note({ comments: [said], reactions: [{ emoji: '👍', author: 'user', by: 'user', created_at: stamp }] })] }));
    expect(html).not.toContain('A long answer');
    expect(html).toMatch(/slip new.*1 comment.*there is a new one/);
    expect(html).toContain('👍');
    expect(show(station({ items: [note({ comments: [{ ...said, author: 'user', by: 'user' }] })] }))).not.toContain('slip new');
  });
  it('hides speech and private notes in presentation mode', () => {
    const s = station({ items: [note({ body: 'secret', hidden_from_peers: true }), note({ id: 'b', body: 'public' })] });
    expect(show(s)).toContain('secret');
    const html = show(s, { present: true });
    expect(html).not.toContain('secret');
    expect(html).not.toContain('Busy.');
    expect(html).toContain('public');
  });
  it('says that a damaged board is damaged, not empty', () => {
    const html = show(station({ damaged: { code: 'board_damaged', detail: 'line 3' } }));
    expect(html).toContain('cannot be read');
    expect(html).not.toContain('The board is empty');
  });
  it('escapes text', () => expect(show(station({ items: [note({ body: '<img src=x>' })] }))).toContain('&lt;img'));
});
