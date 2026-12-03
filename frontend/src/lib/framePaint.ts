import type { LiveFrame } from './live'
import { districtTable, paintDistricts } from './plan'

/** RGBA per hex for a frame: the winner of each district, shaded by its margin (the same colouring as the main map's winner layer). */
export function paintFrame(frame: LiveFrame): Uint8ClampedArray {
  const { margin, winner } = frame.header.per_district
  return paintDistricts(frame.assignment, districtTable({ margin, winner }, 'winner'))
}
