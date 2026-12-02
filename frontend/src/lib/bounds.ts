import { cellToLatLng } from 'h3-js'

/** [west, south, east, north] */
export type Bounds = [number, number, number, number]

export function boundsOfCells(cells: readonly string[]): Bounds {
  let west = Infinity
  let south = Infinity
  let east = -Infinity
  let north = -Infinity
  for (const cell of cells) {
    const [lat, lng] = cellToLatLng(cell)
    if (lng < west) west = lng
    if (lng > east) east = lng
    if (lat < south) south = lat
    if (lat > north) north = lat
  }
  return [west, south, east, north]
}

export function unionBounds(all: readonly Bounds[]): Bounds | null {
  if (all.length === 0) return null
  return all.reduce<Bounds>(
    (a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])],
    [Infinity, Infinity, -Infinity, -Infinity],
  )
}
