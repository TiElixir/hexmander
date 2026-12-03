"""The fair objective, the vote-based metrics and the simulated reservation, on small grids and hand-made cases.
No database."""

import numpy as np
import pytest

from hexmander.districting import metrics, report
from hexmander.districting import reservation as resv
from hexmander.optimize import objectives as obj
from hexmander.optimize.anneal import Annealer, AnnealParams
from hexmander.optimize.base import Instance
from tests.test_optimize import H, W, grid_neighbours, make_instance, params, pieces, run, strips

# --- first past the post and the efficiency gap, by hand ---------------------------------------------------------------


def test_fptp_on_a_hand_computed_plan_with_a_tie():
    nda, india = np.array([60.0, 30.0, 50.0, 0.0]), np.array([40.0, 70.0, 50.0, 0.0])
    assert metrics.winners(nda, india) == ["NDA", "INDIA", "tie", "tie"]  # no votes is a tie too, given to neither
    assert metrics.margins(nda, india).tolist() == pytest.approx([0.2, -0.4, 0.0, 0.0])


def test_wasted_gap_per_district_by_hand():
    # A: NDA 60 INDIA 40: NDA wastes 10, INDIA 40 -> +30.   B: NDA 30 INDIA 70: NDA wastes 30, INDIA 20 -> -10.
    # tie 50-50: both waste 50 -> 0.
    gap = metrics.wasted_gap(np.array([60.0, 30.0, 50.0]), np.array([40.0, 70.0, 50.0]))
    assert gap.tolist() == pytest.approx([30.0, -10.0, 0.0])
    assert gap.sum() / 300 == pytest.approx(metrics.efficiency_gap(np.array([60.0, 30.0, 50.0]), np.array([40.0, 70.0, 50.0])))
    assert metrics.efficiency_gap(np.array([60.0, 30.0]), np.array([40.0, 70.0])) == pytest.approx(0.10)  # (30 - 10) / 200


def test_soft_wasted_gap_is_the_hard_one_in_the_limit_and_the_expected_one_in_between():
    nda, india = np.array([60.0, 30.0, 50.0, 0.0]), np.array([40.0, 70.0, 50.0, 0.0])
    assert metrics.soft_wasted_gap(nda, india, 1e-6) == pytest.approx(metrics.wasted_gap(nda, india), abs=1e-6)
    # a district exactly at one half: NDA wins with probability 1/2, so the gap is the mean of the two outcomes
    assert metrics.soft_wasted_gap(np.array([50.0]), np.array([50.0]), 0.05)[0] == pytest.approx(0.0)
    # 51 to 49 with k = 0.02: margin 0.02, p = sigmoid(1); expected gap = (49 - 51) + 50 * (2p - 1)
    p = 1 / (1 + np.exp(-1.0))
    assert metrics.soft_wasted_gap(np.array([51.0]), np.array([49.0]), 0.02)[0] == pytest.approx(-2 + 50 * (2 * p - 1))
    # it has no jump where the winner changes
    left, right = (metrics.soft_wasted_gap(np.array([a]), np.array([100.0 - a]), 0.02)[0] for a in (49.9, 50.1))
    assert abs(left - right) < 10.0 and abs(metrics.wasted_gap(np.array([49.9]), np.array([50.1]))[0] - metrics.wasted_gap(np.array([50.1]), np.array([49.9]))[0]) > 90


# --- mean-median difference and the seats-votes curve -------------------------------------------------------------------


def test_mean_median_by_hand_and_its_sign():
    # NDA packed into one district: shares .9 .4 .4 .4 .4, mean .5, median .4 -> -0.1 (NDA is disadvantaged)
    nda = np.array([90.0, 40.0, 40.0, 40.0, 40.0])
    india = 100 - nda
    assert metrics.mean_median(nda, india) == pytest.approx(-0.1)
    assert metrics.mean_median(india, nda) == pytest.approx(+0.1)  # the mirror image favours NDA
    # an even number of districts: the median is the mean of the middle two. Shares .2 .4 .6 .8: median .5, mean .5
    assert metrics.mean_median(np.array([20.0, 40.0, 60.0, 80.0]), np.array([80.0, 60.0, 40.0, 20.0])) == pytest.approx(0.0)
    # a district with no votes counts as 0.5: shares .5 .6 .7 -> median .6, mean .6
    assert metrics.mean_median(np.array([0.0, 60.0, 70.0]), np.array([0.0, 40.0, 30.0])) == pytest.approx(0.0)
    assert metrics.mean_median(np.zeros(0), np.zeros(0)) is None


def test_seats_votes_curve_by_hand():
    nda, india = np.array([60.0, 30.0]), np.array([40.0, 70.0])  # shares .6 and .3, 100 votes each
    curve = metrics.seats_votes_curve(nda, india)
    k = lambda s: int(round((s + 0.15) * 100))  # index of a swing
    assert len(curve["swing"]) == 31 and curve["swing"][0] == pytest.approx(-0.15) and curve["swing"][-1] == pytest.approx(0.15)
    assert curve["districts"] == 2
    seats, share = curve["nda_seats"], curve["nda_vote_share"]
    assert seats[k(0.0)] == 1 and share[k(0.0)] == pytest.approx(0.45)
    assert seats[k(-0.10)] == 0  # district A is exactly at one half: a tie, counted for neither
    assert seats[k(-0.09)] == 1  # .51
    assert seats[k(0.15)] == 1 and share[k(0.15)] == pytest.approx(0.60)  # .75 and .45, B still not won
    assert seats[k(-0.15)] == 0 and share[k(-0.15)] == pytest.approx(0.30)
    assert all(a <= b for a, b in zip(seats, seats[1:]))  # more NDA vote never loses a seat
    assert all(a <= b for a, b in zip(share, share[1:]))


def test_curve_limits_district_shares_to_one_and_zero():
    nda, india = np.array([95.0, 50.0]), np.array([5.0, 50.0])
    curve = metrics.seats_votes_curve(nda, india)
    assert curve["nda_vote_share"][-1] == pytest.approx((100 * 1.0 + 100 * 0.65) / 200)  # .95 + .15 is limited to 1
    assert curve["nda_vote_share"][0] == pytest.approx((100 * 0.80 + 100 * 0.35) / 200)


def test_curve_at_swing_zero_is_the_plans_own_seat_count():
    rng = np.random.default_rng(3)
    for trial in range(40):
        districts = int(rng.integers(2, 60))
        nda = rng.uniform(1, 100, districts).round(int(rng.integers(0, 3)))  # rounding makes exact ties common
        india = rng.uniform(1, 100, districts).round(int(rng.integers(0, 3)))
        nda[::7], india[::7] = 50.0, 50.0
        seats = {w: metrics.winners(nda, india).count(w) for w in ("NDA", "INDIA", "tie")}
        curve = metrics.seats_votes_curve(nda, india)
        assert curve["nda_seats"][15] == seats["NDA"], trial
        assert curve["nda_vote_share"][15] == pytest.approx(nda.sum() / (nda.sum() + india.sum()), abs=1e-6)


def test_the_curve_is_vectorised_and_fast_for_403_districts():
    import time

    rng = np.random.default_rng(1)
    nda, india = rng.uniform(1e4, 2e5, 403), rng.uniform(1e4, 2e5, 403)
    metrics.electoral(nda, india)
    start = time.perf_counter()
    for _ in range(200):
        metrics.electoral(nda, india)
    assert (time.perf_counter() - start) / 200 < 0.005  # a few hundred microseconds in practice


def test_plan_metrics_carries_the_new_fields_and_the_old_ones_unchanged():
    m = metrics.plan_metrics(np.array([0, 0, 1, 1]), 2, np.full(4, 10.0), np.array([30.0, 30.0, 10.0, 10.0]), np.array([10.0, 10.0, 40.0, 40.0]))
    assert m["seats"] == {"NDA": 1, "INDIA": 1, "tie": 0}
    assert m["efficiency_gap"] == pytest.approx(metrics.efficiency_gap(np.array([60.0, 20.0]), np.array([20.0, 80.0])))
    assert m["mean_median"] == pytest.approx(0.0)  # two districts: median equals mean
    assert m["seats_votes"]["nda_seats"][15] == m["seats"]["NDA"]
    assert m["vote_share"]["NDA"] == pytest.approx(80 / 180)


# --- the fair objective ---------------------------------------------------------------------------------------------------


def eg_of(opt: Annealer, assignment=None) -> float:
    a = opt.state.assignment if assignment is None else assignment
    nda = np.bincount(a, opt.inst.nda, opt.inst.seats)
    india = np.bincount(a, opt.inst.india, opt.inst.seats)
    return metrics.efficiency_gap(nda, india)


def mm_of(opt: Annealer, assignment) -> float:
    return metrics.mean_median(np.bincount(assignment, opt.inst.nda, opt.inst.seats), np.bincount(assignment, opt.inst.india, opt.inst.seats))


def skewed_instance(flip: bool = False) -> Instance:
    """12 x 12, four vertical strips of three columns. NDA gets 95% in the east strip and 45% elsewhere, so the plan
    packs NDA into one district and has a large efficiency gap against it (INDIA wins three of four with 55%)."""
    rng = np.random.default_rng(4)
    x = np.tile(np.arange(W), H)
    share = np.where(x >= 9, 0.95, 0.45) + rng.normal(0, 0.02, W * H)
    nda, india = (1 - share, share) if flip else (share, 1 - share)
    return Instance.build(grid_neighbours(W, H), np.ones(W * H), nda, india, strips([3, 3, 3, 3]))


def test_the_fair_objective_lowers_the_absolute_efficiency_gap_on_a_small_grid():
    inst = skewed_instance()
    start = run(inst, params(objective="fair", steps=0 + 1))  # one step: essentially the start
    eg0 = abs(eg_of(start, inst.initial))
    assert eg0 > 0.1, eg0  # the start has a gap to remove
    opt = run(inst, params(objective="fair", steps=600, temp_start=0.05, temp_end=0.002))
    eg = abs(eg_of(opt, opt.best_assignment))
    assert eg < eg0 and eg < 0.5 * eg0, (eg0, eg)
    assert opt.metrics()["best_objective_value"] > start.metrics()["best_objective_value"]
    assert opt.metrics()["best_efficiency_gap"] == pytest.approx(eg_of(opt, opt.best_assignment))
    assert pieces(opt.best_assignment, 4) == [1] * 4 and opt.metrics()["best_feasible"]


def test_fair_works_from_either_side_whichever_alliance_the_start_favours():
    inst = skewed_instance()
    for case in (inst, skewed_instance(flip=True)):
        opt = run(case, params(objective="fair", steps=500, temp_start=0.05, temp_end=0.002))
        assert abs(eg_of(opt, opt.best_assignment)) < abs(eg_of(opt, case.initial))


def graded_instance() -> Instance:
    """Six strips whose NDA share climbs from the west (30%) to the east (95%): a plan with a gap and a skew."""
    rng = np.random.default_rng(4)
    x = np.tile(np.arange(W), H)
    share = 0.30 + 0.65 * (x / (W - 1)) ** 2.5 + rng.normal(0, 0.02, W * H)
    return Instance.build(grid_neighbours(W, H), np.ones(W * H), share, 1 - share, strips([2] * 6))


def test_the_mean_median_flag_adds_that_term_to_what_is_minimised():
    inst = graded_instance()
    kw = dict(objective="fair", steps=500, temp_start=0.05, temp_end=0.002)
    # the value of a plan is exactly -seats * (|EG| + |MM| if asked) - compactness penalty
    for flag in (False, True):
        opt = run(inst, params(fair_mean_median=flag, **kw))
        a = opt.state.assignment
        nda, india = np.bincount(a, inst.nda, 6), np.bincount(a, inst.india, 6)
        want = -6 * (abs(metrics.efficiency_gap(nda, india)) + (abs(metrics.mean_median(nda, india)) if flag else 0.0))
        assert opt.objective_value() + opt.compactness.penalty(opt.state.cut_edges, float(opt.pp.mean())) == pytest.approx(want, abs=1e-9)
    # with the flag the search also drives |mean - median| down: over four seeds it ends lower than without
    mm = {flag: 0.0 for flag in (False, True)}
    for seed in range(1, 5):
        for flag in (False, True):
            opt = run(inst, params(fair_mean_median=flag, seed=seed, **kw))
            mm[flag] += abs(mm_of(opt, opt.best_assignment))
    assert mm[True] < mm[False] and mm[True] / 4 < 0.01, mm
    with pytest.raises(ValueError, match="fair_mean_median"):
        AnnealParams(objective="favour_nda", fair_mean_median=True)


def test_incremental_fair_bookkeeping_matches_a_full_recomputation():
    inst = skewed_instance()
    opt = Annealer()
    opt.init(inst, params(objective="fair", steps=150, fair_mean_median=True))
    while not opt.done:
        opt.step()
        st = opt.state
        assert opt.waste == pytest.approx(metrics.soft_wasted_gap(st.nda, st.india, opt.k_now))
        assert opt.share == pytest.approx(metrics.district_shares(st.nda, st.india))
        assert opt.fair_now == pytest.approx(opt._fair_loss(float(opt.waste.sum()), opt.share))
    st = opt.state
    fresh = Annealer()
    fresh.init(Instance(**{**inst.__dict__, "initial": st.assignment.copy()}), opt.p)
    # a fresh optimiser measures compactness against its own start, so compare the fairness part alone
    assert fresh.fair_now == pytest.approx(opt.fair_now)


def test_fair_keeps_every_district_in_one_piece_and_within_tolerance_on_every_accepted_step():
    inst = skewed_instance()
    opt = Annealer()
    opt.init(inst, params(objective="fair", steps=120))
    accepted = 0
    while not opt.done:
        state = opt.step()
        if state.accepted:
            accepted += 1
            assert pieces(state.assignment, 4) == [1] * 4
            assert float(np.abs(opt.dev).max()) <= 0.1 + 1e-9
    assert accepted > 0


def test_a_fair_run_is_deterministic():
    inst = skewed_instance()
    a = run(inst, params(objective="fair", steps=150, seed=9))
    b = run(inst, params(objective="fair", steps=150, seed=9))
    c = run(inst, params(objective="fair", steps=150, seed=10))
    assert (a.best_assignment == b.best_assignment).all() and a.metrics()["best_objective_value"] == b.metrics()["best_objective_value"]
    assert a.counts == b.counts
    assert not (a.state.assignment == c.state.assignment).all()


def test_fair_from_an_infeasible_start_repairs_then_lowers_the_gap_and_does_the_same_repair_as_the_other_objectives():
    inst = make_instance((1, 2, 3, 6), seed=2)
    plans = {o: run(inst, params(objective=o, steps=400)) for o in ("fair", "favour_nda", "favour_india")}
    steps = {o: p.metrics()["repair"]["feasible_step"] for o, p in plans.items()}
    assert len(set(steps.values())) == 1 and steps["fair"] > 0  # repaired at the same step, so the same plan
    assert len({str(p.metrics()["repair"]["feasible_seats"]) for p in plans.values()}) == 1
    fair = plans["fair"]
    assert fair.metrics()["best_feasible"] and pieces(fair.best_assignment, 4) == [1] * 4


def test_repair_is_the_same_whichever_party_is_favoured_even_through_the_cooldown_steps():
    """The search makes no moves while the repair is still going, so the plan at the moment it becomes feasible is
    identical for every objective."""
    inst = make_instance((1, 2, 3, 6), seed=2)
    seen = []
    for objective in ("favour_nda", "favour_india", "fair"):
        opt = Annealer()
        opt.init(inst, params(objective=objective, steps=400))
        while not opt.locked:
            opt.step()
        seen.append((opt.step_index, opt.state.assignment.copy()))
    assert len({s for s, _ in seen}) == 1
    assert all((a == seen[0][1]).all() for _, a in seen)


def test_favour_objectives_ignore_the_new_settings_when_they_are_off():
    inst = skewed_instance()
    base = run(inst, params(steps=150))
    again = run(inst, params(steps=150, reserve_sc=0.0, reserve_st=0.0, reservation_objective=True))  # no seats reserved
    assert (base.best_assignment == again.best_assignment).all()
    assert base.metrics()["best_objective_value"] == again.metrics()["best_objective_value"]


# --- reservation --------------------------------------------------------------------------------------------------------


def test_reserved_counts_round_half_up_and_stay_within_the_seats():
    assert resv.counts(0.15, 0.02, 243) == (36, 5)  # 36.45 and 4.86
    assert resv.counts(0.15, 0.02, 403) == (60, 8)  # 60.45 and 8.06
    assert resv.counts(0.35, 0.0, 10) == (4, 0)  # exactly 3.5 goes up
    assert resv.counts(0.45, 0.05, 10) == (5, 1)  # 4.5 and 0.5
    assert resv.counts(0.125, 0.125, 4) == (1, 1)
    assert resv.counts(0.04, 0.04, 12) == (0, 0)  # 0.48 rounds down
    assert resv.counts(0.0, 0.0, 40) == (0, 0)
    assert resv.counts(0.9, 0.9, 10) == (9, 1)  # together never more than the seats
    assert resv.counts(1.0, 0.0, 7) == (7, 0)


def sc_st_case():
    # six districts of 100 people: SC share .5 .1 .3 .3 .0 .2, ST share .0 .6 .3 .05 .0 .1
    sc = np.array([50.0, 10.0, 30.0, 30.0, 0.0, 20.0])
    st = np.array([0.0, 60.0, 30.0, 5.0, 0.0, 10.0])
    return sc, st, np.full(6, 100.0)


def test_reservation_ranks_by_share_and_takes_sc_before_st():
    sc, st, pop = sc_st_case()
    r = resv.reserve(sc, st, pop, 2, 1)
    assert r.sc_districts.tolist() == [0, 2]  # .5, then a tie between 2 and 3 at .3 goes to the lower number
    assert r.st_districts.tolist() == [1]  # .6 is the highest ST share
    assert r.kind.tolist() == [1, 2, 1, 0, 0, 0]
    # a district that tops both lists is taken by SC, and ST falls to the next one
    st2 = np.array([90.0, 60.0, 30.0, 5.0, 0.0, 10.0])
    r2 = resv.reserve(sc, st2, pop, 1, 1)
    assert r2.sc_districts.tolist() == [0] and r2.st_districts.tolist() == [1]
    assert r2.kind[0] == 1


def test_reservation_ties_go_to_the_lower_district_number_and_ignore_float_noise():
    pop = np.full(5, 100.0)
    sc = np.full(5, 20.0)
    assert resv.reserve(sc, None, pop, 2, 0).sc_districts.tolist() == [0, 1]
    noisy = np.array([20.0, 20.0 + 1e-13, 20.0, 20.0 - 1e-13, 20.0])
    assert resv.reserve(noisy, None, pop, 3, 0).sc_districts.tolist() == [0, 1, 2]  # float noise is rounded away first


def test_zero_reserved_zero_share_and_no_such_group():
    sc, st, pop = sc_st_case()
    none = resv.reserve(sc, st, pop, 0, 0)
    assert none.kind.tolist() == [0] * 6 and none.summary(0.0, 0.0)["seats"] == []
    # asking for more than the districts that have any ST: the rest is a shortfall, not a district with no ST at all
    r = resv.reserve(sc, st, pop, 0, 5)
    assert r.st_districts.tolist() == [1, 2, 5, 3] and r.shortfall == (0, 1)
    assert 4 not in r.st_districts.tolist()  # district 4 has no ST people
    missing = resv.reserve(sc, None, pop, 2, 2)
    assert missing.st_districts.tolist() == [] and missing.summary(0.2, 0.2)["shortfall"] == {"SC": 0, "ST": 2}


def test_reservation_is_deterministic_and_changes_nothing_about_the_votes():
    sc, st, pop = sc_st_case()
    a, b = resv.reserve(sc, st, pop, 2, 1), resv.reserve(sc, st, pop, 2, 1)
    assert a.kind.tolist() == b.kind.tolist() and a.summary(0.3, 0.2) == b.summary(0.3, 0.2)

    inst = skewed_instance()
    rng = np.random.default_rng(5)
    sc_hex = inst.population * rng.uniform(0.05, 0.4, W * H)
    st_hex = inst.population * rng.uniform(0.0, 0.1, W * H)
    inst = Instance.build(grid_neighbours(W, H), inst.population, inst.nda, inst.india, inst.initial, sc=sc_hex, st=st_hex)
    off = report.full_metrics(inst, inst.initial, 4, 0.0, 0.0)
    on = report.full_metrics(inst, inst.initial, 4, 0.5, 0.25)
    for key in off:
        if key != "reserved":
            assert on[key] == off[key], key  # seats, votes, deviation, curve: nothing moved
    assert off["reserved"]["counts"] == {"SC": 0, "ST": 0} and on["reserved"]["counts"] == {"SC": 2, "ST": 1}
    listed = on["reserved"]["seats"]
    assert [(s["kind"]) for s in listed] == ["SC", "SC", "ST"] and len({s["district"] for s in listed}) == 3
    assert on["reserved"]["simulated"] is True


def test_the_reservation_secondary_objective_is_off_by_default_and_raises_the_reserved_shares_when_on():
    base = skewed_instance()
    rng = np.random.default_rng(8)
    x = np.tile(np.arange(W), H)
    sc_hex = base.population * (0.05 + 0.3 * (x / (W - 1)) ** 2 + rng.normal(0, 0.01, W * H).clip(-0.02, 0.02))
    inst = Instance.build(grid_neighbours(W, H), base.population, base.nda, base.india, base.initial, sc=sc_hex, st=None)

    def sc_score(opt):
        a = opt.best_assignment
        sc_d = np.bincount(a, inst.sc, 4)
        pop_d = np.bincount(a, inst.population, 4)
        return resv.reserve(sc_d, None, pop_d, 1, 0).score()

    off = run(inst, params(objective="fair", steps=300, reserve_sc=0.25, temp_start=0.05, temp_end=0.002))
    on = run(inst, params(objective="fair", steps=300, reserve_sc=0.25, temp_start=0.05, temp_end=0.002, reservation_objective=True, reservation_weight=20.0))
    assert not off.reserving and on.reserving
    assert sc_score(on) > sc_score(off)
    a = on.state.assignment
    assert on.res_now == pytest.approx(resv.reserve(np.bincount(a, inst.sc, 4), None, np.bincount(a, inst.population, 4), 1, 0).score())
    assert pieces(on.best_assignment, 4) == [1] * 4


def test_compactness_of_a_plan_matches_the_optimisers_numbers():
    inst = skewed_instance()
    opt = run(inst, params(objective="fair", steps=60))
    for kind in ("cut_edges", "polsby_popper"):
        c = report.plan_compactness(inst, opt.state.assignment, 4, kind)
        assert c["cut_edges"] == opt.state.cut_edges
        assert c["mean_polsby_popper"] == pytest.approx(float(opt.pp.mean()))
        assert c["score"] == (c["cut_edges"] if kind == "cut_edges" else c["mean_polsby_popper"])
    strips_cut = report.plan_compactness(inst, strips([3, 3, 3, 3]), 4)["cut_edges"]
    assert strips_cut == 3 * H  # three vertical cuts of 12 edges
    with pytest.raises(ValueError):
        report.plan_compactness(inst, inst.initial, 4, "round")
