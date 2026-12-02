"""Objective maths. Pure numpy.

An objective is a direction: favour_nda counts margins as they are, favour_india flips their sign. The score of a
plan is

    smooth seats  =  sum over districts of sigmoid(sign * margin / k)
    score         =  smooth seats  -  compactness penalty

and the optimiser maximises it. `margin` is (NDA - INDIA) / (NDA + INDIA) as in districting.metrics. The sigmoid
makes a seat worth between 0 and 1, so a district that is nearly won is worth nearly one seat and a move that adds
votes in it is rewarded before it flips the winner. k is the margin at which a seat is worth 0.73 of a seat.

Compactness penalties are in seats and are zero for the initial plan:

    cut_edges:      weight * seats * (cut edges / initial cut edges - 1)
    polsby_popper:  weight * seats * (1 - mean Polsby-Popper / initial mean Polsby-Popper)

so a plan 10% more ragged than the start costs weight * seats * 0.1 seats.

The `fair` objective has no target alliance. Its score is

    score  =  - seats * (|efficiency gap|  +  |mean-median difference| if asked)  -  compactness penalty

with both terms as defined in districting.metrics (efficiency gap from the hard winners, so it has a jump of about one
district's share of the votes when a seat changes hands). Multiplying by `seats` puts the fairness terms in seats like
everything else: an efficiency gap of 0.1 in a 40-seat plan costs 4 seats of score, so the temperature (in seats) and
the compactness weight mean the same for every objective. The mean-median term is optional (`fair_mean_median`).

Reservation is an optional secondary objective (`reservation_objective`, off by default). Its value is
`reservation_weight * (R - R0)`, where R is `Reservation.score()` of the plan (the SC share of the districts reserved
for SC plus the ST share of the districts reserved for ST, in districting.reservation) and R0 is the same number for
the starting plan, so it is zero at the start like the compactness penalty. The weight is in seats per unit of summed
share.
"""

import math

import numpy as np
from numpy.typing import NDArray

OBJECTIVES: dict[str, float] = {"favour_nda": 1.0, "favour_india": -1.0}
FAIR = "fair"
ALL_OBJECTIVES = (*OBJECTIVES, FAIR)
COMPACTNESS_KINDS = ("cut_edges", "polsby_popper")

# Polsby-Popper 4*pi*A/P^2 of n regular hexagons with side s and P = sides * s on the boundary:
# A = n * 3*sqrt(3)/2 * s^2, so PP = 6*pi*sqrt(3) * n / sides^2. One hexagon: 0.9069.
HEX_PP = 6.0 * math.pi * math.sqrt(3.0)
HEX_SIDES = 6


def sigmoid(x: NDArray[np.floating] | float) -> NDArray[np.float64]:
    """Logistic function, stable for large |x|."""
    return 0.5 * (1.0 + np.tanh(0.5 * np.asarray(x, dtype=np.float64)))


def margin(nda: NDArray[np.floating], india: NDArray[np.floating]) -> NDArray[np.float64]:
    nda = np.asarray(nda, dtype=np.float64)
    india = np.asarray(india, dtype=np.float64)
    total = nda + india
    out = np.zeros(np.broadcast(nda, india).shape)
    np.divide(nda - india, total, out=out, where=total > 0)
    return out


def seat_values(
    nda: NDArray[np.floating], india: NDArray[np.floating], k: float, sign: float
) -> NDArray[np.float64]:
    """Smooth seat value of each district: sigmoid(sign * margin / k)."""
    return sigmoid(sign * margin(nda, india) / k)


def fair_loss(waste_sum: float, total_votes: float, shares: NDArray[np.floating], with_mean_median: bool) -> float:
    """seats * (|efficiency gap| + |median - mean| if asked), from the sum over districts of wasted INDIA minus wasted
    NDA votes and the districts' NDA vote shares. Lower is fairer."""
    seats = len(shares)
    loss = abs(waste_sum / total_votes) if total_votes > 0 else 0.0
    if with_mean_median:
        loss += abs(float(np.median(shares)) - float(shares.mean()))
    return seats * loss


def perimeter_sides(count: NDArray, degree_sum: NDArray, cut: NDArray) -> NDArray[np.float64]:
    """Hex sides on the boundary of each district: every hex has six, a side shared with the district itself is not
    on the boundary. A hex with `degree` neighbours has 6 - degree sides on the state outline; `cut` is the number of
    edges to other districts. (Edges inside the district are counted twice in degree_sum.)"""
    return (HEX_SIDES * np.asarray(count) - np.asarray(degree_sum) + np.asarray(cut)).astype(np.float64)


def polsby_popper(count: NDArray, perimeter: NDArray) -> NDArray[np.float64]:
    return HEX_PP * np.asarray(count, dtype=np.float64) / np.square(perimeter)


class Compactness:
    """The compactness penalty, in seats, for one run. `reference` is measured on the initial plan."""

    def __init__(self, kind: str, weight: float, seats: int, reference: float) -> None:
        if kind not in COMPACTNESS_KINDS:
            raise ValueError(f"unknown compactness kind {kind!r}")
        if not reference > 0:
            raise ValueError("the compactness reference must be positive")
        self.kind = kind
        self.weight = weight
        self.seats = seats
        self.reference = reference

    def penalty(self, cut_edges: float, mean_pp: float) -> float:
        if self.kind == "cut_edges":
            return self.weight * self.seats * (cut_edges / self.reference - 1.0)
        return self.weight * self.seats * (1.0 - mean_pp / self.reference)

    @staticmethod
    def reference_for(kind: str, cut_edges: float, mean_pp: float) -> float:
        return cut_edges if kind == "cut_edges" else mean_pp


def excess(deviation: NDArray[np.floating], tolerance: float) -> NDArray[np.float64]:
    """How far each district is outside the tolerance, as a fraction of the ideal population (0 inside)."""
    return np.maximum(np.abs(deviation) - tolerance, 0.0)


def temperature(step: int, steps: int, start: float, end: float, schedule: str) -> float:
    """Temperature at `step` (0-based) of `steps`: `start` at the first, `end` at the last."""
    frac = step / (steps - 1) if steps > 1 else 1.0
    frac = min(max(frac, 0.0), 1.0)
    if schedule == "linear":
        return start + (end - start) * frac
    if schedule == "geometric":
        return start * (end / start) ** frac
    raise ValueError(f"unknown temperature schedule {schedule!r}")
