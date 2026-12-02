import type { Basemap } from '../map/basemaps'

const link = 'underline underline-offset-2 hover:text-ink'

export default function Credits({ basemap }: { basemap: Basemap }) {
  return (
    <footer className="border-t border-rule pt-3 text-xs leading-relaxed text-ink-muted">
      <p>
        Boundaries:{' '}
        <a className={link} href="https://www.geoboundaries.org/" target="_blank" rel="noreferrer">
          geoBoundaries
        </a>
        , from{' '}
        <a className={link} href="https://datameet.org/" target="_blank" rel="noreferrer">
          DataMeet
        </a>
        ,{' '}
        <a className={link} href="https://creativecommons.org/licenses/by/2.5/in/" target="_blank" rel="noreferrer">
          CC BY 2.5 IN
        </a>
        .
      </p>
      <p className="mt-1">
        Constituency boundaries:{' '}
        <a className={link} href="https://github.com/datameet/maps" target="_blank" rel="noreferrer">
          DataMeet community maps
        </a>{' '}
        (assembly constituencies, 2008 delimitation),{' '}
        <a className={link} href="https://creativecommons.org/licenses/by/2.5/in/" target="_blank" rel="noreferrer">
          CC BY 2.5 India
        </a>
        .
      </p>
      <p className="mt-1">
        {basemap === 'carto' ? (
          <>
            Basemap: &copy;{' '}
            <a className={link} href="https://carto.com/attributions" target="_blank" rel="noreferrer">
              CARTO
            </a>
            , &copy;{' '}
          </>
        ) : (
          <>
            Basemap:{' '}
            <a className={link} href="https://openfreemap.org/" target="_blank" rel="noreferrer">
              OpenFreeMap
            </a>
            , &copy;{' '}
          </>
        )}
        <a className={link} href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">
          OpenStreetMap
        </a>{' '}
        contributors.
      </p>
      {basemap === 'carto' && <p className="mt-1">OpenFreeMap did not load; showing the CARTO Positron fallback.</p>}
      {basemap === 'none' && <p className="mt-1 text-alert">No basemap could be loaded. The hexes are still drawn.</p>}
    </footer>
  )
}
