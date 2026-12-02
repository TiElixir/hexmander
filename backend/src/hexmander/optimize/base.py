"""The optimiser interface and the bookkeeping every optimiser can share.

An optimiser is `init(graph, params)`, then `step()` any number of times, then `metrics()`. `graph` is an `Instance`:
the adjacency, the per-hex population and votes, and the initial plan. A learned agent can implement `Optimizer` and
be run by the same worker loop.

`PlanState` keeps the numbers a move changes (district population, votes, hex count, degree sum, and the matrix of cut
edges between every pair of districts) up to date by touching only the two districts a move changes.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True)
class Instance:
    """A districting problem. `neighbours` is (n, D), padded with the value n; hex ids are the stored `idx`."""

    neighbours: NDArray[np.int32]
    degree: NDArray[np.int64]
    population: NDArray[np.float64]
    nda: NDArray[np.float64]
    india: NDArray[np.float64]
    initial: NDArray[np.int32]
    seats: int
    # The plan the run was asked to start from, when `initial` is that plan with seats added: kept area and the
    # starting seat count refer to it. None when `initial` is the starting plan itself.
    reference: NDArray[np.int32] | None = None
    parents: tuple[int, ...] = ()  # the district each added district was split from, in id order
    # Per-hex SC and ST population, for reservation; None when the scenario has no such group.
    sc: NDArray[np.float64] | None = None
    st: NDArray[np.float64] | None = None

    @property
    def n(self) -> int:
        return len(self.population)

    @staticmethod
    def build(
        neighbours: Sequence[Sequence[int]],
        population: NDArray[np.floating],
        nda: NDArray[np.floating],
        india: NDArray[np.floating],
        initial: NDArray[np.integer],
        seats: int | None = None,
        reference: NDArray[np.integer] | None = None,
        parents: Sequence[int] = (),
        sc: NDArray[np.floating] | None = None,
        st: NDArray[np.floating] | None = None,
    ) -> "Instance":
        n = len(neighbours)
        width = max((len(ns) for ns in neighbours), default=1)
        padded = np.full((n, max(width, 1)), n, dtype=np.int32)
        for i, ns in enumerate(neighbours):
            padded[i, : len(ns)] = ns
        initial = np.asarray(initial, dtype=np.int32)
        seats = int(initial.max()) + 1 if seats is None else seats
        if not (len(population) == len(nda) == len(india) == len(initial) == n):
            raise ValueError("per-hex arrays must all have one entry per hex")
        if initial.min() < 0 or initial.max() >= seats or len(np.unique(initial)) != seats:
            raise ValueError("the initial plan must use every district 0..seats-1 at least once")
        return Instance(
            padded,
            np.asarray([len(ns) for ns in neighbours], dtype=np.int64),
            np.asarray(population, dtype=np.float64),
            np.asarray(nda, dtype=np.float64),
            np.asarray(india, dtype=np.float64),
            initial,
            seats,
            None if reference is None else np.asarray(reference, dtype=np.int32),
            tuple(int(p) for p in parents),
            None if sc is None else np.asarray(sc, dtype=np.float64),
            None if st is None else np.asarray(st, dtype=np.float64),
        )


@dataclass
class Move:
    """Two adjacent districts `a` and `b`, merged and cut again. `nodes` is the merged region (sorted hex ids) and
    `to_a[i]` says whether `nodes[i]` ends up in district a."""

    a: int
    b: int
    nodes: NDArray[np.int64]
    to_a: NDArray[np.bool_]


@dataclass
class Applied:
    """A move written into the assignment but not yet committed to the bookkeeping."""

    move: Move
    old: NDArray[np.int32]
    pop: tuple[float, float]
    nda: tuple[float, float]
    india: tuple[float, float]
    count: tuple[int, int]
    degree_sum: tuple[int, int]
    row_a: NDArray[np.int64]
    row_b: NDArray[np.int64]

    @property
    def cut(self) -> tuple[int, int]:
        return int(self.row_a.sum()), int(self.row_b.sum())


class PlanState:
    """The current plan and its per-district sums. `assign` has one extra entry (district `seats`) so that padded
    neighbour slots can be read without a mask; it is never changed."""

    def __init__(self, inst: Instance, assignment: NDArray[np.integer]) -> None:
        self.inst = inst
        self.seats = inst.seats
        self.assign = np.full(inst.n + 1, inst.seats, dtype=np.int32)
        self.assign[: inst.n] = assignment
        self.recompute()

    @property
    def assignment(self) -> NDArray[np.int32]:
        return self.assign[: self.inst.n]

    def recompute(self) -> None:
        """Every per-district number from scratch. Used at the start and to check the incremental updates."""
        inst, s, n = self.inst, self.seats, self.inst.n
        a = self.assignment
        self.pop = np.bincount(a, inst.population, s).astype(np.float64)
        self.nda = np.bincount(a, inst.nda, s).astype(np.float64)
        self.india = np.bincount(a, inst.india, s).astype(np.float64)
        self.count = np.bincount(a, minlength=s).astype(np.int64)
        self.degree_sum = np.bincount(a, inst.degree, s).astype(np.int64)
        other = self.assign[inst.neighbours]
        cut = (other != a[:, None]) & (inst.neighbours != n)
        pairs = (a[:, None].astype(np.int64) * (s + 1) + other)[cut]
        self.between = np.bincount(pairs, minlength=s * (s + 1)).reshape(s, s + 1)[:, :s].astype(np.int64)
        self.rowsum = self.between.sum(axis=1)

    @property
    def cut_edges(self) -> int:
        return int(self.rowsum.sum()) // 2

    def deviation(self) -> NDArray[np.float64]:
        return self.pop / (self.inst.population.sum() / self.seats) - 1.0

    def apply(self, move: Move) -> Applied:
        """Write the move into the assignment and measure the two new districts. Call `commit` or `undo` next."""
        inst = self.inst
        nodes = move.nodes
        old = self.assign[nodes].copy()
        self.assign[nodes] = np.where(move.to_a, move.a, move.b)
        results = []
        for district, mask in ((move.a, move.to_a), (move.b, ~move.to_a)):
            members = nodes[mask]
            around = self.assign[inst.neighbours[members]]
            row = np.bincount(around.ravel(), minlength=self.seats + 1)[: self.seats].astype(np.int64)
            row[district] = 0
            results.append(
                (
                    float(inst.population[members].sum()),
                    float(inst.nda[members].sum()),
                    float(inst.india[members].sum()),
                    len(members),
                    int(inst.degree[members].sum()),
                    row,
                )
            )
        (pa, na, ia, ca, da, ra), (pb, nb, ib, cb, db, rb) = results
        return Applied(move, old, (pa, pb), (na, nb), (ia, ib), (ca, cb), (da, db), ra, rb)

    def undo(self, applied: Applied) -> None:
        self.assign[applied.move.nodes] = applied.old

    def commit(self, applied: Applied) -> None:
        a, b = applied.move.a, applied.move.b
        for arr, vals in (
            (self.pop, applied.pop),
            (self.nda, applied.nda),
            (self.india, applied.india),
            (self.count, applied.count),
            (self.degree_sum, applied.degree_sum),
        ):
            arr[a], arr[b] = vals
        self.between[a, :] = applied.row_a
        self.between[:, a] = applied.row_a
        self.between[b, :] = applied.row_b
        self.between[:, b] = applied.row_b
        self.between[a, a] = self.between[b, b] = 0
        self.rowsum[a] = applied.row_a.sum()
        self.rowsum[b] = applied.row_b.sum()
        # any other district keeps its number of cut edges: its edges into a and b are cut before and after


@dataclass
class StepState:
    """What `step()` returns: where the run is, and the current plan (a view, copy it to keep it)."""

    step: int
    accepted: bool
    assignment: NDArray[np.int32]


class Optimizer(ABC):
    @abstractmethod
    def init(self, graph: Instance, params: Any) -> None:
        """Prepare a run on `graph`, starting from `graph.initial`."""

    @abstractmethod
    def step(self) -> StepState:
        """Take one step and return the resulting state."""

    @abstractmethod
    def metrics(self) -> dict[str, Any]:
        """Numbers describing the current plan and the run so far."""

    @property
    @abstractmethod
    def done(self) -> bool: ...

    @property
    @abstractmethod
    def best_assignment(self) -> NDArray[np.int32]:
        """The best plan found so far (feasible ones preferred)."""
