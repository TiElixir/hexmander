"""The random plan drawn by recursive bisection (districting/bisect.py, `seed.initial_plan`): every hex has a district,
every district is one piece and inside the tolerance, the same seed gives the same plan, and it is much faster than
gerrychain's recursive_tree_part. All checks here are recomputed from the raw adjacency and population, not through
`seed.check_plan`."""

import time
from collections import deque

import h3.api.basic_int as h3
import numpy as np
import pytest

from hexmander.districting import graph as graphs
from hexmander.districting import seed
from hexmander.districting.bisect import BisectError
from hexmander.geo import grid as geo_grid
from hexmander.geo import store as geo_store
from hexmander.voters import scenario
from hexmander.voters import store as voters_store


def independent_check(neighbours, population, assignment, seats, tolerance):
    n = len(population)
    assert len(assignment) == n
    a = np.asarray(assignment, dtype=np.int64)
    assert a.min() == 0 and a.max() == seats - 1
    counts = np.bincount(a, minlength=seats)
    assert (counts > 0).all(), "a district is empty"
    ideal = population.sum() / seats
    dev = np.bincount(a, population, seats) / ideal - 1
    assert np.abs(dev).max() <= tolerance + 1e-9
    seen = np.zeros(n, dtype=bool)
    pieces = np.zeros(seats, dtype=int)
    for start in range(n):
        if seen[start]:
            continue
        d = a[start]
        pieces[d] += 1
        seen[start] = True
        queue = deque([start])
        while queue:
            v = queue.popleft()
            for w in neighbours[v]:
                if not seen[w] and a[w] == d:
                    seen[w] = True
                    queue.append(w)
    assert (pieces == 1).all(), f"districts in more than one piece: {np.flatnonzero(pieces != 1).tolist()}"
    return dev


@pytest.fixture(scope="module")
def blob():
    """About 1,900 res 7 hexes around Lucknow with a hole in the middle, lognormal population."""
    centre = h3.latlng_to_cell(26.85, 80.95, 7)
    cells = sorted(set(h3.grid_disk(centre, 25)) - set(h3.grid_disk(centre, 3)))
    adj = geo_grid.adjacency(cells)
    index = {c: i for i, c in enumerate(cells)}
    neighbours = [[index[m] for m in adj[c]] for c in cells]
    rng = np.random.default_rng(5)
    population = rng.lognormal(mean=8.0, sigma=0.7, size=len(cells))
    return neighbours, population, graphs.build_graph(neighbours, population)


@pytest.mark.parametrize("seats", [2, 3, 7, 16, 40, 90])
@pytest.mark.parametrize("tolerance", [0.10, 0.05])
def test_every_district_is_one_piece_inside_the_tolerance(blob, seats, tolerance):
    neighbours, population, graph = blob
    plan = seed.initial_plan(graph, seats, tolerance, seed=7)
    independent_check(neighbours, population, plan.assignment, seats, tolerance)
    assert plan.method == seed.BISECTION and plan.attempts >= 1


def test_the_same_seed_gives_the_same_plan_and_another_seed_another(blob):
    _, _, graph = blob
    a = seed.initial_plan(graph, 12, 0.1, seed=3).assignment
    b = seed.initial_plan(graph, 12, 0.1, seed=3).assignment
    c = seed.initial_plan(graph, 12, 0.1, seed=4).assignment
    assert (a == b).all()
    assert not (a == c).all()


def test_districts_are_numbered_by_their_lowest_hex(blob):
    _, _, graph = blob
    a = seed.initial_plan(graph, 12, 0.1, seed=3).assignment
    first = [int(np.flatnonzero(a == d)[0]) for d in range(12)]
    assert first == sorted(first)


def test_a_tight_tolerance_that_fits_is_met(blob):
    neighbours, population, graph = blob
    plan = seed.initial_plan(graph, 6, 0.02, seed=1)
    independent_check(neighbours, population, plan.assignment, 6, 0.02)


def test_a_hex_too_big_for_any_district_fails_with_a_message_and_quickly(blob):
    neighbours, population, _ = blob
    heavy = population.copy()
    heavy[10] = heavy.sum()  # half of everyone in one hex: no district of 1/10 of the people can hold it
    graph = graphs.build_graph(neighbours, heavy)
    began = time.monotonic()
    with pytest.raises(seed.PlanError, match="within 10% population tolerance"):
        seed.initial_plan(graph, 10, 0.1, seed=1)
    assert time.monotonic() - began < 10


def test_the_deadline_is_honoured(blob):
    _, _, graph = blob
    with pytest.raises(seed.PlanTimeout):
        seed.initial_plan(graph, 12, 0.1, seed=1, deadline=time.monotonic() - 1)


def test_the_first_method_is_still_there(blob):
    neighbours, population, graph = blob
    plan = seed.initial_plan(graph, 5, 0.1, seed=2, method=seed.RECURSIVE_TREE_PART)
    independent_check(neighbours, population, plan.assignment, 5, 0.1)
    assert plan.method == "recursive_tree_part"
    with pytest.raises(ValueError):
        seed.initial_plan(graph, 5, 0.1, seed=2, method="nope")


def test_when_bisection_cannot_cut_the_first_method_takes_over(blob, monkeypatch):
    neighbours, population, graph = blob

    def cannot(*args, **kwargs):
        raise BisectError("no balanced cut was found")

    monkeypatch.setattr(seed, "bisect_plan", cannot)
    plan = seed.initial_plan(graph, 5, 0.1, seed=1)
    assert plan.method == seed.RECURSIVE_TREE_PART
    independent_check(neighbours, population, plan.assignment, 5, 0.1)


# --- the stored grids -------------------------------------------------------------------------------------------


def real(conn, state):
    neighbours = geo_store.load_neighbours(conn, state, 7)
    lat, lng, area = voters_store.load_geometry(conn, state, 7)
    result = scenario.generate(scenario.resolve_params(state, {}), 1, lat, lng, area)
    return neighbours, result.hex_population.astype(np.float32).astype(np.float64)


@pytest.mark.parametrize("seats,limit_s", [(40, 15), (243, 15)])
def test_bihar_res7_plans_are_valid_and_fast(conn, seats, limit_s):
    neighbours, population = real(conn, "BR")
    graph = graphs.build_graph(neighbours, population)
    began = time.monotonic()
    plan = seed.initial_plan(graph, seats, 0.10, seed=1)
    took = time.monotonic() - began
    independent_check(neighbours, population, plan.assignment, seats, 0.10)
    assert took < limit_s, f"{took:.1f} s (the first method took 12 s for 40 seats and 88 s for 243)"
    again = seed.initial_plan(graph, seats, 0.10, seed=1)
    assert (again.assignment == plan.assignment).all()


@pytest.mark.slow
@pytest.mark.parametrize("seats,limit_s", [(80, 30), (403, 60)])
def test_up_res7_plans_are_valid_and_fast(conn, seats, limit_s):
    neighbours, population = real(conn, "UP")
    graph = graphs.build_graph(neighbours, population)
    began = time.monotonic()
    plan = seed.initial_plan(graph, seats, 0.10, seed=1)
    took = time.monotonic() - began
    independent_check(neighbours, population, plan.assignment, seats, 0.10)
    assert took < limit_s, f"{took:.1f} s (the first method took 80 s for 80 seats and 443 s for 403)"
