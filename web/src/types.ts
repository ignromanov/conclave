// What GET /api/room answers with. Written by engine/room_server/server.py.
export interface Problem { code: string; detail: string }
export interface Rect { x: number; y: number; w: number; h: number; rotation: number; z: number }
export interface Placement { x: number; y: number; w: number }
export interface Theme {
  surface: string; tint: string; frame: string; fastener: string; lettering: string; accent: string;
  motto: string; backdrop_svg: string; figure: Placement; speech: Placement;
}
export interface Comment { id: string; author: 'agent' | 'user'; by: string; body: string; created_at: string; edited_at?: string | null; /** The value a data sticker showed when this was written. */ about?: string }
export interface Reaction { emoji: string; author: 'agent' | 'user'; by: string; created_at: string }
export interface Item {
  id: string; scope: 'permanent' | 'session'; author: 'agent' | 'user'; by: string;
  kind: 'sticky' | 'card' | 'checklist' | 'sketch_svg'; frame: 'paper' | 'sticker';
  title: string; body: string; checklist: { text: string; done: boolean }[] | null; color: string;
  hidden_from_peers: boolean; comments: Comment[]; /** Absent when the server process is older than this page. */ reactions?: Reaction[]; created_at: string; updated_at: string; expires_at: string | null;
  /** As the file has it, unchecked: what it is worth is in `BoardData.live`. */ source?: unknown;
}
// A data sticker's value, as `live_view` in engine/room_server/refresher.py sends it; the shapes are those of enginelib/board/live.py.
export type Level = 'ok' | 'warn' | 'bad';
export type LiveResult = { note: string; level: Level; as_of: string | null } & (
  | { show: 'number'; value: number; unit: string; was: number | null }
  | { show: 'list'; items: { text: string; note: string; level: Level }[] }
  | { show: 'table'; columns: string[]; rows: string[][] }
  | { show: 'series'; points: { at: string; value: number }[]; unit: string }
  | { show: 'progress'; done: number; total: number; unit: string }
  | { show: 'absent'; reason: string }
);
export interface LiveView {
  status: 'ok' | 'failed' | 'blocked' | 'pending';
  /** The last good result, kept through failures. */ result: LiveResult | null;
  as_of: string | null; tried_at: string | null; every_s: number | null; reason: { code: string; detail: string; /** The command that installs the sandbox. */ install?: string } | null;
  /** The history of a number. */ points: { at: string; value: number }[];
}
/** The `data_updated` event. `board` is an advisor's id, or the project id for the shared board. */
export interface LiveEvent { project_id: string; board: string; item_id: string; live: LiveView }
export interface BoardData {
  /** Absent when the server process is older than this page. */ live?: Record<string, LiveView>;
  theme: Theme; items: Item[]; positions: Record<string, Rect>; damaged: Problem | null;
  counts: { expired_unread: number }; last_board_update_at: string | null; error: null;
}
export interface StationState {
  effective_state: string; speech: string; is_active: boolean; is_quiet: boolean; ended: 'closed' | 'lost' | null;
  session_count: number; last_heartbeat_at: string | null; state_updated_at: string | null;
}
export interface Avatar {
  format: string; poses: Record<string, string> | null; recipe: Record<string, string> | null;
  custom_layers: { layer: string; mode: string; states: string[]; svg: string }[];
}
interface Who { project_id: string; advisor: string; name: string }
export type Station = Who & BoardData & { role: string; state: StationState; avatar: Avatar; avatar_error: Problem | null };
export type BrokenStation = Who & { error: Problem };
export type ProjectBoard = BoardData & { project_id: string; summary: { body: string; by: string; updated_at: string | null } };
export interface Team {
  project_id: string; name: string; data_root: string; available: boolean;
  project_board: ProjectBoard | { project_id: string; error: Problem } | null;
}
export interface Room { state_colors: Record<string, string>; teams: Team[]; stations: (Station | BrokenStation)[] }
export interface ArchiveEvent { event: string; ts: string; item_id: string | null; snapshot: Item | null }
