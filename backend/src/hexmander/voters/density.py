"""Population density over hex centres. Pure functions on arrays in `idx` order."""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

EARTH_RADIUS_KM = 6371.0088

Array = NDArray[np.float64]


@dataclass(frozen=True)
class Peak:
    lat: float
    lng: float
    height: float  # people per km2 added at the centre
    spread_km: float  # standard deviation


def distance_km(lat: Array, lng: Array, lat0: float, lng0: float) -> Array:
    """Great-circle distance from every hex centre to one point (haversine)."""
    p1, p2 = np.radians(lat), np.radians(lat0)
    dphi = p2 - p1
    dlmb = np.radians(lng0) - np.radians(lng)
    a = np.sin(dphi / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def peaks_field(lat: Array, lng: Array, peaks: Sequence[Peak]) -> Array:
    """Sum of Gaussian bumps, people per km2."""
    out = np.zeros(lat.shape, dtype=np.float64)
    for p in peaks:
        d = distance_km(lat, lng, p.lat, p.lng)
        out += p.height * np.exp(-0.5 * (d / p.spread_km) ** 2)
    return out


def lognormal_factor(n: int, sigma: float, rng: np.random.Generator) -> Array:
    """Mean-1 multiplicative noise. The normals are drawn even when sigma is 0 so the stream position never depends on it."""
    z = rng.standard_normal(n)
    return np.exp(sigma * z - 0.5 * sigma**2)


def density_per_km2(
    lat: Array,
    lng: Array,
    *,
    baseline: float,
    peaks: Sequence[Peak],
    noise: float,
    rng: np.random.Generator,
) -> Array:
    base = baseline + peaks_field(lat, lng, peaks)
    return base * lognormal_factor(len(lat), noise, rng)
