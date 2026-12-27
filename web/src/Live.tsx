import { useEffect, useRef, useState } from 'react';
import type { KeyboardEvent, PointerEvent } from 'react';
import { asProblem, call } from './api';
import { builtinName, inWords, unitWord } from './builtins';
import { onPushed, useWorld } from './room';
import type { Owner } from './room';
import type { Item, Level, LiveResult, LiveView, Problem } from './types';
import { past } from './words';
import type { T } from './words';

/** A data sticker's face: what the server last read, drawn as plain text. */

const ROWS = 3;
const MARKS = { warn: '⚠', bad: '✗' };
const REASONS = ['needs_grant', 'sandbox_missing', 'sandbox_version', 'sandbox_broken', 'secret_missing', 'bad_source', 'no_advisor', 'secret', 'cache'];
/** For these the server's words say what exactly is wrong, which the opened note has room for. */
const DETAILED = ['sandbox_broken', 'secret_missing', 'bad_source', 'secret', 'cache'];
/** Longer lists and tables get a filter. */
const FILTER_OVER = 5;
const WAIT_MS = 15000;

/** Past 9999 the digits no longer fit across a note, so the number is shortened; the title of the element keeps it whole. */
const figure = (t: T, value: number) => new Intl.NumberFormat(t.lang, Math.abs(value) < 10000 ? { maximumFractionDigits: 2 } : { notation: 'compact', maximumFractionDigits: 1 }).format(value);
const whole = (t: T, value: number) => new Intl.NumberFormat(t.lang, { maximumFractionDigits: 20 }).format(value);

/** How old the value is, and whether it has outlived two of its intervals. A view without an interval never does. */
export function ageWord(t: T, view: LiveView, now: number): { text: string; stale: boolean } {
  if (!view.as_of) return { text: '', stale: false };
  const ms = now - Date.parse(view.as_of);
  if (Number.isNaN(ms)) return { text: '', stale: false };
  const min = Math.max(0, Math.round(ms / 60000));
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

export function ProblemText({ problem }: { problem: Problem }) {
  const { t } = useWorld();
  return <p className="problem" role="alert">{t('problem.' + problem.code)} <small>{problem.detail}</small></p>;
}

/** A moment as the reader writes it; what is not a time stays as it came. */
export function moment(t: T, at: string): string {
  const ms = Date.parse(at);
  return Number.isNaN(ms) ? at : new Intl.DateTimeFormat(t.lang, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(ms);
}

/** The course of a number with its lowest, highest, first and last written out. The pointer or the
    arrow keys read one point; the table under it has them all. `timed` spaces points by their time. */
function History({ points, unit, from, timed }: { points: { at: string; value: number }[]; unit: string; from?: string; timed?: boolean }) {
  const { t } = useWorld(), [picked, setPicked] = useState<number | null>(null), [heard, setHeard] = useState('');
  const n = points.length, at = Math.min(picked ?? n - 1, n - 1);
  const values = points.map((p) => p.value), low = Math.min(...values), high = Math.max(...values);
  const times = points.map((p) => Date.parse(p.at)), start = times[0], length = times[n - 1] - start;
  // Unreadable times, or all at one moment: evenly spaced, in the order they came.
  const byTime = timed && length > 0 && times.every((ms) => ms >= start && ms - start <= length);
  const x = (i: number) => (n < 2 ? 50 : (byTime ? (times[i] - start) / length : i / (n - 1)) * 100);
  const y = (v: number) => (high > low ? 100 - ((v - low) / (high - low)) * 100 : 50);
  const said = (value: number) => (whole(t, value) + ' ' + unitWord(t, from, unit, value)).trim();
  // Two different ends must not be written alike.
  const end = figure(t, high) === figure(t, low) ? whole : figure;
  const label = (p: { at: string }) => (timed ? moment(t, p.at) : p.at);
  const point = (e: PointerEvent) => {
    const box = e.currentTarget.getBoundingClientRect(), share = ((e.clientX - box.left) / box.width) * 100;
    setHeard('');
    setPicked(points.reduce((best, _, i) => (Math.abs(x(i) - share) < Math.abs(x(best) - share) ? i : best), 0));
  };
  const key = (e: KeyboardEvent) => {
    const to = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: n - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    const next = Math.max(0, Math.min(n - 1, to));
    setPicked(next);
    setHeard(label(points[next]) + ': ' + said(values[next]));
  };
  return <div className="lf-chart">
    <div className="lf-scale" aria-hidden="true">{high > low ? <><span>{end(t, high)}</span><span>{end(t, low)}</span></> : <span className="mid">{figure(t, low)}</span>}</div>
    <div className="lf-plot" tabIndex={0} role="group" aria-label={t('live.chart', { n, low: said(low), high: said(high) })} onPointerMove={point} onPointerLeave={() => setPicked(null)} onKeyDown={key}>
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        <path d={points.map((p, i) => (i ? 'L' : 'M') + x(i).toFixed(2) + ' ' + y(p.value).toFixed(2)).join('')} />
      </svg>
      {picked !== null && <i className="lf-hair" style={{ left: x(at) + '%' }} />}
      <i className="lf-dot" style={{ left: x(at) + '%', top: y(values[at]) + '%' }} />
    </div>
    <div className="lf-ends"><span>{label(points[0])}</span>{n > 1 && <span>{label(points[n - 1])}</span>}</div>
    <p className="lf-read">{label(points[at])}: <b>{said(values[at])}</b></p>
    {/* The pointer moves too often to be read out, so only the keyboard speaks. */}
    <span className="lf-say" aria-live="polite">{heard}</span>
    <details><summary>{t('live.points', { n })}</summary>
      <table className="lf-table"><tbody>{points.map((p, i) => <tr key={i}><td>{label(p)}</td><td>{said(p.value)}</td></tr>)}</tbody></table>
    </details>
  </div>;
}

/** The value in its shape; `rows` is how many entries of a list or a table there is room for.
    `full` is the opened note: every figure whole and a series as a chart to read. */
export function LiveValue({ result, from, rows = ROWS, full }: { result: LiveResult; from?: string; rows?: number; full?: boolean }) {
  const { t } = useWorld();
  // A long figure is set smaller so that it is never the part that gets cut; a unit that does not fit beside it takes its own line.
  const hero = (text: string, unit: string, title?: string) => <p className={text.length > 7 ? 'lf-hero long' : 'lf-hero'} title={title}><b>{text}</b> <span>{unit}</span></p>;
  const number = full ? whole : figure;
  const word = (value: number, unit: string) => unitWord(t, from, unit, full || Math.abs(value) < 10000 ? value : 0);
  const big = (value: number, unit: string) => hero(number(t, value), word(value, unit), whole(t, value));
  const nothing = (key: string) => <p className="lf-none">{t(key)}</p>;
  const more = (n: number) => n > rows && <p className="lf-more">{t('live.more', { n: n - rows })}</p>;
  switch (result.show) {
    case 'number':
      return big(result.value, result.unit);
    case 'progress': {
      const share = result.total > 0 ? Math.max(0, Math.min(1, result.done / result.total)) : 0;
      return <>
        {hero(t('live.of', { done: number(t, result.done), total: number(t, result.total) }), word(result.done, result.unit))}
        <div className="lf-bar" aria-hidden="true"><i style={{ width: share * 100 + '%' }} /></div>
      </>;
    }
    case 'series': {
      const values = result.points.map((p) => p.value), last = values.at(-1);
      if (last === undefined) return nothing('live.nopoints');
      return <>
        {big(last, result.unit)}
        {full ? <History points={result.points} unit={result.unit} from={from} />
          : <Sparkline values={values} label={t('live.series', { n: values.length, value: (whole(t, last) + ' ' + unitWord(t, from, result.unit, last)).trim() })} />}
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
export function LiveFace({ view, from, onAsk }: { view: LiveView; from?: string; onAsk?(): void }) {
  const { t, now } = useWorld(), { status } = view, age = ageWord(t, view, now);
  const result = view.result && inWords(t, from, view.result);
  return <div className="lf">
    {result && <div className={status === 'failed' || status === 'blocked' ? 'lf-old' : undefined}>
      <LiveValue result={result} from={from} />
      {(result.note || result.level !== 'ok') && <p className="lf-note"><LevelMark level={result.level} />{result.note}</p>}
    </div>}
    {status === 'pending' && <p className="lf-none">{t('live.pending')}</p>}
    {(status === 'failed' || status === 'blocked') && <p className={'lf-state ' + status}><span aria-hidden="true">{status === 'failed' ? '✗' : '⊘'}</span> {reasonText(t, view)}</p>}
    {/* The note under it opens on a press and can be dragged; neither is meant here. */}
    {onAsk && status === 'blocked' && view.reason?.code === 'needs_grant' && <button className="btn lf-ask" type="button" onPointerDown={(e) => e.stopPropagation()} onClick={(e) => { e.stopPropagation(); onAsk(); }}>{t('access.review')}</button>}
    {age.text && <p className={age.stale ? 'lf-age stale' : 'lf-age'}>{age.stale && <span aria-hidden="true">◷ </span>}{age.text}</p>}
  </div>;
}

/** Asking for a run now. The wait ends with the pushed value of this item, a newer try found by
    a reload, a refusal, or after 15 seconds: the run may still be queued behind others. */
function useRefresh(owner: Owner, id: string, triedAt: string | null) {
  const [waiting, setWaiting] = useState(false), [problem, setProblem] = useState<Problem | null>(null), stop = useRef(() => {});
  const end = () => { stop.current(); setWaiting(false); };
  useEffect(() => () => stop.current(), []);
  useEffect(end, [triedAt]);
  const refresh = () => {
    setProblem(null); setWaiting(true);
    const board = owner.shared ? owner.pid : owner.key.slice(owner.pid.length + 1);
    const off = onPushed((e) => { if (e.project_id === owner.pid && e.board === board && e.item_id === id) end(); });
    const late = setTimeout(end, WAIT_MS);
    stop.current = () => { off(); clearTimeout(late); };
    call('POST', owner.path + '/items/' + id + '/refresh').catch((error) => { end(); setProblem(asProblem(error)); });
  };
  return { waiting, problem, refresh };
}

/** A data sticker taken off the board: what it measures now, its history, and how it is made. */
export function LiveOpen({ owner, item, view, onAsk }: { owner: Owner; item: Item; view: LiveView; onAsk?(): void }) {
  const { t, now } = useWorld(), { status } = view, age = ageWord(t, view, now), from = builtinName(item);
  const result = view.result && inWords(t, from, view.result);
  const [query, setQuery] = useState(''), [inHistory, setInHistory] = useState(false), { waiting, problem, refresh } = useRefresh(owner, item.id, view.tried_at);
  const lang = t.lang, wanted = query.toLocaleLowerCase(lang), has = (text: string) => text.toLocaleLowerCase(lang).includes(wanted);
  let shown = result, rows = 0, matched = 0;
  if (result?.show === 'list') {
    const items = result.items.filter((row) => has(row.text) || has(row.note));
    shown = { ...result, items }; rows = result.items.length; matched = items.length;
  } else if (result?.show === 'table') {
    const found = result.rows.filter((row) => row.some(has));
    shown = { ...result, rows: found }; rows = result.rows.length; matched = found.length;
  }
  const filtered = rows > FILTER_OVER && wanted !== '';
  if (!filtered) shown = result;
  const history = view.points.length >= 2 && result !== null && result.show !== 'series';
  const unit = result && 'unit' in result ? result.unit : '';
  const source = (item.source ?? {}) as { type?: unknown; name?: unknown; file?: unknown; needs?: unknown };
  // A script that asks for something can be given it, or have it taken back.
  const asks = source.type === 'script' && Object.values(source.needs ?? {}).some((v) => Array.isArray(v) && v.length > 0);
  const waits = view.reason?.code === 'needs_grant' && status === 'blocked';
  const name = [source.name, source.file].find((v): v is string => typeof v === 'string');
  const every = view.every_s === null ? '' : view.every_s % 3600 ? t('live.every.m', { n: view.every_s / 60 }) : t('live.every.h', { n: view.every_s / 3600 });
  const failed = status === 'failed' || status === 'blocked';
  return <div className="lf whole">
    {history && <div className="lf-tabs" role="group" aria-label={t('live.view')}>
      {[false, true].map((tab) => <button key={String(tab)} type="button" aria-pressed={inHistory === tab} onClick={() => setInHistory(tab)}>{t(tab ? 'live.history' : 'live.value')}</button>)}
    </div>}
    <div className={failed ? 'lf-old' : undefined}>
    {history && inHistory ? <History points={view.points} unit={unit} from={from} timed /> : <>
      {rows > FILTER_OVER && <div className="lf-filter">
        <input type="search" aria-label={t('live.filter')} placeholder={t('live.filter')} value={query} onChange={(e) => setQuery(e.target.value)} />
        <p className="lf-count" aria-live="polite">{filtered && t('live.matches', { n: matched, total: rows })}</p>
      </div>}
      {shown && !(filtered && !matched) && <LiveValue result={shown} from={from} rows={Infinity} full />}
    </>}
    {result && (result.note || result.level !== 'ok') && <p className="lf-note"><LevelMark level={result.level} />{result.note}</p>}
    </div>
    {status === 'pending' && <p className="lf-none">{t('live.pending')}</p>}
    {failed && !result && <p className="lf-none">{t('live.' + status)}</p>}
    {age.text && <p className={age.stale ? 'lf-age stale' : 'lf-age'}>{age.stale && <span aria-hidden="true">◷ </span>}{age.text}</p>}
    <dl className="lf-made">
      {name && <><dt>{t('live.source')}</dt><dd>{name}</dd></>}
      {every && <><dt>{t('live.interval')}</dt><dd>{every}</dd></>}
      {view.tried_at && !Number.isNaN(Date.parse(view.tried_at)) && <><dt>{t('live.ran')}</dt><dd title={moment(t, view.tried_at)}>{past(t, view.tried_at, now)}</dd></>}
      {failed && <><dt>{t('live.error')}</dt><dd className={'lf-state ' + status}><span aria-hidden="true">{status === 'failed' ? '✗' : '⊘'}</span> {reasonText(t, view)}
        {view.reason && DETAILED.includes(view.reason.code) && view.reason.detail && <small>{view.reason.detail}</small>}
        {view.reason?.install && <small>{t('live.install')} <code>{view.reason.install}</code></small>}</dd></>}
    </dl>
    {/* One button in both looks, so that the focus stays on it when the sticker starts to run. */}
    {onAsk && asks && view.reason?.code !== 'bad_source' && <button className={waits ? 'btn lf-ask' : 'plain lf-access'} type="button" onClick={onAsk}>{t(waits ? 'access.review' : 'access.its')}</button>}
    <button className="btn ghost lf-refresh" type="button" disabled={waiting} onClick={refresh}>{t(waiting ? 'live.refreshing' : 'live.refresh')}</button>
    {problem && <ProblemText problem={problem} />}
  </div>;
}
