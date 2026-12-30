import { Fragment, useEffect, useRef, useState } from 'react';
import { asProblem, call } from './api';
import { Sheet } from './Dialogs';
import { ProblemText } from './Live';
import { nameOf, useWorld } from './room';
import type { Owner } from './room';
import type { Item, Problem } from './types';

/** The dialog in which a script is read and its access given or withdrawn (spec 126, 5.4). It shows
    what the server has just read, and sends back only the hash and the needs of what is on screen. */

export interface Needs { network: string[]; secrets: string[]; read: string[] }
// What GET …/items/<id>/source answers for a script; see engine/live/access.py.
export interface ScriptInfo {
  file: string; advisor: string; text: string; sha256: string; needs: Needs; reads: { said: string; leads: string }[];
  granted: boolean; had_grant: boolean;
  /** What `changed` and `before` are told against: what was on screen, or the last grant. */
  compared: 'shown' | 'grant' | null; changed: string | null; before: Needs | null;
}
// The answer for a script that was allowed and can no longer be shown: only the grant can be dealt with.
interface Unshown { file: string; had_grant: true; unshown: Problem }

// What draws is named, and the rest is marked: unmarked are printable ASCII, tab, line feed, and letters, marks,
// numbers, punctuation and symbols that are not default-ignorable. So a private-use or unassigned character, a format
// character and every other space get a mark. Five more are of those kinds and draw nothing: U+2800 and U+1D159
// (symbols), U+16FE4 (a mark), U+13441 and U+13442 (letters).
const HIDDEN = /((?![\n\t -~]|(?![\p{Default_Ignorable_Code_Point}\u2800\u{1D159}\u{16FE4}\u{13441}\u{13442}])[\p{L}\p{M}\p{N}\p{P}\p{S}]).)/su;

/** Untrusted text, with every character that would not be seen written out as its code. */
function Marked({ text }: { text: string }) {
  return <>{text.split(HIDDEN).map((part, i) => (i % 2 ? <mark key={i}>{'U+' + part.codePointAt(0)!.toString(16).toUpperCase().padStart(4, '0')}</mark> : part))}</>;
}

// Where a line ends on screen: at every end an interpreter may see, so that nothing after one hides in it.
const ENDS = /(?<=\n|\u2028|\u2029|\r(?!\n))/;
// The ends that a browser would not break at by itself, after the mark.
const UNDRAWN = /[\r\u2028\u2029]$/;
const linesOf = (text: string) => (text ? text.split(ENDS) : []);
/** CR LF throughout, which is said once instead of marked on every line. */
const crlfText = (text: string) => text.includes('\r\n') && !/(^|[^\r])\n/.test(text);
// The same for a diff: every line with something on it ends in CR, on both sides.
const crlfDiff = (lines: string[]) => {
  const full = lines.filter((line) => line.length > 1 && !line.startsWith('@@'));
  return full.length > 0 && full.every((line) => line.endsWith('\r'));
};

/** The whole script, numbered beside its text; long lines are folded, a long file scrolls. */
function Source({ text, label }: { text: string; label: string }) {
  return <pre className="code source" tabIndex={0} role="region" aria-label={label}>
    {linesOf(text).map((line, i) => <span key={i} className="line" data-n={i + 1}><Marked text={line} />{UNDRAWN.test(line) && '\n'}</span>)}
  </pre>;
}

function Diff({ lines, label }: { lines: string[]; label: string }) {
  return <pre className="code diff" tabIndex={0} role="region" aria-label={label}>
    {lines.map((line, i) => <span key={i} className={'line' + (line.startsWith('+') ? ' add' : line.startsWith('-') ? ' del' : '')}>
      {linesOf(line).map((part, k, parts) => <Fragment key={k}><Marked text={part} />{k < parts.length - 1 && '\n'}</Fragment>)}
      {i < lines.length - 1 && '\n'}
    </span>)}
  </pre>;
}

export function AccessSheet({ owner, item, onClose }: { owner: Owner; item: Item; onClose(done: boolean): void }) {
  const world = useWorld(), { t, reload } = world, path = owner.path + '/items/' + item.id;
  const [answer, setAnswer] = useState<ScriptInfo | Unshown | null>(null), [problem, setProblem] = useState<Problem | null>(null);
  const [again, setAgain] = useState<'POST' | 'DELETE' | null>(null), [busy, setBusy] = useState(false), working = useRef(false), done = useRef(false);
  const info = answer && !('unshown' in answer) ? answer : null, gone = answer && 'unshown' in answer ? answer : null;
  const load = (since?: string) => call<ScriptInfo | Unshown>('GET', path + '/source' + (since ? '?since=' + since : ''))
    .then((found) => { setAnswer(found); }, (error) => { setAnswer(null); setProblem(asProblem(error)); });
  useEffect(() => { load(); }, []);

  const send = async (method: 'POST' | 'DELETE', close: () => void) => {
    // The state alone would let a second click through before the button is drawn disabled.
    if (working.current || !answer) return;
    working.current = true; setBusy(true); setProblem(null);
    try {
      // Both name what was on screen: the server refuses either when the sticker is something else by now.
      await call(method, path + '/grant', method === 'POST' && info ? { sha256: info.sha256, needs: info.needs } : { file: answer.file });
      done.current = true;
      await reload();
      close();
    } catch (error) {
      const refused = asProblem(error);
      if (refused.code === 'source_changed') { await load(info?.sha256); setAgain(method); } else setProblem(refused);
    }
    working.current = false; setBusy(false);
  };

  const fresh = (kind: keyof Needs, value: string) => info?.before && !info.before[kind].includes(value) && <b className="new">{t('access.new')}</b>;
  const dropped = info?.before ? (['network', 'secrets', 'read'] as const).flatMap((kind) => info.before![kind].filter((value) => !info.needs[kind].includes(value))) : [];
  const listed = (kind: 'network' | 'secrets') => (info!.needs[kind].length
    ? <ul>{info!.needs[kind].map((value) => <li key={value}><code><Marked text={value} /></code> {fresh(kind, value)}</li>)}</ul>
    : <p className="dim">{t('access.' + kind + '.none')}</p>);
  const crlf = !!info && crlfText(info.text), text = info ? (crlf ? info.text.replace(/\r\n/g, '\n') : info.text) : '';
  let diff = info?.compared && info.changed ? info.changed.replace(/^--- before\n\+\+\+ now\n/, '').split('\n') : [];
  if (crlfDiff(diff)) diff = diff.map((line) => line.replace(/\r$/, ''));
  const hanger = info?.advisor ?? item.by, file = answer?.file;
  const who = hanger ? t('access.who', { name: nameOf(world, owner.pid, hanger) }) : '';
  // One note, above the first block that holds any: the head, the lists, the diff or the source.
  const holds = (parts: string[]) => parts.some((part) => HIDDEN.test(part));
  const inHead = !!answer && holds([who, item.title ?? '', answer.file]);
  const inLists = !!info && holds([...info.needs.network, ...info.needs.secrets, ...info.needs.read, ...info.reads.map((r) => r.leads), ...dropped]);
  const inDiff = holds(diff), inText = holds([text]);
  const at = inHead ? 'head' : inLists ? 'lists' : inDiff ? 'diff' : inText ? 'source' : null;
  const note = <p className="warn"><span aria-hidden="true">⚠ </span>{t('access.hidden')}</p>;
  return <Sheet label={t('access.title')} tone="access" onClose={() => onClose(done.current)}>{(close) => <div className="paper">
    <h2>{t('access.title')}</h2>
    {answer && <>
      {at === 'head' && note}
      {who && <p><Marked text={who} /></p>}
      {/* The title is the agent's to choose: it stands apart, so that it cannot pass for the file. */}
      <dl>
        <dt>{t('access.sticker')}</dt><dd><q><Marked text={item.title || t('note')} /></q></dd>
        <dt>{t('access.file')}</dt><dd className="file"><code><Marked text={file!} /></code></dd>
      </dl>
    </>}
    {info && <p className="state">{t(info.granted ? 'access.granted' : info.had_grant ? 'access.stale' : 'access.first')}</p>}
    {gone && <>
      <p className="state">{t('access.kept')}</p>
      <p className="warn" role="alert">{t('access.unshown.' + gone.unshown.code)} <small><Marked text={gone.unshown.detail} /></small></p>
    </>}
    {again && <p className="warn" role="alert">{t(again === 'POST' ? 'access.again' : 'access.again.withdraw')}</p>}
    {!answer && !problem && <p className="dim">{t('access.loading')}</p>}
    {info && <>
      {at === 'lists' && note}
      <h3>{t('access.network')}</h3>
      {listed('network')}
      <h3>{t('access.secrets')}</h3>
      {listed('secrets')}
      {info.needs.secrets.length > 0 && <p className="dim">{t('access.secrets.how')}</p>}
      <h3>{t('access.read')}</h3>
      {info.reads.length ? <ul>{info.reads.map((r) => <li key={r.said}><code><Marked text={r.said} /></code> {fresh('read', r.said)}
        {r.leads !== r.said && <span className="leads">{t('access.leads')} <code><Marked text={r.leads} /></code></span>}</li>)}</ul>
        : <p className="dim">{t('access.read.none')}</p>}
      <p className="dim">{t('access.limits')}</p>
      {dropped.length > 0 && <p><Marked text={t('access.dropped', { list: dropped.join(', ') })} /></p>}
      {info.needs.network.length > 0 && <p className="warn"><span aria-hidden="true">⚠ </span><Marked text={t('access.warning', { hosts: info.needs.network.join(', ') })} /></p>}
      {at === 'diff' && note}
      {diff.length > 0 && <><h3>{t('access.changed.' + info.compared)}</h3><Diff lines={diff} label={t('access.changed.' + info.compared)} /></>}
      {!info.granted && info.compared && !info.changed && <p>{t('access.same')}</p>}
      <h3>{t('access.source')}</h3>
      {at === 'source' && note}
      <p className="dim">{t('access.lines', { n: linesOf(text).length })}{crlf && ' · ' + t('access.crlf')}</p>
      <Source text={text} label={t('access.source')} />
    </>}
    {problem && <ProblemText problem={problem} />}
    {answer && <div className="row">
      {info && !info.granted && <button className="btn" type="button" disabled={busy} onClick={() => send('POST', close)}>{t('access.allow')}</button>}
      {answer.had_grant && <button className="btn ghost" type="button" disabled={busy} onClick={() => send('DELETE', close)}>{t('access.withdraw')}</button>}
      {!info?.granted && <button className="plain" type="button" onClick={close}>{t('access.later')}</button>}
    </div>}
  </div>}</Sheet>;
}
