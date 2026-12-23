import { DEFAULT_LANG, LOCALES } from './locales.js';
import type { BoardData, Item, StationState } from './types';

type Text = string | Record<string, string>;
const TABLES = LOCALES as Record<string, Record<string, Text>>;
export type T = (key: string, vars?: Record<string, string | number>) => string;

export const LANGUAGES = Object.entries(TABLES).map(([id, table]) => ({ id, name: String(table.language) }));
export const knownLang = (id: string | null | undefined) => (id && Object.hasOwn(TABLES, id) ? id : DEFAULT_LANG);

export function translator(lang: string): T {
  return (key, vars = {}) => {
    let text: Text = TABLES[lang]?.[key] ?? TABLES[DEFAULT_LANG][key] ?? key;
    if (typeof text === 'object') text = text[new Intl.PluralRules(lang).select(Number(vars.n))] ?? text.other;
    return text.replace(/\{(\w+)\}/g, (whole, name) => String(vars[name] ?? whole));
  };
}

const NEEDS_YOU = ['error', 'waiting', 'objecting', 'stuck'];
export const needsYou = (s: StationState) => NEEDS_YOU.includes(s.effective_state);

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

/** The reader's own calendar day, always as YYYY-MM-DD. */
export function day(iso: string): string {
  const d = new Date(iso), two = (n: number) => String(n).padStart(2, '0');
  return d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate());
}

/** How long the state has held, and whether anyone is still behind it. */
export function since(t: T, s: StationState, now: number): string {
  if (s.effective_state === 'offline') return s.last_heartbeat_at ? t(s.ended === 'lost' ? 'since.quiet' : 'since.offline', { time: span(t, ago(s.last_heartbeat_at, now)) }) : '';
  if (s.is_active && s.is_quiet && s.last_heartbeat_at) return t('since.quiet', { time: span(t, ago(s.last_heartbeat_at, now)) });
  const held = s.state_updated_at ? span(t, ago(s.state_updated_at, now)) : '';
  const time = s.effective_state === 'waiting' && held ? t('since.waiting', { time: held }) : held;
  if (!s.is_active) return time ? t(s.ended === 'lost' ? 'since.lost' : 'since.closed', { time }) : '';
  return [time, s.session_count > 1 && t('sessions', { n: s.session_count })].filter(Boolean).join(', ');
}

/** The advisor's words; when there are none, its motto; when nobody is there, a plain fact. */
export function said(t: T, s: StationState, motto: string): string {
  if (s.speech) return s.speech;
  if (s.effective_state === 'offline') return t('session.' + (s.ended ?? 'none'));
  return motto;
}
/** A role is often a whole job description; a caption needs only what comes before the explanation. */
export const shortRole = (role: string) => role.split(/\s[—–]\s|[:;]\s|\.\s/)[0];
export const isQuiet = (s: StationState) => s.effective_state !== 'offline' && (!s.is_active || s.is_quiet);

/** Created, changed, and how long it still hangs. */
export function dates(t: T, it: Item, now: number): string {
  const left = it.expires_at ? t('left', { time: span(t, Math.max(1, minutes(now, Date.parse(it.expires_at)))) }) : t('permanent');
  const born = day(it.created_at), changed = day(it.updated_at);
  return [t('created', { date: born }), changed !== born && t('updated', { date: changed }), left].filter(Boolean).join(', ');
}
export const boardDate = (t: T, b: BoardData) => (b.last_board_update_at ? t('board.updated', { date: day(b.last_board_update_at) }) : '');
