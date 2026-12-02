"""The optimiser on small grids and hand-made cases. No database."""

import math
from dataclasses import replace

import numpy as np
import pytest

from hexmander.districting import graph as graphs
from hexmander.optimize import objectives as obj
from hexmander.optimize.anneal import Annealer, AnnealParams
from hexmander.optimize.base import Instance, PlanState
from hexmander.worker import pubsub

W, H = 12, 12


def grid_neighbours(w: int, h: int) -> list[list[int]]:
    out = []
    for y in range(h):
        for x in range(w):
            out.append([yy * w + xx for xx, yy in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)) if 0 <= xx < w and 0 <= yy < h])
    return out


def strips(widths: list[int], w: int = W, h: int = H) -> np.ndarray:
    cols = np.repeat(np.arange(len(widths)), widths)
    return np.tile(cols, h).astype(np.int32)


def make_instance(widths=(3, 3, 3, 3), pop=None, seed=0) -> Instance:
    rng = np.random.default_rng(seed)
    n = W * H
    population = np.ones(n) if pop is None else pop
    x = np.tile(np.arange(W), H)
    share = 0.35 + 0.3 * x / (W - 1) + rng.normal(0, 0.04, n)  # NDA share climbs from west to east
    return Instance.build(grid_neighbours(W, H), population, population * share, population * (1 - share), strips(list(widths)))


def params(**over) -> AnnealParams:
    # these tests are about the whole-district moves (the square grid here has no hex rings for flips); the hybrid
    # search is tested in test_flips.py
    base = dict(steps=200, seed=1, tolerance=0.1, temp_start=0.1, temp_end=0.01, compactness_weight=0.1, max_attempts=20, proposal="pair_recom")
    base.update(over)
    return AnnealParams(**base)


def run(inst: Instance, p: AnnealParams) -> Annealer:
    opt = Annealer()
    opt.init(inst, p)
    while not opt.done:
        opt.step()
    return opt


def pieces(assignment, seats) -> list[int]:
    edges = np.array([(i, j) for i, ns in enumerate(grid_neighbours(W, H)) for j in ns if i < j])
    return graphs.district_pieces(edges, np.asarray(assignment, dtype=np.int64), seats)


# --- objective maths --------------------------------------------------------------------------------------------


def test_sigmoid_known_values_and_extremes():
    assert obj.sigmoid(0.0) == pytest.approx(0.5)
    assert obj.sigmoid(2.0) == pytest.approx(1 / (1 + math.exp(-2)))
    assert obj.sigmoid(-2.0) == pytest.approx(1 - obj.sigmoid(2.0))
    assert obj.sigmoid(1000.0) == 1.0 and obj.sigmoid(-1000.0) == 0.0
    assert not np.isnan(obj.sigmoid(np.array([-1e9, 1e9]))).any()


def test_margin_and_seat_values_by_hand():
    nda, india = np.array([60.0, 40.0, 0.0]), np.array([40.0, 60.0, 0.0])
    assert obj.margin(nda, india).tolist() == pytest.approx([0.2, -0.2, 0.0])  # no votes: 0, not NaN
    k = 0.1
    assert obj.seat_values(nda, india, k, 1.0).tolist() == pytest.approx([obj.sigmoid(2), obj.sigmoid(-2), 0.5])
    flipped = obj.seat_values(nda, india, k, -1.0)  # favour_india is favour_nda with the sign flipped
    assert flipped.tolist() == pytest.approx([obj.sigmoid(-2), obj.sigmoid(2), 0.5])
    assert (obj.seat_values(nda, india, k, 1.0) + flipped).tolist() == pytest.approx([1.0, 1.0, 1.0])
    assert obj.seat_values(nda, india, k, 1.0).sum() == pytest.approx(0.8808 + 0.1192 + 0.5, abs=1e-4)


def test_a_smaller_k_sharpens_towards_a_hard_seat_count():
    nda, india = np.array([51.0, 49.0, 30.0]), np.array([49.0, 51.0, 70.0])
    hard = np.array([1.0, 0.0, 0.0])
    loose = obj.seat_values(nda, india, 0.5, 1.0)
    sharp = obj.seat_values(nda, india, 0.005, 1.0)
    assert np.abs(sharp - hard).max() < np.abs(loose - hard).max()
    assert sharp.sum() == pytest.approx(1.0, abs=0.02)


def test_compactness_penalties_are_zero_at_the_reference_and_grow_with_ragged_plans():
    cut = obj.Compactness("cut_edges", 0.5, 4, 10.0)
    assert cut.penalty(10, 0.5) == pytest.approx(0.0)
    assert cut.penalty(12, 0.5) == pytest.approx(0.5 * 4 * 0.2)
    assert cut.penalty(8, 0.5) < 0
    pp = obj.Compactness("polsby_popper", 0.5, 4, 0.5)
    assert pp.penalty(7, 0.5) == pytest.approx(0.0)
    assert pp.penalty(7, 0.4) == pytest.approx(0.5 * 4 * 0.2)
    with pytest.raises(ValueError):
        obj.Compactness("round", 1, 4, 1)


def test_polsby_popper_of_hexagons_by_hand():
    one = obj.polsby_popper(np.array([1]), obj.perimeter_sides(np.array([1]), np.array([6]), np.array([6])))
    assert one[0] == pytest.approx(math.pi * math.sqrt(3) / 6)  # 0.9069, a regular hexagon
    # a flower of seven hexagons: 18 boundary sides
    flower = obj.polsby_popper(np.array([7]), np.array([18.0]))
    assert flower[0] == pytest.approx(6 * math.pi * math.sqrt(3) * 7 / 18**2)
    # a state-edge hex has fewer neighbours, and those missing sides are boundary: degree 4, 4 cut = 6*1-4+4
    assert obj.perimeter_sides(np.array([1]), np.array([4]), np.array([4]))[0] == 6


def test_temperature_schedules_hit_their_endpoints():
    for schedule in ("geometric", "linear"):
        assert obj.temperature(0, 100, 0.5, 0.01, schedule) == pytest.approx(0.5)
        assert obj.temperature(99, 100, 0.5, 0.01, schedule) == pytest.approx(0.01)
    assert obj.temperature(50, 101, 1.0, 0.01, "geometric") == pytest.approx(0.1)
    assert obj.temperature(50, 101, 1.0, 0.0, "linear") == pytest.approx(0.5)
    assert obj.temperature(0, 1, 0.5, 0.01, "linear") == pytest.approx(0.01)
    with pytest.raises(ValueError):
        obj.temperature(0, 10, 1, 1, "cubic")


def test_excess_is_zero_inside_the_tolerance():
    assert obj.excess(np.array([-0.2, -0.1, 0.0, 0.05, 0.3]), 0.1).tolist() == pytest.approx([0.1, 0.0, 0.0, 0.0, 0.2])


# --- bookkeeping ------------------------------------------------------------------------------------------------


def assert_state_matches_fresh(opt: Annealer) -> None:
    fresh = PlanState(opt.inst, opt.state.assignment)
    for name in ("pop", "nda", "india", "count", "degree_sum", "between", "rowsum"):
        assert np.allclose(getattr(opt.state, name), getattr(fresh, name)), name
    assert opt.state.cut_edges == fresh.cut_edges
    derived = Annealer()
    derived.init(Instance(**{**opt.inst.__dict__, "initial": opt.state.assignment.copy()}), replace(opt.p, k=opt.k_now, k_end=None))
    assert np.allclose(opt.seat_val, derived.seat_val)
    assert np.allclose(opt.exc, derived.exc)
    assert np.allclose(opt.pp, derived.pp)
    assert np.allclose(opt.dev, derived.dev)


@pytest.mark.parametrize("proposal", ["pair_recom", "recom"])
@pytest.mark.parametrize("kind", ["cut_edges", "polsby_popper"])
def test_incremental_bookkeeping_equals_a_full_recomputation_after_many_steps(proposal, kind):
    opt = Annealer()
    opt.init(make_instance(seed=2), params(steps=250, proposal=proposal, compactness=kind, temp_start=5.0, temp_end=5.0))
    for i in range(250):
        opt.step()
        if i % 25 == 24:
            assert_state_matches_fresh(opt)
    assert opt.counts["accepted"] > 50  # the check means something only if the plan actually moved
    assert_state_matches_fresh(opt)
    assert opt.state.cut_edges == (opt.state.between.sum() // 2)


def test_every_accepted_step_is_contiguous_and_within_tolerance_when_the_start_is_feasible():
    inst = make_instance(seed=3)
    opt = Annealer()
    opt.init(inst, params(steps=300, temp_start=1.0, temp_end=0.05))
    assert opt.started_feasible
    accepted = 0
    while not opt.done:
        state = opt.step()
        if state.accepted:
            accepted += 1
            assert pieces(state.assignment, 4) == [1, 1, 1, 1]
            assert np.abs(opt.state.deviation()).max() <= 0.1 + 1e-9
    assert accepted > 30


def test_the_same_seed_gives_the_same_final_assignment_and_another_seed_does_not():
    runs_ = [run(make_instance(seed=4), params(seed=seed_, steps=150)) for seed_ in (7, 7, 8)]
    assert runs_[0].best_assignment.tolist() == runs_[1].best_assignment.tolist()
    assert runs_[0].state.assignment.tolist() == runs_[1].state.assignment.tolist()
    assert runs_[0].counts == runs_[1].counts
    assert runs_[0].state.assignment.tolist() != runs_[2].state.assignment.tolist()


def test_both_objectives_move_the_score_their_own_way():
    inst = make_instance(seed=5)
    nda = run(inst, params(objective="favour_nda", steps=300))
    india = run(inst, params(objective="favour_india", steps=300))
    def nda_score(o):
        return obj.seat_values(o.state.nda, o.state.india, 0.05, 1.0).sum()

    start = Annealer()
    start.init(inst, params())
    assert nda_score(nda) > nda_score(start) > nda_score(india)
    assert nda.metrics()["seats"]["NDA"] >= india.metrics()["seats"]["NDA"]


def test_a_run_ending_early_best_plan_is_never_worse_than_the_start():
    opt = run(make_instance(seed=6), params(steps=100, temp_start=3.0, temp_end=3.0))  # hot: current drifts away
    start = Annealer()
    start.init(make_instance(seed=6), params())
    assert opt._best_value >= start.objective_value() - 1e-9


# --- infeasible starts ------------------------------------------------------------------------------------------


def test_an_infeasible_start_ends_feasible_with_hard_constraints_after_the_ramp():
    inst = make_instance(widths=(1, 2, 4, 5), seed=7)  # districts of 12, 24, 48, 60 hexes: -67% to +67%
    opt = Annealer()
    opt.init(inst, params(steps=600, ramp_fraction=0.4, temp_start=0.05, temp_end=0.005, repair=False))
    assert not opt.started_feasible and opt.ramp_steps == 240
    previous = opt.exc.copy()
    became_feasible_at = None
    while not opt.done:
        state = opt.step()
        if state.accepted:
            assert pieces(state.assignment, 4) == [1, 1, 1, 1]  # contiguity is never relaxed
            if opt.strict:
                assert (opt.exc[previous > 0] <= previous[previous > 0] + 1e-12).all()  # an outside district never worsens
                assert opt.exc.sum() <= previous.sum() + 1e-12  # and the total excess never rises
        if became_feasible_at is None and opt._feasible():
            became_feasible_at = opt.step_index
        previous = opt.exc.copy()
    m = opt.metrics()
    assert m["feasible"] and m["out_of_tolerance"] == [] and m["best_feasible"]
    assert became_feasible_at is not None
    dev = opt.state.deviation()
    assert np.abs(dev).max() <= 0.1 + 1e-9
    assert opt.locked  # once feasible it stays strict, whatever the ramp says
    assert_state_matches_fresh(opt)


def test_seats_count_for_nothing_at_first_when_the_start_is_infeasible_and_fully_when_it_is_not():
    bad = Annealer()
    bad.init(make_instance(widths=(1, 2, 4, 5), seed=7), params(steps=100, ramp_fraction=0.5, repair=False))
    assert bad.seat_scale == 0.0
    for _ in range(25):
        bad.step()
    assert 0.0 < bad.seat_scale < 1.0 or bad.strict
    good = Annealer()
    good.init(make_instance(), params(steps=100))
    assert good.started_feasible and good.seat_scale == 1.0


def test_once_feasible_during_the_ramp_the_plan_stays_feasible():
    inst = make_instance(widths=(2, 4, 3, 3), seed=8)
    opt = Annealer()
    opt.init(inst, params(steps=500, ramp_fraction=1.0, repair=False))
    seen_feasible = False
    while not opt.done:
        opt.step()
        if seen_feasible:
            assert opt._feasible()
        seen_feasible = seen_feasible or opt._feasible()
    assert seen_feasible


def test_a_plan_that_cannot_be_made_feasible_is_reported_as_infeasible_with_the_failing_districts():
    pop = np.ones(W * H)
    pop[5] = 80.0  # one hex holds more than a whole district's allowance (ideal 56): no plan can meet 10%
    inst = make_instance(pop=pop, seed=9)
    opt = run(inst, params(steps=300))
    m = opt.metrics()
    assert not m["best_feasible"] and not m["feasible"]
    assert m["out_of_tolerance"], "the failing districts are listed"
    assert m["excess"] > 0
    assert m["phase"] == "strict"


def test_a_feasible_start_never_leaves_feasibility_even_with_a_hot_schedule():
    opt = Annealer()
    opt.init(make_instance(seed=10), params(steps=200, temp_start=50.0, temp_end=50.0))
    while not opt.done:
        opt.step()
        assert opt._feasible()


def test_params_are_validated():
    for bad in (dict(steps=0), dict(tolerance=0.0), dict(objective="neutral"), dict(relaxed_tolerance=0.05), dict(schedule="cubic"), dict(ramp_fraction=2)):
        with pytest.raises(ValueError):
            params(**bad)
    with pytest.raises(ValueError):
        Instance.build(grid_neighbours(2, 2), np.ones(4), np.ones(4), np.ones(4), np.array([0, 0, 0, 0]), 2)


# --- kept area --------------------------------------------------------------------------------------------------


def test_kept_area_is_the_share_of_the_starting_hexes_a_district_still_holds():
    inst = make_instance(seed=11)
    opt = Annealer()
    opt.init(inst, params())
    assert opt.kept_area().tolist() == [1.0, 1.0, 1.0, 1.0]
    moved = opt.initial_assignment.copy()
    moved[(np.arange(W * H) % W == 2)] = 1  # district 0 gives its east column (a third of its hexes) to district 1
    moved[(np.arange(W * H) % W == 3) & (np.arange(W * H) < 6 * W)] = 0  # district 1 gives up half a column to district 0
    kept = opt.kept_area(moved)
    assert kept[0] == pytest.approx(2 / 3)
    assert kept[1] == pytest.approx(1 - 6 / 36)
    assert kept[2] == kept[3] == 1.0
    # district 0 holds hexes it did not start with, and that does not count as kept
    assert kept[0] < 1 and (moved == 0).sum() == 2 * 12 + 6


def test_kept_area_in_a_run_matches_a_recomputation():
    opt = run(make_instance(seed=12), params(steps=200, temp_start=2.0, temp_end=2.0))
    again = np.array([((opt.state.assignment == d) & (opt.initial_assignment == d)).sum() / (opt.initial_assignment == d).sum() for d in range(4)])
    assert opt.kept_area().tolist() == pytest.approx(again.tolist())
    assert 0.0 < opt.metrics()["mean_kept_area"] < 1.0


# --- the wire format --------------------------------------------------------------------------------------------


def test_a_frame_round_trips_and_the_body_is_aligned():
    assignment = np.array([0, 3, 65535, 2, 1], dtype=np.uint16)
    header = {"kind": "snapshot", "step": 12, "seats": {"NDA": 3}, "text": "kept 0.5"}
    data = pubsub.encode_frame(header, assignment)
    length = int.from_bytes(data[:4], "little")
    assert length % 4 == 0 and (4 + length) % 4 == 0
    assert len(data) == 4 + length + 2 * len(assignment)
    back, body = pubsub.decode_frame(data)
    assert back == header and body.tolist() == assignment.tolist()
    assert pubsub.decode_frame(pubsub.encode_frame({"kind": "final"}, None))[1].size == 0
    with pytest.raises(ValueError):
        pubsub.decode_frame(data[:-1])
    with pytest.raises(ValueError):
        pubsub.encode_frame({"x": float("nan")}, None)
