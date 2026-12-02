"""Simulated reservation of seats for Scheduled Castes (SC) and Scheduled Tribes (ST).

> The real reservation is decided by law and is NOT what this computes. It is a simulation from the scenario's
> synthetic SC and ST population shares, drawn again for every plan.

Rule, applied to any plan (the initial plan, a real plan, every live frame and the final plan):

1. Counts. `n_SC = round_half_up(sc_fraction * seats)` and `n_ST = round_half_up(st_fraction * seats)`, where
   `round_half_up(x) = floor(x + 0.5)`, evaluated with a 1e-9 allowance so that a product that is exactly a half in
   decimal (0.35 * 10) rounds up whatever the float error. Then `n_ST` is cut to `seats - n_SC` so the two never
   exceed the number of seats. A fraction of 0 gives 0 seats; `n_ST` may be 0.
2. SC first. A district's SC share is its SC population over its population. The `n_SC` districts with the highest
   SC share are reserved for SC.
3. ST next. Among the districts that are left, the `n_ST` with the highest ST share are reserved for ST.
4. Eligibility. A district with a share of exactly 0 for the group is never reserved for it, so a scenario in which
   the group has no population (or has no such group) reserves 0 seats for it, and says so in `shortfall`.
5. Ties. Shares are rounded to 12 decimals, so float noise does not decide anything, and equal shares are broken by
   the lower district number (the stored 0-based id; the UI shows it plus one). The result is a function of the plan
   and the scenario only.

Reservation changes nothing about who votes: it reads populations, never votes, and writes no votes.

A group is identified by its name in the scenario (`config/groups.yaml`): "SC" and "ST". The seven groups there are the
only ones a scenario can have, and every scenario has both; a scenario that lacked one would simply reserve no seats
for it.
"""

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

SC = "SC"
ST = "ST"
GROUPS = (SC, ST)
SHARE_DIGITS = 12
HALF_ALLOWANCE = 1e-9


def reserved_count(fraction: float, seats: int) -> int:
    """`round_half_up(fraction * seats)`, between 0 and `seats`."""
    return min(max(int(math.floor(fraction * seats + 0.5 + HALF_ALLOWANCE)), 0), seats)


def counts(sc_fraction: float, st_fraction: float, seats: int) -> tuple[int, int]:
    """(n_SC, n_ST) for a plan of `seats` districts."""
    n_sc = reserved_count(sc_fraction, seats)
    return n_sc, min(reserved_count(st_fraction, seats), seats - n_sc)


def of_params(params: dict[str, Any]) -> tuple[float, float]:
    """(SC fraction, ST fraction) a run was asked for: in `anneal` for an optimisation, in `reservation` for a plan."""
    given = params.get("reservation") or {}
    anneal = params.get("anneal") or {}
    return float(given.get("sc", anneal.get("reserve_sc", 0.0))), float(given.get("st", anneal.get("reserve_st", 0.0)))


def shares(group: NDArray[np.floating] | None, population: NDArray[np.floating]) -> NDArray[np.float64]:
    """The group's share of each district, rounded; zeros when the scenario has no such group."""
    if group is None:
        return np.zeros(len(population))
    group = np.asarray(group, dtype=np.float64)
    out = np.divide(group, population, out=np.zeros(len(population)), where=population > 0)
    return np.round(out, SHARE_DIGITS)


def top(share: NDArray[np.float64], n: int, taken: NDArray[np.bool_]) -> NDArray[np.int64]:
    """The `n` districts not in `taken` with the highest positive share; ties go to the lower district number."""
    if n <= 0:
        return np.zeros(0, dtype=np.int64)
    order = np.lexsort((np.arange(len(share)), -share))
    order = order[~taken[order] & (share[order] > 0)]
    return order[:n].astype(np.int64)


@dataclass(frozen=True)
class Reservation:
    """`kind[d]` is 0 (open), 1 (reserved for SC) or 2 (reserved for ST). `sc_share` and `st_share` are the districts'
    shares. `wanted` is (n_SC, n_ST) by the counting rule, `shortfall` how many of them no district qualified for."""

    kind: NDArray[np.int8]
    sc_share: NDArray[np.float64]
    st_share: NDArray[np.float64]
    sc_districts: NDArray[np.int64]  # in rank order
    st_districts: NDArray[np.int64]
    wanted: tuple[int, int]

    @property
    def shortfall(self) -> tuple[int, int]:
        return self.wanted[0] - len(self.sc_districts), self.wanted[1] - len(self.st_districts)

    def score(self) -> float:
        """The secondary objective: the shares of the reserved districts for the group each is reserved for, summed
        (SC districts by their SC share, ST districts by their ST share). Higher means the reserved seats sit where
        the groups they are for are most numerous."""
        return float(self.sc_share[self.sc_districts].sum() + self.st_share[self.st_districts].sum())

    def summary(self, sc_fraction: float, st_fraction: float) -> dict[str, Any]:
        """The block stored with a frame: the settings, the counts and the list of reserved seats (SC first, each in
        order of rank), with the district's 0-based id and the group's share of it."""
        seats = [
            {"district": int(d), "kind": SC, "share": float(self.sc_share[d])} for d in self.sc_districts
        ] + [{"district": int(d), "kind": ST, "share": float(self.st_share[d])} for d in self.st_districts]
        return {
            "simulated": True,
            "sc_fraction": sc_fraction,
            "st_fraction": st_fraction,
            "wanted": {SC: self.wanted[0], ST: self.wanted[1]},
            "counts": {SC: len(self.sc_districts), ST: len(self.st_districts)},
            "shortfall": {SC: self.shortfall[0], ST: self.shortfall[1]},
            "seats": seats,
        }


def reserve(
    sc: NDArray[np.floating] | None,
    st: NDArray[np.floating] | None,
    population: NDArray[np.floating],
    n_sc: int,
    n_st: int,
) -> Reservation:
    """Reserve seats in a plan from its per-district SC, ST and total population (arrays of one entry per district;
    `sc` or `st` is None when the scenario has no such group)."""
    population = np.asarray(population, dtype=np.float64)
    sc_share = shares(sc, population)
    st_share = shares(st, population)
    taken = np.zeros(len(population), dtype=bool)
    sc_d = top(sc_share, n_sc, taken)
    taken[sc_d] = True
    st_d = top(st_share, n_st, taken)
    kind = np.zeros(len(population), dtype=np.int8)
    kind[sc_d] = 1
    kind[st_d] = 2
    return Reservation(kind, sc_share, st_share, sc_d, st_d, (n_sc, n_st))
