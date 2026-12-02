// No imports on purpose: the chart's arithmetic is also checked from node.

export interface Curve {
  swing: number[]
  nda_vote_share: (number | null)[]
  nda_seats: number[]
  districts: number
}

export interface Point {
  swing: number
  votes: number
  seats: number
  /** NDA seats as a share of all districts. */
  seatShare: number
}

/** The curve as points; a swing with no votes at all (no vote share) is left out. */
export function curvePoints(curve: Curve): Point[] {
  const out: Point[] = []
  curve.swing.forEach((swing, i) => {
    const votes = curve.nda_vote_share[i]
    if (votes === null || votes === undefined) return
    const seats = curve.nda_seats[i]!
    out.push({ swing, votes, seats, seatShare: curve.districts > 0 ? seats / curve.districts : 0 })
  })
  return out
}

/** The point of the plan itself: swing 0. */
export function currentIndex(points: Point[]): number {
  let best = 0
  points.forEach((p, i) => {
    if (Math.abs(p.swing) < Math.abs(points[best]!.swing)) best = i
  })
  return best
}

/** Index of the point whose vote share is nearest to `votes`. */
export function nearestByVotes(points: Point[], votes: number): number {
  let best = 0
  points.forEach((p, i) => {
    if (Math.abs(p.votes - votes) < Math.abs(points[best]!.votes - votes)) best = i
  })
  return best
}

/** Map a value in [0, 1] to a pixel position along an axis that starts at `from` and ends at `to`. */
export const scale = (v: number, from: number, to: number): number => from + (to - from) * v

/** A swing as "+3 points", "-2 points", "no swing" (the minus is a real minus sign). */
export function swingText(swing: number): string {
  const points = Math.round(swing * 100)
  if (points === 0) return 'no swing'
  return `${points > 0 ? '+' : '−'}${Math.abs(points)} ${Math.abs(points) === 1 ? 'point' : 'points'}`
}

const pct = (v: number) => `${(v * 100).toFixed(1)}%`

/** What a point says, in words: used for the hover readout and the table's text. */
export function pointText(p: Point, districts: number): string {
  return `${swingText(p.swing)}: NDA ${pct(p.votes)} of votes, ${p.seats} of ${districts} seats (${pct(p.seatShare)})`
}

/** The proportional reference: seats share equal to votes share. */
export const proportional = (votes: number): number => votes
