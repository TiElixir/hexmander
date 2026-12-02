"""The full metrics of one plan, as stored with a frame and as sent in a live header.

`plan_metrics` (districting.metrics) gives seats, vote share, efficiency gap, mean-median difference, competitive
seats, the seats-votes curve and population deviation from the votes and populations alone. This adds the two that
need more: compactness (needs the hex adjacency) and the simulated reservation (needs the SC and ST populations).
Sign conventions are defined once in districting.metrics.
"""

from typing import Any

import numpy as np
from numpy.typing import NDArray

from hexmander.districting import metrics as plan_metrics
from hexmander.districting import reservation as resv
from hexmander.optimize.base import Instance
from hexmander.optimize.objectives import COMPACTNESS_KINDS, perimeter_sides, polsby_popper

DEFAULT_COMPACTNESS = "cut_edges"


def plan_compactness(inst: Instance, assignment: NDArray[np.integer], seats: int, kind: str = DEFAULT_COMPACTNESS) -> dict[str, Any]:
    """Both compactness measures of a plan, and `score`, the value of the selected `kind`: the number of edges between
    districts (fewer is more compact) or the mean Polsby-Popper score (higher is rounder, at most 0.9069 for hexes).
    Computed with the same sides-of-hexes perimeter as the optimiser."""
    if kind not in COMPACTNESS_KINDS:
        raise ValueError(f"unknown compactness kind {kind!r}")
    n = inst.n
    a = np.asarray(assignment, dtype=np.int64)
    extended = np.append(a, seats)
    cut = (extended[inst.neighbours] != a[:, None]) & (inst.neighbours != n)
    count = np.bincount(a, minlength=seats)
    rowsum = np.bincount(a, weights=cut.sum(axis=1), minlength=seats)
    degree_sum = np.bincount(a, weights=inst.degree, minlength=seats)
    pp = polsby_popper(count, perimeter_sides(count, degree_sum, rowsum))
    cut_edges = int(cut.sum()) // 2
    mean_pp = float(pp.mean())
    return {
        "kind": kind,
        "score": cut_edges if kind == "cut_edges" else mean_pp,
        "cut_edges": cut_edges,
        "mean_polsby_popper": mean_pp,
    }


def reserve_plan(
    assignment: NDArray[np.integer],
    seats: int,
    population: NDArray[np.floating],
    sc: NDArray[np.floating] | None,
    st: NDArray[np.floating] | None,
    sc_fraction: float,
    st_fraction: float,
) -> resv.Reservation:
    """Reservation of a plan from its per-hex arrays."""
    pop = np.bincount(assignment, weights=population, minlength=seats)
    sc_d = None if sc is None else np.bincount(assignment, weights=sc, minlength=seats)
    st_d = None if st is None else np.bincount(assignment, weights=st, minlength=seats)
    return resv.reserve(sc_d, st_d, pop, *resv.counts(sc_fraction, st_fraction, seats))


def full_metrics(
    inst: Instance,
    assignment: NDArray[np.integer],
    seats: int,
    sc_fraction: float = 0.0,
    st_fraction: float = 0.0,
    compactness: str = DEFAULT_COMPACTNESS,
) -> dict[str, Any]:
    """`plan_metrics` plus `compactness` and `reserved` (the settings, counts and list of reserved seats)."""
    out = plan_metrics.plan_metrics(assignment, seats, inst.population, inst.nda, inst.india)
    out["compactness"] = plan_compactness(inst, assignment, seats, compactness)
    reservation = reserve_plan(assignment, seats, inst.population, inst.sc, inst.st, sc_fraction, st_fraction)
    out["reserved"] = reservation.summary(sc_fraction, st_fraction)
    return out
