import { cellsToMultiPolygon } from 'h3-js'

/** Every ring of every district boundary, as one binary path buffer for deck.gl's PathLayer. */
export interface Borders {
  /** Number of rings. */
  length: number
  /** Index of each ring's first vertex; rings are closed (first vertex repeated at the end). */
  startIndices: Uint32Array
  /** lng, lat pairs. */
  positions: Float64Array
  /** The district each ring belongs to. */
  ringDistrict: Uint16Array
  /**
   * 0, 1 (SC) or 2 (ST) per district, for the plan these outlines were built from, so the reserved outlines always
   * match the borders drawn. Set by the caller after the build.
   */
  reserved?: Uint8Array
}

export interface BuildOptions {
  signal?: AbortSignal
  /** A slice of work longer than this hands the thread back before the next district. */
  sliceMs?: number
  /** Called once per slice; the benchmark uses it to see the longest block. */
  onSlice?: (ms: number) => void
}

const yieldThread = () => new Promise<void>((resolve) => setTimeout(resolve, 0))

/**
 * Outline of each district by `cellsToMultiPolygon`. A hex-to-hex edge shared by two districts shows up in both
 * outlines, so it is drawn twice; that costs nothing visible. Work is cut into slices between districts so the page
 * stays responsive. Returns null when `signal` aborts.
 */
export async function buildBorders(
  ids: readonly string[],
  assignment: ArrayLike<number>,
  seats: number,
  { signal, sliceMs = 10, onSlice }: BuildOptions = {},
): Promise<Borders | null> {
  const cells: string[][] = Array.from({ length: seats }, () => [])
  for (let i = 0; i < assignment.length; i++) cells[assignment[i]!]!.push(ids[i]!)

  const chunks: number[][] = []
  const starts: number[] = []
  const owner: number[] = []
  let vertices = 0
  let sliceStart = performance.now()
  for (let d = 0; d < seats; d++) {
    if (signal?.aborted) return null
    if (cells[d]!.length === 0) continue
    for (const polygon of cellsToMultiPolygon(cells[d]!, true)) {
      for (const ring of polygon) {
        const flat: number[] = []
        for (const [lng, lat] of ring) flat.push(lng!, lat!)
        starts.push(vertices)
        owner.push(d)
        vertices += ring.length
        chunks.push(flat)
      }
    }
    const elapsed = performance.now() - sliceStart
    if (elapsed >= sliceMs) {
      onSlice?.(elapsed)
      await yieldThread()
      sliceStart = performance.now()
    }
  }
  onSlice?.(performance.now() - sliceStart)
  if (signal?.aborted) return null

  const positions = new Float64Array(vertices * 2)
  let at = 0
  for (const flat of chunks) {
    positions.set(flat, at)
    at += flat.length
  }
  return { length: starts.length, startIndices: Uint32Array.from(starts), positions, ringDistrict: Uint16Array.from(owner) }
}
