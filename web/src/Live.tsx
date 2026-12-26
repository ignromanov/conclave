import { useWorld } from './room';
import type { Level, LiveResult, LiveView } from './types';
import type { T } from './words';

/** A data sticker's face: what the server last read, drawn as plain text. */

const ROWS = 3;
const MARKS = { warn: '⚠', bad: '✗' };
const REASONS = ['sandbox_missing', 'needs_grant', 'bad_source', 'secret', 'cache'];

/** Past 9999 the digits no longer fit across a note, so the number is shortened; the title of the element keeps it whole. */
const figure = (t: T, value: number) => new Intl.NumberFormat(t.lang, Math.abs(value) < 10000 ? { maximumFractionDigits: 2 } : { notation: 'compact', maximumFractionDigits: 1 }).format(value);
const whole = (t: T, value: number) => new Intl.NumberFormat(t.lang, { maximumFractionDigits: 20 }).format(value);

/** How old the value is, and whether it has outlived two of its intervals. A view without an interval never does. */
export function ageWord(t: T, view: LiveView, now: number): { text: string; stale: boolean } {
  if (!view.as_of) return { text: '', stale: false };
  const ms = now - Date.parse(view.as_of), min = Math.max(0, Math.round(ms / 60000));
  const stale = view.every_s !== null && ms > 2000 * view.every_s;
  const age = min < 1 ? t('now') : min < 60 ? t('live.age.m', { n: min }) : min < 2880 ? t('live.age.h', { n: Math.floor(min / 60) }) : t('live.age.d', { n: Math.floor(min / 1440) });
  return { text: stale ? age + ', ' + t('live.stale') : age, stale };
}

/** Why the last run gave nothing. A code this page does not know is shown with the server's own words. */
export function reasonText(t: T, view: LiveView): string {
  const { status, reason } = view;
  if (status !== 'failed' && status !== 'blocked') return '';
  if (reason && REASONS.includes(reason.code)) return t('live.reason.' + reason.code);
  const said = t('live.' + status), detail = reason?.detail;
  return detail ? said + ': ' + detail : said;
}

export function LevelMark({ level }: { level: Level }) {
  const { t } = useWorld();
  return level === 'ok' ? null : <span className={'lf-level ' + level}><span aria-hidden="true">{MARKS[level]}</span> {t('live.level.' + level)} </span>;
}

/** The last value large, its course under it. */
function Sparkline({ values, label }: { values: number[]; label: string }) {
  const low = Math.min(...values), span = Math.max(...values) - low;
  const x = (i: number) => (values.length > 1 ? 6 + (i * 242) / (values.length - 1) : 248);
  const y = (v: number) => (span ? 38 - ((v - low) / span) * 32 : 22);
  const line = values.map((v, i) => (i ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(v).toFixed(1)).join('');
  return <svg className="lf-spark" viewBox="0 0 254 44" role="img" aria-label={label}>
    <path d={line} />
    <circle cx={x(values.length - 1)} cy={y(values[values.length - 1])} r="5" />
  </svg>;
}

/** The value in its shape; `rows` is how many entries of a list or a table there is room for. */
export function LiveValue({ result, rows = ROWS }: { result: LiveResult; rows?: number }) {
  const { t } = useWorld();
  // A long figure is set smaller so that it is never the part that gets cut; a unit that does not fit beside it takes its own line.
  const hero = (text: string, unit: string, title?: string) => <p className={text.length > 7 ? 'lf-hero long' : 'lf-hero'} title={title}><b>{text}</b> <span>{unit}</span></p>;
  const big = (value: number, unit: string) => hero(figure(t, value), unit, whole(t, value));
  const nothing = (key: string) => <p className="lf-none">{t(key)}</p>;
  const more = (n: number) => n > rows && <p className="lf-more">{t('live.more', { n: n - rows })}</p>;
  switch (result.show) {
    case 'number':
      return big(result.value, result.unit);
    case 'progress': {
      const share = result.total > 0 ? Math.max(0, Math.min(1, result.done / result.total)) : 0;
      return <>
        {hero(t('live.of', { done: figure(t, result.done), total: figure(t, result.total) }), result.unit)}
        <div className="lf-bar" aria-hidden="true"><i style={{ width: share * 100 + '%' }} /></div>
      </>;
    }
    case 'series': {
      const values = result.points.map((p) => p.value), last = values.at(-1);
      if (last === undefined) return nothing('live.nopoints');
      return <>
        {big(last, result.unit)}
        <Sparkline values={values} label={t('live.series', { n: values.length, value: (whole(t, last) + ' ' + result.unit).trim() })} />
      </>;
    }
    case 'list':
      if (!result.items.length) return nothing('live.empty');
      return <>
        <ul className="lf-list">{result.items.slice(0, rows).map((row, i) => <li key={i}>
          <LevelMark level={row.level} /><span className="lf-text">{row.text}</span>{row.note && <span className="lf-side">{row.note}</span>}
        </li>)}</ul>
        {more(result.items.length)}
      </>;
    case 'table':
      return <>
        <table className="lf-table">
          <thead><tr>{result.columns.map((c, i) => <th key={i} scope="col">{c}</th>)}</tr></thead>
          <tbody>{result.rows.slice(0, rows).map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody>
        </table>
        {!result.rows.length && nothing('live.empty')}
        {more(result.rows.length)}
      </>;
    case 'absent':
      return <>{nothing('live.absent')}<p className="lf-why">{result.reason}</p></>;
    default: // a shape from a newer server: its note and age still show
      return null;
  }
}

/** A data sticker as it hangs: the value, one line of note, what went wrong, the age. */
export function LiveFace({ view }: { view: LiveView }) {
  const { t, now } = useWorld(), { result, status } = view, age = ageWord(t, view, now);
  return <div className="lf">
    {result && <LiveValue result={result} />}
    {result && (result.note || result.level !== 'ok') && <p className="lf-note"><LevelMark level={result.level} />{result.note}</p>}
    {status === 'pending' && <p className="lf-none">{t('live.pending')}</p>}
    {(status === 'failed' || status === 'blocked') && <p className={'lf-state ' + status}><span aria-hidden="true">{status === 'failed' ? '✗' : '⊘'}</span> {reasonText(t, view)}</p>}
    {age.text && <p className={age.stale ? 'lf-age stale' : 'lf-age'}>{age.stale && <span aria-hidden="true">◷ </span>}{age.text}</p>}
  </div>;
}
