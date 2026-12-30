import { moment } from './Live';
import { LOCALES } from './locales.js';
import type { Item, LiveResult } from './types';
import type { T } from './words';

/** The words the built-in sources write, said in the language of the page. The server keeps them
    in English. Only whole known phrases and patterns are changed: text a person or a tool wrote,
    and any word not listed here, is shown as it is. */

/** The built-in behind a sticker; nothing of a script's is translated. */
export function builtinName(item: Item): string | undefined {
  const source = item.source as { type?: unknown; name?: unknown } | null | undefined;
  return source?.type === 'builtin' && typeof source.name === 'string' ? source.name : undefined;
}

const TITLES = LOCALES.en as Record<string, unknown>;
/** The title of an item; the one a built-in came with is said in the reader's language, one an agent wrote stays. */
export function titleOf(t: T, item: Item): string {
  const key = 'b.title.' + builtinName(item);
  return Object.hasOwn(TITLES, key) && TITLES[key] === item.title ? t(key) : item.title;
}

const UNITS = ['open', 'tokens', 'sessions', 'resolved'];
/** `count` is the figure as written: a shortened one ("21K") takes the form of many. */
export const unitWord = (t: T, from: string | undefined, unit: string, count: number) =>
  from && UNITS.includes(unit) ? t('b.unit.' + unit, { n: count }) : unit;

type Say = (found: string[]) => string;
type Rule = [RegExp, Say];
/** The first rule that matches the whole text says it; no rule leaves it alone. */
const said = (text: string, rules: Rule[]) => {
  for (const [pattern, say] of rules) {
    const found = pattern.exec(text);
    if (found) return say(found.slice(1));
  }
  return text;
};
const phrase = (t: T, text: string, key: string): Rule => [new RegExp('^' + text + '$'), () => t(key)];
const counted = (t: T, pattern: RegExp, key: string): Rule => [pattern, ([n]) => t(key, { n: Number(n) })];

const REASONS: Record<string, string> = {
  "this sticker needs an advisor's board": 'advisor', 'no hot.md in this project': 'hot', 'no GitHub snapshot yet': 'snapshot',
  'no transcript on this machine': 'transcript', 'no session records yet': 'sessions', 'no handoffs or session records yet': 'handoffs',
  'no feedback index yet': 'feedback', 'no specs yet': 'specs', 'the code folder of this project is not known': 'coderoot',
  'no code checkout on this machine': 'checkout', 'no code repository declared in roster.yaml': 'repo',
};
const CI_STATES = ['success', 'failure', 'cancelled', 'skipped', 'timed_out', 'startup_failure', 'action_required', 'neutral', 'stale', 'in_progress', 'queued', 'waiting', 'pending', 'requested', 'unknown'];

export function inWords(t: T, from: string | undefined, result: LiveResult): LiveResult {
  if (!from) return result;
  if (result.show === 'absent') {
    const known = Object.hasOwn(REASONS, result.reason) ? REASONS[result.reason] : '';
    const reason = known ? t('b.why.' + known) : said(result.reason, [[/^no CI runs on (\S+)$/, ([branch]) => t('b.why.ci', { branch })]]);
    return { ...result, reason };
  }
  const notes: Record<string, Rule[]> = {
    hot: [[/^newest (\d{4}-\d\d-\d\dT[\d:]+Z)$/, ([at]) => t('b.hot.newest', { at: moment(t, at) })]],
    context: [counted(t, /^briefing (\d+) KB$/, 'b.context.briefing')],
    unfinished: [counted(t, /^(\d+) more not shown$/, 'b.more')],
  };
  // The queue's note is a list of counts, each a phrase of its own.
  const note = from === 'queue'
    ? result.note.split(', ').map((part) => said(part, [counted(t, /^(\d+) without a priority$/, 'b.queue.none'), phrase(t, 'snapshot truncated', 'b.queue.cut')])).join(', ')
    : said(result.note, notes[from] ?? []);
  if (result.show === 'table' && from === 'specs') {
    const cell = (text: string) => said(text, [phrase(t, 'no status', 'b.cell.none'), phrase(t, 'other', 'b.cell.other')]);
    return { ...result, note, columns: result.columns.map((c) => said(c, [phrase(t, 'status', 'b.col.status'), phrase(t, 'count', 'b.col.count')])), rows: result.rows.map(([first, ...rest]) => [cell(first), ...rest]) };
  }
  if (result.show !== 'list') return { ...result, note };
  const rows: Record<string, (row: { text: string; note: string }) => { text?: string; note?: string }> = {
    unfinished: (row) => ({ note: said(row.note, [counted(t, /^(\d+)d$/, 'b.days')]) }),
    audits: (row) => ({
      text: said(row.text, [counted(t, /^all (\d+) checks pass$/, 'b.audit.pass')]),
      note: said(row.note, [
        phrase(t, 'not measured', 'b.audit.unmeasured'), counted(t, /^not measured: timed out after (\d+) s$/, 'b.audit.timeout'),
        counted(t, /^(\d+) warnings?$/, 'b.audit.warnings'), counted(t, /^exit (-?\d+)$/, 'b.audit.exit'),
      ]),
    }),
    ci: (row) => ({ text: said(row.text, [[/^(.* #\d+): (\w+)$/, ([run, state]) => run + ': ' + (CI_STATES.includes(state) ? t('b.ci.' + state) : state)]]) }),
  };
  return { ...result, note, items: rows[from] ? result.items.map((row) => ({ ...row, ...rows[from](row) })) : result.items };
}
