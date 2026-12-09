import {
  RISK_COLORS,
  RISK_LEVELS,
  ROUTE_COLORS,
  formatDuration,
  formatMiles,
  formatNumber,
  formatTime,
  riskColor,
  timeZoneName,
} from '../display.js'

export default function RouteList({ plan, selectedId, onSelectRoute, selectedCheckpoint, onSelectCheckpoint }) {
  const recommended = plan.routes.find((route) => route.id === plan.recommendation.route_id)
  const fastest = Math.min(...plan.routes.map((route) => route.summary.duration_hours))
  const selected = plan.routes.find((route) => route.id === selectedId) ?? recommended

  return (
    <section className="results" aria-label="Route results">
      <div className="recommendation">
        <p className="eyebrow">Recommended</p>
        <h2>
          <span className="route-dot" style={{ background: ROUTE_COLORS[recommended.id] }} />
          {recommended.name}
          <span className="roads">{recommended.roads}</span>
        </h2>
        <ul className="reasons">
          {plan.recommendation.reasons.map((reason) => <li key={reason}>{reason}</li>)}
        </ul>
        <p className="ranking-rule">
          Ranked by No Travel miles → Severe miles → High miles → average risk → travel time.
        </p>
      </div>

      {plan.warnings.length > 0 && (
        <ul className="warnings">
          {plan.warnings.map((warning) => <li key={warning}>{warning}</li>)}
        </ul>
      )}

      <div className="route-cards">
        {[...plan.routes].sort((a, b) => a.rank - b.rank).map((route) => (
          <RouteCard
            key={route.id}
            route={route}
            selected={route.id === selected.id}
            recommended={route.id === recommended.id}
            extraHours={route.summary.duration_hours - fastest}
            onSelect={() => onSelectRoute(route.id)}
          />
        ))}
      </div>

      <CheckpointTable
        route={selected}
        selectedIndex={selectedCheckpoint?.routeId === selected.id ? selectedCheckpoint.index : null}
        onSelect={(index) => onSelectCheckpoint({ routeId: selected.id, index })}
      />
    </section>
  )
}

function RouteCard({ route, selected, recommended, extraHours, onSelect }) {
  const { summary } = route
  return (
    <button
      type="button"
      className={`route-card ${selected ? 'selected' : ''}`}
      style={{ '--route-color': ROUTE_COLORS[route.id] }}
      onClick={onSelect}
      aria-pressed={selected}
    >
      <div className="route-card-head">
        <span className="route-dot" />
        <strong>{route.name}</strong>
        {recommended && <span className="badge">Recommended</span>}
        {route.via_waypoint && (
          <span className="badge muted" title="Generated through an extra waypoint">
            Detour{extraHours >= 0.05 ? ` · +${formatDuration(extraHours)}` : ''}
          </span>
        )}
        <span className="rank">#{route.rank}</span>
      </div>
      <p className="roads">{route.roads}</p>
      <dl className="stats">
        <div><dt>Time</dt><dd>{formatDuration(summary.duration_hours)}</dd></div>
        <div><dt>Distance</dt><dd>{formatMiles(summary.distance_miles)}</dd></div>
        <div><dt>Arrive</dt><dd>{formatTime(route.arrival)}</dd></div>
        <div><dt>Severe</dt><dd className={summary.severe_miles ? 'bad' : ''}>{formatMiles(summary.severe_miles)}</dd></div>
        <div><dt>High</dt><dd className={summary.high_miles ? 'warn' : ''}>{formatMiles(summary.high_miles)}</dd></div>
        <div>
          <dt>Avg risk</dt>
          <dd>{summary.average_risk == null ? '—' : `${summary.average_risk.toFixed(2)} / 4`}</dd>
        </div>
      </dl>
      {summary.no_travel_miles > 0 && (
        <p className="no-travel">⚠ {formatMiles(summary.no_travel_miles)} in No Travel conditions</p>
      )}
      <RiskBar distribution={summary.distribution} total={summary.distance_miles} />
    </button>
  )
}

function RiskBar({ distribution, total }) {
  const levels = [...RISK_LEVELS, 'Unknown'].filter((level) => distribution[level] > 0)
  const sum = levels.reduce((acc, level) => acc + distribution[level], 0) || total
  return (
    <div className="risk-bar-wrap">
      <div className="risk-bar" role="img" aria-label={levels.map((l) => `${l} ${formatMiles(distribution[l])}`).join(', ')}>
        {levels.map((level) => (
          <span
            key={level}
            style={{ width: `${(distribution[level] / sum) * 100}%`, background: RISK_COLORS[level] }}
            title={`${level}: ${formatMiles(distribution[level])}`}
          />
        ))}
      </div>
      <p className="risk-bar-legend">
        {levels.map((level) => (
          <span key={level}><i style={{ background: RISK_COLORS[level] }} />{level} {formatMiles(distribution[level])}</span>
        ))}
      </p>
    </div>
  )
}

function CheckpointTable({ route, selectedIndex, onSelect }) {
  return (
    <div className="checkpoints">
      <h3>
        {route.name} checkpoints <span>{route.checkpoints.length} · times in {timeZoneName()}</span>
      </h3>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">Mile</th>
              <th scope="col">ETA</th>
              <th scope="col">Wind</th>
              <th scope="col">Rain</th>
              <th scope="col">Snow</th>
              <th scope="col">Risk</th>
            </tr>
          </thead>
          <tbody>
            {route.checkpoints.map((checkpoint, index) => (
              <CheckpointRow
                key={checkpoint.mile}
                checkpoint={checkpoint}
                selected={index === selectedIndex}
                onSelect={() => onSelect(index)}
              />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function CheckpointRow({ checkpoint, selected, onSelect }) {
  const { weather } = checkpoint
  return (
    <>
      <tr
        className={selected ? 'selected' : ''}
        onClick={onSelect}
        tabIndex={0}
        onKeyDown={(event) => (event.key === 'Enter' || event.key === ' ') && (event.preventDefault(), onSelect())}
        aria-selected={selected}
      >
        <td>{Math.round(checkpoint.mile)}</td>
        <td>{formatTime(checkpoint.eta)}</td>
        <td>{formatNumber(weather.wind_mph, 'mph', 0)}</td>
        <td>{formatNumber(weather.rain_in_hr, 'in', 2)}</td>
        <td>{formatNumber(weather.snow_in_hr, 'in', 1)}</td>
        <td><span className="risk-pill" style={{ '--risk': riskColor(checkpoint.risk) }}>{checkpoint.risk}</span></td>
      </tr>
      {selected && (
        <tr className="reason-row">
          <td colSpan={6}>
            <ul>{checkpoint.reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>
            {weather.gust_mph != null && <p className="gust-note">Gusts {weather.gust_mph.toFixed(0)} mph (shown for context; risk uses sustained wind).</p>}
          </td>
        </tr>
      )}
    </>
  )
}
