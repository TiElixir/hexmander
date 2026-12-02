"""Social-group populations and votes per hex. Pure functions on arrays in `idx` order."""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from hexmander.voters.density import distance_km

Array = NDArray[np.float64]

MAX_CLUSTERS = 32
WEIGHT_FLOOR = 1e-9  # keeps every row of the weight matrix positive, so no hex has an undefined mix
FIT_TOLERANCE = 1e-10
FIT_MAX_ITERATIONS = 2000


@dataclass(frozen=True)
class FitInfo:
    iterations: int
    max_relative_error: float  # worst |group total - target| / target over groups with a positive share


def cluster_field(lat: Array, lng: Array, rng: np.random.Generator, count: int, spread_km: float) -> Array:
    """Sum of `count` Gaussian clusters at seeded hexes, with seeded relative heights.

    MAX_CLUSTERS centres are always drawn and the first `count` used, so raising the count adds clusters
    without moving the existing ones.
    """
    n = len(lat)
    centres = rng.integers(0, n, size=MAX_CLUSTERS)
    heights = rng.lognormal(0.0, 0.5, size=MAX_CLUSTERS)
    field = np.zeros(n, dtype=np.float64)
    for c, h in zip(centres[:count], heights[:count], strict=True):
        d = distance_km(lat, lng, float(lat[c]), float(lng[c]))
        field += h * np.exp(-0.5 * (d / spread_km) ** 2)
    return field


def spatial_weight(field: Array, population: Array, clumping: float) -> Array:
    """(1 - c) + c * field, with the field scaled to a population-weighted mean of 1.

    At c = 0 the weight is exactly 1 everywhere, whatever the field.
    """
    if clumping == 0.0:
        return np.ones_like(field)
    mean = float(np.average(field, weights=population))
    if not mean > 0.0:
        raise ValueError("cluster field has no mass where people live; raise the cluster spread")
    return np.maximum((1.0 - clumping) + clumping * (field / mean), WEIGHT_FLOOR)


def fit_populations(
    population: Array, weights: Array, shares: Array
) -> tuple[Array, FitInfo]:
    """Split each hex's population among the groups.

    Hex g-fractions are proportional to a_g * weights[h, g]; they sum to 1 per hex, so hex totals match the
    density exactly. The scale a_g is found by iterative proportional fitting so that statewide group totals
    equal shares * total. `shares` must already sum to 1.
    """
    total = float(population.sum())
    if not total > 0.0:
        raise ValueError("total population is zero; raise the baseline or the peak height")
    target = shares * total
    live = target > 0.0
    a = shares.copy()
    err = 0.0
    iterations = 0
    for iterations in range(1, FIT_MAX_ITERATIONS + 1):
        denom = weights @ a
        col = a * (weights.T @ (population / denom))
        err = float(np.max(np.abs(col[live] - target[live]) / target[live])) if live.any() else 0.0
        if err < FIT_TOLERANCE:
            break
        a = np.where(live & (col > 0), a * target / np.where(col > 0, col, 1.0), a)
    mix = weights * a
    mix /= mix.sum(axis=1, keepdims=True)
    return population[:, None] * mix, FitInfo(iterations, err)


def expected_votes(population: Array, p_nda: Array, turnout: Array) -> tuple[Array, Array]:
    """(N, G) expected NDA and INDIA votes."""
    voters = population * turnout
    return voters * p_nda, voters * (1.0 - p_nda)


def binomial_votes(
    population: Array,
    p_nda: Array,
    turnout: Array,
    rngs: Sequence[np.random.Generator],
) -> tuple[Array, Array]:
    """(N, G) votes from binomial draws: voters ~ Bin(round(pop), turnout), NDA ~ Bin(voters, p_nda).

    One generator per group, so editing a group never moves another group's draws.
    """
    nda = np.empty_like(population)
    india = np.empty_like(population)
    for g, rng in enumerate(rngs):
        n = np.rint(population[:, g]).astype(np.int64)
        voters = rng.binomial(n, turnout[g])
        a = rng.binomial(voters, p_nda[g])
        nda[:, g] = a
        india[:, g] = voters - a
    return nda, india
