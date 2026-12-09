import { useEffect, useId, useState } from 'react'
import { searchPlaces } from '../api.js'

const MIN_QUERY = 3
const DEBOUNCE_MS = 250

// Autocomplete for a US place. `value` is the chosen place ({ label, lat, lon }) or null.
export default function PlaceInput({ label, value, onChange, error, placeholder }) {
  const [text, setText] = useState(value?.label ?? '')
  const [results, setResults] = useState([])
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const [searchError, setSearchError] = useState('')
  const id = useId()

  useEffect(() => {
    const query = text.trim()
    if (value || query.length < MIN_QUERY) return
    const controller = new AbortController()  // a newer keystroke cancels the older request
    const timer = setTimeout(() => {
      searchPlaces(query, controller.signal)
        .then((places) => {
          setResults(places)
          setActive(-1)
          setOpen(true)
          setSearchError('')
        })
        .catch((err) => err.name !== 'AbortError' && setSearchError(err.message))
    }, DEBOUNCE_MS)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [text, value])

  function choose(place) {
    setText(place.label)
    setOpen(false)
    onChange(place)
  }

  function handleKeyDown(event) {
    if (!open || results.length === 0) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive((current) => (current + step + results.length) % results.length)
    } else if (event.key === 'Enter' && active >= 0) {
      event.preventDefault()
      choose(results[active])
    } else if (event.key === 'Escape') {
      setOpen(false)
    }
  }

  const message = error || searchError
  return (
    <div className="field place-input">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="text"
        role="combobox"
        aria-expanded={open}
        aria-controls={`${id}-list`}
        aria-activedescendant={active >= 0 ? `${id}-${active}` : undefined}
        aria-invalid={Boolean(message)}
        autoComplete="off"
        placeholder={placeholder}
        value={text}
        onChange={(event) => {
          setText(event.target.value)
          if (value) onChange(null)  // editing the text discards the previous choice
          if (event.target.value.trim().length < MIN_QUERY) setOpen(false)
        }}
        onKeyDown={handleKeyDown}
        onBlur={() => setOpen(false)}
        onFocus={() => results.length > 0 && !value && setOpen(true)}
      />
      {open && (
        <ul className="suggestions" id={`${id}-list`} role="listbox">
          {results.length === 0 && <li className="suggestion empty">No matching US places</li>}
          {results.map((place, index) => (
            <li
              key={`${place.label}-${place.lat}-${place.lon}`}
              id={`${id}-${index}`}
              role="option"
              aria-selected={index === active}
              className={`suggestion ${index === active ? 'active' : ''}`}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => choose(place)}
            >
              {place.label}
            </li>
          ))}
        </ul>
      )}
      {message && <p className="field-error">{message}</p>}
    </div>
  )
}
