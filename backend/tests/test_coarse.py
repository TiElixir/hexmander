"""Coarse-to-fine: the coarse grid derived from the fine one, projecting plans down and up, the piece repair, and a run
through the worker with `coarse` on. Every property is recomputed from the raw adjacency and population."""

import asyncio
import zlib
from collections import deque

import h3.api.basic_int as h3
import numpy as np
import pytest

from hexmander.districting import graph as graphs
from hexmander.districting import seed
from hexmander.geo import grid as geo_grid
from hexmander.geo import plans as plan_store
from hexmander.geo import store as geo_store
from hexmander.optimize import coarse
from hexmander.optimize.anneal import AnnealParams
from hexmander.voters import store as voters_store
from hexmander.worker import runs

SEED = 4_250_000_301  # test rows use seeds from 4e9 up and are removed afterwards (cascading to their runs)


def pieces_of(neighbours, assignment, seats):
    a = np.asarray(assignment, dtype=np.int64)
    seen = np.zeros(len(a), dtype=bool)
    pieces = np.zeros(seats, dtype=int)
    for start in range(len(a)):
        if seen[start]:
            continue
        pieces[a[start]] += 1
        seen[start] = True
        queue = deque([start])
        while queue:
            v = queue.popleft()
            for w in neighbours[v]:
                if not seen[w] and a[w] == a[start]:
                    seen[w] = True
                    queue.append(w)
    return pieces


@pytest.fixture(scope="module")
def blob():
    """About 2,000 res 7 hexes (a disk with a hole), their ids, adjacency and a lognormal population."""
    centre = h3.latlng_to_cell(25.6, 85.1, 7)
    cells = sorted(set(h3.grid_disk(centre, 26)) - set(h3.grid_disk(centre, 4)))
    adj = geo_grid.adjacency(cells)
    index = {c: i for i, c in enumerate(cells)}
    neighbours = [[index[m] for m in adj[c]] for c in cells]
    population = np.random.default_rng(9).lognormal(8.0, 0.6, len(cells))
    return cells, neighbours, population


# --- the coarse grid ----------------------------------------------------------------------------------------------


def test_every_hex_has_a_coarse_node_and_the_sums_add_up(blob):
    cells, neighbours, population = blob
    co = coarse.build(cells, neighbours, 7)
    assert co.res == 6 and len(co.parent) == len(cells)
    assert co.parent.min() == 0 and co.parent.max() == co.n - 1
    for i, c in enumerate(cells):  # the node is the hex's res 6 parent
        assert co.cells[co.parent[i]] == h3.cell_to_parent(c, 6)
    assert np.isclose(co.sums(population).sum(), population.sum())
    assert (np.bincount(co.parent) >= 1).all() and co.n < len(cells) / 4


def test_coarse_adjacency_is_the_fine_adjacency_seen_from_above(blob):
    cells, neighbours, _ = blob
    co = coarse.build(cells, neighbours, 7)
    expected = {(min(co.parent[i], co.parent[j]), max(co.parent[i], co.parent[j])) for i, ns in enumerate(neighbours) for j in ns if co.parent[i] != co.parent[j]}
    got = {(a, b) for a, ns in enumerate(co.neighbours) for b in ns if a < b}
    assert got == expected
    assert all(a in co.neighbours[b] for a, ns in enumerate(co.neighbours) for b in ns)  # symmetric


def test_a_hex_whose_parent_is_not_in_the_stored_res6_grid_still_has_a_node(conn):
    """The stored res 6 grid keeps cells whose centre is inside the outline; the res 7 hexes of Bihar at the border
    have parents that are not in it. Every one of them has a node on the derived grid."""
    ids7 = geo_store.load_hex_ids(conn, "BR", 7)
    ids6 = set(geo_store.load_hex_ids(conn, "BR", 6))
    cells = [h3.str_to_int(i) for i in ids7]
    orphans = [i for i, c in enumerate(cells) if h3.int_to_str(h3.cell_to_parent(c, 6)) not in ids6]
    assert orphans, "the stored res 6 grid of Bihar now contains every parent: this test no longer shows anything"
    co = coarse.build(cells, geo_store.load_neighbours(conn, "BR", 7), 7)
    assert all(0 <= co.parent[i] < co.n for i in orphans)
    assert co.n == len({h3.cell_to_parent(c, 6) for c in cells})


def test_a_split_cell_gives_each_of_its_hexes_a_node(blob):
    cells, neighbours, _ = blob
    base = coarse.build(cells, neighbours, 7)
    parent_cell = base.cells[base.parent[100]]
    members = [i for i, c in enumerate(cells) if h3.cell_to_parent(c, 6) == parent_cell]
    split = coarse.build(cells, neighbours, 7, frozenset({parent_cell}))
    assert split.n == base.n - 1 + len(members)
    assert len({int(split.parent[i]) for i in members}) == len(members)


# --- projecting plans ---------------------------------------------------------------------------------------------


def test_a_coarse_plan_projects_to_every_hex_connected_and_inside_the_tolerance(blob):
    cells, neighbours, population = blob
    co = coarse.build(cells, neighbours, 7)
    seats, tolerance = 9, 0.10
    cgraph = graphs.build_graph(co.neighbours, co.sums(population))
    plan = seed.initial_plan(cgraph, seats, tolerance, seed=4).assignment
    fine, moved = coarse.up(plan, co, neighbours, population, seats)
    assert len(fine) == len(cells) and fine.min() == 0 and fine.max() == seats - 1
    assert (pieces_of(neighbours, fine, seats) == 1).all()
    ideal = population.sum() / seats
    assert np.abs(np.bincount(fine, population, seats) / ideal - 1).max() <= tolerance + 1e-9
    assert (fine == co.up(plan)).all() or moved > 0  # nothing is changed unless a piece had to be joined


def test_projecting_up_is_deterministic(blob):
    cells, neighbours, population = blob
    co = coarse.build(cells, neighbours, 7)
    plan = seed.initial_plan(graphs.build_graph(co.neighbours, co.sums(population)), 7, 0.1, seed=2).assignment
    a, _ = coarse.up(plan, co, neighbours, population, 7)
    b, _ = coarse.up(plan, co, neighbours, population, 7)
    assert (a == b).all()


def test_a_fine_plan_projects_down_to_nodes_with_the_majority_district(blob):
    cells, neighbours, population = blob
    co = coarse.build(cells, neighbours, 7)
    seats = 6
    fine = seed.initial_plan(graphs.build_graph(neighbours, population), seats, 0.1, seed=5).assignment
    plan, co2, stats = coarse.down(fine, co, cells, neighbours, population, seats)
    assert len(plan) == co2.n and sorted(set(plan.tolist())) == list(range(seats))
    assert (pieces_of(co2.neighbours, plan, seats) == 1).all()
    for node in range(co2.n):
        members = np.flatnonzero(co2.parent == node)
        weight = np.bincount(fine[members], population[members], seats)
        if stats["nodes_moved_to_connect"] == 0:
            assert plan[node] == int(np.argmax(weight))


def test_pieces_of_a_district_are_joined_to_the_neighbour_they_share_most_edges_with():
    # a path 0-1-2-3-4-5-6 with district 0 on {0,1,5} and district 1 on {2,3,4,6}: the smaller pieces {5} and {6} are
    # cut off; {5} joins district 1 (both its neighbours are in it) and then {6} joins it too
    neighbours = [[1], [0, 2], [1, 3], [2, 4], [3, 5], [4, 6], [5]]
    plan, moved = coarse.connect_pieces(neighbours, np.array([0, 0, 1, 1, 1, 0, 1]), 2, np.ones(7))
    assert plan.tolist() == [0, 0, 1, 1, 1, 1, 1] and moved == 2
    # the larger piece stays, whichever it is
    plan, _ = coarse.connect_pieces(neighbours, np.array([0, 1, 1, 1, 1, 0, 0]), 2, np.ones(7))
    assert plan.tolist() == [0, 1, 1, 1, 1, 0, 0] or plan.tolist() == [1, 1, 1, 1, 1, 0, 0]
    assert (pieces_of(neighbours, plan, 2) == 1).all()


def test_a_district_smaller_than_a_coarse_cell_gets_a_node_by_splitting_the_cell(blob):
    cells, neighbours, population = blob
    co = coarse.build(cells, neighbours, 7)
    seats = 5
    fine = seed.initial_plan(graphs.build_graph(neighbours, population), seats, 0.1, seed=6).assignment.astype(np.int64)
    # a one-hex sixth district inside a coarse cell that belongs to district 0
    inside = int(np.flatnonzero((fine == fine[200]) & (co.parent == co.parent[200]))[0])
    fine = fine.copy()
    fine[inside] = seats
    plan, co2, stats = coarse.down(fine, co, cells, neighbours, population, seats + 1)
    assert sorted(set(plan.tolist())) == list(range(seats + 1))
    assert stats["cells_split"] >= 1 and co2.n > co.n
    assert (pieces_of(co2.neighbours, plan, seats + 1) == 1).all()


def test_a_start_that_cannot_be_shown_on_the_coarse_grid_is_refused(blob):
    cells, neighbours, population = blob
    co = coarse.build(cells, neighbours, 7)
    fine = np.zeros(len(cells), dtype=np.int64)  # one district holds everything: the other has no hex at all
    with pytest.raises(coarse.CoarseError):
        coarse.down(fine, co, cells, neighbours, population, 2)


# --- real plans ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("level,seats", [("PC", 40), ("AC", 243)])
def test_the_real_bihar_plans_go_down_and_up_with_every_hex_assigned(conn, level, seats):
    plan_row = next(p for p in plan_store.list_for(conn, "BR", 7) if p.level == level)
    fine = plan_store.load_assignment(conn, plan_row.id)
    neighbours = geo_store.load_neighbours(conn, "BR", 7)
    cells = [h3.str_to_int(i) for i in geo_store.load_hex_ids(conn, "BR", 7)]
    population = np.random.default_rng(1).lognormal(8, 0.5, len(cells))
    co = coarse.build(cells, neighbours, 7)
    down, co2, _ = coarse.down(fine, co, cells, neighbours, population, seats)
    assert sorted(set(down.tolist())) == list(range(seats))
    back, _ = coarse.up(down, co2, neighbours, population, seats)
    assert len(back) == len(cells) and sorted(set(back.tolist())) == list(range(seats))
    assert (pieces_of(neighbours, back, seats) == 1).all()
    assert (back == fine).mean() > 0.8  # most hexes keep their real district


# --- a run -------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
def cleanup(conn):
    yield
    conn.execute("DELETE FROM scenarios WHERE seed >= 4000000000")


@pytest.fixture(scope="module")
def scenario(client):
    resp = client.post("/scenarios", json={"state": "BR", "res": 6, "seed": SEED, "params": {}})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def body(scenario, **over):
    out = {
        "scenario_id": scenario["id"], "objective": "favour_nda", "initial_plan": {"kind": "random"}, "seats": 10,
        "tolerance": 0.1, "seed": 3, "steps": 60, "snapshot_steps": 10, "keyframe_every": 2,
    }
    out.update(over)
    return out


def final_assignment(conn, run_id):
    row = conn.execute("SELECT assignment FROM run_results WHERE run_id = %s AND kind = 'final'", (run_id,)).fetchone()
    return np.frombuffer(zlib.decompress(bytes(row[0])), dtype="<u2").astype(np.int64)


def final_assignment_of_initial(conn, run_id):
    row = conn.execute("SELECT assignment FROM run_results WHERE run_id = %s ORDER BY seq DESC LIMIT 1", (run_id,)).fetchone()
    return np.frombuffer(zlib.decompress(bytes(row[0])), dtype="<u2").astype(np.int64)


def execute(client, request):
    resp = client.post("/runs", json=request)
    assert resp.status_code == 202, resp.text
    run_id = resp.json()["id"]
    assert asyncio.run(runs.execute(run_id)) == "done"
    return run_id, client.get(f"/runs/{run_id}").json()


def recompute(conn, scenario, run_id, seats, tolerance=0.1):
    a = final_assignment(conn, run_id)
    pop, nda, india = voters_store.load_vote_arrays(conn, scenario["id"])
    neighbours = geo_store.load_neighbours(conn, "BR", 6)
    assert len(a) == len(pop) and sorted(set(a.tolist())) == list(range(seats))
    assert (pieces_of(neighbours, a, seats) == 1).all()
    assert np.abs(np.bincount(a, pop, seats) / (pop.sum() / seats) - 1).max() <= tolerance + 1e-9
    n, i = np.bincount(a, nda, seats), np.bincount(a, india, seats)
    return {"NDA": int((n > i).sum()), "INDIA": int((i > n).sum())}


def test_a_coarse_run_is_connected_inside_the_tolerance_and_reports_its_stage(client, conn, scenario):
    run_id, run = execute(client, body(scenario, coarse=True))
    info = run["metrics"]["run"]["coarse"]
    assert info["used"] is True and info["resolution"] == 5
    assert info["coarse_steps"] + info["fine_steps"] == 60 and info["coarse_steps_done"] == info["coarse_steps"]
    assert run["metrics"]["run"]["steps_done"] == 60 and run["feasible"] is True
    mine = recompute(conn, scenario, run_id, 10)
    assert mine["NDA"] == run["metrics"]["seats"]["NDA"] and mine["INDIA"] == run["metrics"]["seats"]["INDIA"]
    stored = client.get(f"/runs/{run_id}").json()
    assert stored["params"]["anneal"]["coarse"] is True
    frames = client.get(f"/runs/{run_id}/frames").json()
    assert frames[0]["kind"] == "initial" and frames[-1]["kind"] == "final"


def test_a_coarse_run_is_deterministic(client, conn, scenario):
    a, _ = execute(client, body(scenario, coarse=True))
    b, _ = execute(client, body(scenario, coarse=True))
    assert (final_assignment(conn, a) == final_assignment(conn, b)).all()


def test_a_coarse_run_from_a_start_outside_the_tolerance_repairs_it(client, conn, scenario):
    wide = body(scenario, objective="initial", tolerance=0.3)  # a start plan up to 30% off
    for key in ("steps", "snapshot_steps", "keyframe_every"):
        del wide[key]
    start_id, _ = execute(client, wide)
    start = final_assignment_of_initial(conn, start_id)
    ideal = voters_store.load_vote_arrays(conn, scenario["id"])[0].sum() / 10
    assert np.abs(np.bincount(start, voters_store.load_vote_arrays(conn, scenario["id"])[0], 10) / ideal - 1).max() > 0.1
    request = body(scenario, initial_plan={"kind": "run", "run_id": start_id}, steps=120, coarse=True)
    del request["seats"]
    run_id, run = execute(client, request)
    assert run["metrics"]["run"]["coarse"]["used"] is True and run["feasible"] is True
    recompute(conn, scenario, run_id, 10)


def test_without_the_option_a_run_is_what_it_was(client, conn, scenario):
    run_id, run = execute(client, body(scenario))
    assert run["params"]["anneal"]["coarse"] is False
    assert "coarse" not in run["metrics"]["run"]
    recompute(conn, scenario, run_id, 10)
    old = {**run["params"]["anneal"]}
    del old["coarse"], old["coarse_fraction"]  # a run stored before the option existed
    assert AnnealParams.from_dict(old).coarse is False


def test_a_start_the_coarse_grid_cannot_show_falls_back_to_the_fine_search_and_says_so(client, conn, scenario):
    # 100 districts on a grid whose coarse level has too few cells for them
    run_id, run = execute(client, body(scenario, seats=100, coarse=True, steps=20))
    info = run["metrics"]["run"]["coarse"]
    assert info["used"] is False and "fewer than" in info["reason"]
    assert "Coarse-to-fine was not used" in run["note"]
    recompute(conn, scenario, run_id, 100)


def test_the_options_are_validated(client, scenario):
    for bad in ({"coarse": "yes"}, {"coarse_fraction": 0.01}, {"coarse_fraction": 1.0}):
        assert client.post("/runs", json=body(scenario, **bad)).status_code == 422
    ok = client.post("/runs", json=body(scenario, coarse=True, coarse_fraction=0.3))
    assert ok.status_code == 202 and ok.json()["params"]["anneal"]["coarse_fraction"] == 0.3
    client.post(f"/runs/{ok.json()['id']}/cancel")
