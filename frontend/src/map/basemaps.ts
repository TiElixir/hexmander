export type Basemap = 'openfreemap' | 'carto' | 'none'

export const OPENFREEMAP_STYLE = 'https://tiles.openfreemap.org/styles/positron'
export const CARTO_STYLE = 'https://basemaps.cartocdn.com/gl/positron-gl-style/style.json'

/** How long the map may take to load (style, tiles and fonts) before the fallback is tried. */
export const LOAD_TIMEOUT_MS = 6_000
