import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import { asProblem, call } from './api';
import { Personal, Shared } from './Board';
import { Dialogs, ProblemText } from './Dialogs';
import { findOwner, isWhole, stationKey, stationsOf, wholeBoard, WorldProvider } from './room';
import type { Dialog, Owner, World } from './room';
import type { Problem, Room } from './types';
import { Troubles, Wall } from './Wall';
import { knownLang, LANGUAGES, needsYou, translator } from './words';

interface Place { view: 'wall' | 'crowd'; team: string; focus: string; only: boolean; present: boolean }

function readPlace(): Place {
  const q = new URLSearchParams(location.hash.slice(1));
  return { view: q.get('view') === 'crowd' ? 'crowd' : 'wall', team: q.get('team') || 'all', focus: q.get('focus') || '', only: q.get('only') === '1', present: q.get('present') === '1' };
}
function writePlace(p: Place): string {
  const q = new URLSearchParams({ view: p.view });
  if (p.team !== 'all') q.set('team', p.team);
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

/** The room, read again on every change the server reports and once a minute, since states age by themselves. */
function useRoom() {
  const [room, setRoom] = useState<Room | null>(null), [readAt, setReadAt] = useState(0), [lost, setLost] = useState(false);
  const text = useRef('');
  const reload = useCallback(async () => {
    try {
      const next = await call<Room>('GET', '/api/room'), raw = JSON.stringify(next);
      if (raw !== text.current) { text.current = raw; setRoom(next); }
      setReadAt(Date.now()); setLost(false);
    } catch { setLost(true); }
  }, []);
  useEffect(() => {
    let soon = 0;
    const events = new EventSource('/api/events'), hurry = () => { clearTimeout(soon); soon = window.setTimeout(reload, 150); };
    events.onopen = hurry;
    events.onerror = () => setLost(true);
    for (const name of ['board_updated', 'registry_updated']) events.addEventListener(name, hurry);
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

export function App() {
  const { room, readAt, lost, reload } = useRoom();
  const [place, setPlace] = useState(readPlace), [lang, setLang] = useState(firstLang), [now, setNow] = useState(Date.now);
  const [dialog, setDialog] = useState<Dialog | null>(null), [problem, setProblem] = useState<Problem | null>(null);
  const t = useMemo(() => translator(lang), [lang]);

  useEffect(() => { const tick = setInterval(() => setNow(Date.now()), 20000); return () => clearInterval(tick); }, []);
  useEffect(() => setNow(Date.now()), [room]);
  useEffect(() => { document.documentElement.lang = lang; document.title = t('title'); }, [lang, t]);
  useEffect(() => {
    history.replaceState(history.state, '', writePlace(place));
    const moved = () => { setDialog(null); setProblem(null); setPlace(readPlace()); };
    addEventListener('popstate', moved);
    return () => removeEventListener('popstate', moved);
  }, []);

  const change = (part: Partial<Place>, step = false) => {
    const next = { ...place, ...part };
    if (step) history.pushState({ inside: true }, '', writePlace(next)); else history.replaceState(history.state, '', writePlace(next));
    setProblem(null); setPlace(next);
  };
  const go: World['go'] = ({ team, focus }) => change(focus ? { focus } : { focus: '', view: 'crowd', team: team! }, true);
  const back = () => (history.state?.inside ? history.back() : change({ focus: '', team: 'all', view: 'wall' }));

  const boardKey = place.focus || (place.view === 'crowd' && place.team !== 'all' ? place.team : '');
  const owner = room && boardKey ? findOwner(room, boardKey) : null, open = owner?.key ?? '', burned = useBurned(owner);

  const backRef = useRef(back);
  backRef.current = back;
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape' && !document.querySelector('dialog[open]')) backRef.current(); };
    addEventListener('keydown', esc);
    return () => removeEventListener('keydown', esc);
  }, [open]);
  // Into a board: the top of the page and its Back button. Out of it: the miniature it was opened from.
  const was = useRef('');
  useLayoutEffect(() => {
    document.documentElement.classList.toggle('full', !!open);
    const from = was.current;
    was.current = open;
    if (open && open !== from) {
      scrollTo(0, 0);
      if (history.state?.inside) document.querySelector<HTMLElement>('[data-back]')?.focus({ preventScroll: true });
      const tabs = document.querySelector<HTMLElement>('.mates'), tab = tabs?.querySelector<HTMLElement>('[aria-current=true]');
      if (tabs && tab && tab.offsetLeft + tab.offsetWidth > tabs.offsetLeft + tabs.clientWidth) tabs.scrollLeft = tab.offsetLeft - tabs.offsetLeft - 40;
    }
    if (!open && from) {
      const el = document.querySelector<HTMLElement>('main [data-open="' + CSS.escape(from) + '"], main [data-project="' + CSS.escape(from) + '"]');
      el?.scrollIntoView({ block: 'center' }); el?.focus({ preventScroll: true });
    }
  }, [open]);

  if (!room) return <main className="wrap"><p className="calm">{lost ? t('problem.offline') : t('room.loading')}</p></main>;

  const world: World = { t, now, room, only: place.only, present: place.present, team: place.team, open: setDialog, go, reload, complain: (e) => setProblem(asProblem(e)) };
  const pickLang = (id: string) => { setLang(id); try { localStorage.setItem('room-lang', id); } catch { /* storage is off: this visit only */ } };
  const languages = <select className="lang" aria-label={t('label.language')} value={lang} onChange={(e) => pickLang(e.target.value)}>{LANGUAGES.map((l) => <option key={l.id} value={l.id} lang={l.id}>{l.name}</option>)}</select>;
  const present = <label className="only"><input type="checkbox" checked={place.present} onChange={(e) => change({ present: e.target.checked })} />{t('present')}</label>;
  const known = room.teams.some((p) => p.project_id === place.team), teams = known ? room.teams.filter((p) => p.project_id === place.team) : room.teams;
  const station = room.stations.filter(isWhole).find((s) => stationKey(s) === open), team = owner && room.teams.find((p) => p.project_id === owner.pid);

  return <WorldProvider value={world}>
    <header className="top"><div className="wrap">{owner && team ? <>
      <button className="btn ghost" type="button" data-back onClick={back}>{t('back')}</button>
      <nav className="mates" aria-label={t('label.boards')}>
        <button type="button" aria-current={!station} disabled={!wholeBoard(team)} onClick={() => go({ team: team.project_id })}>{team.name}</button>
        {stationsOf(room, team.project_id).map((s) => <button key={s.advisor} type="button" aria-current={s === station} title={t('state.' + s.state.effective_state)} onClick={() => go({ focus: stationKey(s) })}
          style={needsYou(s.state) ? { '--c': room.state_colors[s.state.effective_state] } as CSSProperties : undefined}>{s.name}</button>)}
      </nav>
      <div className="row push">
        {present}
        <button className="btn ghost" type="button" onClick={() => setDialog({ kind: 'archive', key: open })}>{t('archive')}{burned > 0 && <span className="burned">{t('archive.burned', { n: burned })}</span>}</button>
        <button className="btn" type="button" disabled={!!owner.data.damaged} onClick={() => setDialog({ kind: 'new', key: open })}>{t('note.new')}</button>
        {languages}
      </div>
    </> : <>
      <h1>{t('title')}</h1>
      <fieldset className="seg views" aria-label={t('label.view')}>{(['wall', 'crowd'] as const).map((v) => <label key={v}><input type="radio" name="view" checked={place.view === v} onChange={() => change({ view: v, focus: '' })} /><span>{t('view.' + v)}</span></label>)}</fieldset>
      <fieldset className="seg push" aria-label={t('label.project')}>{[{ project_id: 'all', name: t('project.all') }, ...room.teams].map((p) => <label key={p.project_id}><input type="radio" name="team" checked={(known ? place.team : 'all') === p.project_id} onChange={() => change({ team: p.project_id, focus: '' }, place.view === 'crowd')} /><span>{p.name}</span></label>)}</fieldset>
      <label className="only"><input type="checkbox" checked={place.only} onChange={(e) => change({ only: e.target.checked })} />{t('only')}</label>
      {present}
      {languages}
    </>}</div></header>
    {lost && <p className="lost" role="status">{t('room.lost', { time: new Date(readAt).toLocaleTimeString(lang, { hour: '2-digit', minute: '2-digit' }) })}</p>}
    {station?.avatar_error && <div className="lost"><ProblemText problem={station.avatar_error} /></div>}
    {problem && <div className="lost"><ProblemText problem={problem} /></div>}
    <main>{owner ? (station ? <Personal key={open} station={station} live /> : <Shared key={open} team={team!} live />)
      : <div className="wrap">
        {!room.teams.length && <p className="calm">{t('room.empty')}<br /><code>python3 -m engine room register</code></p>}
        {place.view === 'wall' ? teams.filter((p) => p.available).map((p) => <Wall key={p.project_id} team={p} />)
          : <div className="stack">{teams.map((p) => <Shared key={p.project_id} team={p} live />)}</div>}
        <Troubles teams={teams} />
      </div>}</main>
    <Dialogs dialog={dialog} onClose={() => setDialog(null)} />
  </WorldProvider>;
}
