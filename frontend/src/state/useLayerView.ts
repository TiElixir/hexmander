import { useMemo } from 'react'
import { districtTable, paintDistricts, type PlanMode } from '../lib/plan'
import { colorize, makeDomain, type Domain } from '../lib/ramp'
import type { Plan } from './useRuns'
import type { ScenarioData } from './useScenarios'

export type LayerMode =
  | { kind: 'grid' }
  | { kind: 'population' }
  | { kind: 'group'; group: string }
  | { kind: 'winner' }
  | { kind: 'margin' }

/** What a state's hexes are painted with. `version` changes whenever `colors` is rewritten. */
export type ColorView =
  | { kind: 'grid' }
  | { kind: 'pending' }
  | { kind: 'data'; colors: Uint8ClampedArray; version: number }

export interface Legend {
  domain: Domain
  title: string
  unit: string
}

export interface LayerView {
  views: Record<string, ColorView>
  legend: Legend | null
  /** True when a data layer is selected but the chosen group no longer exists in the scenario. */
  missingGroup: boolean
  /** Which district colouring is on the map, for its legend. */
  plan: PlanMode | null
}

let versionCounter = 0

function valuesFor(mode: LayerMode, data: ScenarioData): Float32Array | null {
  if (mode.kind === 'population') return data.total
  if (mode.kind === 'group') {
    const g = data.groups.indexOf(mode.group)
    return g >= 0 ? (data.population[g] ?? null) : null
  }
  return null
}

/**
 * Paints each shown state's scenario with one shared log scale, so "Both" is comparable between states.
 * Only recolours when the mode or the scenario data changes; hover does not touch it.
 */
export function useLayerView(
  mode: LayerMode,
  shown: readonly string[],
  scenarios: Record<string, { data?: ScenarioData }>,
  sizes: Record<string, number | undefined>,
  plans: Record<string, Plan | undefined>,
): LayerView {
  // Keyed on what the data is, not on object identity: pending flags and hover must not repaint.
  const signature = shown
    .map((s) => {
      const data = scenarios[s]?.data
      return data ? `${s}:${data.meta.id}:${data.key}:${sizes[s]}:${plans[s]?.runId ?? '-'}:${plans[s]?.frame ?? 0}` : `${s}:none`
    })
    .join('|')
  return useMemo(() => {
    if (mode.kind === 'grid') {
      return { views: Object.fromEntries(shown.map((s) => [s, { kind: 'grid' } as const])), legend: null, missingGroup: false, plan: null }
    }
    if (mode.kind === 'winner' || mode.kind === 'margin') {
      const views: Record<string, ColorView> = {}
      for (const state of shown) {
        const plan = plans[state]
        views[state] =
          plan && plan.assignment.length === sizes[state]
            ? {
                kind: 'data',
                colors: paintDistricts(plan.assignment, districtTable(plan.metrics.districts, mode.kind)),
                version: ++versionCounter,
              }
            : { kind: 'grid' }
      }
      return { views, legend: null, missingGroup: false, plan: mode.kind }
    }
    const usable = shown.flatMap((state) => {
      const data = scenarios[state]?.data
      const values = data ? valuesFor(mode, data) : null
      return data && values && data.n === sizes[state] ? [{ state, data, values }] : []
    })
    const perKm2 = (d: ScenarioData) => 1 / d.meta.mean_hex_area_km2
    const area = usable[0] ? perKm2(usable[0].data) : 1
    const domain = makeDomain(
      usable.map((u) => u.values),
      area,
    )
    const views: Record<string, ColorView> = {}
    for (const state of shown) {
      const hit = usable.find((u) => u.state === state)
      views[state] =
        hit && domain
          ? { kind: 'data', colors: colorize(hit.values, domain, undefined, perKm2(hit.data)), version: ++versionCounter }
          : { kind: 'pending' }
    }
    const title = mode.kind === 'population' ? 'Population density' : `${mode.group} density`
    return {
      views,
      legend: domain ? { domain, title, unit: 'people per km²' } : null,
      missingGroup: mode.kind === 'group' && usable.length === 0 && shown.some((s) => scenarios[s]?.data),
      plan: null,
    }
  }, [mode, signature])
}
