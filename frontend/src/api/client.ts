import { decodeFrame, type LiveFrame } from '../lib/live'
import type { Defaults, Limits, ScenarioParams } from '../lib/params'

export interface GridSummary {
  res: number
  n_hexes: number
}

export interface StateInfo {
  code: string
  name: string
  default_res: number
  grids: GridSummary[]
}

export interface GroupSummary {
  name: string
  effective_share: number
  realised_share: number
  population: number
  votes: number
  nda_votes: number
  india_votes: number
}

export interface ScenarioMeta {
  id: number
  state: string
  res: number
  seed: number
  params_hash: string
  n_hexes: number
  mean_hex_area_km2: number
  total_population: number
  max_hex_population: number
  votes: {
    mode: 'expected' | 'binomial'
    total: number
    nda: number
    india: number
    nda_share: number | null
    india_share: number | null
    turnout: number
  }
  groups: GroupSummary[]
  fit: { iterations: number; max_relative_error: number }
}

const BASE = '/api'

interface ValidationDetail {
  loc?: unknown[]
  msg?: string
}

function describeDetail(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const lines = (detail as ValidationDetail[]).slice(0, 3).map((e) => {
      const where = (e.loc ?? []).filter((p) => p !== 'body' && p !== 'params').join('.')
      return where ? `${where}: ${e.msg}` : String(e.msg)
    })
    const more = detail.length > 3 ? ` (and ${detail.length - 3} more)` : ''
    return lines.join('; ') + more
  }
  return fallback
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  let response: Response
  try {
    response = await fetch(BASE + path, init)
  } catch (error) {
    if (init?.signal?.aborted) throw error
    throw new Error('the API is not reachable')
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null
    throw new Error(`${response.status} ${describeDetail(body?.detail, response.statusText)}`)
  }
  return response
}

const getJson = async <T>(path: string, signal?: AbortSignal): Promise<T> =>
  (await request(path, { signal })).json() as Promise<T>

export const isAbort = (error: unknown): boolean => error instanceof DOMException && error.name === 'AbortError'

export const fetchStates = () => getJson<StateInfo[]>('/states')

/** H3 cell ids in idx order. Position in the array is the hex's idx. */
export const fetchHexIds = (state: string, res: number) =>
  getJson<string[]>(`/states/${encodeURIComponent(state)}/hexes?res=${res}`)

export async function fetchDefaults(state: string): Promise<Defaults> {
  const body = await getJson<{
    params: ScenarioParams & { density: { cities?: unknown } }
    group_names: string[]
    limits: Limits
  }>(`/scenarios/defaults?state=${encodeURIComponent(state)}`)
  const { cities: _cities, ...density } = body.params.density
  return { params: { ...body.params, density }, groupNames: body.group_names, limits: body.limits }
}

export async function createScenario(
  state: string,
  res: number,
  seed: number,
  params: ScenarioParams,
  signal: AbortSignal,
): Promise<ScenarioMeta> {
  const response = await request('/scenarios', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ state, res, seed, params }),
    signal,
  })
  return (await response.json()) as ScenarioMeta
}

export async function fetchScenarioArrays(id: number, signal: AbortSignal): Promise<ArrayBuffer> {
  return (await request(`/scenarios/${id}/arrays`, { signal })).arrayBuffer()
}

export type RunStatus = 'queued' | 'running' | 'done' | 'failed' | 'cancelled'

export type Winner = 'NDA' | 'INDIA' | 'tie'

/**
 * Uniform swing from -15 to +15 points, 31 steps: the NDA seats and the statewide NDA vote share at each. Swing 0
 * is the plan itself. A district exactly at one half is a tie and counts for neither.
 */
export interface SeatsVotes {
  swing: number[]
  nda_vote_share: (number | null)[]
  nda_seats: number[]
  districts: number
}

export interface CompactnessScore {
  kind: 'cut_edges' | 'polsby_popper'
  /** The selected measure: the number of cut edges (fewer is more compact) or the mean Polsby-Popper (higher is rounder). */
  score: number
  cut_edges: number
  mean_polsby_popper: number
}

export interface ReservedSeat {
  /** The district's 0-based id; the screen shows it plus one. */
  district: number
  kind: 'SC' | 'ST'
  /** The group's share of the district's population. */
  share: number
}

/** Seats reserved by the simulation from the synthetic SC and ST shares; not the legal reservation. */
export interface Reserved {
  simulated: true
  sc_fraction: number
  st_fraction: number
  wanted: { SC: number; ST: number }
  counts: { SC: number; ST: number }
  shortfall: { SC: number; ST: number }
  seats: ReservedSeat[]
}

export interface PlanMetrics {
  seats: { NDA: number; INDIA: number; tie: number }
  vote_share: { NDA: number | null; INDIA: number | null }
  population: { total: number; ideal: number; max_deviation: number; min_deviation: number }
  competitive_seats: number
  /** Positive favours NDA. */
  efficiency_gap: number | null
  /** Median minus mean of the districts' NDA vote shares; positive favours NDA. */
  mean_median?: number | null
  seats_votes?: SeatsVotes
  compactness?: CompactnessScore
  reserved?: Reserved
  districts: {
    population: number[]
    nda: number[]
    india: number[]
    /** (NDA - INDIA) / (NDA + INDIA), positive when NDA leads. */
    margin: number[]
    /** Relative to the ideal population, e.g. 0.03 is 3% over. */
    deviation: number[]
    winner: Winner[]
  }
  plan: {
    method: string
    attempts: number
    seconds: number
    /** False for a real plan: its population deviation is measured, not limited. */
    tolerance_enforced: boolean
  }
  /** Present on a plan that came from an optimisation run. */
  run?: RunInfo
}

export type Objective = 'favour_nda' | 'favour_india' | 'fair'

export interface SeatCounts {
  NDA: number
  INDIA: number
  tie: number
}

export interface RepairInfo {
  enabled: boolean
  feasible_step: number | null
  feasible_seats: SeatCounts | null
  /** The plan's efficiency gap and mean-median difference when it first came inside the tolerance. */
  feasible_efficiency_gap?: number | null
  feasible_mean_median?: number | null
  /** Shape numbers of the starting plan and of the plan when it first came inside the tolerance. */
  start_compactness?: { cut_edges: number; mean_polsby_popper: number } | null
  feasible_compactness?: { cut_edges: number; mean_polsby_popper: number } | null
  seconds?: number | null
}

export interface RunInfo {
  step: number
  steps: number
  steps_done?: number
  objective: Objective
  objective_value: number
  seats: SeatCounts
  initial_seats: SeatCounts
  feasible: boolean
  failing: { district: number; deviation: number }[]
  tolerance: number
  /** Share of each district's starting hexes it still holds; null for a district added by `new_seats`. */
  kept_area: (number | null)[]
  /** This frame's own district count, and for an expanded plan the seats before and the added ones' parents. */
  districts?: number
  base_seats?: number
  new_seats?: number
  parents?: number[]
  cancelled?: boolean
  /** The run hit its time limit and returned the best plan so far. */
  stopped_by_time?: boolean
  time_limit_seconds?: number
  /** The start was outside the tolerance: the step at which it first came inside, and the seats it had then. */
  repair?: RepairInfo
  /** Coarse-to-fine runs: whether the coarse stage was used and how the steps were split. */
  coarse?: { used: boolean; reason?: string; coarse_steps?: number; fine_steps?: number; coarse_cells?: number; coarse_seconds?: number }
  note?: string | null
}

export type PlanLevel = 'AC' | 'PC'

export type InitialPlan = { kind: 'random' } | { kind: 'baseline'; plan_id: number }

export type RunStart = { kind: 'run'; run_id: number }

export interface BaselineName {
  number: number
  name: string
  reserved: 'SC' | 'ST' | null
  /** Assembly constituencies only: the Lok Sabha seat they belong to. */
  pc_no?: number
  pc_name?: string
  /** Lok Sabha seats only: how many assembly constituencies they hold. */
  acs?: number
}

/** What the projection of real boundaries onto the hexes had to repair. */
export interface BaselineLog {
  hexes: number
  districts: number
  contained?: number
  uncovered?: number
  fragments: number
  fragment_hexes?: number
  rescued?: unknown[]
  rescue_hexes?: number
  reassigned: number
}

/** A stored real-boundary plan. District d is the constituency numbered d + 1. */
export interface BaselinePlan {
  id: number
  state: string
  res: number
  level: PlanLevel
  label: string
  source: string
  n_districts: number
  names: BaselineName[]
  log: BaselineLog
}

export interface RunView {
  id: number
  scenario_id: number
  state: string
  res: number
  objective: string
  seats: number
  /** Null for a run that starts from a real plan: no tolerance is applied. */
  tolerance: number | null
  seed: number
  initial_plan:
    | { kind: 'random' }
    | { kind: 'baseline'; plan_id: number; level: PlanLevel; source: string }
    | { kind: 'run'; run_id: number }
  status: RunStatus
  error: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  result: { seq: number; kind: string } | null
  metrics: PlanMetrics | null
  base_seats?: number
  new_seats?: number
  reservation?: { sc: number; st: number }
  /** Optimisation runs only: whether the plan meets the population tolerance, and which districts do not. */
  feasible?: boolean | null
  note?: string | null
}

/** Where an optimisation run starts: the final plan of a run, a stored real plan, or a random plan made by the worker. */
export type OptStart =
  | { kind: 'run'; run_id: number }
  | { kind: 'baseline'; plan_id: number }
  | { kind: 'random'; seats: number }

export interface SeatCap {
  scenario_id: number
  tolerance: number
  min_seats: number
  max_seats: number
  limit: 'hexes' | 'population'
  by_hexes: number
  by_population: number
  hexes_per_district: number
  n_hexes: number
  total_population: number
  max_hex_population: number
}

export const fetchSeatCap = (scenarioId: number, tolerance: number, signal: AbortSignal) =>
  getJson<SeatCap>(`/runs/seat-cap?scenario_id=${scenarioId}&tolerance=${tolerance}`, signal)

export const fetchPlans = (state: string, signal: AbortSignal) =>
  getJson<BaselinePlan[]>(`/plans?state=${encodeURIComponent(state)}`, signal)

/** Shares of the seats to reserve for SC and ST in the simulation (0 to 1). */
export interface ReservationShares {
  sc: number
  st: number
}

export async function createRun(
  scenarioId: number,
  seats: number,
  tolerance: number,
  seed: number,
  initial: InitialPlan,
  reservation: ReservationShares,
  signal: AbortSignal,
): Promise<RunView> {
  // A real plan has its own seat count and no tolerance or seed, so the server is only told which plan.
  const reserve = { reserve_sc: reservation.sc, reserve_st: reservation.st }
  const body =
    initial.kind === 'baseline'
      ? { scenario_id: scenarioId, objective: 'initial', initial_plan: initial, ...reserve }
      : { scenario_id: scenarioId, seats, tolerance, seed, objective: 'initial', initial_plan: initial, ...reserve }
  const response = await request('/runs', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  return (await response.json()) as RunView
}

export const fetchRun = (id: number, signal: AbortSignal) => getJson<RunView>(`/runs/${id}`, signal)

/** District of every hex in idx order, little-endian uint16 (2 bytes per hex). */
export async function fetchAssignment(id: number, signal: AbortSignal): Promise<Uint16Array> {
  const buffer = await (await request(`/runs/${id}/assignment`, { signal })).arrayBuffer()
  if (buffer.byteLength % 2 !== 0) throw new Error('unexpected assignment format from the API')
  const out = new Uint16Array(buffer.byteLength / 2)
  const view = new DataView(buffer)
  for (let i = 0; i < out.length; i++) out[i] = view.getUint16(i * 2, true)
  return out
}

export interface OptimiseRequest {
  scenarioId: number
  start: OptStart
  objective: Objective
  steps: number
  seed: number
  tempStart: number
  tempEnd: number
  schedule: 'geometric' | 'linear'
  k: number
  compactnessWeight: number
  compactness: 'cut_edges' | 'polsby_popper'
  proposal: 'hybrid' | 'pair_recom' | 'recom'
  /** Search first on the grid one resolution coarser, then refine at the full one. */
  coarse?: boolean
  tolerance: number
  /** Districts to add to the starting plan before the search. */
  newSeats: number
  /** Stop after this many seconds with the best plan so far. */
  timeLimitSeconds?: number
  /** Fair only: also minimise the absolute mean-median difference. */
  fairMeanMedian?: boolean
  reservation: ReservationShares
  /** Treat reservation as a secondary objective, with this weight in seats per unit of summed share. */
  reservationObjective?: boolean
  reservationWeight?: number
}

export async function createOptimisation(r: OptimiseRequest, signal: AbortSignal): Promise<RunView> {
  const response = await request('/runs', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({
      scenario_id: r.scenarioId,
      objective: r.objective,
      initial_plan: r.start.kind === 'random' ? { kind: 'random' } : r.start,
      seats: r.start.kind === 'random' ? r.start.seats : undefined,
      tolerance: r.tolerance,
      seed: r.seed,
      steps: r.steps,
      temp_start: r.tempStart,
      temp_end: r.tempEnd,
      schedule: r.schedule,
      k: r.k,
      compactness_weight: r.compactnessWeight,
      compactness: r.compactness,
      proposal: r.proposal,
      coarse: r.coarse ? true : undefined,
      new_seats: r.newSeats,
      time_limit_seconds: r.timeLimitSeconds,
      fair_mean_median: r.objective === 'fair' ? (r.fairMeanMedian ?? false) : undefined,
      reserve_sc: r.reservation.sc,
      reserve_st: r.reservation.st,
      reservation_objective: r.reservationObjective ? true : undefined,
      reservation_weight: r.reservationObjective ? r.reservationWeight : undefined,
    }),
    signal,
  })
  return (await response.json()) as RunView
}

export async function cancelRun(id: number): Promise<RunView> {
  return (await request(`/runs/${id}/cancel`, { method: 'POST' })).json() as Promise<RunView>
}

/** One stored frame of a run, as listed by GET /runs/{id}/frames. */
export interface FrameInfo {
  seq: number
  kind: 'initial' | 'keyframe' | 'final'
  step: number
  seats: SeatCounts
  objective_value: number | null
  feasible: boolean | null
  districts: number
  failing: number
}

export const fetchFrames = (runId: number, signal?: AbortSignal) => getJson<FrameInfo[]>(`/runs/${runId}/frames`, signal)

/** One stored frame as a live frame (header and assignment), the same decoder as the live socket. */
export async function fetchLiveFrame(runId: number, seq: number, signal?: AbortSignal): Promise<LiveFrame> {
  return decodeFrame(await (await request(`/runs/${runId}/frames/${seq}/live`, { signal })).arrayBuffer())
}

export type CompareRole = 'favour_nda' | 'fair' | 'favour_india'
export const COMPARE_ROLES: readonly CompareRole[] = ['favour_nda', 'fair', 'favour_india']

/** The headline metrics of a run's latest stored plan. */
export interface CompareMetrics {
  seats: SeatCounts
  vote_share: { NDA: number | null; INDIA: number | null }
  efficiency_gap: number | null
  mean_median?: number | null
  competitive_seats: number
  compactness?: CompactnessScore
}

export interface CompareRun {
  id: number
  objective: CompareRole
  status: RunStatus
  error: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  seconds: number | null
  frame: { seq: number; kind: string } | null
  step: number | null
  steps: number | null
  feasible: boolean | null
  note: string | null
  initial_seats: SeatCounts | null
  metrics: CompareMetrics | null
}

export interface CompareView {
  id: number
  scenario_id: number
  state: string
  res: number
  status: RunStatus
  seats: number
  base_seats: number
  new_seats: number
  tolerance: number | null
  seed: number
  steps: number | null
  initial_plan: RunView['initial_plan']
  start: { seats: SeatCounts; districts: number } | null
  created_at: string
  notice: string
  runs: Record<CompareRole, CompareRun>
}

export interface CompareListItem extends Omit<CompareView, 'runs'> {
  runs: Record<CompareRole, { id: number; status: RunStatus; step: number | null; steps: number | null }>
}

/** What POST /compare takes: the settings of POST /runs except the objective. */
export interface CompareRequest {
  scenarioId: number
  start: OptStart
  params: Omit<OptimiseRequest, 'scenarioId' | 'start' | 'objective'>
}

export async function createCompare({ scenarioId, start, params: r }: CompareRequest, signal: AbortSignal): Promise<CompareView> {
  const response = await request('/compare', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({
      scenario_id: scenarioId,
      initial_plan: start.kind === 'random' ? { kind: 'random' } : start,
      seats: start.kind === 'random' ? start.seats : undefined,
      tolerance: r.tolerance,
      seed: r.seed,
      steps: r.steps,
      temp_start: r.tempStart,
      temp_end: r.tempEnd,
      schedule: r.schedule,
      k: r.k,
      compactness_weight: r.compactnessWeight,
      compactness: r.compactness,
      proposal: r.proposal,
      coarse: r.coarse ? true : undefined,
      new_seats: r.newSeats,
      time_limit_seconds: r.timeLimitSeconds,
      reserve_sc: r.reservation.sc,
      reserve_st: r.reservation.st,
      reservation_objective: r.reservationObjective ? true : undefined,
      reservation_weight: r.reservationObjective ? r.reservationWeight : undefined,
    }),
    signal,
  })
  return (await response.json()) as CompareView
}

export const fetchCompare = (id: number, signal?: AbortSignal) => getJson<CompareView>(`/compare/${id}`, signal)

export const fetchCompares = (signal?: AbortSignal) => getJson<CompareListItem[]>('/compare?limit=20', signal)

export async function cancelCompare(id: number): Promise<CompareView> {
  return (await request(`/compare/${id}/cancel`, { method: 'POST' })).json() as Promise<CompareView>
}
