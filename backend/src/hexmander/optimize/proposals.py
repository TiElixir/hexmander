"""Move proposals. A proposal merges two adjacent districts and cuts the merged region again; contiguity of both
new districts is guaranteed because each is one side of a spanning-tree cut of a connected region.

`pair_recom` (the default) differs from gerrychain's `recom` in what the optimiser needs from it:

* `recom` splits towards one fixed target (the ideal population) with one fixed tolerance, so a pair whose total is
  not about twice the ideal cannot be split at all. `pair_recom` splits towards the pair's own mean, so a pair of
  unequal districts can always be pushed towards balance. That is what lets a plan that starts far outside the
  tolerance (real borders with synthetic voters) be repaired.
* Its tolerance comes from the schedule (relaxed early, the run's tolerance once strict), and a pair that cannot be
  split inside the tolerance while strict is skipped instead of tried.
* It keeps no gerrychain Partition; the optimiser's own arrays already hold everything a move changes.
* Every split is bounded to a few spanning trees, and a pair that fails is simply a rejected step.
"""

import random
from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import partial

import networkx as nx
import numpy as np
from gerrychain.graph import Graph
from gerrychain.tree import BalanceError, PopulationBalanceError, ReselectException, bipartition_tree
from numpy.typing import NDArray

from hexmander.optimize.base import Move, PlanState

POPULATION = "population"
SPLIT_ERRORS = (RuntimeError, BalanceError, PopulationBalanceError, ReselectException)
EPS_FLOOR = 1e-9
MIN_RUNG_ATTEMPTS = 3
SKIP_RETRIES = 60  # pairs drawn in one step before it gives up while strict


@dataclass
class Context:
    """What the schedule says about this step."""

    ideal: float
    tolerance: float  # the run's population tolerance, a fraction of the ideal
    epsilon: float  # pair-relative tolerance while relaxed (>= tolerance)
    strict: bool
    excess: NDArray[np.float64]  # per district, how far outside the tolerance (0 inside)
    deviation: NDArray[np.float64]  # per district, population relative to the ideal minus 1
    focus: float  # extra pair weight per unit of excess while some district is outside the tolerance
    locked: bool = False  # the plan is feasible and must stay so


class Proposal(ABC):
    name: str
    last_failure: str = ""

    @abstractmethod
    def propose(self, state: PlanState, ctx: Context, rng: random.Random, gen: np.random.Generator) -> Move | None:
        """A move, or None with `last_failure` set ('skipped', 'no_split')."""

    def accepted(self, state: PlanState, move: Move) -> None:
        """Called after the optimiser kept `move`, with the state already updated."""


def _ladder(start: float, stop: float) -> list[float]:
    """Pair-relative tolerances to try in turn while relaxed: the tight one first, so a pair is split as evenly as
    the tree allows, then doubled up to the schedule's value only if no cut was found."""
    rungs = []
    e = start
    while e < stop * (1 - 1e-9):
        rungs.append(e)
        e *= 2
    rungs.append(stop)
    return rungs


def _relabel(state: PlanState, move_a: int, nodes: NDArray[np.int64], in_part: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """Name the two new districts so that as many hexes as possible keep their old district id."""
    was_a = state.assign[nodes] == move_a
    same = int((in_part & was_a).sum() + (~in_part & ~was_a).sum())
    return in_part if same * 2 >= len(nodes) else ~in_part


def _pick_pair(state: PlanState, ctx: Context, gen: np.random.Generator) -> tuple[int, int] | None:
    """A random pair of adjacent districts, chosen like a random cut edge. While some district is outside the
    tolerance (focus > 0) the first district is drawn more often the further out it is, and its partner more often the
    more their populations differ, since balancing such a pair repairs the most."""
    weight = state.rowsum.astype(np.float64)
    boost = 1.0 + ctx.focus * ctx.excess
    total = weight.sum()
    if total <= 0:
        return None
    first = weight * boost
    a = int(gen.choice(len(first), p=first / first.sum()))
    second = state.between[a].astype(np.float64) * (1.0 + ctx.focus * np.abs(ctx.deviation - ctx.deviation[a]))
    if second.sum() <= 0:
        return None
    b = int(gen.choice(len(second), p=second / second.sum()))
    return a, b


class PairRecom(Proposal):
    name = "pair_recom"

    def __init__(self, max_attempts: int = 12) -> None:
        self.max_attempts = max_attempts
        self.skipped_pairs = 0
        self._loc: NDArray[np.int64] | None = None

    def _region_graph(self, state: PlanState, nodes: NDArray[np.int64]) -> nx.Graph:
        inst = state.inst
        if self._loc is None:
            self._loc = np.full(inst.n + 1, -1, dtype=np.int64)
        loc = self._loc
        m = len(nodes)
        loc[nodes] = np.arange(m)
        local = loc[inst.neighbours[nodes]]
        loc[nodes] = -1
        rows, cols = np.nonzero(local > np.arange(m)[:, None])
        graph = nx.Graph()
        graph.add_nodes_from(zip(range(m), ({POPULATION: p} for p in inst.population[nodes].tolist())))
        graph.add_edges_from(zip(rows.tolist(), local[rows, cols].tolist()))
        return graph

    def _choose(self, state: PlanState, ctx: Context, gen: np.random.Generator):
        """A pair to split, as (a, b, nodes, mean, epsilon). While strict, pairs that cannot be split inside the
        tolerance are skipped and another is drawn, a bounded number of times."""
        for _ in range(SKIP_RETRIES):
            pair = _pick_pair(state, ctx, gen)
            if pair is None or pair[0] == pair[1]:
                break
            a, b = pair
            nodes = np.flatnonzero((state.assignment == a) | (state.assignment == b))
            mean = float(state.inst.population[nodes].sum()) / 2
            if not ctx.strict:
                return a, b, nodes, mean, ctx.epsilon
            width = min(mean - ctx.ideal * (1 - ctx.tolerance), ctx.ideal * (1 + ctx.tolerance) - mean)
            if width > 0:
                return a, b, nodes, mean, width / mean * (1 - EPS_FLOOR)
            if not ctx.locked:
                # a pair whose mean is itself outside the tolerance (a deficit that has to be passed on): split it
                # evenly; the optimiser keeps the move only if it lowers the total excess
                return a, b, nodes, mean, ctx.tolerance
            self.skipped_pairs += 1
        return None

    def propose(self, state: PlanState, ctx: Context, rng: random.Random, gen: np.random.Generator) -> Move | None:
        chosen = self._choose(state, ctx, gen)
        if chosen is None:
            self.last_failure = "skipped"
            return None
        a, b, nodes, mean, epsilon = chosen
        region = Graph.from_networkx(self._region_graph(state, nodes))
        ladder = _ladder(ctx.tolerance, epsilon) if not ctx.strict else [epsilon]
        per_rung = max(MIN_RUNG_ATTEMPTS, self.max_attempts // len(ladder)) if len(ladder) > 1 else self.max_attempts
        side = None
        for rung in ladder:
            try:
                side = bipartition_tree(
                    region,
                    POPULATION,
                    mean,
                    rung,
                    max_attempts=per_rung,
                    warn_attempts=per_rung + 1,
                    rng=rng,
                )
                break
            except SPLIT_ERRORS:
                continue
        if side is None:
            self.last_failure = "no_split"
            return None
        in_part = np.zeros(len(nodes), dtype=bool)
        in_part[list(side)] = True
        if not in_part.any() or in_part.all():
            self.last_failure = "no_split"
            return None
        return Move(a, b, nodes, _relabel(state, a, nodes, in_part))


class Recom(Proposal):
    """gerrychain's own `recom`, on a gerrychain Partition kept in step with the optimiser. The target is the ideal
    population and the tolerance is the schedule's (relative to the ideal), so it needs pairs that can be balanced
    around the ideal; pairs are drawn like a random cut edge. Slower to start and per accepted move than
    `pair_recom`."""

    name = "recom"

    def __init__(self, max_attempts: int = 12) -> None:
        self.max_attempts = max_attempts
        self._partition = None

    def _build(self, state: PlanState):
        from gerrychain import Partition
        from gerrychain.updaters import Tally

        inst = state.inst
        graph = nx.Graph()
        graph.add_nodes_from(zip(range(inst.n), ({POPULATION: p} for p in inst.population.tolist())))
        rows, cols = np.nonzero((inst.neighbours > np.arange(inst.n)[:, None]) & (inst.neighbours < inst.n))
        graph.add_edges_from(zip(rows.tolist(), inst.neighbours[rows, cols].tolist()))
        assignment = dict(enumerate(state.assignment.tolist()))
        return Partition(Graph.from_networkx(graph), assignment, {POPULATION: Tally(POPULATION, alias=POPULATION)})

    def propose(self, state: PlanState, ctx: Context, rng: random.Random, gen: np.random.Generator) -> Move | None:
        from gerrychain.proposals import recom

        if self._partition is None:
            self._partition = self._build(state)
        epsilon = ctx.tolerance * (1 - EPS_FLOOR) if ctx.strict else ctx.epsilon
        split = partial(bipartition_tree, max_attempts=self.max_attempts, warn_attempts=self.max_attempts + 1)
        try:
            proposed = recom(
                self._partition,
                POPULATION,
                ctx.ideal,
                epsilon,
                bipartition_tree_fn=split,
                pair_selection="cut_edges",
                rng=rng,
            )
        except Exception as exc:  # gerrychain gives up with RuntimeError, MetagraphError, ... : a rejected step
            self.last_failure = "no_split"
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return None
        flips = proposed.flips
        if not flips:
            self.last_failure = "no_split"
            return None
        parts = sorted(set(flips.values()))
        if len(parts) != 2:
            self.last_failure = "no_split"
            return None
        a, b = parts
        nodes = np.flatnonzero((state.assignment == a) | (state.assignment == b))
        in_a = np.fromiter((proposed.assignment[int(v)] == a for v in nodes), dtype=bool, count=len(nodes))
        return Move(a, b, nodes, _relabel(state, a, nodes, in_a))

    def accepted(self, state: PlanState, move: Move) -> None:
        if self._partition is None:
            return
        new = np.where(move.to_a, move.a, move.b)
        changed = new != self._partition_old(move)
        flips = {int(v): int(d) for v, d in zip(move.nodes[changed], new[changed])}
        partition = self._partition.flip(flips)
        for key in partition.updaters:  # compute now so the parent chain can be released
            partition[key]
        partition.parent = None
        self._partition = partition

    def _partition_old(self, move: Move) -> NDArray[np.int64]:
        assert self._partition is not None
        return np.fromiter((self._partition.assignment[int(v)] for v in move.nodes), dtype=np.int64, count=len(move.nodes))


HYBRID = "hybrid"  # pair_recom for the large moves plus single-hex flips (optimize/flips.py); the flips live in the Annealer
PROPOSALS: dict[str, type[Proposal]] = {PairRecom.name: PairRecom, Recom.name: Recom, HYBRID: PairRecom}


def make_proposal(name: str, max_attempts: int) -> Proposal:
    try:
        return PROPOSALS[name](max_attempts=max_attempts)
    except KeyError:
        raise ValueError(f"unknown proposal {name!r}; choose from {sorted(PROPOSALS)}") from None
