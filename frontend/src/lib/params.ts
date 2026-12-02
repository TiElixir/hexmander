export interface DensityParams {
  baseline: number
  peak_height: number
  spread_km: number
  noise: number
}

export interface ClusterParams {
  count: number
  spread_km: number
}

export interface GroupParams {
  share: number
  clumping: number
  p_nda: number
  turnout: number
}

/** What the panel edits and the API receives. City positions come from the server's config. */
export interface ScenarioParams {
  density: DensityParams
  clusters: ClusterParams
  groups: Record<string, GroupParams>
  binomial: boolean
}

export interface Limits {
  density: Record<keyof DensityParams, [number, number]>
  clusters: Record<keyof ClusterParams, [number, number]>
  group: Record<keyof GroupParams, [number, number]>
  seed: [number, number]
}

export interface Defaults {
  params: ScenarioParams
  groupNames: string[]
  limits: Limits
}

export const SEED_MAX = 2 ** 32 - 1

export const randomSeed = (): number => crypto.getRandomValues(new Uint32Array(1))[0]!

export const shareSum = (groups: Record<string, GroupParams>): number =>
  Object.values(groups).reduce((sum, g) => sum + g.share, 0)

/** The server divides each share by the sum; this mirrors it for instant display. */
export const effectiveShare = (groups: Record<string, GroupParams>, name: string): number => {
  const sum = shareSum(groups)
  return sum > 0 ? (groups[name]?.share ?? 0) / sum : 0
}

export const sameParams = (a: ScenarioParams, b: ScenarioParams): boolean => JSON.stringify(a) === JSON.stringify(b)
