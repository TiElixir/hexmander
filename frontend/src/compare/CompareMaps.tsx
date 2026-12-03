import { Deck, MapView } from '@deck.gl/core'
import { H3HexagonLayer } from '@deck.gl/geo-layers'
import { WebMercatorViewport } from '@math.gl/web-mercator'
import { useEffect, useLayoutEffect, useRef, useState, type MutableRefObject } from 'react'
import type { CompareRole } from '../api/client'
import type { Borders } from '../lib/borders'
import type { Bounds } from '../lib/bounds'
import { borderLayer } from '../map/layers'

export interface MapPanel {
  role: CompareRole
  /** RGBA per hex in idx order; null while the run has no plan yet (the state is drawn as a quiet outline). */
  colors: Uint8ClampedArray | null
  /** Changes whenever `colors` is rewritten. */
  version: number
  borders: Borders | null
  label: string
}

interface Props {
  ids: readonly string[]
  bounds: Bounds
  panels: MapPanel[]
  /** The slots' rectangles in the container's own pixels, for the video export. */
  slotsRef: MutableRefObject<Rect[]>
}

export interface Rect {
  x: number
  y: number
  width: number
  height: number
}

const WAITING_FILL: [number, number, number, number] = [86, 91, 97, 46]
const PAD = 14

/**
 * The three plans in one WebGL canvas: one deck.gl `Deck` with three views side by side, one per slot of the layout,
 * so the page holds one GL context however many maps it shows. The hex ids array is shared by the three hex layers
 * and nothing is fetched or decoded again per map. The cameras are fixed (no pan or zoom): each view is fitted to
 * the state in its slot, so a screenshot is the same every time. There is no basemap.
 */
export default function CompareMaps({ ids, bounds, panels, slotsRef }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const slots = useRef<(HTMLDivElement | null)[]>([])
  const deck = useRef<Deck<MapView[]> | null>(null)
  const [rects, setRects] = useState<Rect[] | null>(null)

  useLayoutEffect(() => {
    const element = host.current!
    const measure = () => {
      const base = element.getBoundingClientRect()
      const next = slots.current.map((slot) => {
        const r = slot!.getBoundingClientRect()
        return { x: Math.round(r.left - base.left), y: Math.round(r.top - base.top), width: Math.round(r.width), height: Math.round(r.height) }
      })
      slotsRef.current = next
      setRects((prev) => (prev && prev.length === next.length && prev.every((p, i) => JSON.stringify(p) === JSON.stringify(next[i])) ? prev : next))
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [slotsRef])

  useEffect(() => {
    const instance = new Deck<MapView[]>({
      parent: host.current!,
      controller: false,
      useDevicePixels: Math.min(2, window.devicePixelRatio || 1),
      layers: [],
      layerFilter: ({ layer, viewport }) => layer.id.includes(`@${viewport.id}`),
      getCursor: () => 'default',
    })
    deck.current = instance
    return () => {
      deck.current = null
      instance.finalize()
    }
  }, [])

  useEffect(() => {
    if (!deck.current || !rects) return
    // fitBounds asserts that the view is wider and taller than twice the padding; a slot can be smaller for a moment
    // (before layout, a tiny window, a hidden tab), so wait for a size it can fit into.
    if (rects.some((r) => r.width <= 2 * PAD + 1 || r.height <= 2 * PAD + 1)) return
    const views = panels.map((p, i) => new MapView({ id: p.role, ...rects[i]!, controller: false }))
    const viewState = Object.fromEntries(
      panels.map((p, i) => {
        const { width, height } = rects[i]!
        const fit = new WebMercatorViewport({ width, height }).fitBounds(
          [
            [bounds[0], bounds[1]],
            [bounds[2], bounds[3]],
          ],
          { padding: PAD },
        )
        return [p.role, { longitude: fit.longitude, latitude: fit.latitude, zoom: fit.zoom, pitch: 0, bearing: 0 }]
      }),
    )
    const layers = panels.flatMap((p) => {
      const colors = p.colors
      return [
        new H3HexagonLayer<string>({
          id: `hexes@${p.role}`,
          data: ids as string[],
          getHexagon: (id) => id,
          extruded: false,
          filled: true,
          stroked: false,
          getFillColor: colors
            ? (_id, { index, target }) => {
                const i = index * 4
                target[0] = colors[i]!
                target[1] = colors[i + 1]!
                target[2] = colors[i + 2]!
                target[3] = colors[i + 3]!
                return target as unknown as [number, number, number, number]
              }
            : WAITING_FILL,
          updateTriggers: { getFillColor: [colors ? p.version : 0] },
          pickable: false,
        }),
        ...(p.borders ? [borderLayer(`@${p.role}`, p.borders)] : []),
      ]
    })
    deck.current.setProps({ views, viewState: viewState as never, layers })
  }, [panels, rects, ids, bounds])

  // Deck appends its canvas to this element, and a second one it makes for the GL device; neither may take part in the layout.
  return (
    <div
      ref={host}
      className="relative min-h-0 flex-1 overflow-hidden [&>canvas]:pointer-events-none [&>canvas]:absolute [&>canvas]:top-0 [&>canvas]:left-0"
    >
      <div className="pointer-events-none absolute inset-0 z-10 grid grid-cols-3 gap-x-6 px-6">
        {panels.map((p, i) => (
          <div
            key={p.role}
            ref={(el) => {
              slots.current[i] = el
            }}
            role="img"
            aria-label={p.label}
            className="min-h-0"
          />
        ))}
      </div>
    </div>
  )
}
