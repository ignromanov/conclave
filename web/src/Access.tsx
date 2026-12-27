import { useEffect, useRef, useState } from 'react';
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

// Controls, format characters (zero-width and direction marks among them), line separators and whatever else draws as nothing.
const HIDDEN = /((?![\n\t])[\p{Cc}\p{Cf}\p{Zl}\p{Zp}\p{Default_Ignorable_Code_Point}])/u;

/** Untrusted text, with every character that would not be seen written out as its code. */
function Marked({ text }: { text: string }) {
  return <>{text.split(HIDDEN).map((part, i) => (i % 2 ? <mark key={i}>{'U+' + part.codePointAt(0)!.toString(16).toUpperCase().padStart(4, '0')}</mark> : part))}</>;
}

/** A script or its diff, whole: long lines are folded, a long file scrolls. */
function Code({ text, label, diff }: { text: string; label: string; diff?: boolean }) {
  const lines = diff ? text.split('\n') : [];
  return <pre className="code" tabIndex={0} role="region" aria-label={label}>
    {diff ? lines.map((line, i) => <span key={i} className={line.startsWith('+') ? 'add' : line.startsWith('-') ? 'del' : undefined}><Marked text={i < lines.length - 1 ? line + '\n' : line} /></span>) : <Marked text={text} />}
  </pre>;
}

export function AccessSheet({ owner, item, onClose }: { owner: Owner; item: Item; onClose(done: boolean): void }) {
  const world = useWorld(), { t, reload } = world, path = owner.path + '/items/' + item.id;
  const [info, setInfo] = useState<ScriptInfo | null>(null), [problem, setProblem] = useState<Problem | null>(null);
  const [again, setAgain] = useState(false), [busy, setBusy] = useState(false), working = useRef(false), done = useRef(false);
  const load = (since?: string) => call<ScriptInfo>('GET', path + '/source' + (since ? '?since=' + since : ''))
    .then((found) => { setInfo(found); }, (error) => { setInfo(null); setProblem(asProblem(error)); });
  useEffect(() => { load(); }, []);

  const send = async (method: 'POST' | 'DELETE', close: () => void) => {
    // The state alone would let a second click through before the button is drawn disabled.
    if (working.current || !info) return;
    working.current = true; setBusy(true); setProblem(null);
    try {
      await call(method, path + '/grant', method === 'POST' ? { sha256: info.sha256, needs: info.needs } : undefined);
      done.current = true;
      await reload();
      close();
    } catch (error) {
      const refused = asProblem(error);
      if (refused.code === 'source_changed') { await load(info.sha256); setAgain(true); } else setProblem(refused);
    }
    working.current = false; setBusy(false);
  };

  const fresh = (kind: keyof Needs, value: string) => info?.before && !info.before[kind].includes(value) && <b className="new">{t('access.new')}</b>;
  const dropped = info?.before ? (['network', 'secrets', 'read'] as const).flatMap((kind) => info.before![kind].filter((value) => !info.needs[kind].includes(value))) : [];
  const listed = (kind: 'network' | 'secrets') => (info!.needs[kind].length
    ? <ul>{info!.needs[kind].map((value) => <li key={value}><code><Marked text={value} /></code> {fresh(kind, value)}</li>)}</ul>
    : <p className="dim">{t('access.' + kind + '.none')}</p>);
  const hidden = !!info && [info.text, ...info.needs.read, ...info.reads.map((r) => r.leads)].some((text) => HIDDEN.test(text));

  return <Sheet label={t('access.title')} tone="access" onClose={() => onClose(done.current)}>{(close) => <div className="paper">
    <h2>{t('access.title')}</h2>
    {info && <p><Marked text={t('access.who', { name: nameOf(world, owner.pid, info.advisor), title: item.title || t('note'), file: info.file })} /></p>}
    {info && <p className="state">{t(info.granted ? 'access.granted' : info.had_grant ? 'access.stale' : 'access.first')}</p>}
    {again && <p className="warn" role="alert">{t('access.again')}</p>}
    {!info && !problem && <p className="dim">{t('access.loading')}</p>}
    {info && <>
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
      {info.needs.network.length > 0 && <p className="warn"><span aria-hidden="true">⚠ </span>{t('access.warning', { hosts: info.needs.network.join(', ') })}</p>}
      {info.compared && info.changed && <><h3>{t('access.changed.' + info.compared)}</h3><Code diff text={info.changed.replace(/^--- before\n\+\+\+ now\n/, '')} label={t('access.changed.' + info.compared)} /></>}
      {!info.granted && info.compared && !info.changed && <p>{t('access.same')}</p>}
      <h3>{t('access.source')}</h3>
      {hidden && <p className="warn"><span aria-hidden="true">⚠ </span>{t('access.hidden')}</p>}
      <Code text={info.text} label={t('access.source')} />
    </>}
    {problem && <ProblemText problem={problem} />}
    {info && <div className="row">
      {!info.granted && <button className="btn" type="button" disabled={busy} onClick={() => send('POST', close)}>{t('access.allow')}</button>}
      {info.had_grant && <button className="btn ghost" type="button" disabled={busy} onClick={() => send('DELETE', close)}>{t('access.withdraw')}</button>}
      {!info.granted && <button className="plain" type="button" onClick={close}>{t('access.later')}</button>}
    </div>}
  </div>}</Sheet>;
}
