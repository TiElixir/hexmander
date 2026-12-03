"""The initial plan: how many districts a scenario allows, and a random plan drawn by recursive bisection of random
spanning trees (districting/bisect.py). gerrychain's recursive_tree_part, the first implementation, is still here as
`method="recursive_tree_part"`; it is about 200 times slower at 403 seats, and is also what a draw falls back to when
bisection cannot cut (districts of a few dozen hexes under a tight tolerance)."""

import random
import time
from dataclasses import dataclass
from functools import partial
from math import floor
from typing import Any

import networkx as nx
import numpy as np
from gerrychain.graph import Graph
from gerrychain.partition import recursive_tree_part
from gerrychain.tree import bipartition_tree
from numpy.typing import NDArray

from hexmander.districting import graph as graphs
from hexmander.districting.bisect import BisectError, bisect_plan

MIN_SEATS = 2
HEXES_PER_DISTRICT = 20  # a district needs at least this many hexes on average
TOLERANCE_MIN = 0.01
TOLERANCE_MAX = 0.30
DEFAULT_TOLERANCE = 0.10
MAX_ATTEMPTS = 3  # whole plans; each draws fresh spanning trees
CUT_ATTEMPTS = 200  # spanning trees tried for one district before the plan is abandoned (recursive_tree_part only)
BISECTION = "bisection"
RECURSIVE_TREE_PART = "recursive_tree_part"
METHODS = (BISECTION, RECURSIVE_TREE_PART)


class PlanError(Exception):
    """No plan could be made; the message is meant to be shown to the user."""


class PlanTimeout(PlanError):
    pass


@dataclass(frozen=True)
class SeatCap:
    n_hexes: int
    total_population: float
    max_hex_population: float
    tolerance: float
    by_hexes: int
    by_population: int

    min_seats: int = MIN_SEATS

    @property
    def max_seats(self) -> int:
        return min(self.by_hexes, self.by_population)

    @property
    def limit(self) -> str:
        """Which limit binds: 'hexes' (20 per district) or 'population' (the largest hex must fit in a district)."""
        return "population" if self.by_population < self.by_hexes else "hexes"

    def reason(self, seats: int) -> str:
        if seats < self.min_seats:
            return f"at least {self.min_seats} districts are needed"
        if seats <= self.max_seats:
            return f"{seats} districts are possible"
        if self.limit == "population":
            return (
                f"{seats} districts are too many at {self.tolerance:.0%} tolerance: a district may hold at most "
                f"{self.total_population * (1 + self.tolerance) / seats:,.0f} people, but one hex holds "
                f"{self.max_hex_population:,.0f}. The most this scenario allows is {self.max_seats}"
            )
        return (
            f"{seats} districts are too many: each needs at least {HEXES_PER_DISTRICT} hexes on average and the "
            f"grid has {self.n_hexes:,}. The most this grid allows is {self.max_seats}"
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "min_seats": self.min_seats,
            "max_seats": self.max_seats,
            "limit": self.limit,
            "by_hexes": self.by_hexes,
            "by_population": self.by_population,
            "hexes_per_district": HEXES_PER_DISTRICT,
            "n_hexes": self.n_hexes,
            "total_population": self.total_population,
            "max_hex_population": self.max_hex_population,
        }


def seat_cap(n_hexes: int, total_population: float, max_hex_population: float, tolerance: float) -> SeatCap:
    """max seats = min(floor(n / 20), floor(total * (1 + tolerance) / largest hex)).

    The second term is there because a district may hold at most total / seats * (1 + tolerance) people. If one hex
    is bigger than that, no plan can meet the tolerance.
    """
    by_population = floor(total_population * (1 + tolerance) / max_hex_population) if max_hex_population > 0 else 0
    return SeatCap(
        n_hexes, total_population, max_hex_population, tolerance, n_hexes // HEXES_PER_DISTRICT, by_population
    )


@dataclass(frozen=True)
class Plan:
    assignment: NDArray[np.uint16]  # district of each hex, idx order, numbered by the lowest idx in each
    attempts: int
    seconds: float
    method: str = BISECTION


def _renumber(flips: dict[Any, Any], n: int, seats: int) -> NDArray[np.uint16]:
    if len(flips) != n or set(flips) != set(range(n)):
        raise PlanError("the planner returned an assignment that does not cover every hex")
    raw = np.empty(n, dtype=np.int64)
    for node, part in flips.items():
        raw[node] = part
    return _number_by_lowest_hex(raw, seats)


def _number_by_lowest_hex(raw: NDArray[np.integer], seats: int) -> NDArray[np.uint16]:
    """Districts numbered by their lowest hex idx, which only makes the numbering stable."""
    n = len(raw)
    first = np.full(seats, n, dtype=np.int64)
    np.minimum.at(first, raw, np.arange(n))
    order = np.argsort(first, kind="stable")
    relabel = np.empty(seats, dtype=np.int64)
    relabel[order] = np.arange(seats)
    return relabel[raw].astype(np.uint16)


def check_plan(
    graph: nx.Graph,
    assignment: NDArray[np.integer],
    seats: int,
    tolerance: float,
    edges: NDArray[np.int64] | None = None,
) -> str | None:
    """None when the plan meets every hard constraint, otherwise what is wrong with it."""
    n = graph.number_of_nodes()
    if assignment.shape != (n,):
        return "assignment length does not match the grid"
    if assignment.min() < 0 or assignment.max() >= seats:
        return "a hex is assigned to a district outside 0..seats-1"
    population = np.array([graph.nodes[i][graphs.POPULATION] for i in range(n)])
    pop = np.bincount(assignment, weights=population, minlength=seats)
    if (np.bincount(assignment, minlength=seats) == 0).any():
        return "a district is empty"
    ideal = population.sum() / seats
    if (np.abs(pop / ideal - 1) > tolerance + 1e-9).any():
        return "a district is outside the population tolerance"
    pieces = graphs.district_pieces(graphs.edge_array(graph) if edges is None else edges, assignment, seats)
    if any(p != 1 for p in pieces):
        return "a district is not contiguous"
    return None


def initial_plan(
    graph: nx.Graph,
    seats: int,
    tolerance: float,
    seed: int,
    *,
    max_attempts: int = MAX_ATTEMPTS,
    deadline: float | None = None,
    method: str = BISECTION,
) -> Plan:
    """Split the graph into `seats` contiguous districts within `tolerance` of equal population.

    Deterministic: the same graph, seats, tolerance, seed and method give the same plan. `method` is `bisection`
    (default, districting/bisect.py, with `recursive_tree_part` as the fallback) or gerrychain's `recursive_tree_part` alone. Every plan is checked (`check_plan`)
    before it is returned; one that fails counts as a failed attempt. Raises PlanError (with a message for the user)
    when no attempt succeeds. `deadline` is a time.monotonic() value.
    """
    if method not in METHODS:
        raise ValueError(f"method must be one of {METHODS}")
    n = graph.number_of_nodes()
    if seats < MIN_SEATS:
        raise PlanError(f"at least {MIN_SEATS} districts are needed")
    if n < seats:
        raise PlanError(f"{seats} districts cannot be drawn on {n} hexes")
    population = np.array([graph.nodes[i][graphs.POPULATION] for i in range(n)], dtype=np.float64)
    cut = partial(bipartition_tree, max_attempts=CUT_ATTEMPTS)
    edges = graphs.edge_array(graph)
    started = time.monotonic()
    last = "no balanced cut was found"
    # bisection first; if it cannot cut (districts of a few dozen hexes under a tight tolerance) the slower method has
    # its turn, so nothing that could be drawn before cannot be drawn now
    for how in (BISECTION, RECURSIVE_TREE_PART) if method == BISECTION else (method,):
        for attempt in range(max_attempts):
            if deadline is not None and time.monotonic() > deadline:
                raise PlanTimeout("the time limit was reached before a plan was found")
            try:
                if how == BISECTION:
                    raw = bisect_plan(edges, population, seats, tolerance, seed, attempt)
                    assignment = _number_by_lowest_hex(raw, seats)
                else:
                    flips = recursive_tree_part(
                        Graph.from_networkx(graph),
                        list(range(seats)),
                        float(population.sum()) / seats,
                        graphs.POPULATION,
                        tolerance,
                        bipartition_tree_fn=cut,
                        rng=random.Random(f"hexmander/initial/{seed}/{attempt}"),
                    )
                    assignment = _renumber(flips, n, seats)
            except PlanError:
                raise
            except BisectError as exc:
                last = str(exc)
                continue
            except Exception as exc:  # gerrychain raises RuntimeError and PopulationBalanceError when it gives up
                last = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                continue
            problem = check_plan(graph, assignment, seats, tolerance, edges)
            if problem is None:
                return Plan(assignment, attempt + 1, time.monotonic() - started, how)
            last = problem
    raise PlanError(
        f"no plan with {seats} districts within {tolerance:.0%} population tolerance was found after "
        f"{max_attempts} attempts ({last}). Try fewer districts or a looser tolerance"
    )
