// No imports from the app on purpose: this file is also checked from node.

/** One entry of the server's reserved list: a district (0-based id), the group it is reserved for and that group's share. */
export interface ReservedEntry {
  district: number
  kind: 'SC' | 'ST'
  share: number
}

export const OPEN = 0
export const RESERVED_SC = 1
export const RESERVED_ST = 2

/** 0 (open), 1 (reserved for SC) or 2 (reserved for ST) for each of `seats` districts. */
export function reservedKinds(seats: number, reserved: { seats: ReservedEntry[] } | undefined): Uint8Array {
  const out = new Uint8Array(seats)
  for (const r of reserved?.seats ?? []) {
    if (r.district >= 0 && r.district < seats) out[r.district] = r.kind === 'SC' ? RESERVED_SC : RESERVED_ST
  }
  return out
}

/** The reserved entry of each district, by district id. */
export function reservedById(reserved: { seats: ReservedEntry[] } | undefined): Map<number, ReservedEntry> {
  return new Map((reserved?.seats ?? []).map((r) => [r.district, r]))
}
