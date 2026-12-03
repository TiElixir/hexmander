"""Single-hex flips and the hybrid search (recom for the large moves, flips for the fine ones). No database except
where a test says so."""

from collections import deque

import numpy as np
import pytest

from hexmander.districting import metrics
from hexmander.optimize.anneal import Annealer, AnnealParams
from hexmander.optimize.base import Instance
from tests import test_optimize
from tests.test_optimize import W, H, assert_state_matches_fresh, run

def params(**over) -> AnnealParams:
    return test_optimize.params(**{"proposal": "hybrid", **over})


HOT = 5.0
COLD = 1e-12
HEX_STEPS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, -1), (-1, 1))  # axial coordinates: six neighbours, ring in order


def hex_instance(widths=(3, 3, 3, 3), gone=frozenset(), seed=0, share_noise=0.05) -> Instance:
    """A W x H patch of a hexagonal grid (the flip's contiguity test needs real hex adjacency: on a square grid no two
    neighbours of a cell touch). Cells in `gone` are left out, so cells next to them have fewer than six neighbours.
    The start is vertical strips of the given widths; NDA's share climbs from west to east."""
    cells = [(x, y) for y in range(H) for x in range(W) if (x, y) not in gone]
    index = {c: i for i, c in enumerate(cells)}
    neighbours = [[index[(x + dx, y + dy)] for dx, dy in HEX_STEPS if (x + dx, y + dy) in index] for x, y in cells]
    rng = np.random.default_rng(seed)
    share = np.array([0.35 + 0.3 * x / (W - 1) for x, _ in cells]) + rng.normal(0, share_noise, len(cells))
    population = np.ones(len(cells))
    edges = np.cumsum(widths)
    start = np.array([int(np.searchsorted(edges, x, side="right")) for x, _ in cells], dtype=np.int32)
    return Instance.build(neighbours, population, population * share, population * (1 - share), start)


def make_instance(widths=(3, 3, 3, 3), seed=0) -> Instance:
    return hex_instance(widths, seed=seed)


def holed_instance() -> Instance:
    """A hole in the middle of the second strip and three cells missing from the state border (a corner and an edge)."""
    return hex_instance(gone={(x, y) for x in (4, 5) for y in (4, 5, 6)} | {(11, 0), (11, 1), (0, 11)}, seed=5)


def components(inst: Instance, assignment: np.ndarray) -> list[int]:
    """Connected pieces of each district, by a breadth-first search over the stored neighbours (independent of the
    optimiser's code)."""
    seen = np.zeros(inst.n, dtype=bool)
    pieces = [0] * inst.seats
    for s in range(inst.n):
        if seen[s]:
            continue
        pieces[assignment[s]] += 1
        seen[s] = True
        queue = deque([s])
        while queue:
            u = queue.popleft()
            for v in inst.neighbours[u, : inst.degree[u]]:
                if not seen[v] and assignment[v] == assignment[u]:
                    seen[v] = True
                    queue.append(v)
    return pieces


def flip_only(inst: Instance, p: AnnealParams) -> Annealer:
    opt = Annealer()
    opt.init(inst, p)
    assert opt.flipper is not None and opt.locked
    return opt


# --- correctness of one flip --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tolerance", [0.2, 0.12])
def test_every_single_flip_keeps_every_district_in_one_piece_and_inside_the_tolerance(tolerance):
    inst = holed_instance()
    opt = flip_only(inst, params(tolerance=tolerance, steps=10, compactness_weight=0.0))
    assert opt.started_feasible
    accepted = 0
    for _ in range(600):
        accepted += opt.flipper.batch(1, HOT)
        assert components(inst, opt.state.assignment) == [1, 1, 1, 1]
        assert np.abs(opt.state.deviation()).max() <= tolerance + 1e-9
        assert (opt.state.count >= 1).all()
    assert accepted > 80  # the hot chain really moved, so the checks above mean something
    assert opt.counts["flip_accepted"] == accepted and opt.counts["flip_tries"] == 600
    assert_state_matches_fresh(opt)


def test_a_flip_never_takes_a_hex_that_is_a_district_s_only_link_nor_its_last_hex():
    # a 1-wide corridor: district 0 is a path of 6 cells, district 1 a block; no interior cell of the path may leave
    n_path = 6
    neighbours = [[1]] + [[i - 1, i + 1] for i in range(1, n_path - 1)] + [[n_path - 2, n_path]]
    block = [(n_path, [n_path - 1, n_path + 1, n_path + 2]), (n_path + 1, [n_path, n_path + 2]), (n_path + 2, [n_path, n_path + 1])]
    neighbours += [ns for _, ns in block]
    start = np.array([0] * n_path + [1] * 3, dtype=np.int32)
    population = np.ones(len(neighbours))
    inst = Instance.build(neighbours, population, population * 0.5, population * 0.5, start)
    p = params(tolerance=0.9, relaxed_tolerance=0.95, steps=10, compactness_weight=0.0)
    opt = flip_only(inst, p)
    for _ in range(400):
        opt.flipper.batch(1, HOT)
        assert components(inst, opt.state.assignment) == [1, 1]


@pytest.mark.parametrize("objective, kind, mm", [("favour_nda", "cut_edges", False), ("favour_india", "polsby_popper", False), ("fair", "cut_edges", False), ("fair", "polsby_popper", True)])
def test_a_flip_s_own_score_change_equals_the_change_in_the_optimiser_s_objective(objective, kind, mm):
    """Every accepted flip reports the score change it used. It must be the change of the optimiser's objective value,
    recomputed from scratch after the flip: this checks the incremental terms (seats, efficiency gap, mean-median,
    both compactness kinds) against the full ones, over hundreds of flips at a temperature that accepts bad ones."""
    inst = make_instance(seed=11)
    opt = flip_only(inst, params(objective=objective, compactness=kind, fair_mean_median=mm, steps=10, compactness_weight=0.3, k=0.05))
    opt.flipper.trace = trace = []
    kept = 0
    for _ in range(1500):
        before = opt.objective_value()
        got = opt.flipper.batch(1, 0.5)
        if got:
            kept += 1
            assert opt.objective_value() - before == pytest.approx(trace[-1], abs=1e-9), (kept, objective, kind)
    assert kept > 100 and len(trace) == kept
    assert min(trace) < 0 < max(trace)  # both uphill and downhill flips were checked
    assert_state_matches_fresh(opt)
    if opt.fair:
        assert np.allclose(opt.waste, metrics.soft_wasted_gap(opt.state.nda, opt.state.india, opt.k_now))
        assert np.allclose(opt.share, metrics.district_shares(opt.state.nda, opt.state.india))


def test_at_a_temperature_of_nearly_zero_a_flip_is_kept_only_if_the_score_does_not_fall():
    inst = make_instance(seed=11)
    opt = flip_only(inst, params(steps=10, compactness_weight=0.3, k=0.05))
    for _ in range(3000):
        before = opt.objective_value()
        if opt.flipper.batch(1, COLD):
            assert opt.objective_value() >= before - 1e-9


def test_the_flips_reach_a_better_score_than_the_start_at_low_temperature():
    inst = make_instance(seed=12)
    opt = flip_only(inst, params(steps=10, compactness_weight=0.05, k=0.05))
    start = opt.objective_value()
    for _ in range(40):
        opt.flipper.batch(300, 0.002)
    assert opt.objective_value() > start + 0.05


# --- inside the search ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("objective", ["favour_nda", "fair"])
def test_hybrid_steps_stay_contiguous_inside_the_tolerance_and_match_a_fresh_recomputation(objective):
    inst = holed_instance()
    opt = Annealer()
    opt.init(inst, params(objective=objective, steps=120, tolerance=0.2, flips_per_step=30, temp_start=2.0, temp_end=0.1, k=0.02, k_end=0.002))
    while not opt.done:
        opt.step()
        assert components(inst, opt.state.assignment) == [1, 1, 1, 1]
        assert np.abs(opt.state.deviation()).max() <= 0.2 + 1e-9
    assert opt.counts["flip_tries"] == 120 * 30 and opt.counts["flip_accepted"] > 100
    assert opt.counts["accepted"] > 5  # the recom moves still run
    assert_state_matches_fresh(opt)


def test_hybrid_is_deterministic_and_the_seed_matters():
    runs_ = [run(make_instance(seed=4), params(seed=s, steps=80, flips_per_step=40)) for s in (7, 7, 8)]
    assert runs_[0].state.assignment.tolist() == runs_[1].state.assignment.tolist()
    assert runs_[0].best_assignment.tolist() == runs_[1].best_assignment.tolist()
    assert runs_[0].counts == runs_[1].counts
    assert runs_[0].state.assignment.tolist() != runs_[2].state.assignment.tolist()


def test_flips_wait_for_a_feasible_plan_and_a_repaired_plan_is_the_same_with_or_without_them():
    inst = make_instance((2, 3, 3, 4), seed=1)  # populations 24, 36, 36, 48 around an ideal of 36: starts infeasible
    results = {}
    for proposal in ("hybrid", "pair_recom"):
        opt = Annealer()
        opt.init(inst, params(steps=400, proposal=proposal, flips_per_step=50, temp_start=0.5, temp_end=0.05))
        assert not opt.started_feasible
        tries_when_locked = None
        while not opt.done:
            opt.step()
            if tries_when_locked is None and opt.locked:
                tries_when_locked = opt.counts["flip_tries"]
                results[proposal] = (opt.feasible_step, opt.state.assignment.tolist() if opt.step_index == opt.feasible_step else None)
        assert tries_when_locked is not None
        if proposal == "hybrid":
            assert tries_when_locked <= 50  # at most the batch of the step that made it feasible: none before
            assert opt.counts["flip_tries"] > 50
        else:
            assert opt.counts["flip_tries"] == 0
    assert results["hybrid"][0] == results["pair_recom"][0]  # the repair itself is the same


def test_recom_alone_stays_selectable_and_does_no_flips():
    opt = run(make_instance(seed=3), params(proposal="pair_recom", steps=60))
    assert opt.flipper is None and opt.counts["flip_tries"] == 0 and opt.metrics()["flips_per_step"] == 0
    other = run(make_instance(seed=3), params(proposal="recom", steps=30))
    assert other.counts["flip_tries"] == 0


def test_the_reservation_objective_turns_the_flips_off_and_the_default_flips_per_step_follows_the_grid():
    inst = make_instance(seed=3)
    on = Annealer()
    on.init(inst, params(reserve_sc=0.25, reservation_objective=True))
    assert on.flipper is None
    auto = Annealer()
    auto.init(inst, params())
    assert auto.flips == max(1, inst.n // 25)
    assert Annealer().__class__ is Annealer
    for bad in ({"flips_per_step": -1}, {"k_end": 0.0}, {"flip_temperature": 0.0}):
        with pytest.raises(ValueError):
            params(**bad)


def test_k_end_moves_k_down_and_the_best_plan_is_compared_at_the_same_k():
    inst = make_instance(seed=2)
    opt = Annealer()
    opt.init(inst, params(steps=60, k=0.1, k_end=0.002, flips_per_step=20, temp_start=0.5, temp_end=0.02))
    ks = []
    while not opt.done:
        opt.step()
        ks.append(opt.k_now)
        fresh = float(metrics_seat_sum(opt, opt._best_votes)) + opt._best_extra
        assert opt._best_value == pytest.approx(fresh)
    assert ks[0] > ks[-1] and ks[-1] == pytest.approx(0.002, rel=0.05) and all(a >= b - 1e-12 for a, b in zip(ks, ks[1:]))


def test_k_end_with_fair_rescores_the_best_plan_at_the_current_k():
    opt = Annealer()
    opt.init(make_instance(seed=2), params(objective="fair", steps=60, k=0.1, k_end=0.002, flips_per_step=20, temp_start=0.5, temp_end=0.02))
    while not opt.done:
        opt.step()
        assert opt._best_value == pytest.approx(opt._smooth_part(opt._best_votes) + opt._best_extra)
    assert opt.k_now == pytest.approx(0.002, rel=0.05)


def metrics_seat_sum(opt: Annealer, votes) -> float:
    from hexmander.optimize import objectives as obj

    return obj.seat_values(votes[0], votes[1], opt.k_now, opt.sign).sum()


# --- on the real BR grid (database) -------------------------------------------------------------------------------------

SEED = 4_250_000_301  # test rows use seeds from 4e9 up and are removed afterwards


@pytest.mark.slow
def test_hybrid_beats_recom_alone_for_both_parties_on_bihar_res_6_over_the_same_steps(client, conn):
    from hexmander.districting import graph as graphs
    from hexmander.districting import seed as seeding
    from hexmander.geo import store as geo_store
    from hexmander.voters import store as voters_store

    resp = client.post("/scenarios", json={"state": "BR", "res": 6, "seed": SEED, "params": {}})
    assert resp.status_code in (200, 201), resp.text
    try:
        pop, nda, india = voters_store.load_vote_arrays(conn, resp.json()["id"])
        neighbours = geo_store.load_neighbours(conn, "BR", 6)
        start = seeding.initial_plan(graphs.build_graph(neighbours, pop), 30, 0.1, 3).assignment
        inst = Instance.build(neighbours, pop, nda, india, start, 30)
        seats = {}
        for objective in ("favour_nda", "favour_india"):
            for proposal in ("pair_recom", "hybrid"):
                opt = Annealer()
                opt.init(inst, AnnealParams(objective=objective, steps=600, seed=5, proposal=proposal))
                while not opt.done:
                    opt.step()
                m = opt.metrics()
                assert m["feasible"] and opt.best_assignment is not None
                assert components_of(inst, opt.best_assignment, 30) == [1] * 30
                seats[objective, proposal] = (m["best_seats"]["NDA"], m["best_objective_value"])
        assert seats["favour_nda", "hybrid"][1] > seats["favour_nda", "pair_recom"][1]
        assert seats["favour_india", "hybrid"][1] > seats["favour_india", "pair_recom"][1]
        assert seats["favour_nda", "hybrid"][0] > seats["favour_nda", "pair_recom"][0]
        assert seats["favour_india", "hybrid"][0] < seats["favour_india", "pair_recom"][0]
    finally:
        conn.execute("DELETE FROM scenarios WHERE seed >= 4000000000")


def components_of(inst: Instance, assignment: np.ndarray, seats: int) -> list[int]:
    out = components(inst, np.asarray(assignment))
    assert len(out) == seats
    return out
