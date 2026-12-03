import { H3HexagonLayer } from '@deck.gl/geo-layers'
import { PathStyleExtension } from '@deck.gl/extensions'
import { PathLayer } from '@deck.gl/layers'
import type { Borders } from '../lib/borders'
import { colorOf } from '../lib/colors'
import type { ColorView } from '../state/useLayerView'
import type { HexSet } from '../state/useHexes'

export interface HoverInfo {
  state: string
  index: number
  hexId: string
  x: number
  y: number
}

const PENDING_FILL: [number, number, number, number] = [86, 91, 97, 28]
const DATA_HIGHLIGHT: [number, number, number, number] = [28, 32, 36, 110]

/**
 * One layer per state. `data` is the cached id array, so the same reference is passed on every rebuild and
 * deck.gl never recomputes geometry. A recolour only rewrites the fill attribute, because the accessor reads
 * the typed colour array by index and `updateTriggers.getFillColor` changes with the array's version.
 */
export function hexLayer(set: HexSet, view: ColorView, onHover: (info: HoverInfo | null) => void) {
  const [r, g, b] = colorOf(set.state)
  const painted = view.kind === 'data'
  const colors = view.kind === 'data' ? view.colors : null
  return new H3HexagonLayer<string>({
    id: `hexes-${set.state}-${set.res}`,
    data: set.ids as string[],
    getHexagon: (id) => id,
    extruded: false,
    filled: true,
    stroked: !painted,
    getFillColor: colors
      ? (_id, { index, target }) => {
          const i = index * 4
          target[0] = colors[i]!
          target[1] = colors[i + 1]!
          target[2] = colors[i + 2]!
          target[3] = colors[i + 3]!
          return target as unknown as [number, number, number, number]
        }
      : view.kind === 'pending'
        ? PENDING_FILL
        : [r, g, b, 80],
    getLineColor: [r, g, b, 190],
    lineWidthUnits: 'pixels',
    getLineWidth: 0.6,
    updateTriggers: { getFillColor: [view.kind, view.kind === 'data' ? view.version : 0] },
    pickable: true,
    autoHighlight: true,
    highlightColor: painted ? DATA_HIGHLIGHT : [r, g, b, 200],
    onHover: (info) => {
      if (info.object === undefined || info.index < 0) onHover(null)
      else onHover({ state: set.state, index: info.index, hexId: info.object, x: info.x, y: info.y })
    },
  })
}

const BORDER_COLOR: [number, number, number, number] = [28, 32, 36, 235]

// deck.gl compares `data` by reference; one object per outline keeps a recolour from re-uploading the paths.
const binary = new WeakMap<Borders, object>()

/** District outlines of one state: a single layer, built once per plan. */
export function borderLayer(state: string, borders: Borders) {
  let data = binary.get(borders)
  if (!data) {
    data = {
      length: borders.length,
      startIndices: borders.startIndices,
      attributes: { getPath: { value: borders.positions, size: 2 } },
    }
    binary.set(borders, data)
  }
  return new PathLayer({
    id: `borders-${state}`,
    data: data as never,
    getColor: BORDER_COLOR,
    getWidth: 1.6,
    widthUnits: 'pixels',
    widthMinPixels: 1,
    jointRounded: true,
    pickable: false,
  })
}

// The outlines of the reserved districts, drawn over the district borders: a pale casing so the dashes read on any
// fill, then a dark dashed line. SC is long dashes and ST is dots, so the two never rest on colour or on the legend alone.
const CASING_COLOR: [number, number, number, number] = [255, 255, 255, 235]
const DASH_COLOR: [number, number, number, number] = [28, 32, 36, 255]
const SC_DASH: [number, number] = [11, 6]
const ST_DASH: [number, number] = [2.5, 6]
// 'path' keeps the pattern running along a ring; the default restarts it on every segment, and a border segment is one
// hex edge (a few pixels), shorter than an SC dash, so the outline drew solid.
const dashes = new PathStyleExtension({ dash: true, dashMode: 'path' })

const reservedData = new WeakMap<Borders, Record<1 | 2, object | null>>()

/** The rings of the districts reserved for `kind` as a binary path buffer, once per outline set. */
function reservedRings(borders: Borders, kind: 1 | 2): object | null {
  let entry = reservedData.get(borders)
  if (!entry) {
    entry = { 1: null, 2: null }
    reservedData.set(borders, entry)
    const kinds = borders.reserved
    if (kinds) {
      for (const k of [1, 2] as const) {
        const rings: number[] = []
        for (let r = 0; r < borders.length; r++) if (kinds[borders.ringDistrict[r]!] === k) rings.push(r)
        if (rings.length === 0) continue
        let vertices = 0
        const ends = (r: number) => (r + 1 < borders.length ? borders.startIndices[r + 1]! : borders.positions.length / 2)
        for (const r of rings) vertices += ends(r) - borders.startIndices[r]!
        const positions = new Float64Array(vertices * 2)
        const starts = new Uint32Array(rings.length)
        let at = 0
        rings.forEach((r, i) => {
          starts[i] = at
          const from = borders.startIndices[r]! * 2
          const to = ends(r) * 2
          positions.set(borders.positions.subarray(from, to), at * 2)
          at += (to - from) / 2
        })
        entry[k] = { length: rings.length, startIndices: starts, attributes: { getPath: { value: positions, size: 2 } } }
      }
    }
  }
  return entry[kind]
}

/** Two layers per reserved group: the casing and the dashed line. Empty when nothing is reserved. */
export function reservedLayers(state: string, borders: Borders): PathLayer[] {
  const out: PathLayer[] = []
  for (const kind of [1, 2] as const) {
    const data = reservedRings(borders, kind)
    if (!data) continue
    const name = kind === 1 ? 'sc' : 'st'
    const common = { data: data as never, widthUnits: 'pixels' as const, jointRounded: true, pickable: false }
    out.push(
      new PathLayer({ ...common, id: `reserved-casing-${name}-${state}`, getColor: CASING_COLOR, getWidth: 6 }),
      new PathLayer({
        ...common,
        id: `reserved-dash-${name}-${state}`,
        getColor: DASH_COLOR,
        getWidth: 3,
        getDashArray: kind === 1 ? SC_DASH : ST_DASH,
        dashUnits: 'pixels',
        extensions: [dashes],
      } as never),
    )
  }
  return out
}
