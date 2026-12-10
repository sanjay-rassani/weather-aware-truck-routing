async function request(url, options) {
  let response
  try {
    response = await fetch(url, options)
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new ApiError('Cannot reach the server. Check your connection and try again.')
  }
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new ApiError(body.error || `Request failed (${response.status}).`, body.fields)
  }
  return body
}

export class ApiError extends Error {
  constructor(message, fields = {}) {
    super(message)
    this.fields = fields
  }
}

export function searchPlaces(query, signal) {
  return request(`/api/geocode?q=${encodeURIComponent(query)}`, { signal }).then((body) => body.results)
}

function postJson(url, body) {
  return request(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
}

// Planning takes two calls. /api/forecasts says which Open-Meteo forecasts the trip needs; the
// browser fetches them from its own IP (each visitor has their own free quota, whereas a cloud
// host's shared IP is often already over it), then /api/plan scores the routes with them.
// If the server has a paid Open-Meteo key, it answers source "server" and fetches them itself.
export async function planTrip({ origin, destination, departure, loadLb, intervalMiles }, onStatus = () => {}) {
  const trip = {
    origin_lat: origin.lat,
    origin_lon: origin.lon,
    destination_lat: destination.lat,
    destination_lon: destination.lon,
    departure: new Date(departure).toISOString(),
    load_lb: loadLb,
    interval_miles: intervalMiles,
  }
  const needed = await postJson('/api/forecasts', trip)
  const forecasts = needed.source === 'browser' ? await fetchForecasts(needed, onStatus) : undefined
  return postJson('/api/plan', { ...trip, forecasts })
}

const PARALLEL_BATCHES = 2
const RATE_LIMIT_WAIT_MS = 61_000 // Open-Meteo's free tier allows 600 locations per minute

// Batches go out in order, two at a time. The server lists checkpoint cells first and heatmap
// cells last, so if the quota runs out, the heatmap loses edge cells before any route loses
// its risk data. A very long trip can need more than a minute's quota: on the first rate
// limit we wait for the next minute once, then carry on.
async function fetchForecasts({ url, params, cells, batch_size: batchSize }, onStatus) {
  const batches = []
  for (let i = 0; i < cells.length; i += batchSize) batches.push(cells.slice(i, i + batchSize))
  const forecasts = []
  let firstError = null
  let waited = false
  for (let i = 0; i < batches.length; i += PARALLEL_BATCHES) {
    const group = batches.slice(i, i + PARALLEL_BATCHES)
    let results = await Promise.allSettled(group.map((batch) => fetchForecastBatch(url, params, batch)))
    if (!waited && results.some((result) => result.reason?.rateLimited)) {
      waited = true
      onStatus("Long trip: waiting for Open-Meteo's free per-minute limit to reset (about a minute)…")
      await new Promise((resolve) => setTimeout(resolve, RATE_LIMIT_WAIT_MS))
      onStatus('Checking the rest of the forecast…')
      results = await Promise.allSettled(group.map((batch) => fetchForecastBatch(url, params, batch)))
    }
    for (const result of results) {
      if (result.status === 'fulfilled') forecasts.push(...result.value)
      else firstError ??= result.reason
    }
  }
  if (!forecasts.length) throw firstError // nothing came back: report why
  return forecasts // a failed batch only leaves those cells Unknown, as on the server
}

async function fetchForecastBatch(url, params, cells) {
  const query = new URLSearchParams({
    ...params,
    latitude: cells.map(([lat]) => lat).join(','),
    longitude: cells.map(([, lon]) => lon).join(','),
  })
  let response
  try {
    response = await fetch(`${url}?${query}`)
  } catch {
    throw new ApiError('Cannot reach the weather service (Open-Meteo). Check your connection and try again.')
  }
  const data = await response.json().catch(() => null)
  if (response.status === 429) {
    const error = new ApiError('Open-Meteo rate limit reached for your network. Please try again in a minute.')
    error.rateLimited = true
    throw error
  }
  if (!response.ok || !data || data.error) {
    throw new ApiError(`Weather service error: ${data?.reason || `request failed (${response.status})`}.`)
  }
  const locations = Array.isArray(data) ? data : [data]
  if (locations.length !== cells.length) throw new ApiError('Weather service returned an unexpected response.')

  // Send back only the variables we asked for, tagged with the cell we asked about (Open-Meteo
  // reports its own model grid point instead).
  const variables = params.hourly.split(',')
  return locations.map((location, i) => ({
    lat: cells[i][0],
    lon: cells[i][1],
    hourly: Object.fromEntries(variables.map((name) => [name, location.hourly?.[name]])),
  }))
}
