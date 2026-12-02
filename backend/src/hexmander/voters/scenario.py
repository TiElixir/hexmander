"""Scenario parameters, defaults and generation.

A scenario is (state, res, seed, params). `resolve_params` fills the request from config/groups.yaml and
validates it; `generate` is a pure function of the resolved params, the seed and the hex centres.
Randomness comes from named streams, one SeedSequence child per purpose, so changing one parameter never
reshuffles another one's draws.
"""

import copy
import hashlib
import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

import numpy as np
import yaml
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from hexmander.config import ROOT
from hexmander.voters import density, groups

ALGORITHM_VERSION = 1  # part of the params hash; bump when generation changes
SEED_MAX = 2**32 - 1
NOTICE = "Synthetic data — not real demographics or results."

# Single source for validation and for the sliders in the UI.
LIMITS: dict[str, dict[str, tuple[float, float]]] = {
    "density": {
        "baseline": (0, 5_000),
        "peak_height": (0, 200_000),
        "spread_km": (0.5, 150),
        "noise": (0, 2),
    },
    "clusters": {"count": (1, groups.MAX_CLUSTERS), "spread_km": (5, 400)},
    "group": {"share": (0, 1), "clumping": (0, 1), "p_nda": (0, 1), "turnout": (0, 1)},
}


def _num(section: str, key: str) -> Any:
    lo, hi = LIMITS[section][key]
    return Annotated[float, Field(ge=lo, le=hi, allow_inf_nan=False)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class City(_Strict):
    name: Annotated[str, Field(min_length=1, max_length=60)]
    lat: Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)]
    lng: Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)]
    height_weight: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)] = 1.0
    spread_weight: Annotated[float, Field(ge=0.1, le=10, allow_inf_nan=False)] = 1.0


class DensityParams(_Strict):
    baseline: _num("density", "baseline")
    peak_height: _num("density", "peak_height")
    spread_km: _num("density", "spread_km")
    noise: _num("density", "noise")
    cities: Annotated[list[City], Field(max_length=50)]


class ClusterParams(_Strict):
    count: Annotated[int, Field(ge=1, le=groups.MAX_CLUSTERS)]
    spread_km: _num("clusters", "spread_km")


class GroupParams(_Strict):
    share: _num("group", "share")
    clumping: _num("group", "clumping")
    p_nda: _num("group", "p_nda")
    turnout: _num("group", "turnout")


class Params(_Strict):
    density: DensityParams
    clusters: ClusterParams
    groups: Annotated[dict[str, GroupParams], Field(min_length=1, max_length=16)]
    binomial: bool

    @model_validator(mode="after")
    def _shares_have_mass(self) -> "Params":
        if not sum(g.share for g in self.groups.values()) > 0:
            raise ValueError("group shares must not all be zero")
        return self


class ParamsError(ValueError):
    """Invalid scenario parameters. `errors` follow FastAPI's 422 shape (loc, msg, type)."""

    def __init__(self, errors: list[dict[str, Any]]):
        super().__init__(f"{len(errors)} invalid parameter(s)")
        self.errors = errors


@lru_cache
def _raw_defaults() -> dict[str, Any]:
    path = Path(os.environ.get("HEXMANDER_GROUPS_CONFIG", ROOT / "config" / "groups.yaml"))
    return yaml.safe_load(path.read_text())


def default_params(state: str) -> dict[str, Any]:
    """The YAML defaults for one state as a plain dict, in the shape `Params` validates."""
    raw = _raw_defaults()
    cities = raw["cities"].get(state)
    if cities is None:
        raise KeyError(state)
    return {
        "density": {**copy.deepcopy(raw["density"]), "cities": copy.deepcopy(cities)},
        "clusters": copy.deepcopy(raw["clusters"]),
        "groups": copy.deepcopy(raw["groups"]),
        "binomial": raw["binomial"],
    }


def _merge(base: Any, over: Any) -> Any:
    if isinstance(base, dict) and isinstance(over, dict):
        return {**base, **{k: _merge(base.get(k), v) if k in base else v for k, v in over.items()}}
    return over


def resolve_params(state: str, partial: dict[str, Any]) -> Params:
    """Defaults for `state` overlaid with the request's partial params, then strictly validated."""
    base = default_params(state)
    errors: list[dict[str, Any]] = []
    known = list(base["groups"])
    given = partial.get("groups")
    if isinstance(given, dict):
        for name in given:
            if name not in base["groups"]:
                errors.append(
                    {
                        "loc": ["body", "params", "groups", name],
                        "msg": f"unknown group; known groups are {', '.join(known)}",
                        "type": "unknown_group",
                    }
                )
        partial = {**partial, "groups": {k: v for k, v in given.items() if k in base["groups"]}}
    merged = _merge(base, partial)
    try:
        params = Params.model_validate(merged)
    except ValidationError as exc:
        errors.extend(
            {"loc": ["body", "params", *e["loc"]], "msg": e["msg"], "type": e["type"]}
            for e in exc.errors(include_url=False, include_context=False, include_input=False)
        )
        params = None
    if errors:
        raise ParamsError(errors)
    assert params is not None
    return params


def params_hash(params: Params) -> str:
    canonical = json.dumps(
        {"version": ALGORITHM_VERSION, "params": params.model_dump(mode="json")},
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def stream(seed: int, *names: str) -> np.random.Generator:
    """Independent generator for a named purpose, e.g. stream(7, "cluster", "SC")."""
    key = tuple(int.from_bytes(hashlib.blake2b(n.encode(), digest_size=4).digest(), "little") for n in names)
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(seed, spawn_key=key)))


@dataclass(frozen=True)
class Result:
    names: tuple[str, ...]
    shares: NDArray[np.float64]  # effective (normalised) statewide shares
    population: NDArray[np.float64]  # (N, G)
    nda: NDArray[np.float64]  # (N, G)
    india: NDArray[np.float64]  # (N, G)
    fit: groups.FitInfo
    hex_area_km2: float
    binomial: bool

    @property
    def hex_population(self) -> NDArray[np.float64]:
        return self.population.sum(axis=1)

    def wire_arrays(self) -> tuple[NDArray[np.float32], NDArray[np.float32], NDArray[np.float32]]:
        """float32, C-contiguous: population (G, N) group-major, then NDA (N,) and INDIA (N,) per hex."""
        return (
            np.ascontiguousarray(self.population.T, dtype="<f4"),
            np.ascontiguousarray(self.nda.sum(axis=1), dtype="<f4"),
            np.ascontiguousarray(self.india.sum(axis=1), dtype="<f4"),
        )

    def summary(self) -> dict[str, Any]:
        pop_g = self.population.sum(axis=0)
        nda_g = self.nda.sum(axis=0)
        india_g = self.india.sum(axis=0)
        total = float(pop_g.sum())
        nda, india = float(nda_g.sum()), float(india_g.sum())
        votes = nda + india
        return {
            "n_hexes": int(self.population.shape[0]),
            "mean_hex_area_km2": self.hex_area_km2,
            "total_population": total,
            "max_hex_population": float(self.hex_population.max()),
            "votes": {
                "mode": "binomial" if self.binomial else "expected",
                "total": votes,
                "nda": nda,
                "india": india,
                "nda_share": nda / votes if votes > 0 else None,
                "india_share": india / votes if votes > 0 else None,
                "turnout": votes / total,
            },
            "groups": [
                {
                    "name": name,
                    "effective_share": float(self.shares[g]),
                    "population": float(pop_g[g]),
                    "realised_share": float(pop_g[g] / total),
                    "votes": float(nda_g[g] + india_g[g]),
                    "nda_votes": float(nda_g[g]),
                    "india_votes": float(india_g[g]),
                }
                for g, name in enumerate(self.names)
            ],
            "fit": {"iterations": self.fit.iterations, "max_relative_error": self.fit.max_relative_error},
        }


def generate(
    params: Params,
    seed: int,
    lat: NDArray[np.float64],
    lng: NDArray[np.float64],
    hex_area_km2: float,
) -> Result:
    d = params.density
    peaks = [
        density.Peak(c.lat, c.lng, d.peak_height * c.height_weight, d.spread_km * c.spread_weight)
        for c in d.cities
    ]
    dens = density.density_per_km2(
        lat, lng, baseline=d.baseline, peaks=peaks, noise=d.noise, rng=stream(seed, "density", "noise")
    )
    population = dens * hex_area_km2
    if not population.sum() > 0.0:
        raise ValueError("total population is zero; raise the baseline or the peak height")

    names = tuple(params.groups)
    cfg = [params.groups[n] for n in names]
    raw_shares = np.array([g.share for g in cfg], dtype=np.float64)
    shares = raw_shares / raw_shares.sum()
    clumping = np.array([g.clumping for g in cfg])
    p_nda = np.array([g.p_nda for g in cfg])
    turnout = np.array([g.turnout for g in cfg])

    weights = np.empty((len(lat), len(names)), dtype=np.float64)
    for g, name in enumerate(names):
        field = groups.cluster_field(lat, lng, stream(seed, "cluster", name), params.clusters.count, params.clusters.spread_km)
        weights[:, g] = groups.spatial_weight(field, population, float(clumping[g]))
    by_group, fit = groups.fit_populations(population, weights, shares)

    if params.binomial:
        nda, india = groups.binomial_votes(
            by_group, p_nda, turnout, [stream(seed, "binomial", name) for name in names]
        )
    else:
        nda, india = groups.expected_votes(by_group, p_nda, turnout)
    return Result(names, shares, by_group, nda, india, fit, hex_area_km2, params.binomial)


def limits_payload() -> dict[str, Any]:
    return {section: {k: list(v) for k, v in entries.items()} for section, entries in LIMITS.items()} | {
        "seed": [0, SEED_MAX]
    }
