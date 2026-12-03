export type ViewName = 'map' | 'compare'

const base =
  'flex min-h-11 items-center justify-center px-4 text-sm transition-colors hover:bg-ink/10 active:bg-ink/20 aria-[current=page]:bg-ink aria-[current=page]:text-paper aria-[current=page]:hover:bg-ink'

/** Map and Compare are two views of the same app; the address says which one, so a reload keeps it. */
export default function ViewSwitch({ current }: { current: ViewName }) {
  return (
    <nav aria-label="View" className="inline-flex divide-x divide-ink overflow-hidden rounded-ctl border border-ink">
      <a href="#/" aria-current={current === 'map' ? 'page' : undefined} className={base}>
        Map
      </a>
      <a href="#/compare" aria-current={current === 'compare' ? 'page' : undefined} className={base}>
        Compare
      </a>
    </nav>
  )
}
