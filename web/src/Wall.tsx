import type { CSSProperties } from 'react';
import { Opener, Personal, Role, Shared, Since, Tag } from './Board';
import { ProblemText } from './Dialogs';
import { shownItems, stationKey, stationsOf, useWorld, wholeBoard } from './room';
import type { BoardData, Station, Team } from './types';
import { boardDate, needsYou, nextStep, said } from './words';

/** One project is one row: the shared board, then everybody who works there. */
export function Wall({ team }: { team: Team }) {
  const { t, room, only, present, go } = useWorld();
  const all = stationsOf(room, team.project_id), board = wholeBoard(team);
  const here = t('project.here', { n: all.filter((s) => s.state.effective_state !== 'offline').length, total: all.length });
  return <section className="project">
    <header><h2>{team.name}</h2><p>{here}</p>
      {all.filter((s) => needsYou(s.state)).map((s) => <button key={s.advisor} className="ask" type="button" onClick={() => go(stationKey(s))}
        style={{ '--c': room.state_colors[s.state.effective_state] } as CSSProperties}><b>{s.name}</b> {!present && s.state.speech || t('state.' + s.state.effective_state)}</button>)}
    </header>
    <div className={board ? 'crew' : 'crew alone'}>
      {board && <article className="mini"><Shared team={team} live={false} /><div className="cap">
        <div className="row"><h3 className="who">{t('project.board')}</h3><Fresh board={board} /></div>
        <p className="say">{board.summary.body || t('project.nosummary')}</p>
      </div><button className="open" type="button" data-project={team.project_id} aria-label={t('project.open', { name: team.name })} onClick={() => go(team.project_id)} /></article>}
      <div className="people">{stationsOf(room, team.project_id, only).map((s) => <Person key={s.advisor} station={s} />)}</div>
    </div>
  </section>;
}
function Person({ station: s }: { station: Station }) {
  const { t, present } = useWorld(), next = nextStep(shownItems(s, present));
  // Of somebody who left, the caption already says so; only a motto adds anything.
  const words = present ? '' : s.state.effective_state === 'offline' ? s.theme.motto : said(t, s.state, s.theme.motto);
  return <article className="mini"><Personal station={s} live={false} /><div className="cap">
    <div className="row"><h3 className="who">{s.name}</h3><Tag station={s} /></div>
    <Role station={s} as="p" />
    {next && <p className="next"><b>{t('next')}</b> {next}</p>}
    {words && <p className="say">{words}</p>}
    <p className="fresh"><Since station={s} /></p>
    <Fresh board={s} />
    {s.avatar_error && <p className="fresh">{t('problem.' + s.avatar_error.code)}</p>}
  </div><Opener station={s} /></article>;
}
function Fresh({ board }: { board: BoardData }) {
  const { t, now } = useWorld();
  const n = board.counts.expired_unread, text = [boardDate(t, board, now), n > 0 && t('archive.burned', { n })].filter(Boolean).join(', ');
  return text ? <span className="fresh">{text}</span> : null;
}
/** What the room could not show, said out loud. */
export function Troubles({ teams }: { teams: Team[] }) {
  const { t, room } = useWorld();
  return <>{teams.map((p) => !p.available
    ? <div key={p.project_id} className="missing"><b>{p.name}</b><span>{t('project.missing')}</span><code>{p.data_root}</code></div>
    : p.project_board?.error && <div key={p.project_id} className="missing"><b>{p.name}</b><ProblemText problem={p.project_board.error} /></div>)}
  {room.stations.map((s) => s.error && teams.some((p) => p.project_id === s.project_id)
    && <div key={stationKey(s)} className="missing"><b>{s.name}</b><ProblemText problem={s.error} /></div>)}</>;
}
