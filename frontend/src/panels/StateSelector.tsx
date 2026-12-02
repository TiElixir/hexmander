export interface Option {
  id: string
  label: string
}

interface Props {
  options: Option[]
  value: string
  onChange: (id: string) => void
}

export default function StateSelector({ options, value, onChange }: Props) {
  return (
    <fieldset>
      <legend className="text-sm font-semibold">Show</legend>
      <div className="mt-2 grid grid-cols-[1.5fr_1fr_1fr] gap-1.5">
        {options.map((option) => (
          <label key={option.id} className="relative block">
            <input
              type="radio"
              name="state"
              value={option.id}
              checked={value === option.id}
              onChange={() => onChange(option.id)}
              className="peer sr-only"
            />
            <span className="flex min-h-11 items-center justify-center rounded-ctl border border-ink px-2 text-center text-sm leading-tight transition-colors hover:bg-ink/10 active:bg-ink/20 peer-checked:bg-ink peer-checked:text-paper peer-checked:hover:bg-ink peer-checked:active:bg-ink peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-ink">
              {option.label}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  )
}
