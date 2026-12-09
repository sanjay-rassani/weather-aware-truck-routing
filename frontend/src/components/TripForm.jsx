import { useState } from 'react'
import { toLocalInputValue } from '../display.js'
import PlaceInput from './PlaceInput.jsx'

const INTERVALS = [10, 25, 50]
const MAX_LOAD_LB = 80_000
const MAX_DAYS_AHEAD = 7

function nextHour() {
  const date = new Date()
  date.setHours(date.getHours() + 1, 0, 0, 0)
  return date
}

export default function TripForm({ onSubmit, loading, serverFields }) {
  const [origin, setOrigin] = useState(null)
  const [destination, setDestination] = useState(null)
  const [departure, setDeparture] = useState(() => toLocalInputValue(nextHour()))
  const [loadLb, setLoadLb] = useState('35000')
  const [intervalMiles, setIntervalMiles] = useState(25)
  const [errors, setErrors] = useState({})
  const [limits] = useState(() => ({
    min: toLocalInputValue(new Date()),
    max: toLocalInputValue(new Date(Date.now() + MAX_DAYS_AHEAD * 24 * 3600 * 1000)),
  }))

  function validate() {
    const found = {}
    if (!origin) found.origin = 'Choose an origin from the suggestions.'
    if (!destination) found.destination = 'Choose a destination from the suggestions.'
    const load = Number(loadLb)
    if (loadLb === '' || !Number.isInteger(load) || load < 0 || load > MAX_LOAD_LB) {
      found.loadLb = `Enter a whole number from 0 to ${MAX_LOAD_LB.toLocaleString()} lb.`
    }
    const when = new Date(departure)
    const latest = Date.now() + MAX_DAYS_AHEAD * 24 * 3600 * 1000
    if (Number.isNaN(when.getTime())) found.departure = 'Enter a departure date and time.'
    else if (when.getTime() < Date.now() - 3600 * 1000) found.departure = 'Departure cannot be in the past.'
    else if (when.getTime() > latest) found.departure = `Departure must be within ${MAX_DAYS_AHEAD} days.`
    return found
  }

  function handleSubmit(event) {
    event.preventDefault()
    const found = validate()
    setErrors(found)
    if (Object.keys(found).length === 0) {
      onSubmit({ origin, destination, departure, loadLb: Number(loadLb), intervalMiles })
    }
  }

  // Server-side errors are keyed by API field; show them next to the matching input.
  const fieldError = (name, apiNames) => errors[name] || apiNames.map((key) => serverFields?.[key]).find(Boolean)

  return (
    <form className="trip-form" onSubmit={handleSubmit} noValidate>
      <PlaceInput
        label="Origin"
        placeholder="City or address"
        value={origin}
        onChange={setOrigin}
        error={fieldError('origin', ['origin_lat', 'origin_lon'])}
      />
      <PlaceInput
        label="Destination"
        placeholder="City or address"
        value={destination}
        onChange={setDestination}
        error={fieldError('destination', ['destination_lat', 'destination_lon'])}
      />

      <div className="field-row">
        <div className="field">
          <label htmlFor="departure">Departure</label>
          <input
            id="departure"
            type="datetime-local"
            value={departure}
            min={limits.min}
            max={limits.max}
            onChange={(event) => setDeparture(event.target.value)}
            aria-invalid={Boolean(fieldError('departure', ['departure']))}
          />
          {fieldError('departure', ['departure']) && <p className="field-error">{fieldError('departure', ['departure'])}</p>}
        </div>
        <div className="field">
          <label htmlFor="load">Load weight</label>
          <div className="input-suffix">
            <input
              id="load"
              type="number"
              inputMode="numeric"
              min="0"
              max={MAX_LOAD_LB}
              step="1000"
              value={loadLb}
              onChange={(event) => setLoadLb(event.target.value)}
              aria-invalid={Boolean(fieldError('loadLb', ['load_lb']))}
            />
            <span>lb</span>
          </div>
          {fieldError('loadLb', ['load_lb']) && <p className="field-error">{fieldError('loadLb', ['load_lb'])}</p>}
        </div>
      </div>

      <fieldset className="field">
        <legend>Weather checkpoint every</legend>
        <div className="segmented">
          {INTERVALS.map((miles) => (
            <label key={miles} className={intervalMiles === miles ? 'selected' : ''}>
              <input
                type="radio"
                name="interval"
                value={miles}
                checked={intervalMiles === miles}
                onChange={() => setIntervalMiles(miles)}
              />
              {miles} mi
            </label>
          ))}
        </div>
      </fieldset>

      <button className="primary" type="submit" disabled={loading}>
        {loading ? 'Checking weather along routes…' : 'Find safest route'}
      </button>
    </form>
  )
}
