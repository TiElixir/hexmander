import networkx as nx
import numpy as np
import pytest

from hexmander.districting import graph as graphs
from hexmander.districting import metrics, seed

TRIANGULAR = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1)]  # hex adjacency on offset coordinates


def lattice(width: int, height: int, rng_seed: int = 0):
    """Neighbour lists and uneven populations for a width x height hex-like lattice, node id = y * width + x."""
    neighbours = []
    for y in range(height):
        for x in range(width):
            neighbours.append(
                sorted(
                    ny * width + nx_
                    for dx, dy in TRIANGULAR
                    if 0 <= (nx_ := x + dx) < width and 0 <= (ny := y + dy) < height
                )
            )
    population = np.random.default_rng(rng_seed).lognormal(0.0, 0.6, width * height) * 1000
    return neighbours, population


def independent_check(g: nx.Graph, assignment, seats: int, tolerance: float) -> None:
    """Recomputes everything with networkx and plain numpy, sharing no code with check_plan."""
    n = g.number_of_nodes()
    assert len(assignment) == n
    assert set(np.unique(assignment).tolist()) == set(range(seats)), "every district number used exactly, none empty"
    pop = np.array([g.nodes[i]["population"] for i in range(n)])
    ideal = pop.sum() / seats
    for d in range(seats):
        members = np.flatnonzero(assignment == d).tolist()
        assert nx.is_connected(g.subgraph(members)), f"district {d} is not contiguous"
        assert abs(pop[members].sum() / ideal - 1) <= tolerance + 1e-9, f"district {d} outside tolerance"


# (seats, lattice width, height, slow)
SYNTHETIC = [
    (2, 40, 40, False),
    (5, 40, 40, False),
    (20, 40, 40, False),
    (80, 60, 60, False),
    (243, 80, 80, True),
    (403, 100, 100, True),
]


@pytest.mark.parametrize(
    "seats,w,h",
    [pytest.param(s, w, h, marks=[pytest.mark.slow] if slow else [], id=f"{s}-seats") for s, w, h, slow in SYNTHETIC],
)
def test_plan_is_contiguous_balanced_and_complete(seats, w, h):
    neighbours, population = lattice(w, h)
    g = graphs.build_graph(neighbours, population)
    plan = seed.initial_plan(g, seats, 0.10, seed=7)
    assert plan.assignment.dtype == np.uint16
    independent_check(g, plan.assignment, seats, 0.10)


@pytest.mark.parametrize("tolerance", [0.02, 0.05])
def test_tighter_tolerances_hold(tolerance):
    neighbours, population = lattice(40, 40, rng_seed=3)
    g = graphs.build_graph(neighbours, population)
    plan = seed.initial_plan(g, 8, tolerance, seed=1)
    independent_check(g, plan.assignment, 8, tolerance)


def test_same_seed_same_plan_and_other_seed_differs():
    neighbours, population = lattice(40, 40)
    g = graphs.build_graph(neighbours, population)
    a = seed.initial_plan(g, 10, 0.1, seed=11).assignment
    b = seed.initial_plan(g, 10, 0.1, seed=11).assignment
    c = seed.initial_plan(g, 10, 0.1, seed=12).assignment
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)


def test_districts_are_numbered_by_lowest_hex():
    neighbours, population = lattice(30, 30)
    plan = seed.initial_plan(graphs.build_graph(neighbours, population), 6, 0.1, seed=5).assignment
    firsts = [int(np.flatnonzero(plan == d)[0]) for d in range(6)]
    assert firsts == sorted(firsts)


def test_unbalanceable_graph_fails_with_a_readable_message():
    neighbours, population = lattice(10, 10)
    population[:] = 1.0
    population[55] = 500.0  # one hex holds most of the people, so two districts within 10% cannot exist
    g = graphs.build_graph(neighbours, population)
    with pytest.raises(seed.PlanError) as err:
        seed.initial_plan(g, 2, 0.10, seed=1, max_attempts=2)
    assert "no plan with 2 districts" in str(err.value)
    assert "looser tolerance" in str(err.value)


def test_expired_deadline_raises_timeout():
    neighbours, population = lattice(10, 10)
    g = graphs.build_graph(neighbours, population)
    with pytest.raises(seed.PlanTimeout):
        seed.initial_plan(g, 2, 0.1, seed=1, deadline=0.0)


def test_graph_ids_are_idx_and_population_is_a_node_attribute():
    neighbours, population = lattice(5, 4)
    g = graphs.build_graph(neighbours, population)
    assert list(g.nodes) == list(range(20))
    assert all(g.nodes[i]["population"] == pytest.approx(population[i]) for i in range(20))
    assert all(g.has_edge(i, j) == g.has_edge(j, i) for i in range(20) for j in neighbours[i])
    assert g.number_of_edges() == sum(len(ns) for ns in neighbours) // 2
    with pytest.raises(ValueError):
        graphs.build_graph(neighbours, population[:-1])


def test_bridge_edges_count_as_adjacency():
    # two triangles joined only by the edge 2-3
    neighbours = [[1, 2], [0, 2], [0, 1, 3], [2, 4, 5], [3, 5], [3, 4]]
    g = graphs.build_graph(neighbours, [1.0] * 6)
    edges = graphs.edge_array(g)
    assert graphs.district_pieces(edges, np.array([0, 0, 0, 1, 1, 1]), 2) == [1, 1]
    assert graphs.district_pieces(edges, np.array([0, 1, 0, 1, 0, 1]), 2) == [2, 2]


def test_check_plan_names_each_violation():
    neighbours, population = lattice(6, 6)
    g = graphs.build_graph(neighbours, population)
    ok = np.array([0] * 18 + [1] * 18)
    population[:] = 1.0
    graphs.set_population(g, population)
    assert seed.check_plan(g, ok, 2, 0.1) is None
    assert "tolerance" in seed.check_plan(g, np.array([0] * 25 + [1] * 11), 2, 0.1)
    assert "empty" in seed.check_plan(g, np.zeros(36, dtype=int), 2, 0.1)
    split = ok.copy()
    split[0], split[35] = 1, 0  # swap two far-apart hexes: still balanced, no longer contiguous
    assert "contiguous" in seed.check_plan(g, split, 2, 0.1)


# --- seat cap -------------------------------------------------------------------------------------------------------


def test_seat_cap_takes_the_smaller_limit():
    by_hexes = seed.seat_cap(1000, 1_000_000.0, 100.0, 0.10)
    assert (by_hexes.by_hexes, by_hexes.by_population, by_hexes.max_seats, by_hexes.limit) == (50, 11000, 50, "hexes")
    by_pop = seed.seat_cap(1000, 1_000_000.0, 200_000.0, 0.10)
    assert by_pop.by_population == 5 and by_pop.max_seats == 5 and by_pop.limit == "population"
    assert by_pop.as_dict()["limit"] == "population"


def test_seat_cap_reasons_name_the_limit():
    cap = seed.seat_cap(1000, 1_000_000.0, 200_000.0, 0.10)
    assert "one hex holds 200,000" in cap.reason(6)
    assert "10% tolerance" in cap.reason(6)
    assert "20 hexes" in seed.seat_cap(1000, 1e6, 100.0, 0.1).reason(51)
    assert "at least 2" in cap.reason(1)


# --- metrics --------------------------------------------------------------------------------------------------------


def test_fptp_winners_margins_and_seat_totals():
    # three districts of two hexes each
    assignment = np.array([0, 0, 1, 1, 2, 2])
    population = np.array([10, 10, 10, 10, 10, 10.0])
    nda = np.array([30, 30, 10, 10, 25, 25.0])
    india = np.array([10, 10, 40, 40, 25, 25.0])
    m = metrics.plan_metrics(assignment, 3, population, nda, india)
    assert m["districts"]["winner"] == ["NDA", "INDIA", "tie"]
    assert m["seats"] == {"NDA": 1, "INDIA": 1, "tie": 1}
    assert sum(m["seats"].values()) == 3
    assert m["districts"]["margin"] == pytest.approx([0.5, -0.6, 0.0])
    assert m["competitive_seats"] == 1  # only the tie is under 5%
    assert m["vote_share"]["NDA"] == pytest.approx(130 / 280)
    assert m["population"]["max_deviation"] == pytest.approx(0.0)


def test_population_deviation_is_relative_to_the_equal_share():
    assignment = np.array([0, 0, 0, 1])
    pop = np.array([30.0, 30.0, 30.0, 10.0])  # 90 and 10 against an ideal of 50
    m = metrics.plan_metrics(assignment, 2, pop, pop, pop)
    assert m["population"]["max_deviation"] == pytest.approx(0.8)
    assert m["population"]["min_deviation"] == pytest.approx(-0.8)
    assert m["districts"]["deviation"] == pytest.approx([0.8, -0.8])


def test_competitive_seat_threshold():
    nda = np.array([52.4, 52.6, 47.4, 47.6])  # margins +4.8%, +5.2%, -5.2%, -4.8%
    india = 100 - nda
    m = metrics.plan_metrics(np.arange(4), 4, np.full(4, 100.0), nda, india)
    assert m["districts"]["margin"] == pytest.approx([0.048, 0.052, -0.052, -0.048])
    assert m["competitive_seats"] == 2


def test_efficiency_gap_worked_example():
    # A: NDA 60, INDIA 40. NDA wastes 60 - 50 = 10, INDIA wastes 40.
    # B: NDA 30, INDIA 70. NDA wastes 30, INDIA wastes 70 - 50 = 20.
    # wasted NDA 40, wasted INDIA 60, 200 votes: EG = (60 - 40) / 200 = +0.10, an advantage to NDA.
    assert metrics.efficiency_gap(np.array([60.0, 30.0]), np.array([40.0, 70.0])) == pytest.approx(0.10)
    # mirror image: the same map with the alliances swapped flips the sign
    assert metrics.efficiency_gap(np.array([40.0, 70.0]), np.array([60.0, 30.0])) == pytest.approx(-0.10)


def test_efficiency_gap_is_zero_when_symmetric_and_ties_cancel():
    assert metrics.efficiency_gap(np.array([60.0, 40.0]), np.array([40.0, 60.0])) == pytest.approx(0.0)
    assert metrics.efficiency_gap(np.array([50.0]), np.array([50.0])) == pytest.approx(0.0)
    assert metrics.efficiency_gap(np.array([0.0]), np.array([0.0])) is None


def test_packed_wins_show_up_as_a_gap():
    # INDIA wins one seat 95-5 (packed) and loses three 45-55: INDIA wastes far more, so NDA gains.
    nda = np.array([5.0, 55.0, 55.0, 55.0])
    india = np.array([95.0, 45.0, 45.0, 45.0])
    assert metrics.efficiency_gap(nda, india) > 0.2
