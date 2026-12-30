import { createContext, useContext } from 'react';
import { isQuiet } from './words';
import type { BoardData, BrokenStation, Item, LiveEvent, ProjectBoard, Room, Station, Team } from './types';
import type { T } from './words';

export type Dialog = { kind: 'item' | 'access'; key: string; id: string } | { kind: 'archive' | 'summary'; key: string }
  /** `at` is a place on the 1600 x 900 scene; without it the board finds a free one. */
  | { kind: 'new'; key: string; at?: { x: number; y: number }; from?: { x: number; y: number } };

/** A board somebody can write on: an advisor's, or the shared one of a project. */
export interface Owner { key: string; path: string; pid: string; shared: boolean; data: BoardData }

export interface World {
  t: T; now: number; room: Room; only: boolean; present: boolean;
  /** Nothing moves: the reader asked for it, or the room has lost the server and cannot claim anybody is at work. */
  still: boolean;
  open(dialog: Dialog): void; go(board: string): void;
  reload(): Promise<void>; complain(error: unknown): void;
}
const Context = createContext<World | null>(null);
export const WorldProvider = Context.Provider;
export const useWorld = () => useContext(Context)!;

export const stationKey = (s: { project_id: string; advisor: string }) => s.project_id + '/' + s.advisor;
export const isWhole = (s: Station | BrokenStation): s is Station => !s.error;
export const wholeBoard = (team: Team): ProjectBoard | null => (team.project_board && !team.project_board.error ? (team.project_board as ProjectBoard) : null);

export const stationOwner = (s: Station): Owner => ({ key: stationKey(s), path: '/api/projects/' + s.project_id + '/boards/' + s.advisor, pid: s.project_id, shared: false, data: s });
export const sharedOwner = (b: ProjectBoard): Owner => ({ key: b.project_id, path: '/api/projects/' + b.project_id + '/board', pid: b.project_id, shared: true, data: b });

export function findOwner(room: Room, key: string): Owner | null {
  const station = room.stations.filter(isWhole).find((s) => stationKey(s) === key);
  if (station) return stationOwner(station);
  const board = room.teams.map(wholeBoard).find((b) => b?.project_id === key);
  return board ? sharedOwner(board) : null;
}
export const stationsOf = (room: Room, pid: string, only = false) =>
  room.stations.filter(isWhole).filter((s) => s.project_id === pid && (!only || s.state.effective_state !== 'offline'));

/** Who wants to hear of each pushed value, beside the room itself: a sheet waiting for the one it asked for. */
const listeners = new Set<(event: LiveEvent) => void>();
export function onPushed(listener: (event: LiveEvent) => void): () => void {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}
export const announce = (event: LiveEvent) => listeners.forEach((listener) => listener(event));

/** The room with one data sticker's value replaced; the same room when it has no such sticker. */
export function patchLive(room: Room, { project_id, board, item_id, live }: LiveEvent): Room {
  const patch = <B extends BoardData>(data: B): B => (data.items.some((it) => it.id === item_id) ? { ...data, live: { ...data.live, [item_id]: live } } : data);
  let found = false;
  const put = <B extends BoardData>(data: B): B => {
    const next = patch(data);
    found ||= next !== data;
    return next;
  };
  const stations = room.stations.map((s) => (isWhole(s) && s.project_id === project_id && s.advisor === board ? put(s) : s));
  const teams = room.teams.map((team) => {
    const shared = board === project_id && team.project_id === project_id ? wholeBoard(team) : null;
    const next = shared && put(shared);
    return next && next !== shared ? { ...team, project_board: next } : team;
  });
  return found ? { ...room, stations, teams } : room;
}

export const shownItems = (data: BoardData, present: boolean) => data.items.filter((it) => !present || !it.hidden_from_peers);

export function nameOf({ room, t }: World, pid: string, by: string): string {
  return by === 'user' ? t('you') : room.stations.find((s) => s.project_id === pid && s.advisor === by)?.name ?? by;
}
export function inkOf({ room }: World, pid: string, by: string): string {
  return by === 'user' ? '#3b7fa0' : stationsOf(room, pid).find((s) => s.advisor === by)?.theme.accent ?? '#6c655c';
}
export const quietClass = (s: Station) => (isQuiet(s.state) ? ' quiet' : '');

/** Which answers were already read in this browser: note id to the id of its last comment. */
const SEEN = 'room-seen';
function seen(): Record<string, string> {
  try { return JSON.parse(localStorage.getItem(SEEN) ?? '{}'); } catch { return {}; }
}
export function hasNews(item: Item): boolean {
  const last = item.comments.at(-1);
  return !!last && last.by !== 'user' && seen()[item.id] !== last.id;
}
export function markRead(item: Item) {
  if (hasNews(item)) try { localStorage.setItem(SEEN, JSON.stringify({ ...seen(), [item.id]: item.comments.at(-1)!.id })); } catch { /* storage is off: it stays new */ }
}
