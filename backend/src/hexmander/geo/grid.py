"""H3 grid construction: cells, adjacency, island handling. Pure functions, no I/O.

Cells are 64-bit H3 integers. `Grid.cells` is sorted ascending and the position in it is the
hex's `idx`, the fixed order every later per-hex array uses.
"""

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Any

import h3.api.basic_int as h3
import networkx as nx
import numpy as np
from numpy.typing import NDArray
from shapely.geometry.base import BaseGeometry

log = logging.getLogger("hexmander.grid")

_MAX_BLOCK = 4_000_000  # floats per distance block, bounds memory


@dataclass(frozen=True)
class Grid:
    cells: tuple[int, ...]
    neighbours: tuple[tuple[int, ...], ...]  # idx lists, real and bridge neighbours together
    bridge_neighbours: tuple[tuple[int, ...], ...]  # the subset of `neighbours` that are bridge edges
    log: dict[str, Any]


def cells_for_geometry(geometry: BaseGeometry, res: int) -> list[int]:
    """Cells whose centre lies inside the geometry, sorted by integer index."""
    return sorted(h3.geo_to_cells(geometry, res))


def assert_disjoint(cells_by_state: Mapping[str, Iterable[int]]) -> None:
    owner: dict[int, str] = {}
    for state, cells in cells_by_state.items():
        for cell in cells:
            if cell in owner:
                raise AssertionError(f"cell {h3.int_to_str(cell)} is in both {owner[cell]} and {state}")
            owner[cell] = state


def adjacency(cells: Iterable[int]) -> dict[int, list[int]]:
    """Neighbours at grid distance 1 that are in the same cell set."""
    members = set(cells)
    return {c: sorted(n for n in h3.grid_disk(c, 1) if n != c and n in members) for c in sorted(members)}


def components(adj: Mapping[int, Sequence[int]]) -> list[list[int]]:
    """Connected components, largest first (ties by smallest cell), each sorted."""
    graph = nx.Graph()
    graph.add_nodes_from(adj)
    graph.add_edges_from((c, n) for c, ns in adj.items() for n in ns)
    comps = [sorted(comp) for comp in nx.connected_components(graph)]
    return sorted(comps, key=lambda comp: (-len(comp), comp[0]))


def _unit_vectors(cells: Sequence[int]) -> NDArray[np.float64]:
    latlng = np.radians([h3.cell_to_latlng(c) for c in cells])
    lat, lng = latlng[:, 0], latlng[:, 1]
    return np.column_stack([np.cos(lat) * np.cos(lng), np.cos(lat) * np.sin(lng), np.sin(lat)])


def _nearest_pair(
    a: Sequence[int], va: NDArray[np.float64], b: Sequence[int], vb: NDArray[np.float64]
) -> tuple[int, int]:
    """Closest (cell in a, cell in b); the largest dot product of unit vectors is the smallest distance."""
    step = max(1, _MAX_BLOCK // len(b))
    best, pair = -2.0, (0, 0)
    for start in range(0, len(a), step):
        dots = va[start : start + step] @ vb.T
        row, col = divmod(int(np.argmax(dots)), dots.shape[1])
        if dots[row, col] > best:
            best, pair = float(dots[row, col]), (start + row, col)
    return a[pair[0]], b[pair[1]]


def _km(a: int, b: int) -> float:
    return h3.great_circle_distance(h3.cell_to_latlng(a), h3.cell_to_latlng(b), unit="km")


def plan_bridges(kept: list[list[int]]) -> list[tuple[int, int, int]]:
    """Join `kept` (largest first) into one tree with one edge per extra component.

    Each step attaches the component nearest to the already-joined set (Prim's algorithm over
    components). Returns (cell_in_joined_set, cell_in_island, island_size).
    """
    vectors = [_unit_vectors(comp) for comp in kept]
    pair_best: dict[tuple[int, int], tuple[float, int, int]] = {}
    for i, j in combinations(range(len(kept)), 2):
        a, b = _nearest_pair(kept[i], vectors[i], kept[j], vectors[j])
        pair_best[(i, j)] = (_km(a, b), a, b)

    joined = {0}
    bridges: list[tuple[int, int, int]] = []
    while len(joined) < len(kept):
        km, i, j = min(
            (pair_best[(min(i, j), max(i, j))][0], i, j) for i in sorted(joined) for j in range(len(kept)) if j not in joined
        )
        _, a, b = pair_best[(min(i, j), max(i, j))]
        in_joined, in_island = (a, b) if i < j else (b, a)
        bridges.append((in_joined, in_island, len(kept[j])))
        joined.add(j)
    return bridges


def build_grid(cells: Iterable[int], island_min_hexes: int) -> Grid:
    """Adjacency, island dropping and bridging for one state at one resolution."""
    ordered = sorted(set(cells))
    if not ordered:
        raise ValueError("no cells")
    adj = adjacency(ordered)
    comps = components(adj)

    kept = [comps[0]] + [c for c in comps[1:] if len(c) >= island_min_hexes]
    dropped = [c for c in comps[1:] if len(c) < island_min_hexes]
    bridges = plan_bridges(kept) if len(kept) > 1 else []

    final = sorted(c for comp in kept for c in comp)
    idx = {c: i for i, c in enumerate(final)}
    real = {idx[c]: {idx[n] for n in adj[c]} for c in final}
    bridged: dict[int, set[int]] = {i: set() for i in range(len(final))}
    for a, b, _ in bridges:
        bridged[idx[a]].add(idx[b])
        bridged[idx[b]].add(idx[a])

    neighbours = tuple(tuple(sorted(real[i] | bridged[i])) for i in range(len(final)))
    bridge_neighbours = tuple(tuple(sorted(bridged[i])) for i in range(len(final)))

    graph = nx.Graph((i, n) for i, ns in enumerate(neighbours) for n in ns)
    graph.add_nodes_from(range(len(final)))
    if not nx.is_connected(graph):
        raise AssertionError("grid is not a single connected component after bridging")

    info: dict[str, Any] = {
        "cells_in_polygon": len(ordered),
        "n_hexes": len(final),
        "component_sizes": [len(c) for c in comps],
        "island_min_hexes": island_min_hexes,
        "dropped": [{"size": len(c), "cell": h3.int_to_str(c[0])} for c in dropped],
        "dropped_hexes": sum(len(c) for c in dropped),
        "bridges": [
            {
                "from": h3.int_to_str(a),
                "to": h3.int_to_str(b),
                "from_idx": idx[a],
                "to_idx": idx[b],
                "island_size": size,
                "km": round(_km(a, b), 2),
            }
            for a, b, size in bridges
        ],
    }
    log.info(
        "grid: %d cells, %d components, %d dropped (%d hexes), %d bridged",
        len(ordered), len(comps), len(dropped), info["dropped_hexes"], len(bridges),
    )
    return Grid(tuple(final), neighbours, bridge_neighbours, info)
