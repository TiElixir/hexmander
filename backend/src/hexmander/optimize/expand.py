"""Add seats to a plan before the search starts: split the most populous districts in two.

The result is a plan with `seats + new_seats` districts. The original ids 0..S-1 are kept (the part with more
population keeps the parent's id), and the new districts get ids S..S+N-1, each recording the district it was split
from. Which district is split next, and how, depends only on the plan, the population and the seed.
"""

import random
from collections.abc import Sequence
from dataclasses import dataclass

import networkx as nx
import numpy as np
from gerrychain.graph import Graph
from gerrychain.tree import bipartition_tree
from numpy.typing import NDArray

from hexmander.districting.seed import PlanError
from hexmander.optimize.proposals import POPULATION, SPLIT_ERRORS

# Pair-relative tolerance of the two halves, tried in turn: as even as the tree allows first.
LADDER = (0.05, 0.15, 0.3, 0.5, 0.9)
ATTEMPTS = 10


class ExpansionError(PlanError):
    pass


@dataclass
class Expansion:
    assignment: NDArray[np.int32]
    parents: list[int]  # parents[i] is the district that district S + i was split from


def _split(
    neighbours: Sequence[Sequence[int]], population: NDArray[np.floating], nodes: NDArray[np.int64], rng: random.Random
) -> NDArray[np.bool_] | None:
    """Which of `nodes` go to the second part, or None if no connected split with two non-empty parts was found."""
    where = {int(h): i for i, h in enumerate(nodes)}
    graph = nx.Graph()
    graph.add_nodes_from((i, {POPULATION: float(population[h])}) for h, i in where.items())
    for h, i in where.items():
        graph.add_edges_from((i, where[j]) for j in neighbours[h] if j in where and where[j] > i)
    if not nx.is_connected(graph):
        return None
    region = Graph.from_networkx(graph)
    half = float(population[nodes].sum()) / 2
    for eps in LADDER:
        try:
            side = bipartition_tree(region, POPULATION, half, eps, max_attempts=ATTEMPTS, warn_attempts=ATTEMPTS + 1, rng=rng)
        except SPLIT_ERRORS:
            continue
        mask = np.zeros(len(nodes), dtype=bool)
        mask[list(side)] = True
        if mask.any() and not mask.all():
            return mask
    return None


def add_seats(
    neighbours: Sequence[Sequence[int]],
    population: NDArray[np.floating],
    assignment: NDArray[np.integer],
    new_seats: int,
    seed: int,
) -> Expansion:
    out = np.asarray(assignment, dtype=np.int32).copy()
    base = int(out.max()) + 1
    rng = random.Random(f"hexmander/expand/{seed}")
    pops = list(np.bincount(out, weights=population, minlength=base))
    counts = list(np.bincount(out, minlength=base))
    parents: list[int] = []
    for added in range(new_seats):
        new_id = base + added
        done = False
        for d in sorted(range(len(pops)), key=lambda d: (-pops[d], d)):
            if counts[d] < 2:
                continue
            nodes = np.flatnonzero(out == d)
            part = _split(neighbours, population, nodes, rng)
            if part is None:
                continue
            first = float(population[nodes[~part]].sum())
            second = float(population[nodes[part]].sum())
            # the larger part keeps the parent's id
            moved = part if first >= second else ~part
            out[nodes[moved]] = new_id
            pops[d] = float(population[nodes[~moved]].sum())
            pops.append(float(population[nodes[moved]].sum()))
            counts[d] = int((~moved).sum())
            counts.append(int(moved.sum()))
            parents.append(d)
            done = True
            break
        if not done:
            raise ExpansionError(
                f"could not add seat {added + 1} of {new_seats}: no district with two or more hexes could be split in two connected parts"
            )
    return Expansion(out, parents)
