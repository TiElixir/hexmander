import random

import h3.api.basic_int as h3
import pytest
from shapely.geometry import box

from hexmander.geo import grid

RES = 7
CENTRE = h3.latlng_to_cell(26.0, 80.0, RES)


def disk_at(lat: float, lng: float, k: int) -> set[int]:
    return set(h3.grid_disk(h3.latlng_to_cell(lat, lng, RES), k))


def synthetic_cells() -> tuple[set[int], set[int], set[int], set[int]]:
    main = disk_at(26.0, 80.0, 12)
    tiny = disk_at(26.0, 81.0, 1)  # 7 hexes: dropped
    big = disk_at(27.0, 80.0, 3)  # 37 hexes: bridged
    return main, tiny, big, main | tiny | big


def test_two_adjacent_states_have_symmetric_same_state_neighbours():
    west = grid.cells_for_geometry(box(80.0, 26.0, 80.6, 26.6), RES)
    east = grid.cells_for_geometry(box(80.6, 26.0, 81.2, 26.6), RES)
    grid.assert_disjoint({"W": west, "E": east})

    for cells in (west, east):
        built = grid.build_grid(cells, island_min_hexes=20)
        members = set(built.cells)
        assert members == set(cells)
        for idx, neighbours in enumerate(built.neighbours):
            assert idx not in neighbours
            for n in neighbours:
                assert idx in built.neighbours[n]
            cell = built.cells[idx]
            assert {built.cells[n] for n in neighbours} == set(h3.grid_disk(cell, 1)) & members - {cell}


def test_assert_disjoint_rejects_shared_cell():
    with pytest.raises(AssertionError):
        grid.assert_disjoint({"A": [1, 2, 3], "B": [3, 4]})


def test_small_island_dropped_and_larger_island_bridged():
    main, tiny, big, cells = synthetic_cells()
    built = grid.build_grid(cells, island_min_hexes=20)

    kept = set(built.cells)
    assert kept == main | big
    assert not kept & tiny
    assert built.log["component_sizes"] == [len(main), len(big), len(tiny)]
    assert built.log["dropped"] == [{"size": 7, "cell": h3.int_to_str(min(tiny))}]

    bridges = built.log["bridges"]
    assert len(bridges) == 1
    assert sum(len(b) for b in built.bridge_neighbours) == 2
    a, b = built.cells[bridges[0]["from_idx"]], built.cells[bridges[0]["to_idx"]]
    assert a in main and b in big
    nearest = min(
        h3.great_circle_distance(h3.cell_to_latlng(x), h3.cell_to_latlng(y), unit="km") for x in main for y in big
    )
    assert bridges[0]["km"] == pytest.approx(nearest, abs=0.01)

    flagged = {(i, n) for i, ns in enumerate(built.bridge_neighbours) for n in ns}
    assert flagged == {(bridges[0]["from_idx"], bridges[0]["to_idx"]), (bridges[0]["to_idx"], bridges[0]["from_idx"])}
    assert all(set(bns) <= set(ns) for bns, ns in zip(built.bridge_neighbours, built.neighbours))


def test_multiple_islands_each_get_one_bridge():
    main, _, big, cells = synthetic_cells()
    second = disk_at(27.0, 81.0, 4)  # 61 hexes
    built = grid.build_grid(cells | second, island_min_hexes=20)
    assert len(built.log["bridges"]) == 2
    assert set(built.cells) == main | big | second


def test_largest_component_is_kept_even_below_threshold():
    built = grid.build_grid(disk_at(26.0, 80.0, 1), island_min_hexes=20)
    assert len(built.cells) == 7
    assert built.log["bridges"] == []


def test_idx_is_assigned_after_dropping_and_follows_integer_order():
    _, _, _, cells = synthetic_cells()
    built = grid.build_grid(cells, island_min_hexes=20)
    assert list(built.cells) == sorted(built.cells)
    assert len(built.neighbours) == len(built.cells) == built.log["n_hexes"]


def test_same_input_gives_same_order():
    _, _, _, cells = synthetic_cells()
    shuffled = list(cells)
    random.Random(1).shuffle(shuffled)
    first = grid.build_grid(cells, 20)
    second = grid.build_grid(shuffled, 20)
    assert first == second

    poly = box(80.0, 26.0, 80.5, 26.5)
    assert grid.cells_for_geometry(poly, RES) == grid.cells_for_geometry(poly, RES)


def test_interior_hexes_have_six_neighbours_and_the_edge_of_a_patch_has_fewer():
    centre = h3.latlng_to_cell(26.0, 82.0, 7)
    patch = set(h3.grid_disk(centre, 4))
    adj = grid.adjacency(patch)
    assert len(adj[centre]) == 6
    interior = set(h3.grid_disk(centre, 3))
    assert all(len(adj[c]) == 6 for c in interior)
    assert all(len(adj[c]) < 6 for c in h3.grid_ring(centre, 4))
    assert all(a in adj[b] for a, ns in adj.items() for b in ns)  # symmetric
