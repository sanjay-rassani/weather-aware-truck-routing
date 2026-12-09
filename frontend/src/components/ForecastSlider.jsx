import { useEffect, useState } from 'react'
import { RISK_COLORS, RISK_LEVELS, formatTime } from '../display.js'

const MAX_HOUR = 48
const PLAY_STEP_MS = 350

export default function ForecastSlider({ hour, onChange, departure, longestTripHours }) {
  const [playing, setPlaying] = useState(false)

  useEffect(() => {
    if (!playing) return
    const timer = setInterval(() => onChange((current) => (current >= MAX_HOUR ? 0 : current + 1)), PLAY_STEP_MS)
    return () => clearInterval(timer)
  }, [playing, onChange])

  const moment = new Date(new Date(departure).getTime() + hour * 3600 * 1000)
  const trucks = hour >= longestTripHours ? 'all trucks have arrived' : "dots show each truck's position"
  return (
    <div className="forecast-slider">
      <div className="slider-head">
        <button
          type="button"
          className="play"
          onClick={() => setPlaying((value) => !value)}
          aria-label={playing ? 'Pause forecast animation' : 'Play forecast animation'}
        >
          {playing ? '❚❚' : '▶'}
        </button>
        <div>
          <p className="slider-title">Corridor forecast · +{hour} h</p>
          <p className="slider-time">{formatTime(moment.toISOString())} · {trucks}</p>
        </div>
      </div>
      <input
        type="range"
        min="0"
        max={MAX_HOUR}
        step="1"
        value={hour}
        onChange={(event) => {
          setPlaying(false)
          onChange(Number(event.target.value))
        }}
        aria-label="Hours after departure"
        aria-valuetext={`${hour} hours after departure`}
      />
      <div className="slider-scale" aria-hidden="true">
        <span>Departure</span><span>+12 h</span><span>+24 h</span><span>+36 h</span><span>+48 h</span>
      </div>
      <ul className="legend" aria-label="Risk legend">
        {RISK_LEVELS.map((level) => (
          <li key={level}><i style={{ background: RISK_COLORS[level] }} />{level}</li>
        ))}
      </ul>
    </div>
  )
}
