import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { ComponentProps, CSSProperties, FormEvent, KeyboardEvent, PointerEvent, ReactNode, Ref } from 'react';
import { AccessSheet } from './Access';
import { asProblem, call } from './api';
import { Content } from './Board';
import { titleOf } from './builtins';
import { LiveOpen, moment, ProblemText } from './Live';
import { findOwner, inkOf, markRead, nameOf, useWorld } from './room';
import type { Dialog, Owner, World } from './room';
import type { ArchiveEvent, Comment, Item, Problem, ProjectBoard } from './types';
import { dates, day, past } from './words';

const TITLE_MAX = 80, TEXT_MAX = 2000, COMMENT_MAX = 280, GAP = 12;
// The same list as REACTIONS in enginelib/board/models.py.
const REACTIONS = ['👍', '❤️', '😄', '🎉', '🤔', '👀'];
type Point = { x: number; y: number };

export { ProblemText };

/** A sheet lifted off the board: it opens over the place it hangs and closes on Esc or a press beside it.
    `leave` runs first and can keep it open, so what was typed is never lost by closing. */
export function Sheet({ label, tone = '', from, typing, leave, onClose, children }: { label: string; tone?: string; from?: Point | null; typing?: boolean; leave?(): Promise<boolean>; onClose(): void; children(close: () => void): ReactNode }) {
  const { t } = useWorld(), ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const el = ref.current!, put = () => {
      const w = el.offsetWidth, h = el.offsetHeight, at = from ?? { x: (innerWidth - w) / 2, y: innerHeight * 0.14 };
      el.style.setProperty('--left', Math.max(GAP, Math.min(innerWidth - w - GAP, at.x)) + 'px');
      el.style.setProperty('--top', Math.max(GAP, Math.min(innerHeight - h - GAP, at.y)) + 'px');
    };
    el.showModal();
    // Opened to read: no field takes the focus, so a phone keeps its keyboard down.
    if (!typing) el.focus();
    put();
    const grown = new ResizeObserver(put);
    grown.observe(el);
    addEventListener('resize', put);
    return () => { grown.disconnect(); removeEventListener('resize', put); };
  }, []);
  const close = async () => { if (!leave || await leave()) ref.current?.close(); };
  const beside = (e: PointerEvent<HTMLDialogElement>) => {
    const box = ref.current!.getBoundingClientRect();
    if (e.target === ref.current && (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom)) close();
  };
  return <dialog ref={ref} tabIndex={-1} className={tone} aria-label={label} onClose={onClose} onCancel={(e) => { e.preventDefault(); close(); }} onPointerDown={beside}>
    {children(close)}
    {/* Last to reach by Tab, drawn first: it stays in the corner while a long sheet scrolls under it. */}
    <div className="corner"><button className="shut" type="button" aria-label={t('close')} onClick={close}>×</button></div>
  </dialog>;
}

const inWords = (e: KeyboardEvent) => e.key === 'Enter' && !e.nativeEvent.isComposing;

/** A field as tall as its text. Where CSS cannot do that, the height follows every change. */
function Area({ box, ...rest }: ComponentProps<'textarea'> & { box?: Ref<HTMLTextAreaElement> }) {
  const own = useRef<HTMLTextAreaElement | null>(null);
  useLayoutEffect(() => {
    const el = own.current;
    if (!el || globalThis.CSS?.supports?.('field-sizing', 'content')) return;
    el.style.height = 'auto'; el.style.height = el.scrollHeight + 'px';
  }, [rest.value]);
  return <textarea {...rest} ref={(el) => { own.current = el; if (typeof box === 'function') box(el); else if (box) (box as { current: typeof el }).current = el; }} />;
}

/** Comments typed and not sent yet, by note: closing the sheet must not cost them. */
const unsent = new Map<string, string>();
/** One comment being written. Enter sends it, Shift and Enter starts a new line. */
function Reply({ start = '', keep, label, submit, focus, send, children }: { start?: string; keep?: string; label: string; submit: string; focus?: boolean; send(text: string): Promise<unknown>; children?: ReactNode }) {
  const { t } = useWorld(), [text, setText] = useState((keep && unsent.get(keep)) || start), [busy, setBusy] = useState(false), [problem, setProblem] = useState<Problem | null>(null);
  const type = (next: string) => { setText(next); if (keep) { if (next) unsent.set(keep, next); else unsent.delete(keep); } };
  const go = async (e?: FormEvent) => {
    e?.preventDefault();
    if (!text.trim() || busy) return;
    setBusy(true); setProblem(null);
    try { await send(text.trim()); type(''); } catch (error) { setProblem(asProblem(error)); }
    setBusy(false);
  };
  const left = COMMENT_MAX - text.length;
  return <form className="reply" onSubmit={go}>
    <Area rows={1} autoFocus={focus} maxLength={COMMENT_MAX} aria-label={label} placeholder={label} value={text} onChange={(e) => type(e.target.value)}
      onKeyDown={(e) => { if (inWords(e) && !e.shiftKey) { e.preventDefault(); go(); } }} />
    <div className="row">{text.trim() && <button className="btn" disabled={busy}>{submit}</button>}{children}{left < 60 && <span className="dim">{t('letters.left', { n: left })}</span>}</div>
    {problem && <ProblemText problem={problem} />}
  </form>;
}

/** The two fields of the operator's note, looking like the note itself. */
function Fields({ title, body, focus, onTitle, onBody, onLeave, onDone }: { title: string; body: string; focus?: boolean; onTitle(v: string): void; onBody(v: string): void; onLeave?(): void; onDone(): void }) {
  const { t } = useWorld(), text = useRef<HTMLTextAreaElement>(null);
  const done = (e: KeyboardEvent) => { if (inWords(e) && (e.metaKey || e.ctrlKey)) { e.preventDefault(); onDone(); } };
  return <div className="fields" onBlur={onLeave}>
    {/* A field of several lines, so that a long title is seen whole; it is still one line of text. */}
    <Area className="head" rows={1} autoFocus={focus} maxLength={TITLE_MAX} aria-label={t('note.title')} placeholder={t('note.title')} value={title} onChange={(e) => onTitle(e.target.value.replace(/\s*\n\s*/g, ' '))}
      onKeyDown={(e) => { done(e); if (inWords(e) && !e.defaultPrevented) { e.preventDefault(); text.current!.focus(); } }} />
    <Area box={text} rows={3} maxLength={TEXT_MAX} aria-label={t('note.text')} placeholder={t('note.ask')} value={body} onChange={(e) => onBody(e.target.value)} onKeyDown={done} />
  </div>;
}

/** The operator's note is saved by itself: when a field is left and when the sheet closes. */
function useAutosave(item: Item, path: string, reload: World['reload']) {
  const [text, setText] = useState({ title: item.title, body: item.body }), [status, setStatus] = useState<'' | 'saving' | 'saved'>(''), [problem, setProblem] = useState<Problem | null>(null);
  const now = useRef(text), kept = useRef(text), queue = useRef(Promise.resolve(true)), refused = useRef('');
  const change = (part: Partial<typeof text>) => { now.current = { ...now.current, ...part }; setText(now.current); setStatus(''); };
  const write = async () => {
    const next = { title: now.current.title.trim(), body: now.current.body.trim() };
    if (next.title === kept.current.title && next.body === kept.current.body) return true;
    if (!next.title && !next.body) { now.current = kept.current; setText(kept.current); return true; }
    setStatus('saving'); setProblem(null);
    try { await call('PATCH', path, next); } catch (error) { setProblem(asProblem(error)); setStatus(''); return false; }
    kept.current = next; setStatus('saved');
    await reload();
    return true;
  };
  const save = () => (queue.current = queue.current.then(write));
  // Closing a second time with the same refused text means: let it go.
  const leave = async () => {
    const mark = JSON.stringify(now.current);
    if (await save() || refused.current === mark) return true;
    refused.current = mark;
    return false;
  };
  return { text, status, problem, change, save, leave };
}

function Reactions({ owner, item, react }: { owner: Owner; item: Item; react(emoji: string, on: boolean): void }) {
  const world = useWorld(), { t } = world, given = item.reactions ?? [];
  return <div className="reactions" role="group" aria-label={t('reactions')}>
    {[...new Set([...REACTIONS, ...given.map((r) => r.emoji)])].map((emoji) => {
      const all = given.filter((r) => r.emoji === emoji), mine = all.some((r) => r.by === 'user'), who = all.map((r) => nameOf(world, owner.pid, r.by)).join(', ');
      return <button key={emoji} type="button" aria-pressed={mine} title={who || undefined} aria-label={who ? emoji + ' ' + who : emoji} onClick={() => react(emoji, !mine)}>{emoji}{all.length > 0 && <b>{all.length}</b>}</button>;
    })}
  </div>;
}

/** The value a data sticker showed when the comment was written. */
function About({ comment }: { comment: Comment }) {
  const { t } = useWorld();
  if (!comment.about) return null;
  // The server ends it with the time of the value, in UTC; here it is told in the reader's own zone.
  const value = comment.about.replace(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z$/, (at) => moment(t, at));
  return <p className="about">{t('comment.about', { value })}</p>;
}

function Said({ owner, comment: c, path, attempt }: { owner: Owner; comment: Comment; path: string; attempt(work: Promise<unknown>): Promise<unknown> }) {
  const world = useWorld(), { t, now, reload } = world, [editing, setEditing] = useState(false), [sure, setSure] = useState(false);
  return <li style={{ '--by': inkOf(world, owner.pid, c.by) } as CSSProperties}>
    <b>{nameOf(world, owner.pid, c.by)}</b><span className="dim">{past(t, c.created_at, now)}{c.edited_at && ', ' + t('comment.edited')}</span>
    {editing
      ? <Reply focus start={c.body} label={t('comment')} submit={t('save')} send={async (body) => { await call('PATCH', path, { body }); await reload(); setEditing(false); }}>
        <button className="plain" type="button" onClick={() => setEditing(false)}>{t('cancel')}</button></Reply>
      : <>{c.author === 'user' && !sure && <><button type="button" className="plain" onClick={() => setEditing(true)}>{t('comment.edit')}</button>
        <button type="button" className="plain" onClick={() => setSure(true)}>{t('comment.remove')}</button></>}<About comment={c} /><p>{c.body}</p>
        {sure && <div className="row" role="group" aria-label={t('comment.sure')}><span>{t('comment.sure')}</span>
          <button type="button" className="btn" onClick={() => attempt(call('DELETE', path)).then(() => setSure(false))}>{t('comment.remove')}</button>
          <button type="button" className="btn ghost" autoFocus onClick={() => setSure(false)}>{t('cancel')}</button></div>}</>}
  </li>;
}

function ItemSheet({ owner, item, from, onClose }: { owner: Owner; item: Item; from: Point | null; onClose(): void }) {
  const world = useWorld(), { t, now, reload } = world, path = owner.path + '/items/' + item.id;
  const [sure, setSure] = useState(false), [problem, setProblem] = useState<Problem | null>(null), draft = useAutosave(item, path, reload);
  const value = owner.data.live?.[item.id];
  const own = item.author === 'user' && item.kind !== 'sketch_svg', last = item.comments.at(-1)?.id;
  const [asking, setAsking] = useState(false);
  useEffect(() => markRead(item), [last]);
  const attempt = (work: Promise<unknown>) => { setProblem(null); return work.then(reload, (e) => setProblem(asProblem(e))); };
  const react = (emoji: string, on: boolean) => attempt(on ? call('POST', path + '/reactions', { emoji }) : call('DELETE', path + '/reactions/' + encodeURIComponent(emoji)));
  const about = [nameOf(world, owner.pid, item.by), item.hidden_from_peers && t('hidden'), dates(t, item, now)].filter(Boolean).join(', ');
  // The access dialog lies over this one as its sibling: a child would pass its close and cancel on to it.
  return <><Sheet label={titleOf(t, item) || t('note')} tone={item.kind === 'sticky' ? item.color : ''} from={from} leave={own && !sure ? draft.leave : undefined} onClose={onClose}>{(close) => <>
    <div className="paper">
      <p className="dim" aria-live="polite">{about}{draft.status && ', ' + t('note.' + draft.status)}</p>
      {own ? <><Fields {...draft.text} onTitle={(title) => draft.change({ title })} onBody={(body) => draft.change({ body })} onLeave={draft.save} onDone={close} />
          {item.checklist && <div className="text"><Content item={{ ...item, body: '' }} /></div>}</>
        : <>{item.title && <h2>{titleOf(t, item)}</h2>}{value ? <LiveOpen owner={owner} item={item} view={value} onAsk={() => setAsking(true)} /> : <div className="text"><Content item={item} /></div>}</>}
      {draft.problem && <ProblemText problem={draft.problem} />}
      <Reactions owner={owner} item={item} react={react} />
    </div>
    <div className="talk">
      {item.comments.length > 0 && <ul className="thread">{item.comments.map((c) => <Said key={c.id} owner={owner} comment={c} path={path + '/comments/' + c.id} attempt={attempt} />)}</ul>}
      <Reply keep={path} label={t('comment.ask')} submit={t('reply')} send={async (body) => { await call('POST', path + '/comments', { body }); await reload(); }}>
        {item.author === 'user' && !sure && <button className="plain end" type="button" onClick={() => setSure(true)}>{t('note.remove')}</button>}
      </Reply>
      {problem && <ProblemText problem={problem} />}
      {sure && <div className="sure" role="group" aria-labelledby="sure"><p id="sure">{t('note.sure')}</p><div className="row">
        <button className="btn" type="button" onClick={() => attempt(call('DELETE', path).then(onClose))}>{t('note.remove')}</button>
        <button className="btn ghost" type="button" autoFocus onClick={() => setSure(false)}>{t('note.keep')}</button>
      </div></div>}
    </div>
  </>}</Sheet>
  {asking && <AccessSheet owner={owner} item={item} onClose={() => setAsking(false)} />}
  </>;
}

/** What was typed into a new note and not pinned yet, by board: a stray press outside must not cost it. */
const drafts = new Map<string, { title: string; body: string }>();
function NewSheet({ owner, at, from, onClose }: { owner: Owner; at?: Point; from?: Point; onClose(): void }) {
  const world = useWorld(), { t, reload } = world, [text, setText] = useState(drafts.get(owner.key) ?? { title: '', body: '' }), [busy, setBusy] = useState(false), [problem, setProblem] = useState<Problem | null>(null);
  const change = (part: Partial<typeof text>) => { const next = { ...text, ...part }; drafts.set(owner.key, next); setText(next); };
  const reader = owner.shared ? t('note.for.team') : t('note.for', { name: nameOf(world, owner.pid, owner.key.slice(owner.pid.length + 1)) });
  const empty = !text.title.trim() && !text.body.trim();
  return <Sheet typing label={t('note.new')} tone="sky" from={from} onClose={onClose}>{(close) => {
    const pin = async () => {
      if (empty || busy) return;
      setBusy(true); setProblem(null);
      try { await call('POST', owner.path + '/items', { title: text.title.trim(), body: text.body.trim(), ...at }); drafts.delete(owner.key); await reload(); close(); } catch (error) { setProblem(asProblem(error)); }
      setBusy(false);
    };
    return <form className="paper" onSubmit={(e) => { e.preventDefault(); pin(); }}>
      <p className="dim">{reader}</p>
      <Fields focus {...text} onTitle={(title) => change({ title })} onBody={(body) => change({ body })} onDone={pin} />
      {problem && <ProblemText problem={problem} />}
      <div className="row"><button className="btn" disabled={busy || empty}>{t('note.pin')}</button><span className="dim">{t('note.keys')}</span></div>
    </form>;
  }}</Sheet>;
}

const GONE = ['expired', 'unpin', 'user_delete'];
function ArchiveSheet({ owner, onClose }: { owner: Owner; onClose(): void }) {
  const world = useWorld(), { t, now, present } = world;
  const [events, setEvents] = useState<ArchiveEvent[] | null>(null), [problem, setProblem] = useState<Problem | null>(null);
  useEffect(() => { call<{ events: ArchiveEvent[] }>('GET', owner.path + '/archive').then((a) => setEvents(a.events), (e) => setProblem(asProblem(e))); }, [owner.path]);
  const gone = events?.filter((e) => e.snapshot && GONE.includes(e.event) && !(present && e.snapshot.hidden_from_peers)).reverse();
  return <Sheet label={t('archive')} onClose={onClose}>{() => <div className="paper">
    <h2>{t('archive')}</h2>
    {problem && <ProblemText problem={problem} />}
    {gone?.length === 0 && <p className="dim">{t('archive.empty')}</p>}
    <ul className="gone">{gone?.map((e, i) => <li key={i}>
      <h3>{e.snapshot!.title || t('note')}</h3>
      <p className="dim">{nameOf(world, owner.pid, e.snapshot!.by)}, {t('archive.' + e.event, { date: day(t, e.ts, now) })}</p>
      <div className="text"><Content item={e.snapshot!} /></div>
      {e.snapshot!.comments.map((c) => <div key={c.id} className="dim"><About comment={c} /><p><b>{nameOf(world, owner.pid, c.by)}:</b> {c.body}</p></div>)}
    </li>)}</ul>
  </div>}</Sheet>;
}

function SummarySheet({ owner, from, onClose }: { owner: Owner; from: Point | null; onClose(): void }) {
  const world = useWorld(), { t, now, room } = world, { summary } = owner.data as ProjectBoard, name = room.teams.find((p) => p.project_id === owner.pid)!.name;
  return <Sheet label={name} from={from} onClose={onClose}>{() => <div className="paper"><h2>{name}</h2>
    <p className="dim">{nameOf(world, owner.pid, summary.by)}{summary.updated_at && ', ' + past(t, summary.updated_at, now)}</p>
    <div className="text"><p className="words">{summary.body}</p></div></div>}</Sheet>;
}

/** Where on the screen the thing being opened hangs. */
function spotOf(selector: string): Point | null {
  const box = document.querySelector('.live ' + selector)?.getBoundingClientRect();
  return box ? { x: box.left, y: box.top } : null;
}

export function Dialogs({ dialog, onClose }: { dialog: Dialog | null; onClose(): void }) {
  const { room } = useWorld(), owner = dialog && findOwner(room, dialog.key);
  const item = dialog?.kind === 'item' || dialog?.kind === 'access' ? owner?.data.items.find((it) => it.id === dialog.id) : undefined;
  const vanished = !!dialog && (!owner || ((dialog.kind === 'item' || dialog.kind === 'access') && !item));
  useEffect(() => { if (vanished) onClose(); }, [vanished]);
  if (!dialog || !owner) return null;
  if (dialog.kind === 'new') return <NewSheet owner={owner} at={dialog.at} from={dialog.from} onClose={onClose} />;
  if (dialog.kind === 'archive') return <ArchiveSheet owner={owner} onClose={onClose} />;
  if (dialog.kind === 'summary') return <SummarySheet owner={owner} from={spotOf('.brief')} onClose={onClose} />;
  if (!item) return null;
  // After a grant the button that asked is gone, or soon will be: the focus goes back to its note.
  if (dialog.kind === 'access') return <AccessSheet owner={owner} item={item} onClose={(done) => {
    onClose();
    if (done) setTimeout(() => document.querySelector<HTMLElement>('.live [data-item="' + CSS.escape(item.id) + '"] .open')?.focus());
  }} />;
  return <ItemSheet key={item.id} owner={owner} item={item} from={spotOf('[data-item="' + CSS.escape(item.id) + '"]')} onClose={onClose} />;
}
