import { useId, useState } from 'react'
import type { DefaultsResult } from '../state/useDefaults'
import { randomSeed, SEED_MAX, type GroupParams, type ScenarioParams } from '../lib/params'
import GroupEditor from './GroupEditor'
import NumberSlider from './NumberSlider'

interface Props {
  defaults: DefaultsResult
  onRetryDefaults: () => void
  seed: number
  onSeed: (seed: number) => void
  params: ScenarioParams | null
  onParams: (params: ScenarioParams) => void
  /** Anything differs from the YAML defaults. */
  modified: boolean
  onReset: () => void
}

export default function ScenarioPanel({
  defaults,
  onRetryDefaults,
  seed,
  onSeed,
  params,
  onParams,
  modified,
  onReset,
}: Props) {
  return (
    <section aria-labelledby="scenario-heading">
      <h2 id="scenario-heading" className="text-sm font-semibold">
        Scenario
      </h2>
      <p className="mt-1 text-xs text-ink-muted">
        The same seed and parameters always give the same voters. Edits apply after a short pause.
      </p>

      {defaults.status === 'loading' && (
        <p role="status" className="mt-2 text-sm text-ink-muted">
          Loading scenario defaults…
        </p>
      )}
      {defaults.status === 'error' && (
        <div role="alert" className="mt-2 rounded-ctl border border-alert p-3 text-sm">
          <p className="font-semibold text-alert">Could not load the scenario defaults</p>
          <p className="mt-1">{defaults.message}</p>
          <button
            type="button"
            onClick={onRetryDefaults}
            className="mt-2 min-h-11 rounded-ctl border border-ink px-4 text-sm transition-colors hover:bg-ink/10 active:bg-ink/20"
          >
            Retry
          </button>
        </div>
      )}

      {defaults.status === 'ready' && params && (
        <Editor
          defaults={defaults}
          seed={seed}
          onSeed={onSeed}
          params={params}
          onParams={onParams}
          modified={modified}
          onReset={onReset}
        />
      )}
    </section>
  )
}

function Editor({
  defaults: { defaults },
  seed,
  onSeed,
  params,
  onParams,
  modified,
  onReset,
}: Omit<Props, 'defaults' | 'onRetryDefaults' | 'params'> & {
  defaults: Extract<DefaultsResult, { status: 'ready' }>
  params: ScenarioParams
}) {
  const { limits, groupNames } = defaults
  const seedId = useId()
  const [seedText, setSeedText] = useState<string | null>(null)
  const seedValid = seedText === null || /^\d+$/.test(seedText) && Number(seedText) <= SEED_MAX

  const setDensity = (patch: Partial<ScenarioParams['density']>) => onParams({ ...params, density: { ...params.density, ...patch } })
  const setClusters = (patch: Partial<ScenarioParams['clusters']>) => onParams({ ...params, clusters: { ...params.clusters, ...patch } })
  const setGroup = (name: string, patch: Partial<GroupParams>) =>
    onParams({ ...params, groups: { ...params.groups, [name]: { ...params.groups[name]!, ...patch } } })
  const d = limits.density
  const c = limits.clusters

  return (
    <div className="mt-3 flex flex-col gap-3">
      <div>
        <label htmlFor={seedId} className="text-sm">
          Seed
        </label>
        <div className="mt-1 flex gap-2">
          <input
            id={seedId}
            type="text"
            inputMode="numeric"
            value={seedText ?? String(seed)}
            aria-invalid={!seedValid}
            aria-describedby={seedValid ? undefined : `${seedId}-hint`}
            onChange={(e) => {
              setSeedText(e.target.value)
              if (/^\d+$/.test(e.target.value) && Number(e.target.value) <= SEED_MAX) onSeed(Number(e.target.value))
            }}
            onBlur={() => setSeedText(null)}
            className="min-h-11 min-w-0 flex-1 rounded-ctl border border-ink bg-paper px-2 text-sm tabular-nums aria-invalid:border-alert aria-invalid:bg-alert/10"
          />
          <button
            type="button"
            onClick={() => {
              setSeedText(null)
              onSeed(randomSeed())
            }}
            className="min-h-11 shrink-0 rounded-ctl border border-ink px-3 text-sm transition-colors hover:bg-ink/10 active:bg-ink/20"
          >
            Randomise
          </button>
        </div>
        {!seedValid && (
          <p id={`${seedId}-hint`} className="mt-1 text-xs text-alert">
            Use a whole number from 0 to {SEED_MAX.toLocaleString('en-IN')}. The last valid seed is still in use.
          </p>
        )}
      </div>

      <fieldset className="flex flex-col gap-2 border-t border-rule pt-2">
        <legend className="float-left mb-1 w-full text-sm font-semibold">Population density</legend>
        <NumberSlider label="Rural baseline" unit="/km²" value={params.density.baseline} min={d.baseline[0]} max={d.baseline[1]} sliderMax={2000} step={10} onChange={(baseline) => setDensity({ baseline })} />
        <NumberSlider label="City peak height" unit="/km²" value={params.density.peak_height} min={d.peak_height[0]} max={d.peak_height[1]} sliderMax={30000} step={100} onChange={(peak_height) => setDensity({ peak_height })} />
        <NumberSlider label="City peak spread" unit="km" value={params.density.spread_km} min={d.spread_km[0]} max={d.spread_km[1]} sliderMax={60} step={0.5} onChange={(spread_km) => setDensity({ spread_km })} />
        <NumberSlider label="Noise" value={params.density.noise} min={d.noise[0]} max={d.noise[1]} sliderMax={1.5} step={0.05} onChange={(noise) => setDensity({ noise })} />
      </fieldset>

      <fieldset className="flex flex-col gap-2 border-t border-rule pt-2">
        <legend className="float-left mb-1 w-full text-sm font-semibold">Group clusters</legend>
        <NumberSlider label="Clusters per group" value={params.clusters.count} min={c.count[0]} max={c.count[1]} sliderMax={12} step={1} onChange={(count) => setClusters({ count: Math.round(count) })} />
        <NumberSlider label="Cluster spread" unit="km" value={params.clusters.spread_km} min={c.spread_km[0]} max={c.spread_km[1]} sliderMax={200} step={5} onChange={(spread_km) => setClusters({ spread_km })} />
      </fieldset>

      <GroupEditor names={groupNames} groups={params.groups} limits={limits.group} onChange={setGroup} />

      <label className="flex min-h-11 items-start gap-3 border-t border-rule pt-3 text-sm">
        <input
          type="checkbox"
          checked={params.binomial}
          onChange={(e) => onParams({ ...params, binomial: e.target.checked })}
          className="mt-0.5 size-5 shrink-0 accent-ink"
        />
        <span>
          Binomial votes
          <span className="block text-xs text-ink-muted">
            Draw turnout and vote choice per hex from seeded binomials instead of using expected values.
          </span>
        </span>
      </label>

      <button
        type="button"
        onClick={() => {
          setSeedText(null)
          onReset()
        }}
        disabled={!modified}
        className="min-h-11 rounded-ctl border border-ink px-4 text-sm transition-colors hover:bg-ink/10 active:bg-ink/20 disabled:border-rule disabled:text-ink-muted disabled:hover:bg-transparent"
      >
        Reset parameters to defaults
      </button>
    </div>
  )
}
