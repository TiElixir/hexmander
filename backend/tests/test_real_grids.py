"""Plans on the stored grids, with voters generated from the default scenario parameters."""

import networkx as nx
import numpy as np
import pytest

from hexmander.districting import graph as graphs
from hexmander.districting import metrics, seed
from hexmander.geo import store as geo_store
from hexmander.voters import scenario
from hexmander.voters import store as voters_store


def load(conn, state: str, res: int):
    neighbours = geo_store.load_neighbours(conn, state, res)
    lat, lng, area = voters_store.load_geometry(conn, state, res)
    result = scenario.generate(scenario.resolve_params(state, {}), 1, lat, lng, area)
    pop = result.hex_population.astype(np.float32).astype(np.float64)
    nda = result.nda.sum(axis=1).astype(np.float32).astype(np.float64)
    india = result.india.sum(axis=1).astype(np.float32).astype(np.float64)
    return neighbours, pop, nda, india


def verify(neighbours, pop, nda, india, assignment, seats, tolerance):
    g = nx.Graph([(i, j) for i, ns in enumerate(neighbours) for j in ns])
    assert len(assignment) == len(neighbours)
    assert sorted(set(assignment.tolist())) == list(range(seats))
    ideal = pop.sum() / seats
    for d in range(seats):
        members = np.flatnonzero(assignment == d)
        assert abs(pop[members].sum() / ideal - 1) <= tolerance + 1e-9
        assert nx.is_connected(g.subgraph(members.tolist()))
    m = metrics.plan_metrics(assignment, seats, pop, nda, india)
    assert sum(m["seats"].values()) == seats
    return m


@pytest.mark.parametrize("state,seats", [("UP", 80), ("BR", 40)])
def test_res6_plan_on_the_stored_grid(conn, state, seats):
    neighbours, pop, nda, india = load(conn, state, 6)
    plan = seed.initial_plan(graphs.build_graph(neighbours, pop), seats, 0.10, seed=3)
    verify(neighbours, pop, nda, india, plan.assignment, seats, 0.10)


@pytest.mark.slow
def test_up_res7_plan_with_80_seats(conn):
    neighbours, pop, nda, india = load(conn, "UP", 7)
    assert len(pop) > 46_000
    plan = seed.initial_plan(graphs.build_graph(neighbours, pop), 80, 0.10, seed=3)
    m = verify(neighbours, pop, nda, india, plan.assignment, 80, 0.10)
    assert -0.10 <= m["population"]["min_deviation"] and m["population"]["max_deviation"] <= 0.10
