/** Decoder for GET /scenarios/{id}/arrays: uint32 LE header length, JSON header, then float32 LE arrays. */

export interface ArraysHeader {
  format: string
  version: number
  dtype: string
  byte_order: string
  n_hexes: number
  groups: string[]
  arrays: { name: string; group?: string }[]
}

export interface DecodedArrays {
  n: number
  groups: string[]
  /** One view per group, idx order. */
  population: Float32Array[]
  nda: Float32Array
  india: Float32Array
  /** Sum over groups, idx order. */
  total: Float32Array
}

export function decodeArrays(buffer: ArrayBuffer): DecodedArrays {
  const length = new DataView(buffer).getUint32(0, true)
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 4, length))) as ArraysHeader
  if (header.format !== 'hexmander-scenario-arrays' || header.version !== 1 || header.dtype !== 'float32') {
    throw new Error('unexpected array format from the API')
  }
  const n = header.n_hexes
  const count = header.arrays.length
  const all = new Float32Array(buffer, 4 + length, count * n)
  const view = (k: number) => all.subarray(k * n, (k + 1) * n)
  const groups = header.groups
  const population = groups.map((_, g) => view(g))
  const total = new Float32Array(n)
  for (const p of population) for (let i = 0; i < n; i++) total[i]! += p[i]!
  return { n, groups, population, nda: view(count - 2), india: view(count - 1), total }
}
