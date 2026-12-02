import { useId, useState, type KeyboardEvent, type PointerEvent } from 'react'
import type { SeatsVotes } from '../api/client'
import { curvePoints, currentIndex, nearestByVotes, pointText, scale, swingText } from '../lib/seatsVotes'

const W = 320
const H = 250
const LEFT = 46
const RIGHT = 12
const TOP = 12
const BOTTOM = 44
const TICKS = [0, 0.25, 0.5, 0.75, 1]

const px = (v: number) => scale(v, LEFT, W - RIGHT)
const py = (v: number) => scale(v, H - BOTTOM, TOP)
const label = (v: number) => `${Math.round(v * 100)}%`

/**
 * NDA's share of the seats against its share of the votes as every district swings together from -15 to +15 points,
 * drawn by hand in SVG. The dashed diagonal is proportional representation (seats share equal to votes share); a
 * curve above it favours NDA. The ring marks the plan itself (no swing). Move the pointer over the plot, or focus it
 * and use the arrow keys, to read each swing.
 */
export default function SeatsVotesChart({ curve, state }: { curve: SeatsVotes; state: string }) {
  const points = curvePoints(curve)
  const now = currentIndex(points)
  const [picked, setPicked] = useState<number | null>(null)
  const id = useId()
  if (points.length === 0) return null
  const at = Math.min(picked ?? now, points.length - 1)
  const p = points[at]!
  const current = points[now]!
  const path = points.map((q, i) => `${i === 0 ? 'M' : 'L'}${px(q.votes).toFixed(1)},${py(q.seatShare).toFixed(1)}`).join(' ')

  const onPointer = (e: PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    const x = ((e.clientX - box.left) / box.width) * W
    const votes = (x - LEFT) / (W - RIGHT - LEFT)
    setPicked(nearestByVotes(points, votes))
  }
  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    const step = e.key === 'ArrowRight' || e.key === 'ArrowUp' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? -1 : 0
    if (step !== 0) setPicked(Math.max(0, Math.min(points.length - 1, at + step)))
    else if (e.key === 'Home') setPicked(0)
    else if (e.key === 'End') setPicked(points.length - 1)
    else if (e.key === 'Escape') setPicked(null)
    else return
    e.preventDefault()
  }

  return (
    <figure className="mt-3">
      <figcaption className="text-xs font-semibold">Seats against votes, {state}</figcaption>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="mt-1 block w-full touch-none rounded-ctl border border-rule bg-paper"
        role="group"
        tabIndex={0}
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-readout`}
        onPointerMove={onPointer}
        onPointerLeave={() => setPicked(null)}
        onKeyDown={onKey}
        onBlur={() => setPicked(null)}
      >
        <title id={`${id}-title`}>
          {`Seats against votes. NDA share of seats against NDA share of votes under a uniform swing of every district from −15 to +15 points. Left and right arrow keys step through the swings.`}
        </title>
        {TICKS.map((t) => (
          <g key={t}>
            <line x1={px(0)} x2={px(1)} y1={py(t)} y2={py(t)} className="stroke-rule" strokeWidth={t === 0.5 ? 1.25 : 0.75} />
            <line x1={px(t)} x2={px(t)} y1={py(0)} y2={py(1)} className="stroke-rule" strokeWidth={t === 0.5 ? 1.25 : 0.75} />
            <text x={LEFT - 6} y={py(t) + 4} textAnchor="end" className="fill-ink text-[11px]">
              {label(t)}
            </text>
            <text x={px(t)} y={H - BOTTOM + 15} textAnchor="middle" className="fill-ink text-[11px]">
              {label(t)}
            </text>
          </g>
        ))}
        <rect x={px(0)} y={py(1)} width={px(1) - px(0)} height={py(0) - py(1)} fill="none" className="stroke-ink" strokeWidth={1} />
        <line x1={px(0)} y1={py(0)} x2={px(1)} y2={py(1)} className="stroke-ink-muted" strokeWidth={1.5} strokeDasharray="5 4" />
        <text x={px(0.64)} y={py(0.64) + 16} transform={`rotate(-45 ${px(0.64)} ${py(0.64) + 16})`} textAnchor="middle" className="fill-ink-muted text-[10px]">
          proportional
        </text>
        <path d={path} fill="none" className="stroke-ink" strokeWidth={2.25} strokeLinejoin="round" />
        {points.map((q, i) => (
          <circle key={q.swing} cx={px(q.votes)} cy={py(q.seatShare)} r={i === at ? 0 : 1.6} className="fill-ink" />
        ))}
        <circle cx={px(current.votes)} cy={py(current.seatShare)} r={6} fill="none" className="stroke-ink" strokeWidth={2.5} />
        <circle cx={px(current.votes)} cy={py(current.seatShare)} r={2.5} className="fill-ink" />
        {at !== now && (
          <g>
            <line x1={px(p.votes)} x2={px(p.votes)} y1={py(0)} y2={py(1)} className="stroke-ink" strokeWidth={0.75} strokeDasharray="2 3" />
            <rect x={px(p.votes) - 4} y={py(p.seatShare) - 4} width={8} height={8} className="fill-paper stroke-ink" strokeWidth={2} />
          </g>
        )}
        <text x={(LEFT + W - RIGHT) / 2} y={H - 6} textAnchor="middle" className="fill-ink text-[11px]">
          NDA share of votes
        </text>
        <text transform={`translate(11 ${(TOP + H - BOTTOM) / 2}) rotate(-90)`} textAnchor="middle" className="fill-ink text-[11px]">
          NDA share of seats
        </text>
      </svg>
      <p id={`${id}-readout`} role="status" className="mt-1 text-xs tabular-nums">
        {at === now ? `This plan, ${pointText(current, curve.districts)}` : pointText(p, curve.districts)}
      </p>
      <p className="text-xs text-ink-muted">
        Ring: this plan. Dashed line: seats in proportion to votes. Each dot is one point of swing, every district moved
        by the same amount, from {swingText(points[0]!.swing)} to {swingText(points[points.length - 1]!.swing)}. Above the dashed line
        NDA gets more seats than its votes alone would give.
      </p>
      <details className="text-xs">
        <summary className="flex min-h-11 items-center text-ink-muted">Values as a table</summary>
        <table className="w-full text-left">
          <caption className="sr-only">NDA seats and vote share by swing</caption>
          <thead className="text-ink-muted">
            <tr>
              <th scope="col" className="pb-1 font-normal">Swing</th>
              <th scope="col" className="pb-1 text-right font-normal">Votes</th>
              <th scope="col" className="pb-1 text-right font-normal">Seats</th>
            </tr>
          </thead>
          <tbody>
            {points.map((q) => (
              <tr key={q.swing} className={`border-t border-rule ${q.swing === current.swing ? 'font-semibold' : ''}`}>
                <th scope="row" className="py-0.5 font-normal">{swingText(q.swing)}</th>
                <td className="py-0.5 text-right tabular-nums">{(q.votes * 100).toFixed(1)}%</td>
                <td className="py-0.5 text-right tabular-nums">
                  {q.seats} of {curve.districts}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  )
}
