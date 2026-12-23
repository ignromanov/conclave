import { Opener, Personal, Role, Shared, Since, Tag } from './Board';
import { ProblemText } from './Dialogs';
import { stationKey, stationsOf, useWorld, wholeBoard } from './room';
import type { BoardData, Team } from './types';
import { boardDate, needsYou, said } from './words';

export function Wall({ team }: { team: Team }) {
  const { t, room, only, present, go } = useWorld();
  const all = stationsOf(room, team.project_id), waiting = all.filter((s) => needsYou(s.state)).length, board = wholeBoard(team);
  const here = t('project.here', { n: all.filter((s) => s.state.effective_state !== 'offline').length, total: all.length });
  return <section className="project">
    <header><h2>{team.name}</h2><p>{here}{waiting > 0 && ', ' + t('project.needs', { n: waiting })}</p></header>
    <div className="grid">
      {board && <article className="mini"><Shared team={team} live={false} /><div className="cap">
        <div className="row"><h3 className="who">{t('project.board')}</h3><Fresh board={board} /></div>
        <p className="say">{board.summary.body || t('project.nosummary')}</p>
      </div><button className="open" type="button" data-project={team.project_id} aria-label={t('project.open', { name: team.name })} onClick={() => go({ team: team.project_id })} /></article>}
      {stationsOf(room, team.project_id, only).map((s) => <article key={s.advisor} className="mini"><Personal station={s} live={false} /><div className="cap">
        <div className="row"><h3 className="who">{s.name}</h3><Tag station={s} /><Since station={s} /></div>
        <Role station={s} as="p" />
        {!present && <p className="say">{said(t, s.state, s.theme.motto)}</p>}
        <Fresh board={s} />
        {s.avatar_error && <p className="fresh">{t('problem.' + s.avatar_error.code)}</p>}
      </div><Opener station={s} /></article>)}
    </div>
  </section>;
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
