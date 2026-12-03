"""Coarse-to-fine: search on a grid one H3 resolution coarser, then project the plan onto the fine grid.

The coarse grid is derived from the fine one: every fine hex belongs to the coarse cell `h3.cell_to_parent(cell, res - 1)`,
one coarse node per parent that has at least one hex in the fine grid, adjacent when any of their hexes are adjacent
(the stored fine adjacency, bridge edges included). Its population and votes are the sums over the children.
Deriving it, instead of reading the stored res 6 grid, gives three things that the stored grid does not: every fine hex
has a coarse node (the stored res 6 grid keeps cells whose *centre* lies in the outline, so a few res 7 hexes at the
border have a parent that is not in it), the coarse sums add up to the fine sums exactly (a plan keeps its district
populations and votes when it is projected, so a plan inside the tolerance on the coarse grid is inside it on the fine
one), and the coarse adjacency agrees with the fine one.

Projecting a coarse plan up is `plan[parent]`. Projecting a fine plan down gives each coarse node the district that
holds most of its population. Either way a district can come out in more than one piece (a parent whose children
in the grid are not one connected set, or a majority vote that splits a district) and `connect_pieces` repairs that:
the largest piece (by population) stays and every other piece joins the neighbouring district it shares most edges
with. A district that has no coarse node after the vote takes the node that holds most of its population, if that node's
district stays in one piece without it.
"""

from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass

import h3.api.basic_int as h3
import numpy as np
from numpy.typing import NDArray

from hexmander.districting.seed import PlanError
from hexmander.optimize.base import Instance

MAX_ROUNDS = 8  # votes taken before a start with districts smaller than a coarse cell is given up on


class CoarseError(PlanError):
    """The coarse stage cannot be used for this start; the run goes on at the fine resolution."""


@dataclass(frozen=True)
class Coarsening:
    parent: NDArray[np.int64]  # coarse node of every fine hex
    cells: tuple[int, ...]  # the coarse H3 cells, sorted; the position is the node id
    neighbours: list[list[int]]  # coarse adjacency
    res: int  # the coarse resolution
    split: frozenset[int] = frozenset()  # parents whose hexes are nodes of their own

    @property
    def n(self) -> int:
        return len(self.cells)

    def up(self, coarse_plan: NDArray[np.integer]) -> NDArray[np.int32]:
        """Every fine hex takes the district of its coarse node."""
        return np.asarray(coarse_plan, dtype=np.int32)[self.parent]

    def sums(self, values: NDArray[np.floating]) -> NDArray[np.float64]:
        return np.bincount(self.parent, weights=values, minlength=self.n).astype(np.float64)


def build(
    fine_cells: Sequence[int],
    fine_neighbours: Sequence[Sequence[int]],
    fine_res: int,
    split: frozenset[int] = frozenset(),
) -> Coarsening:
    """The coarsening of a grid whose hex `i` is the H3 integer `fine_cells[i]` at `fine_res`. A parent in `split`
    is not merged: each of its hexes is a node of its own (used when a start plan has a district smaller than a
    coarse cell, see `down`)."""
    if fine_res < 1:
        raise CoarseError("there is no coarser resolution than 0")
    res = fine_res - 1
    parents = [h3.cell_to_parent(int(c), res) for c in fine_cells]
    keys = [(p, int(c)) if p in split else (p, 0) for p, c in zip(parents, fine_cells, strict=True)]
    cells = sorted(set(keys))
    index = {k: i for i, k in enumerate(cells)}
    parent = np.fromiter((index[k] for k in keys), dtype=np.int64, count=len(keys))
    pairs: set[tuple[int, int]] = set()
    for i, ns in enumerate(fine_neighbours):
        a = int(parent[i])
        for j in ns:
            b = int(parent[j])
            if a != b:
                pairs.add((a, b) if a < b else (b, a))
    neighbours: list[list[int]] = [[] for _ in cells]
    for a, b in sorted(pairs):
        neighbours[a].append(b)
        neighbours[b].append(a)
    return Coarsening(parent, tuple(c for c, _ in cells), neighbours, res, frozenset(split))


def instance(fine: Instance, co: Coarsening, coarse_plan: NDArray[np.integer]) -> Instance:
    """The coarse problem: summed population and votes, the coarse adjacency, `coarse_plan` as the start."""
    return Instance.build(
        co.neighbours,
        co.sums(fine.population),
        co.sums(fine.nda),
        co.sums(fine.india),
        coarse_plan,
        fine.seats,
        sc=None if fine.sc is None else co.sums(fine.sc),
        st=None if fine.st is None else co.sums(fine.st),
    )


def _pieces(neighbours: Sequence[Sequence[int]], members: list[int]) -> list[list[int]]:
    """Connected pieces of the nodes of one district."""
    inside = set(members)
    seen: set[int] = set()
    out: list[list[int]] = []
    for start in members:
        if start in seen:
            continue
        piece = [start]
        seen.add(start)
        queue = deque([start])
        while queue:
            v = queue.popleft()
            for w in neighbours[v]:
                if w in inside and w not in seen:
                    seen.add(w)
                    piece.append(w)
                    queue.append(w)
        out.append(piece)
    return out


def connect_pieces(
    neighbours: Sequence[Sequence[int]], assignment: NDArray[np.integer], seats: int, weight: NDArray[np.floating]
) -> tuple[NDArray[np.int32], int]:
    """Make every district one piece. Returns the new assignment and the number of nodes that changed district. The
    largest piece of a district (by `weight`, ties by the lowest node) stays; every other piece goes to the neighbouring
    district it shares most edges with (lowest id on a tie). Raises CoarseError if a district is empty."""
    plan = np.asarray(assignment, dtype=np.int32).copy()
    members: dict[int, list[int]] = defaultdict(list)
    for v, d in enumerate(plan.tolist()):
        members[d].append(v)
    if len(members) != seats:
        raise CoarseError(f"{seats - len(members)} district(s) have no node")
    moved = 0
    fragments: list[list[int]] = []
    for d in range(seats):
        pieces = _pieces(neighbours, members[d])
        if len(pieces) > 1:
            pieces.sort(key=lambda p: (-float(weight[p].sum()), min(p)))
            fragments.extend(pieces[1:])
    fragments.sort(key=lambda p: (float(weight[p].sum()), min(p)))  # the smallest first
    for piece in fragments:
        inside = set(piece)
        shared: dict[int, int] = defaultdict(int)
        for v in piece:
            for w in neighbours[v]:
                if w not in inside:
                    shared[int(plan[w])] += 1
        if not shared:
            raise CoarseError("a piece of a district touches no other district")
        target = min(shared, key=lambda d: (-shared[d], d))
        plan[piece] = target
        moved += len(piece)
    return plan, moved


def down(
    fine_plan: NDArray[np.integer],
    co: Coarsening,
    fine_cells: Sequence[int],
    fine_neighbours: Sequence[Sequence[int]],
    population: NDArray[np.floating],
    seats: int,
) -> tuple[NDArray[np.int32], Coarsening, dict[str, int]]:
    """A fine plan on the coarse grid: each node takes the district with most of its population (most hexes if it has
    none), then `connect_pieces`. A district that wins no node (it is smaller than a coarse cell) makes the coarse
    cell that holds most of it a set of single-hex nodes, and the vote is taken again; this costs a few nodes and
    gives the district a node of its own. Returns the coarse plan, the coarsening it is on (the given one unless cells
    were split) and counts. Raises CoarseError if a district still has no node after `MAX_ROUNDS` rounds."""
    plan_fine = np.asarray(fine_plan, dtype=np.int64)
    splits = 0
    for _ in range(MAX_ROUNDS):
        key = co.parent * seats + plan_fine
        weight = np.bincount(key, weights=population, minlength=co.n * seats).reshape(co.n, seats)
        count = np.bincount(key, minlength=co.n * seats).reshape(co.n, seats)
        vote = weight + 1e-9 * (float(population.mean()) + 1.0) * count
        plan = vote.argmax(axis=1).astype(np.int32)
        empty = np.flatnonzero(np.bincount(plan, minlength=seats) == 0)
        if not len(empty):
            break
        more = set(co.split)
        for d in empty.tolist():
            hexes = np.flatnonzero(plan_fine == d)
            if not len(hexes):
                raise CoarseError(f"district {d + 1} has no hex")
            best = hexes[int(np.argmax(population[hexes]))]  # the district's most populous hex
            more.add(h3.cell_to_parent(int(fine_cells[best]), co.res))
        if more == set(co.split):
            raise CoarseError(f"district {int(empty[0]) + 1} has no coarse node")
        splits = len(more)
        co = build(fine_cells, fine_neighbours, co.res + 1, frozenset(more))
    else:
        raise CoarseError(f"district {int(empty[0]) + 1} has no coarse node")
    node_pop = co.sums(population)
    plan, moved = connect_pieces(co.neighbours, plan, seats, node_pop)
    return plan, co, {"coarse_nodes": co.n, "cells_split": splits, "nodes_moved_to_connect": moved}


def up(
    coarse_plan: NDArray[np.integer],
    co: Coarsening,
    fine_neighbours: Sequence[Sequence[int]],
    population: NDArray[np.floating],
    seats: int,
) -> tuple[NDArray[np.int32], int]:
    """A coarse plan on the fine grid: `plan[parent]`, then `connect_pieces` on the fine adjacency. Every hex gets a
    district. Returns the plan and how many hexes the piece repair moved; the district populations are those of the
    coarse plan except for those hexes."""
    return connect_pieces(fine_neighbours, co.up(coarse_plan), seats, population)
