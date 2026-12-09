import type { Scoreboard, SourceScore, Unit } from '@/lib/types'

// Days of paired hours before the board states a winner (pipeline MIN_DAYS_FOR_VERDICT).
const VERDICT_DAYS = 30

// An error is a temperature difference, so converting it scales without the 32 degree offset.
function err(v: number | null | undefined, unit: Unit): string {
  if (v === null || v === undefined) return 'n/a'
  return `${(unit === 'F' ? v : (v * 5) / 9).toFixed(1)}°`
}

// NWS against our model, as the hourly pipeline last scored them. Numbers only, no color: the
// table is the honest form for a handful of values that a person compares row by row.
export function ScoresPanel({ board, failed, unit }: { board: Scoreboard | null; failed: boolean; unit: Unit }) {
  const nws: SourceScore | undefined = board?.by_source.nws
  const ours: SourceScore | undefined = board?.by_source.model
  const leads = Object.keys(nws?.by_lead ?? ours?.by_lead ?? {})
  const scored = board !== null && board.pairs > 0 && nws && ours
  return (
    <section className="panel scores-panel" data-testid="scores" aria-labelledby="scores-h">
      <h2 id="scores-h" className="panel-kicker">Forecast accuracy</h2>
      {failed ? (
        <p className="muted" data-testid="scores-status">Accuracy scores are unavailable right now.</p>
      ) : !board ? (
        <p className="muted" data-testid="scores-status">No accuracy scores are published here yet.</p>
      ) : (
        <>
          <p className="scores-status" data-testid="scores-status">
            {board.status === 'scored'
              ? `Scored over ${board.days.toFixed(0)} days and ${board.pairs.toLocaleString()} paired hours.`
              : scored
                ? `Collecting: ${board.pairs.toLocaleString()} paired hours over ${board.days.toFixed(1)} of ${VERDICT_DAYS} days, so no verdict yet.`
                : 'Collecting: hours are scored about 3 hours after they pass, once observations arrive.'}
          </p>
          {scored && (
            <div className="table-scroll" tabIndex={0} role="region" aria-label="Forecast error by lead time">
              <table>
                <caption className="muted">Average miss in degrees (mean absolute error), lower is better</caption>
                <thead>
                  <tr><th scope="col">Hours ahead</th><th scope="col">NWS</th><th scope="col">Our model</th></tr>
                </thead>
                <tbody>
                  {leads.map((k) => (
                    <tr key={k}><th scope="row">{k}</th><td>{err(nws.by_lead[k], unit)}</td><td>{err(ours.by_lead[k], unit)}</td></tr>
                  ))}
                  <tr className="total" data-testid="scores-total"><th scope="row">All</th><td>{err(nws.mae_f, unit)}</td><td>{err(ours.mae_f, unit)}</td></tr>
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  )
}
