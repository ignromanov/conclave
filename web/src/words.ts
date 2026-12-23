import { DEFAULT_LANG, LOCALES } from './locales.js';
import type { BoardData, Item, Station, StationState } from './types';

type Text = string | Record<string, string>;
const TABLES = LOCALES as Record<string, Record<string, Text>>;
export type T = ((key: string, vars?: Record<string, string | number>) => string) & { lang: string };

export const LANGUAGES = Object.entries(TABLES).map(([id, table]) => ({ id, name: String(table.language) }));
export const knownLang = (id: string | null | undefined) => (id && Object.hasOwn(TABLES, id) ? id : DEFAULT_LANG);

export function translator(lang: string): T {
  const t = (key: string, vars: Record<string, string | number> = {}) => {
    let text: Text = TABLES[lang]?.[key] ?? TABLES[DEFAULT_LANG][key] ?? key;
    if (typeof text === 'object') text = text[new Intl.PluralRules(lang).select(Number(vars.n))] ?? text.other;
    return text.replace(/\{(\w+)\}/g, (whole, name) => String(vars[name] ?? whole));
  };
  return Object.assign(t, { lang });
}

const ASKING = ['waiting', 'objecting', 'stuck'];
/** The operator wrote on this board after the question was asked. An answer given in the chat is not visible here. */
export const answered = ({ state, items }: Pick<Station, 'state' | 'items'>) => {
  const asked = Date.parse(state.state_updated_at ?? '');
  return ASKING.includes(state.effective_state) && items.flatMap((it) => [it, ...it.comments]).some((x) => x.author === 'user' && Date.parse(x.created_at) > asked);
};
/** An error is not a question: writing on the board does not settle it. */
export const needsYou = (s: Pick<Station, 'state' | 'items'>) => s.state.effective_state === 'error' || (ASKING.includes(s.state.effective_state) && !answered(s));
export const stateWord = (t: T, s: Pick<Station, 'state' | 'items'>) => t(answered(s) ? 'answered' : 'state.' + s.state.effective_state);

/** What the advisor does next: the first open line of the checklist it touched last. */
export function nextStep(items: Item[]): string {
  const lists = items.filter((it) => it.author === 'agent' && it.checklist?.some((e) => !e.done));
  const last = lists.sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0];
  return last?.checklist!.find((e) => !e.done)!.text ?? '';
}

const minutes = (from: number, to: number) => Math.max(0, Math.round((to - from) / 60000));
export const ago = (iso: string, now: number) => minutes(Date.parse(iso), now);

export function span(t: T, min: number): string {
  const h = Math.floor(min / 60), m = min % 60;
  if (min < 1) return t('now');
  if (min < 60) return t('time.m', { m });
  if (min < 2880) return m && min < 600 ? t('time.hm', { h, m }) : t('time.h', { h });
  return t('time.d', { d: Math.floor(min / 1440) });
}
export const past = (t: T, iso: string, now: number) => (ago(iso, now) < 1 ? t('now') : t('ago', { time: span(t, ago(iso, now)) }));

/** The reader's own calendar day: "22 Dec", with the year only when it is not this one. */
export function day(t: T, iso: string, now: number): string {
  const d = new Date(iso), old = d.getFullYear() !== new Date(now).getFullYear();
  const parts = new Intl.DateTimeFormat(t.lang, { day: 'numeric', month: 'short', year: 'numeric' }).formatToParts(d);
  const part = (type: string) => parts.find((p) => p.type === type)!.value.replace('.', '');
  return [part('day'), part('month'), old && part('year')].filter(Boolean).join(' ');
}

/** How long the state has held, and whether anyone is still behind it. */
export function since(t: T, s: StationState, now: number, answer = false): string {
  if (s.effective_state === 'offline') return s.last_heartbeat_at ? t(s.ended === 'lost' ? 'since.quiet' : 'since.offline', { time: span(t, ago(s.last_heartbeat_at, now)) }) : '';
  if (s.is_active && s.is_quiet && s.last_heartbeat_at) return t('since.quiet', { time: span(t, ago(s.last_heartbeat_at, now)) });
  const held = s.state_updated_at ? span(t, ago(s.state_updated_at, now)) : '';
  const time = answer ? t('since.answered') : s.effective_state === 'waiting' && held ? t('since.waiting', { time: held }) : held;
  if (!s.is_active) return time ? t(s.ended === 'lost' ? 'since.lost' : 'since.closed', { time }) : '';
  return [time, s.session_count > 1 && t('sessions', { n: s.session_count })].filter(Boolean).join(', ');
}

/** What hangs on the board of a note: a heading and the text under it. One without a title is headed by its own first words. */
export function fold(it: Item): { title: string; text: string } {
  const body = it.body.trim();
  if (it.title || it.kind === 'sketch_svg') return { title: it.title, text: body };
  const line = body.split('\n')[0], first = line.length <= HEADING ? line : line.match(/^.{8,69}?[.!?](?=\s)/)?.[0];
  if (first !== undefined) return { title: first, text: body.slice(first.length).trim() };
  const cut = line.slice(0, HEADING).replace(/\s+\S*$/, '');
  return { title: cut + '…', text: '…' + body.slice(cut.length).trim() };
}
const HEADING = 70;
/** A role is often a whole job description; a caption needs only what comes before the explanation. */
export const shortRole = (role: string) => role.split(/\s[—–]\s|[:;]\s|\.\s/)[0];
export const isQuiet = (s: StationState) => s.effective_state !== 'offline' && (!s.is_active || s.is_quiet);

/** Created, changed, and how long it still hangs. */
export function dates(t: T, it: Item, now: number): string {
  const left = it.expires_at ? t('left', { time: span(t, Math.max(1, minutes(now, Date.parse(it.expires_at)))) }) : t('permanent');
  const born = day(t, it.created_at, now), changed = day(t, it.updated_at, now);
  return [t('created', { date: born }), changed !== born && t('updated', { date: changed }), left].filter(Boolean).join(', ');
}
/** The one date a folded card has room for, and the term when it is nearly over. */
export function stamp(t: T, it: Item, now: number): string {
  const left = it.expires_at ? minutes(now, Date.parse(it.expires_at)) : Infinity;
  return day(t, it.updated_at, now) + (left < 2880 ? ', ' + t('left', { time: span(t, Math.max(1, left)) }) : '');
}
export const boardDate = (t: T, b: BoardData, now: number) => (b.last_board_update_at ? t('board.updated', { date: day(t, b.last_board_update_at, now) }) : '');
