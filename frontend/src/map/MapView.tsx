import { MapboxOverlay } from '@deck.gl/mapbox'
import maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import { useEffect, useRef } from 'react'
import type { Bounds } from '../lib/bounds'
import { CARTO_STYLE, OPENFREEMAP_STYLE, LOAD_TIMEOUT_MS, type Basemap } from './basemaps'
import { watchLoad } from './loadWatch'
import type { Layer } from '@deck.gl/core'

interface Props {
  layers: Layer[]
  fitTo: Bounds | null
  onBasemap: (basemap: Basemap) => void
}

const INDIA_NORTH: [number, number] = [82.5, 26.3]

export default function MapView({ layers, fitTo, onBasemap }: Props) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<maplibregl.Map | null>(null)
  const overlayRef = useRef<MapboxOverlay | null>(null)
  const onBasemapRef = useRef(onBasemap)
  onBasemapRef.current = onBasemap
  const fitRef = useRef<Bounds | null>(fitTo)
  fitRef.current = fitTo
  const fitKey = fitTo ? fitTo.join(',') : ''
  const userMoved = useRef(false)
  const fitNow = useRef<(animate: boolean) => void>(() => {})

  useEffect(() => {
    const map = new maplibregl.Map({
      container: container.current!,
      style: OPENFREEMAP_STYLE,
      center: INDIA_NORTH,
      zoom: 5,
      attributionControl: { compact: true },
    })
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')
    const overlay = new MapboxOverlay({ interleaved: false, layers: [] })
    map.addControl(overlay as unknown as maplibregl.IControl)
    mapRef.current = map
    overlayRef.current = overlay

    fitNow.current = (animate: boolean) => {
      const bounds = fitRef.current
      if (!bounds) return
      const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
      map.fitBounds(
        [
          [bounds[0], bounds[1]],
          [bounds[2], bounds[3]],
        ],
        { padding: 32, maxZoom: 9, duration: animate && !reduceMotion ? 500 : 0 },
      )
    }
    // The map is fitted again when its container changes size or the map finishes loading, unless the person has
    // panned or zoomed by hand since the last fit.
    const element = container.current!
    const touched = () => {
      userMoved.current = true
    }
    for (const type of ['wheel', 'pointerdown', 'keydown', 'touchstart'] as const) {
      element.addEventListener(type, touched, { passive: true })
    }
    let frame = 0
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        map.resize()
        if (!userMoved.current) fitNow.current(false)
      })
    })
    observer.observe(element)
    map.on('load', () => {
      if (!userMoved.current) fitNow.current(false)
    })

    let current: Basemap = 'openfreemap'
    let styleLoaded = false
    let disposed = false
    let stopWatch = () => {}
    const fallBack = () => {
      stopWatch()
      if (disposed) return
      if (current === 'openfreemap') {
        current = 'carto'
        styleLoaded = false
        onBasemapRef.current('carto')
        map.setStyle(CARTO_STYLE)
        stopWatch = watchLoad(LOAD_TIMEOUT_MS, fallBack)
      } else if (!styleLoaded) {
        current = 'none'
        onBasemapRef.current('none')
      }
    }
    // `load` waits for tiles and fonts; a style can load while its font files stall. The limit counts only time the
    // page could run (see loadWatch.ts): a main thread blocked by a stalled GPU process is not a slow network.
    stopWatch = watchLoad(LOAD_TIMEOUT_MS, fallBack)
    map.on('style.load', () => {
      styleLoaded = true
    })
    map.on('load', () => stopWatch())
    map.on('error', () => {
      if (!disposed && !styleLoaded && current !== 'none') fallBack()
    })

    return () => {
      disposed = true
      stopWatch()
      observer.disconnect()
      cancelAnimationFrame(frame)
      for (const type of ['wheel', 'pointerdown', 'keydown', 'touchstart'] as const) {
        element.removeEventListener(type, touched)
      }
      map.remove()
      mapRef.current = null
      overlayRef.current = null
    }
  }, [])

  useEffect(() => {
    overlayRef.current?.setProps({ layers })
  }, [layers])

  useEffect(() => {
    if (!mapRef.current || !fitKey) return
    userMoved.current = false
    fitNow.current(true)
  }, [fitKey])

  // maplibre-gl.css is unlayered, so its `position: relative` beats Tailwind's `absolute` on the map element.
  return (
    <div className="absolute inset-0">
      <div ref={container} className="h-full w-full" />
    </div>
  )
}
