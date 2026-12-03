import { useEffect, useState } from 'react'
import App from './App'
import CompareView from './compare/CompareView'

type Route = { view: 'map' } | { view: 'compare'; id: number | null }

/** `#/compare/12` is compare 12, `#/compare` the list of recent ones, anything else the map. */
export function parseRoute(hash: string): Route {
  const m = /^#\/compare(?:\/(\d{1,18}))?\/?$/.exec(hash)
  return m ? { view: 'compare', id: m[1] ? Number(m[1]) : null } : { view: 'map' }
}

export const compareHref = (id: number) => `#/compare/${id}`

export default function Root() {
  const [route, setRoute] = useState<Route>(() => parseRoute(window.location.hash))
  // The map is mounted the first time it is shown and then kept, hidden, so its state (scenario, runs, camera) is still
  // there when the person comes back from a compare. A compare opened straight from its address never builds the map.
  const [mapSeen, setMapSeen] = useState(route.view === 'map')
  useEffect(() => {
    const onHash = () => setRoute(parseRoute(window.location.hash))
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])
  useEffect(() => {
    if (route.view === 'map') setMapSeen(true)
  }, [route.view])

  return (
    <>
      {mapSeen && (
        <div className={route.view === 'map' ? 'contents' : 'hidden'}>
          <App onOpenCompare={(id) => (window.location.hash = compareHref(id))} />
        </div>
      )}
      {route.view === 'compare' && <CompareView id={route.id} />}
    </>
  )
}
