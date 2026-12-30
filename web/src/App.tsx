import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import { flushSync } from 'react-dom';
import { asProblem, call } from './api';
import { Personal, Shared } from './Board';
import { Dialogs, ProblemText } from './Dialogs';
import { announce, findOwner, isWhole, patchLive, stationKey, stationsOf, wholeBoard, WorldProvider } from './room';
import type { Dialog, Owner, World } from './room';
import { measure, piled, tidy } from './tidy';
import type { LiveEvent, Problem, Room } from './types';
import { Troubles, Wall } from './Wall';
import { knownLang, LANGUAGES, inError, stateWord, translator } from './words';

/** `focus` is the open board: a project id, or project/advisor. Empty is the wall. */
interface Place { focus: string; only: boolean; present: boolean }

function readPlace(): Place {
  const q = new URLSearchParams(location.hash.slice(1));
  // Links made before the single navigation named a shared board as view=crowd&team=<id>.
  const team = q.get('view') === 'crowd' ? q.get('team') : '';
  return { focus: q.get('focus') || (team && team !== 'all' ? team : ''), only: q.get('only') === '1', present: q.get('present') === '1' };
}
function writePlace(p: Place): string {
  const q = new URLSearchParams();
  if (p.focus) q.set('focus', p.focus);
  if (p.only) q.set('only', '1');
  if (p.present) q.set('present', '1');
  return '#' + q;
}
// The address wins, then the last choice in this browser, then English.
function firstLang(): string {
  let kept: string | null = null;
  try { kept = localStorage.getItem('room-lang'); } catch { /* storage is off: English */ }
  return knownLang(new URLSearchParams(location.hash.slice(1)).get('lang') ?? kept);
}

function movesAtFirst(): boolean {
  try { return localStorage.getItem('room-motion') !== 'off'; } catch { return true; }
}

/** The room, read again on every change the server reports and once a minute, since states age by themselves.
    The value of a data sticker is pushed by itself and patched in. */
function useRoom() {
  const [room, setRoom] = useState<Room | null>(null), [readAt, setReadAt] = useState(0), [lost, setLost] = useState(false);
  const text = useRef(''), shown = useRef<Room | null>(null);
  // Values pushed while a reload is on its way: its answer may have been read before them.
  const flights = useRef(new Set<LiveEvent[]>());
  const put = useCallback((next: Room) => {
    const raw = JSON.stringify(next);
    if (raw !== text.current) { text.current = raw; shown.current = next; setRoom(next); }
  }, []);
  const reload = useCallback(async () => {
    const pushed: LiveEvent[] = [];
    flights.current.add(pushed);
    try {
      put(pushed.reduce(patchLive, await call<Room>('GET', '/api/room')));
      setReadAt(Date.now()); setLost(false);
    } catch { setLost(true); } finally { flights.current.delete(pushed); }
  }, []);
  useEffect(() => {
    let soon = 0;
    const events = new EventSource('/api/events'), hurry = () => { clearTimeout(soon); soon = window.setTimeout(reload, 150); };
    events.onopen = hurry;
    events.onerror = () => setLost(true);
    for (const name of ['board_updated', 'registry_updated']) events.addEventListener(name, hurry);
    events.addEventListener('data_updated', (e) => {
      const event: LiveEvent = JSON.parse((e as MessageEvent<string>).data);
      for (const pushed of flights.current) pushed.push(event);
      if (shown.current) put(patchLive(shown.current, event));
      announce(event);
    });
    const minute = setInterval(reload, 60000);
    reload();
    return () => { events.close(); clearInterval(minute); clearTimeout(soon); };
  }, [reload]);
  return { room, readAt, lost, reload };
}

/** Opening a board marks it seen, which resets the count, so the page keeps the number it came with. */
function useBurned(owner: Owner | null): number {
  const [burned, setBurned] = useState({ key: '', n: 0 }), key = owner?.key ?? '';
  const count = owner?.data.counts.expired_unread ?? 0, changed = owner?.data.last_board_update_at, damaged = !!owner?.data.damaged;
  useEffect(() => {
    if (!owner || damaged) return;
    setBurned((was) => ({ key, n: was.key === key ? Math.max(was.n, count) : count }));
    // Only a counter: if it fails, the next visit counts the same notes again.
    call('POST', owner.path + '/viewed').catch(() => {});
  }, [key, count, changed, damaged]);
  return burned.key === key ? burned.n : count;
}

const stageOf = (scope: string, key: string) => document.querySelector<HTMLElement>(scope + '.stage[data-owner="' + CSS.escape(key) + '"]');
/** From the wall into a board and back: the miniature grows into the board it is a picture of, and shrinks to it again.
    Between two boards, for a reader who wants no motion and where the browser cannot, the page just changes. */
function turn(from: string, to: string, calm: boolean, change: () => void) {
  const key = from || to, scope = (open: string) => (open ? '.live' : '.mini ');
  if (calm || !!from === !!to || !document.startViewTransition || matchMedia('(prefers-reduced-motion:reduce)').matches) return change();
  const old = stageOf(scope(from), key);
  if (!old) return change();
  let next: HTMLElement | null = null;
  old.style.viewTransitionName = 'board';
  const shown = document.startViewTransition(() => {
    flushSync(change);
    old.style.viewTransitionName = '';
    next = stageOf(scope(to), key);
    if (next) next.style.viewTransitionName = 'board';
  });
  // A page out of sight skips the picture and only changes.
  shown.ready.catch(() => {});
  shown.finished.finally(() => { if (next) next.style.viewTransitionName = ''; });
}

export function App() {
  const { room, readAt, lost, reload } = useRoom();
  const [place, setPlace] = useState(readPlace), [lang, setLang] = useState(firstLang), [now, setNow] = useState(Date.now), [moves, setMoves] = useState(movesAtFirst);
  const [dialog, setDialog] = useState<Dialog | null>(null), [problem, setProblem] = useState<Problem | null>(null);
  const t = useMemo(() => translator(lang), [lang]);

  useEffect(() => { const tick = setInterval(() => setNow(Date.now()), 20000); return () => clearInterval(tick); }, []);
  useEffect(() => setNow(Date.now()), [room]);
  useEffect(() => { document.documentElement.lang = lang; }, [lang]);
  const here = useRef({ place, moves });
  here.current = { place, moves };
  useEffect(() => {
    history.replaceState(history.state, '', writePlace(place));
    const moved = () => {
      const next = readPlace();
      turn(here.current.place.focus, next.focus, !here.current.moves, () => { setDialog(null); setProblem(null); setPlace(next); });
    };
    addEventListener('popstate', moved);
    return () => removeEventListener('popstate', moved);
  }, []);

  const change = (part: Partial<Place>, step = false) => {
    const next = { ...place, ...part };
    if (step) history.pushState({ inside: true }, '', writePlace(next)); else history.replaceState(history.state, '', writePlace(next));
    turn(place.focus, next.focus, !moves, () => { setProblem(null); setPlace(next); });
  };
  const go: World['go'] = (focus) => { if (focus !== place.focus) change({ focus }, true); };

  const owner = room && place.focus ? findOwner(room, place.focus) : null, open = owner?.key ?? '', burned = useBurned(owner);

  const goRef = useRef(go);
  goRef.current = go;
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape' && !document.querySelector('dialog[open], :popover-open')) goRef.current(''); };
    addEventListener('keydown', esc);
    return () => removeEventListener('keydown', esc);
  }, [open]);
  // Into a board: the top of the page and its tab. Out of it: the miniature it was opened from.
  const was = useRef('');
  useLayoutEffect(() => {
    document.documentElement.classList.toggle('full', !!open);
    const from = was.current;
    was.current = open;
    if (open && open !== from) {
      scrollTo(0, 0);
      const tabs = document.querySelector<HTMLElement>('.boards'), tab = tabs?.querySelector<HTMLElement>('[aria-current=true]');
      if (history.state?.inside) tab?.focus({ preventScroll: true });
      if (tabs && tab) tabs.scrollLeft = tab.offsetLeft - tabs.offsetLeft - 90;
    }
    if (!open && from) {
      const el = document.querySelector<HTMLElement>('main [data-open="' + CSS.escape(from) + '"], main [data-project="' + CSS.escape(from) + '"]');
      el?.scrollIntoView({ block: 'center' }); el?.focus({ preventScroll: true });
    }
  }, [open]);

  // Read off the screen, where the real heights are. In a column nothing covers anything.
  const [heap, setHeap] = useState(false);
  useLayoutEffect(() => {
    const scene = document.querySelector<HTMLElement>('.live .scene'), found = scene && matchMedia('(min-width:1201px)').matches ? measure(scene) : null;
    setHeap(!!found && piled(found.own, found.fixed));
  }, [room, open]);

  if (!room) return <main className="wrap"><p className="calm">{lost ? t('problem.offline') : t('room.loading')}</p></main>;

  const world: World = { t, now, room, only: place.only, present: place.present, still: lost || !moves, open: setDialog, go, reload, complain: (e) => setProblem(asProblem(e)) };
  const arrange = () => {
    const { own, fixed } = measure(document.querySelector<HTMLElement>('.live .scene')!), patches = tidy(own, fixed, owner!.shared ? 600 : 900);
    if (patches.length) call('PATCH', owner!.path + '/layout', { patches }).then(reload, world.complain);
  };
  // The menu lies in the top layer, where the place of its button is not known.
  const hang = (button: HTMLElement) => {
    const box = button.getBoundingClientRect(), menu = document.getElementById('view-menu')!;
    menu.style.top = box.bottom + 8 + 'px'; menu.style.right = Math.max(14, document.documentElement.clientWidth - box.right) + 'px';
  };
  const pickLang = (id: string) => { setLang(id); try { localStorage.setItem('room-lang', id); } catch { /* storage is off: this visit only */ } };
  const pickMotion = (on: boolean) => { setMoves(on); try { localStorage.setItem('room-motion', on ? 'on' : 'off'); } catch { /* storage is off: this visit only */ } };
  const whole = room.stations.filter(isWhole), station = whole.find((s) => stationKey(s) === open), team = owner && room.teams.find((p) => p.project_id === owner.pid);
  const failed = whole.filter(inError).length;
  document.title = (failed ? '(' + failed + ') ' : '') + (station ? station.name + ', ' + team!.name : team ? team.name : t('title'));

  return <WorldProvider value={world}>
    <header className="top"><div className="wrap">
      <nav className="boards" aria-label={t('label.boards')}>
        <button type="button" aria-current={!owner} onClick={() => go('')}>{t('project.all')}</button>
        {room.teams.map((p) => {
          const mates = stationsOf(room, p.project_id), failed = mates.filter(inError).length;
          return <div key={p.project_id} className={p === team ? 'team here' : 'team'}>
            <button type="button" className="lead" aria-current={open === p.project_id} disabled={!wholeBoard(p)} onClick={() => go(p.project_id)}>{p.name}
              {failed > 0 && <span className="errors" role="img" aria-label={t('project.errors', { n: failed })}>{failed}</span>}</button>
            {p === team && mates.map((s) => <button key={s.advisor} type="button" aria-current={s === station} title={stateWord(t, s)} onClick={() => go(stationKey(s))}
              style={inError(s) ? { '--c': room.state_colors[s.state.effective_state] } as CSSProperties : undefined}>{s.name}</button>)}
          </div>;
        })}
      </nav>
      <div className="row push">
        {owner && <>
          {heap && <button className="btn ghost" type="button" onClick={arrange}>{t('notes.tidy')}</button>}
          <button className="btn ghost" type="button" onClick={() => setDialog({ kind: 'archive', key: open })}>{t('archive')}{burned > 0 && <span className="burned">{t('archive.burned', { n: burned })}</span>}</button>
          <button className="btn" type="button" disabled={!!owner.data.damaged} onClick={() => setDialog({ kind: 'new', key: open })}>{t('note.new')}</button>
        </>}
        <button className="btn ghost" type="button" onClick={(e) => hang(e.currentTarget)} {...{ popovertarget: 'view-menu' }}>{t('label.view')}</button>
        <div id="view-menu" className="menu" {...{ popover: 'auto' }}>
          <label className="only"><input type="checkbox" checked={place.only} onChange={(e) => change({ only: e.target.checked })} />{t('only')}</label>
          <label className="only"><input type="checkbox" checked={place.present} onChange={(e) => change({ present: e.target.checked })} />{t('present')}</label>
          <label className="only"><input type="checkbox" checked={moves} onChange={(e) => pickMotion(e.target.checked)} />{t('motion')}</label>
          <label className="only">{t('label.language')}<select className="lang" value={lang} onChange={(e) => pickLang(e.target.value)}>{LANGUAGES.map((l) => <option key={l.id} value={l.id} lang={l.id}>{l.name}</option>)}</select></label>
        </div>
      </div>
    </div></header>
    {lost && <p className="lost" role="status">{t('room.lost', { time: new Date(readAt).toLocaleTimeString(lang, { hour: '2-digit', minute: '2-digit' }) })}</p>}
    {station?.avatar_error && <div className="lost"><ProblemText problem={station.avatar_error} /></div>}
    {problem && <div className="lost"><ProblemText problem={problem} /></div>}
    <main>{owner ? (station ? <Personal key={open} station={station} live /> : <Shared key={open} team={team!} live />)
      : <div className="wrap">
        <h1 className="unseen">{t('title')}</h1>
        {!room.teams.length && <p className="calm">{t('room.empty')}<br /><code>python3 -m engine room register</code></p>}
        {room.teams.filter((p) => p.available).map((p) => <Wall key={p.project_id} team={p} />)}
        <Troubles teams={room.teams} />
      </div>}</main>
    <Dialogs dialog={dialog} onClose={() => setDialog(null)} />
  </WorldProvider>;
}
