import { useEffect, useRef, useState } from 'react'
import { LngLatBounds, Map, NavigationControl, Popup, setWorkerUrl } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import { RISK_COLORS, RISK_LEVELS, ROUTE_COLORS, formatNumber, formatTime, riskColor } from '../display.js'

// MapLibre looks for its worker next to its own script, which doesn't exist once Vite bundles it.
setWorkerUrl(workerUrl)

const STYLE_URL = 'https://tiles.openfreemap.org/styles/positron'
const US_VIEW = { center: [-97, 38.5], zoom: 3.3 }
const EMPTY = { type: 'FeatureCollection', features: [] }

// Heatmap cells sit on a 0.2° grid, roughly 0.2–0.3° apart along the corridor. A circle's pixel
// radius doubles with each zoom level, so neighbouring blurred circles overlap by the same amount
// at every zoom and blend into a continuous field.
const CELL_SPACING_DEG = 0.3
const RADIUS_AT_ZOOM_0 = CELL_SPACING_DEG * (512 / 360) * 1.5

export default function RouteMap({ plan, selectedId, onSelectRoute, hour, selectedCheckpoint, onSelectCheckpoint }) {
  const containerRef = useRef(null)
  const mapRef = useRef(null)
  const popupRef = useRef(null)
  const [ready, setReady] = useState(false)
  const handlers = useRef({})

  useEffect(() => {
    handlers.current = { onSelectRoute, onSelectCheckpoint }
  })

  // Create the map once. Event handlers read the latest callbacks through `handlers`.
  useEffect(() => {
    const map = new Map({ container: containerRef.current, style: STYLE_URL, ...US_VIEW, attributionControl: { compact: true } })
    map.addControl(new NavigationControl({ showCompass: false }), 'top-right')
    map.on('load', () => {
      addLayers(map)
      setReady(true)
    })
    map.on('click', 'checkpoints', (event) => {
      const { routeId, index } = event.features[0].properties
      handlers.current.onSelectCheckpoint({ routeId, index })
    })
    map.on('click', 'route-hit', (event) => {
      if (map.queryRenderedFeatures(event.point, { layers: ['checkpoints'] }).length) return  // checkpoint wins
      handlers.current.onSelectRoute(event.features[0].properties.id)
    })
    for (const layer of ['checkpoints', 'route-hit']) {
      map.on('mouseenter', layer, () => { map.getCanvas().style.cursor = 'pointer' })
      map.on('mouseleave', layer, () => { map.getCanvas().style.cursor = '' })
    }
    mapRef.current = map
    return () => map.remove()
  }, [])

  // New plan: replace route, checkpoint and heatmap data, then frame all routes.
  useEffect(() => {
    const map = mapRef.current
    if (!ready) return
    popupRef.current?.remove()
    map.getSource('routes').setData(plan ? routeFeatures(plan) : EMPTY)
    map.getSource('checkpoints').setData(plan ? checkpointFeatures(plan) : EMPTY)
    map.getSource('heatmap').setData(plan ? heatmapFeatures(plan) : EMPTY)
    if (plan) {
      const bounds = new LngLatBounds()
      plan.routes.forEach((route) => route.geometry.coordinates.forEach((c) => bounds.extend(c)))
      const bottom = Math.min(210, map.getContainer().clientHeight * 0.4)  // keep routes clear of the slider
      map.fitBounds(bounds, { padding: { top: 50, bottom, left: 50, right: 50 }, duration: 800 })
    }
  }, [plan, ready])

  // Selection only changes filters and paint properties: no data is re-uploaded.
  useEffect(() => {
    const map = mapRef.current
    if (!ready) return
    const id = selectedId ?? ''
    map.setFilter('route-selected-casing', ['==', ['get', 'id'], id])
    map.setFilter('route-selected', ['==', ['get', 'id'], id])
    map.setPaintProperty('checkpoints', 'circle-radius', ['case', ['==', ['get', 'routeId'], id], 6, 3.5])
    map.setPaintProperty('checkpoints', 'circle-opacity', ['case', ['==', ['get', 'routeId'], id], 1, 0.55])
    map.setLayoutProperty('checkpoints', 'circle-sort-key', ['case', ['==', ['get', 'routeId'], id], 1, 0])
  }, [selectedId, ready])

  // Forecast slider: recolour the heatmap on the GPU and move the truck markers.
  useEffect(() => {
    const map = mapRef.current
    if (!ready) return
    map.setPaintProperty('heatmap', 'circle-color', heatColorAt(hour))
    map.getSource('trucks').setData(plan ? truckFeatures(plan, hour) : EMPTY)
  }, [hour, plan, ready])

  // Selected checkpoint: open its popup and bring it into view.
  useEffect(() => {
    const map = mapRef.current
    popupRef.current?.remove()
    if (!ready || !plan || !selectedCheckpoint) return
    const route = plan.routes.find((r) => r.id === selectedCheckpoint.routeId)
    const checkpoint = route?.checkpoints[selectedCheckpoint.index]
    if (!checkpoint) return
    const lngLat = [checkpoint.lon, checkpoint.lat]
    popupRef.current = new Popup({ maxWidth: '250px', offset: 10 })
      .setLngLat(lngLat)
      .setHTML(popupHtml(route, checkpoint))
      .addTo(map)
    if (!map.getBounds().contains(lngLat)) map.easeTo({ center: lngLat, duration: 600 })
  }, [selectedCheckpoint, plan, ready])

  return <div ref={containerRef} className="map" role="region" aria-label="Route map" />
}

function addLayers(map) {
  // Draw the heatmap under the basemap's labels so place names stay readable.
  const firstLabel = map.getStyle().layers.find((layer) => layer.type === 'symbol')?.id
  for (const id of ['routes', 'checkpoints', 'heatmap', 'trucks']) {
    map.addSource(id, { type: 'geojson', data: EMPTY })
  }
  map.addLayer({
    id: 'heatmap',
    type: 'circle',
    source: 'heatmap',
    paint: {
      'circle-radius': ['interpolate', ['exponential', 2], ['zoom'], 0, RADIUS_AT_ZOOM_0, 20, RADIUS_AT_ZOOM_0 * 2 ** 20],
      'circle-blur': 1,
      'circle-opacity': ['interpolate', ['linear'], ['zoom'], 4, 0.55, 9, 0.35],
      'circle-color': heatColorAt(0),
    },
  }, firstLabel)
  map.addLayer({
    id: 'route-lines',
    type: 'line',
    source: 'routes',
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': ['get', 'color'], 'line-width': 3, 'line-opacity': 0.45 },
  })
  map.addLayer({
    id: 'route-selected-casing',
    type: 'line',
    source: 'routes',
    filter: ['==', ['get', 'id'], ''],
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': '#ffffff', 'line-width': 9 },
  })
  map.addLayer({
    id: 'route-selected',
    type: 'line',
    source: 'routes',
    filter: ['==', ['get', 'id'], ''],
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': ['get', 'color'], 'line-width': 5 },
  })
  map.addLayer({  // wide invisible line: makes routes easy to click
    id: 'route-hit',
    type: 'line',
    source: 'routes',
    paint: { 'line-color': '#000000', 'line-width': 16, 'line-opacity': 0 },
  })
  map.addLayer({
    id: 'checkpoints',
    type: 'circle',
    source: 'checkpoints',
    paint: {
      'circle-color': ['get', 'color'],
      'circle-radius': 4,
      'circle-stroke-color': '#ffffff',
      'circle-stroke-width': 1.5,
    },
  })
  map.addLayer({
    id: 'trucks',
    type: 'circle',
    source: 'trucks',
    paint: {
      'circle-color': ['get', 'color'],
      'circle-radius': 8,
      'circle-stroke-color': '#ffffff',
      'circle-stroke-width': 3,
    },
  })
}

function heatColorAt(hour) {
  const value = ['coalesce', ['get', `h${hour}`], -1]
  return ['match', value, ...RISK_LEVELS.flatMap((level, score) => [score, RISK_COLORS[level]]), 'rgba(0,0,0,0)']
}

function routeFeatures(plan) {
  return {
    type: 'FeatureCollection',
    features: plan.routes.map((route) => ({
      type: 'Feature',
      geometry: route.geometry,
      properties: { id: route.id, color: ROUTE_COLORS[route.id] },
    })),
  }
}

function checkpointFeatures(plan) {
  return {
    type: 'FeatureCollection',
    features: plan.routes.flatMap((route) => route.checkpoints.map((checkpoint, index) => ({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [checkpoint.lon, checkpoint.lat] },
      properties: { routeId: route.id, index, color: riskColor(checkpoint.risk) },
    }))),
  }
}

// One property per forecast hour (h0..h48), so the slider can switch hours inside a paint expression.
function heatmapFeatures(plan) {
  return {
    type: 'FeatureCollection',
    features: plan.heatmap.points.map((point) => ({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [point.lon, point.lat] },
      properties: Object.fromEntries(point.risk.map((score, hour) => [`h${hour}`, score])),
    })),
  }
}

function truckFeatures(plan, hour) {
  return {
    type: 'FeatureCollection',
    features: plan.routes.map((route) => ({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: route.hourly_positions[hour] },
      properties: { color: ROUTE_COLORS[route.id] },
    })),
  }
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => `&#${ch.charCodeAt(0)};`)
}

function popupHtml(route, checkpoint) {
  const { weather } = checkpoint
  const gust = weather.gust_mph == null ? '' : ` (gusts ${weather.gust_mph.toFixed(0)})`
  return `
    <div class="popup">
      <p class="popup-title">${escapeHtml(route.name)} · mile ${Math.round(checkpoint.mile)}</p>
      <p class="popup-eta">ETA ${escapeHtml(formatTime(checkpoint.eta))}</p>
      <span class="risk-pill" style="--risk:${riskColor(checkpoint.risk)}">${escapeHtml(checkpoint.risk)}</span>
      <dl>
        <dt>Wind</dt><dd>${escapeHtml(formatNumber(weather.wind_mph, 'mph', 0) + gust)}</dd>
        <dt>Rain</dt><dd>${escapeHtml(formatNumber(weather.rain_in_hr, 'in/hr', 2))}</dd>
        <dt>Snow</dt><dd>${escapeHtml(formatNumber(weather.snow_in_hr, 'in/hr', 1))}</dd>
      </dl>
      <ul>${checkpoint.reasons.map((reason) => `<li>${escapeHtml(reason)}</li>`).join('')}</ul>
    </div>`
}
