"""Project real constituencies onto the hex grid. Pure functions: planar coordinates in, assignments out.

Steps for one level of constituencies (`project`):

1. each hex goes to the constituency whose polygon contains its centre;
2. a hex inside none of them goes to the constituency whose polygon is nearest (distance to the polygon, not to a
   centroid);
3. a piece of a constituency that is cut off from the rest is merged into the neighbour it shares the most hex edges
   with (the largest piece of each constituency always stays, so none can empty);
4. a constituency left with no hex takes the hex that overlaps it most, if its current owner stays one non-empty
   connected piece without it.

Coordinates must be planar (metres); the caller projects. Hex ids are the grid `idx`.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import networkx as nx
import numpy as np
import shapely
from numpy.typing import NDArray
from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree

log = logging.getLogger("hexmander.baseline")

MAX_PASSES = 50
SEARCH_RADII_M = (5_000, 50_000)  # a hex centre lies within about 1.3 km of any hex that overlaps a polygon
UNCOVERED = -1


class BaselineError(Exception):
    pass


@dataclass(frozen=True)
class Projected:
    assignment: NDArray[np.int32]  # constituency index of every hex, idx order
    log: dict[str, Any]


def edge_array(neighbours: Sequence[Sequence[int]]) -> NDArray[np.int64]:
    pairs = [(i, j) for i, ns in enumerate(neighbours) for j in ns if i < j]
    return np.array(pairs, dtype=np.int64).reshape(-1, 2)


def contain(points: NDArray[np.float64], polygons: Sequence[BaseGeometry]) -> tuple[NDArray[np.int32], int]:
    """Index of the polygon containing each point (a boundary point counts), UNCOVERED if none, and how many points
    sit in more than one polygon (they take the lowest index)."""
    owner = np.full(len(points), UNCOVERED, dtype=np.int32)
    tree = STRtree(list(polygons))
    pt, poly = tree.query(shapely.points(points), predicate="intersects")
    order = np.lexsort((poly, pt))
    pt, poly = pt[order], poly[order]
    first = np.ones(len(pt), dtype=bool)
    first[1:] = pt[1:] != pt[:-1]
    owner[pt[first]] = poly[first]
    return owner, int(len(np.unique(pt[~first])))


def nearest(points: NDArray[np.float64], polygons: Sequence[BaseGeometry]) -> tuple[NDArray[np.int32], NDArray[np.float64]]:
    """Nearest polygon to each point and the distance to it."""
    tree = STRtree(list(polygons))
    pairs, dist = tree.query_nearest(shapely.points(points), return_distance=True, all_matches=False)
    out = np.empty(len(points), dtype=np.int32)
    out[pairs[0]] = pairs[1]
    gap = np.empty(len(points), dtype=np.float64)
    gap[pairs[0]] = dist
    return out, gap


def _pieces(labels: NDArray[np.int32], edges: NDArray[np.int64], members: NDArray[np.intp] | None = None) -> list[list[int]]:
    """Connected pieces of the labelled partition, each a sorted list of hex ids, ordered by their lowest hex id."""
    graph = nx.Graph()
    graph.add_nodes_from(range(len(labels)) if members is None else members.tolist())
    same = labels[edges[:, 0]] == labels[edges[:, 1]]
    graph.add_edges_from(edges[same].tolist())
    return sorted((sorted(c) for c in nx.connected_components(graph)), key=lambda c: c[0])


def fragments(labels: NDArray[np.int32], edges: NDArray[np.int64]) -> list[list[int]]:
    """Every piece that is not the largest of its constituency (the lowest hex id breaks a tie in size)."""
    by_label: dict[int, list[list[int]]] = {}
    for piece in _pieces(labels, edges):
        by_label.setdefault(int(labels[piece[0]]), []).append(piece)
    out = []
    for pieces in by_label.values():
        keep = max(pieces, key=lambda p: (len(p), -p[0]))
        out.extend(p for p in pieces if p is not keep)
    return sorted(out, key=lambda p: p[0])


def merge_fragments(
    labels: NDArray[np.int32], neighbours: Sequence[Sequence[int]], edges: NDArray[np.int64]
) -> tuple[NDArray[np.int32], dict[str, int]]:
    """Merge every fragment into the neighbouring constituency it shares the most edges with (the lowest index on a
    tie). Repeats until none is left, since a fragment can land on a fragment of its new owner."""
    labels = labels.copy()
    merged = moves = 0
    for passes in range(1, MAX_PASSES + 1):
        found = fragments(labels, edges)
        if not found:
            return labels, {"passes": passes - 1, "fragments": merged, "hex_moves": moves}
        for piece in found:
            own = int(labels[piece[0]])
            members = set(piece)
            shared: dict[int, int] = {}
            for h in piece:
                for n in neighbours[h]:
                    if n not in members and labels[n] != own:
                        shared[int(labels[n])] = shared.get(int(labels[n]), 0) + 1
            if not shared:
                raise BaselineError(f"a fragment of constituency {own} has no neighbour to join")
            labels[piece] = min(shared, key=lambda k: (-shared[k], k))
            merged += 1
            moves += len(piece)
    raise BaselineError(f"fragments were still being merged after {MAX_PASSES} passes")


def _stays_connected(labels: NDArray[np.int32], neighbours: Sequence[Sequence[int]], owner: int, hex_: int) -> bool:
    """True when the owner's hexes, without `hex_`, are non-empty and in one piece."""
    rest = np.flatnonzero(labels == owner)
    rest = rest[rest != hex_]
    if len(rest) == 0:
        return False
    members = set(rest.tolist())
    seen = {int(rest[0])}
    stack = [int(rest[0])]
    while stack:
        for n in neighbours[stack.pop()]:
            if n in members and n not in seen:
                seen.add(n)
                stack.append(n)
    return len(seen) == len(members)


def rescue_empty(
    labels: NDArray[np.int32],
    n_districts: int,
    neighbours: Sequence[Sequence[int]],
    points: NDArray[np.float64],
    polygons: Sequence[BaseGeometry],
    hex_shape: Callable[[int], BaseGeometry],
) -> tuple[NDArray[np.int32], list[dict[str, Any]]]:
    """Give every constituency without a hex the hex that overlaps it most, if its owner survives the loss.

    Candidates are the hexes that overlap the polygon, largest overlap first. When none can be spared, the hexes
    nearest the polygon are tried, over a wider search if needed. Raises BaselineError when nothing works.
    """
    labels = labels.copy()
    done: list[dict[str, Any]] = []
    present = np.bincount(labels, minlength=n_districts)
    for d in np.flatnonzero(present == 0).tolist():
        poly = polygons[d]
        chosen, method, candidates = None, "overlap", 0
        for radius in SEARCH_RADII_M:
            near = np.flatnonzero(shapely.dwithin(shapely.points(points), poly, radius))
            overlapping = [(int(h), hex_shape(int(h)).intersection(poly).area) for h in near]
            ranked = sorted((t for t in overlapping if t[1] > 0), key=lambda t: (-t[1], t[0]))
            candidates = len(ranked)
            method = "overlap"
            chosen = next(((h, a) for h, a in ranked if _can_spare(labels, neighbours, int(labels[h]), h)), None)
            if chosen is None:
                method = "nearest"
                by_distance = sorted(near.tolist(), key=lambda h: (float(shapely.distance(shapely.Point(points[h]), poly)), h))
                chosen = next(((h, 0.0) for h in by_distance if _can_spare(labels, neighbours, int(labels[h]), h)), None)
            if chosen is not None:
                break
        if chosen is None:
            raise BaselineError(f"constituency {d} has no hex and none can be taken from a neighbour")
        h, area = chosen
        donor = int(labels[h])
        labels[h] = d
        done.append({"district": d, "hex": h, "donor": donor, "overlap_m2": round(area, 1), "method": method,
                     "candidates": candidates})
    return labels, done


def _can_spare(labels: NDArray[np.int32], neighbours: Sequence[Sequence[int]], donor: int, h: int) -> bool:
    return donor >= 0 and _stays_connected(labels, neighbours, donor, h)


def project(
    points: NDArray[np.float64],
    polygons: Sequence[BaseGeometry],
    neighbours: Sequence[Sequence[int]],
    hex_shape: Callable[[int], BaseGeometry],
) -> Projected:
    """Assign every hex to one of `polygons` (by position); see the module docstring for the four steps."""
    n, k = len(points), len(polygons)
    edges = edge_array(neighbours)
    owner, ambiguous = contain(points, polygons)
    uncovered = np.flatnonzero(owner == UNCOVERED)
    gap = np.zeros(0)
    if len(uncovered):
        near, gap = nearest(points[uncovered], polygons)
        owner[uncovered] = near
    after_step2 = owner.copy()

    owner, frag = merge_fragments(owner, neighbours, edges)
    after_fragments = owner.copy()
    owner, rescued = rescue_empty(owner, k, neighbours, points, polygons, hex_shape)

    # A hex counts under the last step that moved it, so fragment_hexes + rescue_hexes == reassigned.
    moved_by_rescue = int((owner != after_fragments).sum())
    moved_by_fragments = int(((owner != after_step2) & (owner == after_fragments)).sum())
    reassigned = int((owner != after_step2).sum())
    info = {
        "hexes": n,
        "districts": k,
        "contained": n - len(uncovered),
        "ambiguous": ambiguous,
        "uncovered": int(len(uncovered)),
        "uncovered_max_km": round(float(gap.max()) / 1000, 2) if len(gap) else 0.0,
        "fragments": frag["fragments"],
        "fragment_passes": frag["passes"],
        "fragment_hex_moves": frag["hex_moves"],
        "fragment_hexes": moved_by_fragments,
        "rescued": rescued,
        "rescue_hexes": moved_by_rescue,
        "reassigned": reassigned,
    }
    log.info(
        "%d hexes onto %d districts: %d contained, %d uncovered, %d fragments merged, %d rescued, %d hexes reassigned",
        n, k, info["contained"], info["uncovered"], info["fragments"], len(rescued), reassigned,
    )
    return Projected(owner, info)


def merge_to_parents(
    labels: NDArray[np.int32], parent_of: Sequence[int], n_parents: int, neighbours: Sequence[Sequence[int]]
) -> Projected:
    """Union of constituencies into their parents (ACs into PCs), then the fragment rule at the parent level."""
    edges = edge_array(neighbours)
    union = np.asarray(parent_of, dtype=np.int32)[labels]
    merged, frag = merge_fragments(union, neighbours, edges)
    info = {
        "hexes": len(labels),
        "districts": n_parents,
        "fragments": frag["fragments"],
        "fragment_passes": frag["passes"],
        "fragment_hex_moves": frag["hex_moves"],
        "reassigned": int((merged != union).sum()),
    }
    log.info("%d hexes onto %d parents: %d fragments merged, %d hexes reassigned", len(labels), n_parents, info["fragments"], info["reassigned"])
    return Projected(merged, info)


def piece_counts(labels: NDArray[np.integer], n_districts: int, neighbours: Sequence[Sequence[int]]) -> list[int]:
    """Number of connected pieces of each district (0 for an empty one); every entry must be 1."""
    lab = np.asarray(labels, dtype=np.int32)
    out = [0] * n_districts
    for piece in _pieces(lab, edge_array(neighbours)):
        out[int(lab[piece[0]])] += 1
    return out
