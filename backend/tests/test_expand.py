"""Adding seats before the search: the expansion itself and the optimiser on an expanded plan. No database."""

import numpy as np
import pytest

from hexmander.optimize.anneal import Annealer
from hexmander.optimize.base import Instance
from hexmander.optimize.expand import ExpansionError, add_seats
from tests.test_optimize import H, W, grid_neighbours, params, pieces, run, strips

NEIGHBOURS = grid_neighbours(W, H)


def votes(seed=0):
    rng = np.random.default_rng(seed)
    pop = rng.integers(50, 150, W * H).astype(float)
    share = 0.35 + 0.3 * np.tile(np.arange(W), H) / (W - 1)
    return pop, pop * share, pop * (1 - share)


def test_the_new_districts_get_the_next_ids_and_record_their_parents():
    pop, _, _ = votes()
    start = strips([4, 4, 4])
    out = add_seats(NEIGHBOURS, pop, start, 3, seed=1)
    assert sorted(set(out.assignment.tolist())) == list(range(6))
    assert len(out.parents) == 3 and all(0 <= p < 3 + i for i, p in enumerate(out.parents))
    # every hex of a new district came from its parent (or from a district that was itself split)
    for i, parent in enumerate(out.parents):
        new = out.assignment == 3 + i
        assert new.any()
        assert (start[new] == (parent if parent < 3 else out.parents[parent - 3])).all()


def test_the_larger_part_keeps_the_parents_id_and_every_district_is_contiguous_and_non_empty():
    pop, _, _ = votes(2)
    start = strips([3, 3, 3, 3])
    out = add_seats(NEIGHBOURS, pop, start, 4, seed=3)
    P = np.bincount(out.assignment, pop)
    assert (np.bincount(out.assignment) > 0).all()
    assert pieces(out.assignment, 8) == [1] * 8
    for i, parent in enumerate(out.parents):
        assert P[parent] >= P[4 + i] - 1e-9 or parent >= 4  # a first split's child is never the larger half


def test_the_most_populous_district_is_split_first():
    pop = np.ones(W * H)
    start = strips([2, 2, 8])  # the last district holds two thirds
    out = add_seats(NEIGHBOURS, pop, start, 1, seed=0)
    assert out.parents == [2]


def test_the_same_seed_gives_the_same_expansion():
    pop, _, _ = votes()
    start = strips([4, 4, 4])
    a, b = add_seats(NEIGHBOURS, pop, start, 5, seed=9), add_seats(NEIGHBOURS, pop, start, 5, seed=9)
    assert (a.assignment == b.assignment).all() and a.parents == b.parents


def test_zero_new_seats_returns_the_plan_unchanged():
    pop, _, _ = votes()
    start = strips([4, 4, 4])
    out = add_seats(NEIGHBOURS, pop, start, 0, seed=1)
    assert (out.assignment == start).all() and out.parents == []


def test_a_plan_that_cannot_be_split_further_fails_readably():
    start = np.arange(4, dtype=np.int32)  # four one-hex districts
    with pytest.raises(ExpansionError, match="could not add seat 1 of 1"):
        add_seats([[1], [0, 2], [1, 3], [2]], np.ones(4), start, 1, seed=0)


def expanded(new_seats, seed=1, steps=400, **over):
    pop, nda, india = votes()
    start = strips([4, 4, 4])
    out = add_seats(NEIGHBOURS, pop, start, new_seats, seed)
    inst = Instance.build(NEIGHBOURS, pop, nda, india, out.assignment, 3 + new_seats, reference=start, parents=out.parents)
    return run(inst, params(steps=steps, tolerance=0.1, **over)), inst, start


def test_the_ideal_is_the_total_over_the_new_seat_count_and_the_start_counts_as_infeasible():
    opt = Annealer()
    pop, nda, india = votes()
    start = strips([2, 3, 7])
    out = add_seats(NEIGHBOURS, pop, start, 3, seed=1)
    opt.init(Instance.build(NEIGHBOURS, pop, nda, india, out.assignment, 6, reference=start, parents=out.parents), params())
    assert opt.ideal == pytest.approx(pop.sum() / 6)
    assert not opt.started_feasible and opt.base_seats == 3 and opt.new_seats == 3 and opt.parents == out.parents
    # the starting seat count is the real plan's three districts, not the six of the expanded plan
    assert sum(opt.initial_seats.values()) == 3


def test_kept_area_is_null_for_new_districts_and_measured_against_the_untouched_start():
    opt, inst, start = expanded(2, steps=1)  # the start is three equal strips
    kept = opt.kept_area()
    assert np.isnan(kept[3:]).all() and not np.isnan(kept[:3]).any()
    # at step 0 an original district holds what the split left it: its share of its own starting hexes
    for d in range(3):
        assert kept[d] == pytest.approx(((opt.state.assignment == d) & (start == d)).sum() / (start == d).sum())
    metrics = opt.metrics()
    assert metrics["kept_area"][3:] == [None, None]
    assert 0 < metrics["mean_kept_area"] <= 1


def test_the_search_reaches_the_tolerance_on_the_expanded_plan_and_keeps_every_district_in_one_piece():
    opt, inst, _ = expanded(3, steps=600, ramp_fraction=0.4)
    m = opt.metrics()
    assert m["best_feasible"] and m["feasible"]
    assert np.abs(opt.state.deviation()).max() <= 0.1 + 1e-9
    assert pieces(opt.best_assignment, 6) == [1] * 6


def test_a_run_that_starts_feasible_after_expansion_never_leaves_feasibility():
    pop, nda, india = np.ones(W * H), np.ones(W * H) * 0.6, np.ones(W * H) * 0.4
    start = strips([4, 4, 4])
    out = add_seats(NEIGHBOURS, pop, start, 3, seed=0)  # 48 hexes into six districts of 24: feasible at once
    inst = Instance.build(NEIGHBOURS, pop, nda, india, out.assignment, 6, reference=start, parents=out.parents)
    opt = Annealer()
    opt.init(inst, params(steps=200, temp_start=0.5))
    assert opt.started_feasible
    while not opt.done:
        state = opt.step()
        assert opt._feasible()
        assert pieces(state.assignment, 6) == [1] * 6


def test_without_added_seats_a_reference_changes_nothing():
    pop, nda, india = votes()
    start = strips([4, 4, 4])
    plain = run(Instance.build(NEIGHBOURS, pop, nda, india, start, 3), params())
    with_ref = run(Instance.build(NEIGHBOURS, pop, nda, india, start, 3, reference=start), params())
    assert (plain.best_assignment == with_ref.best_assignment).all()
    assert plain.metrics()["kept_area"] == with_ref.metrics()["kept_area"]
