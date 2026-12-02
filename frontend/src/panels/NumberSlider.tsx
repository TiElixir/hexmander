import { useEffect, useId, useState } from 'react'

interface Props {
  label: string
  value: number
  /** Range of the number field; values outside it are not sent. */
  min: number
  max: number
  /** Narrower range for the slider, when the allowed maximum is far above a useful one. */
  sliderMin?: number
  sliderMax?: number
  step: number
  unit?: string
  onChange: (value: number) => void
  compact?: boolean
  /** Why the value cannot be changed. When set, both controls are disabled and the reason is printed under them. */
  lockedReason?: string
}

const show = (v: number) => String(Number(v.toPrecision(10)))

export default function NumberSlider({
  label,
  value,
  min,
  max,
  sliderMin = min,
  sliderMax = max,
  step,
  unit,
  onChange,
  compact = false,
  lockedReason,
}: Props) {
  const id = useId()
  const [text, setText] = useState(show(value))
  const [focused, setFocused] = useState(false)
  useEffect(() => {
    if (!focused) setText(show(value))
  }, [value, focused])

  const parsed = text.trim() === '' ? NaN : Number(text)
  const valid = Number.isFinite(parsed) && parsed >= min && parsed <= max

  return (
    <div className={compact ? 'min-w-0' : undefined}>
      <div className="flex items-center justify-between gap-2">
        <label htmlFor={id} className="text-sm">
          {label}
        </label>
        <span className="flex items-center gap-1">
          <input
            id={id}
            type="number"
            inputMode="decimal"
            min={min}
            max={max}
            step={step}
            value={text}
            disabled={lockedReason !== undefined}
            aria-invalid={!valid}
            aria-describedby={valid ? undefined : `${id}-hint`}
            onFocus={() => setFocused(true)}
            onBlur={() => {
              setFocused(false)
              setText(show(value))
            }}
            onChange={(e) => {
              setText(e.target.value)
              const n = e.target.value.trim() === '' ? NaN : Number(e.target.value)
              if (Number.isFinite(n) && n >= min && n <= max) onChange(n)
            }}
            className="min-h-11 w-24 rounded-ctl border border-ink bg-paper px-2 text-right text-sm tabular-nums aria-invalid:border-alert aria-invalid:bg-alert/10 disabled:border-rule disabled:bg-transparent disabled:text-ink-muted"
          />
          {unit && <span className="text-xs text-ink-muted">{unit}</span>}
        </span>
      </div>
      <input
        type="range"
        aria-label={`${label}, slider`}
        min={sliderMin}
        max={sliderMax}
        step={step}
        disabled={lockedReason !== undefined}
        value={Math.min(sliderMax, Math.max(sliderMin, value))}
        onChange={(e) => onChange(Number(e.target.value))}
        className="mt-0.5 block h-8 w-full accent-ink"
      />
      {lockedReason && <p className="text-xs text-ink-muted">{lockedReason}</p>}
      {!valid && !lockedReason && (
        <p id={`${id}-hint`} className="text-xs text-alert">
          Enter a number from {show(min)} to {show(max)}. The last valid value is still in use.
        </p>
      )}
    </div>
  )
}
