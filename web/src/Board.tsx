import { useEffect, useId, useMemo, useRef, useState } from 'react';
import type { CSSProperties, KeyboardEvent, MouseEvent, PointerEvent, ReactNode } from 'react';
import { renderModularSvg } from '@kit';
import { call } from './api';
import { builtinName, titleOf } from './builtins';
import { LiveFace } from './Live';
import { actorClass, useMotion } from './motion';
import { hasNews, inkOf, nameOf, quietClass, sharedOwner, shownItems, stationKey, stationOwner, stationsOf, useWorld, wholeBoard } from './room';
import type { Owner } from './room';
import { safeLayer, safeSvg } from './sanitize';
import type { Item, LiveView, Station, Team, Theme } from './types';
import { fold, past, shortRole, since, stamp, stateWord } from './words';

const SCENE = { w: 1600, h: 900, floor: 600 };
const BASE: Record<string, string> = { plain: '#f1eee7', cork: '#cba06b', kraft: '#c9ae88', chalkboard: '#2c3f3a', whiteboard: '#f6f8f7' };
const ARROWS: Record<string, [number, number]> = { ArrowLeft: [-10, 0], ArrowRight: [10, 0], ArrowUp: [0, -10], ArrowDown: [0, 10] };

const useUid = () => 'r' + useId().replace(/\W/g, '');
const spot = (p: { x: number; y: number; w: number; rotation?: number; z?: number }) =>
  ({ '--x': p.x, '--y': p.y, '--w': p.w, '--r': (p.rotation || 0) + 'deg', '--z': p.z || 1 }) as CSSProperties;
const isColumn = () => matchMedia('(max-width:1200px)').matches;

function isDark(theme: Theme) {
  const n = parseInt((theme.tint || BASE[theme.surface] || BASE.plain).slice(1), 16);
  return (n >> 16) * 0.3 + ((n >> 8) & 255) * 0.59 + (n & 255) * 0.11 < 118;
}

export function Drawing({ svg, box }: { svg: string; box?: string }) {
  const uid = useUid(), html = useMemo(() => safeSvg(svg, uid + '-', box), [svg, uid, box]);
  return <div className="drawing" dangerouslySetInnerHTML={{ __html: html }} />;
}

function Figure({ station: s, live }: { station: Station; live: boolean }) {
  const { t } = useWorld(), state = s.state.effective_state, pose = s.avatar.poses?.[state], label = t('state.' + state);
  if (!pose) return <Drawn station={s} />;
  const src = '/assets/avatars/' + s.project_id + '/' + s.advisor + '/' + pose.split('/').map(encodeURIComponent).join('/');
  return live && src.endsWith('.svg') ? <Pose key={src} src={src} label={label} /> : <img src={src} alt={label} draggable={false} />;
}

/** Poses already read, so that a figure seen before does not blink into place. */
const poses = new Map<string, string>();
/** An SVG pose of an open board is put into the page: as a picture it could not move a part of itself. Until it is read, it is a picture. */
function Pose({ src, label }: { src: string; label: string }) {
  const uid = useUid(), [svg, setSvg] = useState(poses.get(src) ?? '');
  useEffect(() => {
    let here = true;
    fetch(src).then((r) => (r.ok ? r.text() : '')).then((text) => {
      // Without a viewBox a picture scales and a drawing in the page does not.
      if (!/<svg\b[^>]*\bviewBox=/.test(text)) return;
      poses.set(src, text);
      if (here) setSvg(text);
    }).catch(() => { /* the picture stays a picture */ });
    return () => { here = false; };
  }, [src]);
  const html = useMemo(() => svg && safeSvg(svg, uid + '-', '0 0 240 360'), [svg, uid]);
  return html ? <div role="img" aria-label={label} dangerouslySetInnerHTML={{ __html: html }} /> : <img src={src} alt={label} draggable={false} />;
}

function Drawn({ station: s }: { station: Station }) {
  const { t } = useWorld(), uid = useUid(), state = s.state.effective_state, label = t('state.' + state);
  // The payload is new on every reload; the picture changes only when its text does.
  const recipe = JSON.stringify(s.avatar.recipe), layers = JSON.stringify(s.avatar.custom_layers);
  const html = useMemo(() => {
    const own = (JSON.parse(layers) as Station['avatar']['custom_layers']).map((l, i) => ({ ...l, svg: safeLayer(l.svg, uid + i + '-') }));
    return renderModularSvg(JSON.parse(recipe), state, uid, own).replace(/aria-label="[^"]*"/, () => 'aria-label="' + label.replace(/[&<>"]/g, '') + '"');
  }, [recipe, layers, state, uid, label]);
  return <div dangerouslySetInnerHTML={{ __html: html }} />;
}

export function Role({ station: s, as: As = 'div' }: { station: Station; as?: 'div' | 'p' }) {
  return <As className="role" title={s.role}>{shortRole(s.role)}</As>;
}
export function Tag({ station }: { station: Station }) {
  const { t, room } = useWorld(), state = station.state.effective_state;
  return <span className="tag" style={{ '--c': room.state_colors[state] } as CSSProperties}>{stateWord(t, station)}</span>;
}
export function Since({ station }: { station: Station }) {
  const { t, now } = useWorld();
  return <span className="since">{since(t, station.state, now)}</span>;
}

/** All a note says. */
export function Content({ item }: { item: Item }) {
  if (item.kind === 'sketch_svg') return <Drawing svg={item.body} />;
  return <>{item.body && <p className="words">{item.body}</p>}<Rows rows={item.checklist ?? []} /></>;
}
function Rows({ rows }: { rows: { text: string; done: boolean }[] }) {
  return rows.length ? <ul>{rows.map((row, i) => <li key={i} className={row.done ? 'ok' : ''}><i aria-hidden="true" /><span>{row.text}</span></li>)}</ul> : null;
}
/** A note as it hangs: the heading, the start of the text, what is still to do. `natural_size` in layout.py counts on these limits.
    A data sticker shows its value in place of the text. */
function Folded({ item, live, onAsk }: { item: Item; live?: LiveView; onAsk?(): void }) {
  const { t } = useWorld(), { title, text } = fold({ ...item, title: titleOf(t, item) }), rows = item.checklist ?? [];
  if (live) return <>{title && <h2>{title}</h2>}<LiveFace view={live} from={builtinName(item)} onAsk={onAsk} /></>;
  return <>
    {title && <h2>{title}</h2>}
    {item.kind === 'sketch_svg' ? <Drawing svg={item.body} /> : text && <p className={'words ' + (title ? rows.length ? 'two' : 'three' : rows.length ? 'four' : 'five')}>{text}</p>}
    <Rows rows={rows.filter((row) => !row.done).slice(0, 2)} />
  </>;
}
/** Comments stay folded: a slip in the color of whoever spoke last looks out from under the card and says how many there are. */
function Slip({ owner, item }: { owner: Owner; item: Item }) {
  const world = useWorld(), { t } = world, last = item.comments.at(-1), n = item.comments.length;
  if (!last) return null;
  return <div className={hasNews(item) ? 'slip new' : 'slip'} style={{ '--by': inkOf(world, owner.pid, last.by) } as CSSProperties}>{t('comments', { n })}{hasNews(item) && <span className="unseen">, {t('comments.new')}</span>}</div>;
}
/** How far a checklist is and what people put under the note, in one line. */
function Marks({ item }: { item: Item }) {
  const { t } = useWorld(), count = new Map<string, number>(), rows = item.checklist ?? [];
  for (const r of item.reactions ?? []) count.set(r.emoji, (count.get(r.emoji) ?? 0) + 1);
  if (!count.size && !rows.length) return null;
  return <span className="marks">
    {rows.length > 0 && <span>{t('list.done', { n: rows.filter((row) => row.done).length, total: rows.length })}</span>}
    {[...count].map(([emoji, k]) => <span key={emoji}>{emoji}{k > 1 && k}</span>)}  </span>;
}

interface Move { x: number; y: number; h: number; z: number }
export function Note({ owner, item, live }: { owner: Owner; item: Item; live: boolean }) {
  const world = useWorld(), { t, now } = world;
  const saved = owner.data.positions[item.id] ?? { x: 40, y: 40, w: 290, h: 180, rotation: 0, z: 1 };
  const own = live && item.author === 'user';
  const [moved, setMoved] = useState<Move | null>(null);
  const [held, setHeld] = useState(false);
  const drag = useRef<{ x: number; y: number; left: number; top: number; unit: number; far: boolean } | null>(null);
  const skipClick = useRef(false), timer = useRef(0), place = { ...saved, ...moved };
  const pending = useRef<(() => void) | null>(null), sending = useRef(0), passed = useRef(false);
  // The board's place wins, but not over a step of the keys that is still to be saved or read back: a reload
  // on its way, for an earlier save or another change, would put the note back under the next step. A place
  // passed over while a save is unanswered may be another writer's, newer than ours: it counts once answered.
  useEffect(() => { if (!pending.current && !sending.current) setMoved(null); else passed.current = true; }, [saved.x, saved.y, saved.z]);
  useEffect(() => () => pending.current?.(), []);

  const put = (el: HTMLElement, unit: number, x: number, y: number) => {
    const tall = Math.ceil(el.offsetHeight / unit), floor = owner.shared ? SCENE.floor : SCENE.h;
    const next = {
      x: Math.round(Math.max(0, Math.min(SCENE.w - saved.w, x))), y: Math.round(Math.max(0, Math.min(floor - tall, y))), h: tall,
      z: Math.max(place.z, 1 + Math.max(0, ...Object.entries(owner.data.positions).filter(([id]) => id !== item.id).map(([, p]) => p.z))),
    };
    setMoved(next);
    return next;
  };
  const save = (next: Move) => {
    sending.current++;
    passed.current = false;   // this save replaces whatever place was there before it
    call('PATCH', owner.path + '/layout', { patches: [{ id: item.id, ...next }] })
      .then(world.reload, (e) => { setMoved(null); world.complain(e); })
      .finally(() => { if (!--sending.current && !pending.current && passed.current) setMoved(null); });
  };
  const unitOf = (el: HTMLElement) => el.closest('.scene')!.getBoundingClientRect().width / SCENE.w;

  const down = (e: PointerEvent<HTMLElement>) => {
    skipClick.current = false;
    if (!own || e.button || isColumn()) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { x: e.clientX, y: e.clientY, left: place.x, top: place.y, unit: unitOf(e.currentTarget), far: false };
  };
  const move = (e: PointerEvent<HTMLElement>) => {
    const d = drag.current;
    if (!d) return;
    const dx = e.clientX - d.x, dy = e.clientY - d.y;
    if (!d.far && Math.hypot(dx, dy) < 5) return;
    if (!d.far) { d.far = true; setHeld(true); }
    put(e.currentTarget, d.unit, d.left + dx / d.unit, d.top + dy / d.unit);
  };
  const up = (e: PointerEvent<HTMLElement>) => {
    const d = drag.current;
    drag.current = null;
    if (!d?.far) return;
    setHeld(false);
    skipClick.current = true;
    save(put(e.currentTarget, d.unit, d.left + (e.clientX - d.x) / d.unit, d.top + (e.clientY - d.y) / d.unit));
  };
  const lost = () => { if (drag.current?.far) { setHeld(false); setMoved(null); } drag.current = null; };
  const keys = (e: KeyboardEvent<HTMLElement>) => {
    const step = ARROWS[e.key];
    if (!own || !step || isColumn()) return;
    e.preventDefault();
    const next = put(e.currentTarget, unitOf(e.currentTarget), place.x + step[0], place.y + step[1]);
    clearTimeout(timer.current);
    pending.current = () => { clearTimeout(timer.current); pending.current = null; save(next); };
    timer.current = window.setTimeout(() => pending.current?.(), 500);
  };
  const click = () => {
    if (skipClick.current) skipClick.current = false;
    else if (live) world.open({ kind: 'item', key: owner.key, id: item.id });
  };

  const who = item.author === 'user' || owner.shared ? nameOf(world, owner.pid, item.by) : '';
  const value = owner.data.live?.[item.id], sticker = item.frame === 'sticker' && !value, open = t('note.open', { name: titleOf(t, item) || fold(item).title || item.body.trim().slice(0, 60) || t('note') });
  return <div className={'at item' + (sticker ? ' sticker' : '') + (held ? ' drag' : '')} style={spot(place)} data-item={item.id} data-move={own ? '' : undefined}
    onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={lost} onKeyDown={keys} onClick={click}>
    {sticker ? <><Drawing svg={item.body} /><Marks item={item} /></>
      : <div className={'sheet' + (item.kind === 'sticky' ? ' ' + item.color : '')}>
        <Folded item={item} live={value} onAsk={live ? () => world.open({ kind: 'access', key: owner.key, id: item.id }) : undefined} />
        {/* A data sticker has its own age; the day the card was written would only be mistaken for it. */}
        <div className="foot"><span>{item.hidden_from_peers && <span role="img" aria-label={t('hidden')}>🔒 </span>}{who && <><b>{who}</b>{!value && ', '}</>}{!value && stamp(t, item, now)}</span><Marks item={item} /></div>
      </div>}
    <Slip owner={owner} item={item} />
    <button className="open" type="button" aria-label={open} />
  </div>;
}

function Stage({ owner, crew, live, children }: { owner: Owner; crew: Station[]; live: boolean; children: ReactNode }) {
  const { t, open, still: calm } = useWorld(), root = useRef<HTMLDivElement>(null), theme = owner.data.theme, dark = isDark(theme);
  const classes = ['stage', theme.surface, theme.frame === 'none' ? 'none' : theme.frame, theme.fastener === 'none' ? 'fnone' : theme.fastener, theme.lettering,
    dark && 'ondark', !dark && ['cork', 'kraft'].includes(theme.surface) && 'strip', live && 'live flow', calm && 'still'].filter(Boolean).join(' ');
  useMotion(root, crew, owner.data.items, live, calm);
  // A miniature is a picture: its caption and its one button say everything.
  const still = live ? {} : { inert: '', 'aria-hidden': true };
  // A double click on bare board starts a note right there.
  const write = (e: MouseEvent<HTMLElement>) => {
    if (!live || owner.data.damaged || isColumn() || (e.target as Element).closest('.at')) return;
    const box = e.currentTarget.getBoundingClientRect(), unit = box.width / SCENE.w;
    open({ kind: 'new', key: owner.key, at: { x: Math.round((e.clientX - box.left) / unit), y: Math.round((e.clientY - box.top) / unit) }, from: { x: e.clientX, y: e.clientY } });
  };
  return <div ref={root} className={classes} data-owner={owner.key} style={{ '--accent': theme.accent, ...(theme.tint && { '--tint': theme.tint }) } as CSSProperties} {...still}>
    {theme.backdrop_svg && <div className="backdrop" aria-hidden="true"><Drawing svg={theme.backdrop_svg} /></div>}
    <div className="scene" onDoubleClick={write}>
      {children}
      {owner.data.damaged && <div className="broken" role="alert"><p>{t('problem.board_damaged')}</p><code>{owner.data.damaged.detail}</code></div>}
    </div>
  </div>;
}

function Empty({ owner, text, place }: { owner: Owner; text: string; place: { x: number; y: number; w: number } }) {
  const { t, open } = useWorld();
  return <div className="at empty" style={spot(place)}><p>{text}</p><button className="btn" type="button" onClick={() => open({ kind: 'new', key: owner.key })}>{t('note.new')}</button></div>;
}

/** On a wide screen every note has its own place; in a column the sheets come first, then the stickers. */
function Notes({ owner, items, live }: { owner: Owner; items: Item[]; live: boolean }) {
  const list = (kind: string, some: Item[]) => some.length > 0 && <div className={kind}>{some.map((it) => <Note key={it.id} owner={owner} item={it} live={live} />)}</div>;
  return <>{list('sheets', items.filter((it) => it.frame !== 'sticker'))}{list('stickers', items.filter((it) => it.frame === 'sticker'))}</>;
}

export function Personal({ station: s, live }: { station: Station; live: boolean }) {
  const { t, present } = useWorld(), owner = stationOwner(s), items = shownItems(s, present);
  const { figure, speech } = s.theme, words = present ? '' : s.state.speech || s.theme.motto, Name = live ? 'h1' : 'div';
  // The wider side of the board, so the invitation never lies under the figure.
  const right = SCENE.w - figure.x - figure.w, side = right >= figure.x ? { x: figure.x + figure.w + 90, w: right - 150 } : { x: 60, w: figure.x - 120 };
  return <Stage owner={owner} crew={[s]} live={live}>
    <div className={'hero' + actorClass(s)} data-actor={s.advisor}>
    <div className="at sign" style={spot({ x: figure.x + 24, y: Math.max(20, figure.y - 196), w: 400 })}>
      <Name className="who">{s.name}</Name><Role station={s} /><Tag station={s} /><Since station={s} />
    </div>
    {words && <div className="at talk" style={spot(speech)}><p className="say">{words}</p></div>}
    <div className={'at fig' + quietClass(s)} style={spot(figure)}><Figure station={s} live={live} /></div>
    </div>
    <Notes owner={owner} items={items} live={live} />
    {live && !items.length && !s.damaged && <Empty owner={owner} text={t('board.empty', { name: s.name })} place={{ x: side.x, y: 430, w: Math.min(720, side.w) }} />}
  </Stage>;
}

export function Shared({ team, live }: { team: Team; live: boolean }) {
  const world = useWorld(), { t, now, room, only, present, open } = world, board = wholeBoard(team);
  if (!board) return null;
  const mates = stationsOf(room, team.project_id, only), owner = sharedOwner(board), { summary } = board, items = shownItems(board, present);
  const Name = live ? 'h1' : 'div';
  const w = Math.min(400, 1540 / Math.max(mates.length, 1)), left = (SCENE.w - w * mates.length) / 2 + 8;
  return <Stage owner={owner} crew={mates} live={live}>
    <div className="at brief" style={spot({ x: 40, y: 48, w: 410 })}>
      <Name className="name">{team.name}</Name>
      <p className="sum">{summary.body || t('project.nosummary')}</p>
      {summary.body && <div className="foot"><span><b>{nameOf(world, team.project_id, summary.by)}</b>{summary.updated_at && ', ' + past(t, summary.updated_at, now)}</span></div>}
      {live && summary.body && <button className="open" type="button" aria-label={t('summary.open')} onClick={() => open({ kind: 'summary', key: owner.key })} />}
    </div>
    {live && !items.length && !board.damaged && <Empty owner={owner} text={t('board.empty.team')} place={{ x: 540, y: 200, w: 720 }} />}
    <Notes owner={owner} items={items} live={live} />
    <div className="mates">{mates.map((s, i) => <div key={s.advisor} className={'at mate' + quietClass(s) + actorClass(s)} data-actor={s.advisor}
      style={{ '--phase': -i * 1.3 + 's', '--c': room.state_colors[s.state.effective_state], ...spot({ x: Math.round(left + i * w), y: 612, w: Math.round(w) }) } as CSSProperties}>
      {s.state.speech && !present && <div className="slipsay">{s.state.speech}</div>}
      <div className="fig"><Figure station={s} live={live} /></div>
      <div className="card" title={s.role}><div className="who">{s.name}</div><Tag station={s} /><Since station={s} /></div>
      {live && <Opener station={s} />}
    </div>)}</div>
  </Stage>;
}

export function Opener({ station: s }: { station: Station }) {
  const { t, go } = useWorld();
  return <button className="open" type="button" data-open={stationKey(s)} onClick={() => go(stationKey(s))}
    aria-label={t('board.open', { name: s.name, state: stateWord(t, s) })} />;
}
