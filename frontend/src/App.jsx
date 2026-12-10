import { useState } from 'react'
import { ApiError, planTrip } from './api.js'
import ForecastSlider from './components/ForecastSlider.jsx'
import RouteList from './components/RouteList.jsx'
import RouteMap from './components/RouteMap.jsx'
import TripForm from './components/TripForm.jsx'

const PLANNING_MESSAGE = 'Finding routes and checking the forecast at every checkpoint…'

export default function App() {
  const [plan, setPlan] = useState(null)
  const [loading, setLoading] = useState(false) // false, or the status message to show
  const [error, setError] = useState(null)
  const [selectedId, setSelectedId] = useState(null)
  const [hour, setHour] = useState(0)
  const [selectedCheckpoint, setSelectedCheckpoint] = useState(null)

  async function handleSubmit(trip) {
    setLoading(PLANNING_MESSAGE)
    setError(null)
    try {
      const result = await planTrip(trip, setLoading)
      setPlan(result)
      setSelectedId(result.recommendation.route_id)
      setHour(0)
      setSelectedCheckpoint(null)
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError('Something went wrong. Please try again.'))
    } finally {
      setLoading(false)
    }
  }

  function selectRoute(id) {
    setSelectedId(id)
    setSelectedCheckpoint(null)
  }

  function selectCheckpoint(checkpoint) {
    setSelectedId(checkpoint.routeId)
    setSelectedCheckpoint(checkpoint)
  }

  return (
    <div className="app">
      <aside className="sidebar">
        <header className="brand">
          <h1>Weather-Aware Truck Routing</h1>
          <p>Compare three routes by the forecast your truck will actually drive through.</p>
        </header>
        <TripForm onSubmit={handleSubmit} loading={Boolean(loading)} serverFields={error?.fields} />
        {error && <div className="alert" role="alert">{error.message}</div>}
        {plan && (
          <RouteList
            plan={plan}
            selectedId={selectedId}
            onSelectRoute={selectRoute}
            selectedCheckpoint={selectedCheckpoint}
            onSelectCheckpoint={selectCheckpoint}
          />
        )}
      </aside>

      <main className="map-panel">
        <RouteMap
          plan={plan}
          selectedId={selectedId}
          onSelectRoute={selectRoute}
          hour={hour}
          selectedCheckpoint={selectedCheckpoint}
          onSelectCheckpoint={selectCheckpoint}
        />
        {plan && (
          <ForecastSlider
            hour={hour}
            onChange={setHour}
            departure={plan.departure}
            longestTripHours={Math.max(...plan.routes.map((route) => route.summary.duration_hours))}
          />
        )}
        {loading && (
          <div className="map-overlay" role="status">
            <span className="spinner" aria-hidden="true" />
            {loading}
          </div>
        )}
        {!plan && !loading && (
          <div className="map-hint">Enter a trip to compare three routes by weather risk.</div>
        )}
      </main>
    </div>
  )
}
