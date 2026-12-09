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

export function planTrip({ origin, destination, departure, loadLb, intervalMiles }) {
  return request('/api/plan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      origin_lat: origin.lat,
      origin_lon: origin.lon,
      destination_lat: destination.lat,
      destination_lon: destination.lon,
      departure: new Date(departure).toISOString(),
      load_lb: loadLb,
      interval_miles: intervalMiles,
    }),
  })
}
