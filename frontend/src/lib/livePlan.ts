import type { PlanMetrics, Winner } from '../api/client'
import type { LiveHeader } from './live'

const COMPETITIVE = 0.05

/**
 * The plan metrics of a live frame, worked out from the per-district sums in its header with the same rules as the
 * server (districting/metrics.py). Alliance vote shares do not depend on the plan, so they come from `base`.
 */
export function liveMetrics(base: PlanMetrics, h: LiveHeader): PlanMetrics {
  const { population, nda, india, winner: serverWinner, margin: serverMargin } = h.per_district
  const n = population.length
  const ideal = base.population.total / n
  const margin = new Array<number>(n)
  const deviation = new Array<number>(n)
  const winner = new Array<Winner>(n)
  const seats = { NDA: 0, INDIA: 0, tie: 0 }
  let competitive = 0
  let wastedNda = 0
  let wastedIndia = 0
  let total = 0
  for (let d = 0; d < n; d++) {
    const a = nda[d]!
    const b = india[d]!
    const t = a + b
    margin[d] = serverMargin?.[d] ?? (t > 0 ? (a - b) / t : 0)
    deviation[d] = population[d]! / ideal - 1
    winner[d] = serverWinner?.[d] ?? (a > b ? 'NDA' : b > a ? 'INDIA' : 'tie')
    seats[winner[d]!] += 1
    if (Math.abs(margin[d]!) < COMPETITIVE) competitive += 1
    total += t
    wastedNda += winner[d] === 'NDA' ? a - t / 2 : a
    wastedIndia += winner[d] === 'INDIA' ? b - t / 2 : b
  }
  // The server's metrics for this frame, when it sent them; the sums above are the fallback for a header without.
  const server = h.metrics
  return {
    ...base,
    seats,
    population: { ...base.population, ideal, max_deviation: h.max_deviation, min_deviation: h.min_deviation },
    competitive_seats: server?.competitive_seats ?? competitive,
    efficiency_gap: server ? server.efficiency_gap : total > 0 ? (wastedIndia - wastedNda) / total : null,
    mean_median: server?.mean_median ?? undefined,
    seats_votes: server?.seats_votes,
    compactness: server?.compactness,
    reserved: server?.reserved,
    vote_share: server?.vote_share ?? base.vote_share,
    districts: { population, nda, india, margin, deviation, winner },
  }
}
