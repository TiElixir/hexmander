"""A random plan by recursive bisection of random spanning trees. Pure numpy and plain Python, no gerrychain.

`recursive_tree_part` (the first implementation of the initial plan) cuts one district at a time off the rest of the
graph, so it draws one spanning tree over everything that is left for every district: the cost grows with
seats times hexes (UP at 403 seats took 451 s, 80% of it in spanning trees). Here a region that has to hold `k`
districts is cut once, in two parts for `k // 2` and `k - k // 2` districts, and each part is cut again. Every level
touches every hex once, so the cost is hexes times log2(seats) and every tree is drawn by a union-find loop over
randomly ordered edges, which is far cheaper than a networkx minimum spanning tree.

Guarantees, the same as before:

* **One piece.** A part is one side of a spanning tree of a connected region with one tree edge removed, so it is
  connected, and so is the other side.
* **Tolerance.** The cut targets the region's own mean population per district (`R / k` per district), within a
  window. Cutting at the mean, not at the global ideal, keeps the error of one level from piling onto the next:
  after a cut the mean of a part moves by at most `window / k_part`, and the window of every cut is set from the
  budget that is *left* (`tolerance` minus the deviation of the region's mean from the ideal, as measured), spending
  at most 30% of it unless the cut is the last one (two districts), which may use 95% of it. A region one of whose
  parts cannot be split is cut again, with a wider window the next time. Every district is therefore within
  `tolerance` of `total / seats`; `seed.check_plan` verifies it again on the result.
* **Deterministic.** The generator is seeded from `(seed, attempt)` and the regions are processed in a fixed order.
"""

import random

import numpy as np
from numpy.typing import NDArray

NON_LEAF_SHARE = 0.3  # share of the remaining tolerance a cut that is not the last may spend
LEAF_SHARE = 0.95  # the last cut (two districts) may spend nearly all of it
MAX_SHARE = 0.9  # ... and a region that has to be cut again gets a wider window, up to this share
TREES_PER_CUT = 40  # spanning trees tried for one window before it is widened or the region is cut again
CUTS_PER_REGION = 6  # times a region is cut again when one of its parts cannot be split
TREES_BASE, TREES_PER_SEAT = 200, 60  # spanning trees one attempt may draw: base + per seat


class BisectError(Exception):
    """No cut was found inside the window; the caller starts the attempt again with a fresh generator."""


def _spanning_tree(
    m: int, eu: list[int], ev: list[int], gen: np.random.Generator
) -> tuple[list[int], list[int]]:
    """Random spanning tree of a connected graph on 0..m-1 as (u, v) lists: the edges taken by Kruskal in random
    order."""
    order = gen.permutation(len(eu))
    uf = list(range(m))
    tu: list[int] = []
    tv: list[int] = []
    need = m - 1
    for e in order.tolist():
        a, b = eu[e], ev[e]
        while uf[a] != a:
            uf[a] = uf[uf[a]]
            a = uf[a]
        while uf[b] != b:
            uf[b] = uf[uf[b]]
            b = uf[b]
        if a != b:
            uf[a] = b
            tu.append(eu[e])
            tv.append(ev[e])
            need -= 1
            if not need:
                break
    if need:
        raise BisectError("a region is not connected")
    return tu, tv


def _cut(
    m: int,
    eu: list[int],
    ev: list[int],
    pop: NDArray[np.float64],
    lo_target: float,
    hi_target: float,
    window: float,
    gen: np.random.Generator,
) -> NDArray[np.bool_] | None:
    """One try: a random spanning tree of the region and a random tree edge whose subtree holds `lo_target` or
    `hi_target` people to within `window`. The subtree as a boolean mask, or None if the tree has no such edge."""
    tu, tv = _spanning_tree(m, eu, ev, gen)
    adj: list[list[int]] = [[] for _ in range(m)]
    for a, b in zip(tu, tv, strict=True):
        adj[a].append(b)
        adj[b].append(a)
    root = int(gen.integers(m))
    parent = [-1] * m
    parent[root] = root
    order: list[int] = []
    stack = [root]
    while stack:
        v = stack.pop()
        order.append(v)
        for w in adj[v]:
            if parent[w] < 0:
                parent[w] = v
                stack.append(w)
    sub = pop.tolist()
    size = [1] * m
    for v in reversed(order):
        p = parent[v]
        if p != v:
            sub[p] += sub[v]
            size[p] += size[v]
    s = np.asarray(sub)
    near = (np.abs(s - lo_target) <= window) | (np.abs(s - hi_target) <= window)
    near[root] = False
    candidates = np.flatnonzero(near)
    if not len(candidates):
        return None
    v = int(candidates[int(gen.integers(len(candidates)))])
    # in a stack-driven depth-first order the subtree of v is a contiguous run starting at v
    position = order.index(v)
    mask = np.zeros(m, dtype=bool)
    mask[order[position : position + size[v]]] = True
    return mask


def bisect_plan(
    edges: NDArray[np.int64],
    population: NDArray[np.floating],
    seats: int,
    tolerance: float,
    seed: int | str,
    attempt: int = 0,
) -> NDArray[np.int64]:
    """District 0..seats-1 of every hex, or raise BisectError. `edges` is an (E, 2) array of hex pairs (each pair
    once); the graph must be connected.

    A region whose children cannot be split is cut again (a different tree, a wider window): up to `CUTS_PER_REGION`
    cuts of a region, and `TREES_BASE + TREES_PER_SEAT * seats` spanning trees in all, before the attempt is given up."""
    n = len(population)
    pop_all = np.asarray(population, dtype=np.float64)
    ideal = float(pop_all.sum()) / seats
    gen = np.random.default_rng(np.random.SeedSequence([random.Random(f"hexmander/bisect/{seed}/{attempt}").getrandbits(64), attempt]))
    out = np.full(n, -1, dtype=np.int64)
    loc = np.full(n, -1, dtype=np.int64)
    trees_left = TREES_BASE + TREES_PER_SEAT * seats

    def solve(nodes: NDArray[np.int64], inner: NDArray[np.int64], k: int, first: int) -> bool:
        nonlocal trees_left
        if k == 1:
            out[nodes] = first
            return True
        m = len(nodes)
        loc[nodes] = np.arange(m)
        eu_arr, ev_arr = loc[inner[:, 0]], loc[inner[:, 1]]
        loc[nodes] = -1
        eu, ev = eu_arr.tolist(), ev_arr.tolist()
        pop = pop_all[nodes]
        mean = float(pop.sum()) / k
        k1 = k // 2
        k2 = k - k1
        remaining = tolerance - abs(mean / ideal - 1.0)
        if remaining <= 0:
            return False
        for retry in range(CUTS_PER_REGION):
            share = LEAF_SHARE if k == 2 else min(MAX_SHARE, NON_LEAF_SHARE * (1 + retry))
            window = share * remaining * ideal * k1
            mask = None
            for _ in range(TREES_PER_CUT):
                trees_left -= 1
                if trees_left < 0:
                    raise BisectError("too many spanning trees were needed")
                mask = _cut(m, eu, ev, pop, k1 * mean, k2 * mean, window, gen)
                if mask is not None:
                    break
            if mask is None:
                continue
            # the subtree holds either the k1 or the k2 districts: whichever it is closer to
            sub_pop = float(pop[mask].sum())
            sub_k = k1 if abs(sub_pop - k1 * mean) <= abs(sub_pop - k2 * mean) else k2
            keep_in = mask[eu_arr] & mask[ev_arr]
            keep_out = ~mask[eu_arr] & ~mask[ev_arr]
            if solve(nodes[mask], inner[keep_in], sub_k, first) and solve(nodes[~mask], inner[keep_out], k - sub_k, first + sub_k):
                return True
        return False

    if not solve(np.arange(n, dtype=np.int64), np.asarray(edges, dtype=np.int64).reshape(-1, 2), seats, 0):
        raise BisectError("no balanced cut was found")
    if (out < 0).any():
        raise BisectError("a hex was left unassigned")
    return out
