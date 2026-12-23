import { useEffect, useRef, useState } from 'react';
import type { CSSProperties, FormEvent, ReactNode } from 'react';
import { asProblem, call } from './api';
import { Content } from './Board';
import { findOwner, inkOf, nameOf, useWorld } from './room';
import type { Dialog, Owner } from './room';
import type { ArchiveEvent, Item, Problem } from './types';
import { dates, day, past } from './words';

export function ProblemText({ problem }: { problem: Problem }) {
  const { t } = useWorld();
  return <p className="problem" role="alert">{t('problem.' + problem.code)} <small>{problem.detail}</small></p>;
}

function Modal({ title, onClose, children }: { title: string; onClose(): void; children(close: () => void): ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current!.showModal(); }, []);
  return <dialog ref={ref} aria-labelledby="cardtitle" onClose={onClose}><h2 id="cardtitle">{title}</h2>{children(() => ref.current!.close())}</dialog>;
}

/** One text box and its button. What was typed stays until the server has accepted it. */
function TextForm(p: { label: string; hint?: string; max: number; start?: string; submit: string; focus?: boolean; send(text: string): Promise<unknown>; children?: ReactNode }) {
  const [text, setText] = useState(p.start ?? ''), [busy, setBusy] = useState(false), [problem, setProblem] = useState<Problem | null>(null);
  const send = async (e: FormEvent) => {
    e.preventDefault();
    if (!text.trim() || busy) return;
    setBusy(true); setProblem(null);
    try { await p.send(text.trim()); setText(''); } catch (error) { setProblem(asProblem(error)); }
    setBusy(false);
  };
  return <form onSubmit={send}>
    <textarea required autoFocus={p.focus} maxLength={p.max} aria-label={p.label} placeholder={p.hint ?? p.label} value={text} onChange={(e) => setText(e.target.value)} />
    {problem && <ProblemText problem={problem} />}
    <div className="row"><button className="btn" disabled={busy}>{p.submit}</button>{p.children}</div>
  </form>;
}

function ItemDialog({ owner, item, onClose }: { owner: Owner; item: Item; onClose(): void }) {
  const world = useWorld(), { t, now } = world;
  const [editing, setEditing] = useState(false), [sure, setSure] = useState(false), [problem, setProblem] = useState<Problem | null>(null);
  const path = owner.path + '/items/' + item.id, own = item.author === 'user';
  const attempt = (work: Promise<unknown>) => { setProblem(null); return work.then(world.reload, (e) => setProblem(asProblem(e))); };
  const about = [nameOf(world, owner.pid, item.by), item.hidden_from_peers && t('hidden'), dates(t, item, now)].filter(Boolean).join(', ');
  return <Modal title={item.title || t('note')} onClose={onClose}>{(close) => <>
    <p className="dim">{about}</p>
    {editing
      ? <TextForm focus label={t('note.text')} max={600} start={item.body} submit={t('save')} send={async (body) => { await call('PATCH', path, { body }); await world.reload(); setEditing(false); }} />
      : <div className="text"><Content item={item} whole /></div>}
    <ul className="thread">{item.comments.map((c) => <li key={c.id} style={{ '--by': inkOf(world, owner.pid, c.by) } as CSSProperties}>
      <b>{nameOf(world, owner.pid, c.by)}</b><span className="dim">{past(t, c.created_at, now)}</span>
      {c.author === 'user' && <button type="button" className="plain" onClick={() => attempt(call('DELETE', path + '/comments/' + c.id))}>{t('comment.remove')}</button>}
      <br />{c.body}</li>)}</ul>
    {problem && <ProblemText problem={problem} />}
    <TextForm label={t('comment')} max={280} submit={t('reply')} send={async (body) => { await call('POST', path + '/comments', { body }); await world.reload(); }}>
      <button className="btn ghost" type="button" onClick={close}>{t('close')}</button>
      {own && !editing && <button className="btn ghost" type="button" onClick={() => setEditing(true)}>{t('note.edit')}</button>}
      {own && !sure && <button className="btn ghost" type="button" onClick={() => setSure(true)}>{t('note.remove')}</button>}
    </TextForm>
    {sure && <div className="sure" role="group" aria-labelledby="sure"><p id="sure">{t('note.sure')}</p><div className="row">
      <button className="btn" type="button" onClick={() => attempt(call('DELETE', path).then(close))}>{t('note.remove')}</button>
      <button className="btn ghost" type="button" autoFocus onClick={() => setSure(false)}>{t('note.keep')}</button>
    </div></div>}
  </>}</Modal>;
}

function NewDialog({ owner, onClose }: { owner: Owner; onClose(): void }) {
  const { t, reload } = useWorld();
  return <Modal title={t('note.new')} onClose={onClose}>{(close) =>
    <TextForm focus label={t('note.text')} hint={t('note.ask')} max={600} submit={t('note.pin')} send={async (body) => { await call('POST', owner.path + '/items', { body }); await reload(); close(); }}>
      <button className="btn ghost" type="button" onClick={close}>{t('close')}</button>
    </TextForm>}</Modal>;
}

const GONE = ['expired', 'unpin', 'user_delete'];
function ArchiveDialog({ owner, onClose }: { owner: Owner; onClose(): void }) {
  const world = useWorld(), { t, now, present } = world;
  const [events, setEvents] = useState<ArchiveEvent[] | null>(null), [problem, setProblem] = useState<Problem | null>(null);
  useEffect(() => { call<{ events: ArchiveEvent[] }>('GET', owner.path + '/archive').then((a) => setEvents(a.events), (e) => setProblem(asProblem(e))); }, [owner.path]);
  const gone = events?.filter((e) => e.snapshot && GONE.includes(e.event) && !(present && e.snapshot.hidden_from_peers)).reverse();
  return <Modal title={t('archive')} onClose={onClose}>{(close) => <>
    {problem && <ProblemText problem={problem} />}
    {gone?.length === 0 && <p className="dim">{t('archive.empty')}</p>}
    <ul className="gone">{gone?.map((e, i) => <li key={i}>
      <h3>{e.snapshot!.title || t('note')}</h3>
      <p className="dim">{nameOf(world, owner.pid, e.snapshot!.by)}, {t('archive.' + e.event, { date: day(t, e.ts, now) })}</p>
      <div className="text"><Content item={e.snapshot!} whole /></div>
      {e.snapshot!.comments.map((c) => <p key={c.id} className="dim"><b>{nameOf(world, owner.pid, c.by)}:</b> {c.body}</p>)}
    </li>)}</ul>
    <button className="btn ghost" type="button" onClick={close}>{t('close')}</button>
  </>}</Modal>;
}

export function Dialogs({ dialog, onClose }: { dialog: Dialog | null; onClose(): void }) {
  const { room } = useWorld(), owner = dialog && findOwner(room, dialog.key);
  const item = dialog?.kind === 'item' ? owner?.data.items.find((it) => it.id === dialog.id) : undefined;
  const vanished = !!dialog && (!owner || (dialog.kind === 'item' && !item));
  useEffect(() => { if (vanished) onClose(); }, [vanished]);
  if (!dialog || !owner) return null;
  if (dialog.kind === 'new') return <NewDialog owner={owner} onClose={onClose} />;
  if (dialog.kind === 'archive') return <ArchiveDialog owner={owner} onClose={onClose} />;
  return item ? <ItemDialog owner={owner} item={item} onClose={onClose} /> : null;
}
