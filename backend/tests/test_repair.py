"""Repair of a start outside the population tolerance: population is carried along a tree of the districts. No database."""

import numpy as np
import pytest

from hexmander.optimize.anneal import Annealer
from hexmander.optimize.base import Instance
from hexmander.worker import pubsub
from tests.test_optimize import H, W, grid_neighbours, make_instance, params, pieces, run, strips

NEIGHBOURS = grid_neighbours(W, H)


def until_feasible(inst: Instance, p, limit=2000):
    opt = Annealer()
    opt.init(inst, p)
    steps = 0
    while not opt.locked and steps < limit:
        opt.step()
        steps += 1
        assert pieces(opt.state.assignment, inst.seats) == [1] * inst.seats  # contiguity holds after every move
    return opt, steps


@pytest.mark.parametrize("widths", [(1, 1, 2, 3, 5), (9, 1, 1, 1), (1, 1, 1, 9), (6, 1, 1, 1, 1, 1, 1)])
def test_a_plan_far_outside_the_tolerance_becomes_feasible_within_a_few_sweeps(widths):
    inst = make_instance(widths)
    opt, steps = until_feasible(inst, params(steps=500))
    S = len(widths)
    assert not opt.started_feasible and opt.locked
    assert steps <= 6 * S, (steps, widths)
    assert opt.metrics()["repair"]["feasible_step"] == steps
    assert opt.counts["repair_moves"] > 0
    assert len(np.unique(opt.state.assignment)) == S
    assert float(np.abs(opt.dev).max()) <= 0.1 + 1e-9


def test_a_deficit_larger_than_a_leaf_and_its_parent_together_is_passed_down_the_tree():
    # the middle district holds almost everything, both ends are almost empty: neither end can be filled from its neighbour alone
    inst = make_instance((1, 10, 1))
    opt, steps = until_feasible(inst, params(steps=500))
    assert opt.locked and steps <= 12
    assert float(np.abs(opt.dev).max()) <= 0.1 + 1e-9


def test_the_repaired_plan_does_not_depend_on_the_objective():
    inst = make_instance((1, 2, 3, 6))
    a, _ = until_feasible(inst, params(objective="favour_nda", steps=500))
    b, _ = until_feasible(inst, params(objective="favour_india", steps=500))
    assert (a.state.assignment == b.state.assignment).all()


def test_repair_is_deterministic_and_a_feasible_start_makes_no_repair_moves():
    inst = make_instance((1, 2, 3, 6))
    a, _ = until_feasible(inst, params(steps=500))
    b, _ = until_feasible(inst, params(steps=500))
    assert (a.state.assignment == b.state.assignment).all()
    ok = run(make_instance((3, 3, 3, 3)), params(steps=30))
    assert ok.started_feasible and ok.counts["repair_moves"] == 0 and ok.metrics()["repair"]["feasible_step"] == 0


def test_the_search_after_a_repair_never_leaves_feasibility_and_keeps_every_district_in_one_piece():
    inst = make_instance((1, 2, 3, 6))
    opt = run(inst, params(steps=300))
    assert opt.metrics()["feasible"] and opt.metrics()["best_feasible"]
    assert pieces(opt.state.assignment, 4) == [1] * 4
    assert pieces(opt.best_assignment, 4) == [1] * 4


def test_without_repair_the_ramp_still_gets_there_on_an_easy_case():
    inst = make_instance((2, 3, 3, 4))
    opt = run(inst, params(steps=600, repair=False))
    assert opt.counts["repair_moves"] == 0 and opt.metrics()["feasible"]


def test_the_original_hexes_are_kept_where_the_tree_does_not_need_them():
    inst = make_instance((2, 3, 3, 4))
    opt, _ = until_feasible(inst, params(steps=500))
    kept = opt.kept_area()
    assert np.nanmean(kept) > 0.6  # only the surplus moved


def test_votes_block_decides_a_near_tie_from_the_unrounded_sums():
    nda, india = np.array([10.001, 5.0, 7.0]), np.array([10.0, 5.001, 7.0])
    block = pubsub.votes_block(nda, india)
    assert block["nda"][:2] == [10.0, 5.0] and block["india"][:2] == [10.0, 5.0]  # rounded values would tie
    assert block["winner"] == ["NDA", "INDIA", "tie"]
    assert block["margin"][0] > 0 > block["margin"][1] and block["margin"][2] == 0


def test_a_repair_that_makes_no_progress_hands_over_to_the_ramp_and_the_run_still_ends_feasible(monkeypatch):
    from hexmander.optimize.repair import Repair

    monkeypatch.setattr(Repair, "next_move", lambda self, state: None)
    inst = make_instance((1, 2, 4, 5), seed=7)
    opt = Annealer()
    opt.init(inst, params(steps=600, ramp_fraction=0.4))
    assert opt.repair is not None and opt.ramp_steps == 0  # strict from the first step while repair is expected to work
    while not opt.done:
        opt.step()
    assert opt.repair is None and opt.counts["repair_moves"] == 0
    assert opt.metrics()["feasible"]


def test_when_the_repair_gives_up_the_plan_at_feasibility_is_still_the_same_for_every_objective(monkeypatch):
    from hexmander.optimize.repair import Repair

    monkeypatch.setattr(Repair, "next_move", lambda self, state: None)
    inst = make_instance((1, 2, 4, 5), seed=7)
    plans = {}
    for objective in ("favour_nda", "favour_india", "fair"):
        opt = Annealer()
        opt.init(inst, params(objective=objective, steps=900, ramp_fraction=0.4))
        while not opt.locked and not opt.done:
            opt.step()
        assert opt.locked and opt.repair is None and opt.gave_up_repair
        plans[objective] = (opt.step_index, opt.state.assignment.tolist())
    assert plans["favour_nda"] == plans["favour_india"] == plans["fair"]
