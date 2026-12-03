"""Simulated annealing over district plans.

Each step proposes merging two adjacent districts and cutting them again (see proposals.py), scores the change and
accepts it with the Metropolis rule at the current temperature. The score being maximised is

    seat score  -  compactness penalty  -  lambda * (total population excess)

where excess is how far a district is outside the population tolerance, as a fraction of the ideal population.

Feasibility. A plan that starts outside the tolerance is first repaired by carrying population along a tree of the
districts (repair.py), one transfer per step, until every district is inside; the plan is then feasible and the search
starts from it. If that gets stuck, or `repair` is off, the ramp below does the work. A plan that starts inside the tolerance never leaves it: moves that would push any district out are
rejected, and the proposal only splits inside the tolerance. A plan that starts outside (real borders carry
synthetic population) gets a ramp: for the first `ramp_fraction` of the steps lambda grows geometrically from
`pop_weight_start` to `pop_weight_end` and ReCom splits are allowed a pair-relative tolerance that shrinks from
`relaxed_tolerance` to the run's tolerance. After the ramp, or as soon as the plan becomes feasible, a move that
makes a district that is outside the tolerance worse is rejected; while the plan is still infeasible a district that
is inside may be pushed out if the pair's total excess falls (that is how a deficit is passed along), and once the
plan is feasible nothing may leave the tolerance. Contiguity is never relaxed: it holds for every proposal by
construction.

Everything is a function of the initial plan, the parameters and the seed.
"""

import math
import random
from dataclasses import asdict, dataclass, fields
from typing import Any

import numpy as np
from numpy.typing import NDArray

from hexmander.districting import metrics as plan_metrics
from hexmander.districting import reservation as resv
from hexmander.optimize import objectives as obj
from hexmander.optimize.base import Instance, Optimizer, PlanState, StepState
from hexmander.optimize.flips import Flipper
from hexmander.optimize.proposals import HYBRID, PROPOSALS, Context, make_proposal
from hexmander.optimize.repair import Repair

FLIP_FACTOR = 0.2  # flip temperature as a multiple of the step's
FLIP_DIVISOR = 25  # automatic flips per step: one try per this many hexes
REPAIR_PATIENCE = 5  # sweeps (of one step per district) without a lower total excess before repair gives up
SLACK = 1e-9  # a district this close to the tolerance edge counts as inside it (float rounding)


@dataclass(frozen=True)
class AnnealParams:
    objective: str = "favour_nda"
    steps: int = 2000
    seed: int = 0
    tolerance: float = 0.10
    temp_start: float = 0.03
    temp_end: float = 0.002
    schedule: str = "geometric"
    k: float = 0.005
    compactness_weight: float = 0.05
    compactness: str = "cut_edges"
    proposal: str = HYBRID
    flips_per_step: int = 0  # hybrid only: flip tries after each recom move; 0 = automatic (hexes / FLIP_DIVISOR)
    k_end: float | None = None  # the seat sigmoid's k falls geometrically from k to k_end over the steps; None = constant
    flip_temperature: float | None = None  # the flips' temperature as a multiple of the step's (None = 0.2)
    max_attempts: int = 12
    ramp_fraction: float = 0.5
    pop_weight_start: float = 1.0
    pop_weight_end: float = 1000.0
    relaxed_tolerance: float = 0.5
    focus: float = 100.0
    repair: bool = True
    fair_mean_median: bool = False  # fair only: also minimise |median - mean| of the district shares
    reserve_sc: float = 0.0  # fraction of seats reserved for SC and for ST (districting.reservation)
    reserve_st: float = 0.0
    reservation_objective: bool = False  # treat reservation as a secondary objective (objectives.py)
    reservation_weight: float = 1.0
    coarse: bool = False  # search first on the grid one resolution coarser, then refine at this one (worker/optimize.py)
    coarse_fraction: float = 0.5  # share of the steps spent on the coarse grid when `coarse` is on

    def __post_init__(self) -> None:
        problems = []
        if self.objective not in obj.ALL_OBJECTIVES:
            problems.append(f"objective must be one of {sorted(obj.ALL_OBJECTIVES)}")
        if self.schedule not in ("geometric", "linear"):
            problems.append("schedule must be geometric or linear")
        if self.compactness not in obj.COMPACTNESS_KINDS:
            problems.append(f"compactness must be one of {list(obj.COMPACTNESS_KINDS)}")
        if self.proposal not in PROPOSALS:
            problems.append(f"proposal must be one of {sorted(PROPOSALS)}")
        if self.steps < 1:
            problems.append("steps must be at least 1")
        if not 0 < self.tolerance < 1:
            problems.append("tolerance must be between 0 and 1")
        if not (self.temp_start > 0 and self.temp_end > 0):
            problems.append("temperatures must be positive")
        if not self.k > 0:
            problems.append("k must be positive")
        if self.k_end is not None and not self.k_end > 0:
            problems.append("k_end must be positive")
        if self.flips_per_step < 0:
            problems.append("flips_per_step must not be negative")
        if self.flip_temperature is not None and not self.flip_temperature > 0:
            problems.append("flip_temperature must be positive")
        if self.compactness_weight < 0:
            problems.append("compactness_weight must not be negative")
        if self.max_attempts < 1:
            problems.append("max_attempts must be at least 1")
        if not 0 <= self.ramp_fraction <= 1:
            problems.append("ramp_fraction must be between 0 and 1")
        if not (0 < self.pop_weight_start <= self.pop_weight_end):
            problems.append("pop_weight_start must be positive and at most pop_weight_end")
        if not self.tolerance <= self.relaxed_tolerance < 1:
            problems.append("relaxed_tolerance must be at least tolerance and below 1")
        if self.focus < 0:
            problems.append("focus must not be negative")
        if not (0 <= self.reserve_sc <= 1 and 0 <= self.reserve_st <= 1 and self.reserve_sc + self.reserve_st <= 1):
            problems.append("reserve_sc and reserve_st must be fractions between 0 and 1 that add up to at most 1")
        if not self.reservation_weight >= 0:
            problems.append("reservation_weight must not be negative")
        if not 0.05 <= self.coarse_fraction <= 0.95:
            problems.append("coarse_fraction must be between 0.05 and 0.95")
        if self.fair_mean_median and self.objective != obj.FAIR:
            problems.append("fair_mean_median only applies to the fair objective")
        if problems:
            raise ValueError("; ".join(problems))

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AnnealParams":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def nullable(a: NDArray[np.floating]) -> list[float | None]:
    """A list for JSON: NaN becomes null."""
    return [None if np.isnan(v) else float(v) for v in a]


class Annealer(Optimizer):
    def init(
        self, graph: Instance, params: AnnealParams, *, compactness_start: tuple[float, float] | None = None
    ) -> None:
        """`compactness_start` is (cut edges, mean Polsby-Popper) of the plan the compactness penalty is measured
        against, when that is not `graph.initial` (the second stage of a coarse-to-fine run measures it on the plan the
        run started from, as a plain run does)."""
        self.inst = graph
        self.p = params
        self.step_offset = 0  # steps taken before this optimiser's own (coarse-to-fine), added in metrics()
        self.total_steps = 0  # the run's steps over all stages when that is not p.steps
        self.report: dict[str, Any] = {}  # values metrics() reports in place of its own (a view of another stage)
        self.state = PlanState(graph, graph.initial)
        self.rng = random.Random(f"hexmander/anneal/{params.seed}")
        self.gen = np.random.default_rng(np.random.SeedSequence([params.seed, 0x414E]))
        self.proposal = make_proposal(params.proposal, params.max_attempts)
        # The reservation secondary objective needs the reserved list re-ranked after every move, which a flip cannot
        # afford, so a run that asks for it uses whole-district moves only.
        self.flips = 0
        if params.proposal == HYBRID and not (params.reservation_objective and params.reserve_sc + params.reserve_st > 0):
            self.flips = params.flips_per_step or max(1, graph.n // FLIP_DIVISOR)
        self.flipper = Flipper(self) if self.flips else None
        self.k_now = params.k
        self.fair = params.objective == obj.FAIR
        self.flip_factor = params.flip_temperature or FLIP_FACTOR
        self.sign = obj.OBJECTIVES.get(params.objective, 1.0)  # fair: the smooth NDA seats are reported, not optimised
        self.ideal = float(graph.population.sum()) / graph.seats
        self.total_votes = float(graph.nda.sum() + graph.india.sum())
        n_sc, n_st = resv.counts(params.reserve_sc, params.reserve_st, graph.seats)
        self.reserved_counts = (n_sc, n_st)
        self.reserving = params.reservation_objective and n_sc + n_st > 0
        self._derive()
        self.initial_assignment = graph.initial.copy()
        self.reference = (graph.initial if graph.reference is None else graph.reference).copy()
        self.reference_count = np.bincount(self.reference)
        self.start_compactness = compactness_start or (self.state.cut_edges, float(self.pp.mean()))
        self.feasible_compactness: tuple[int, float] | None = None
        self.compactness = obj.Compactness(
            params.compactness,
            params.compactness_weight,
            graph.seats,
            obj.Compactness.reference_for(params.compactness, *self.start_compactness),
        )
        self.initial_seats = self._seats(
            np.bincount(self.reference, weights=graph.nda), np.bincount(self.reference, weights=graph.india)
        )
        self.started_feasible = self._feasible()
        self.locked = self.started_feasible
        self.repair = None if self.started_feasible or not params.repair else Repair(self.ideal, params.tolerance, params.seed, self.reference)
        self.ramp_steps = 0 if self.started_feasible or self.repair is not None else round(params.ramp_fraction * params.steps)
        self.gave_up_repair = False
        self._repair_best = float("inf")
        self._repair_last = 0
        self.feasible_step: int | None = 0 if self.started_feasible else None
        self.feasible_seats: dict[str, int] | None = self.initial_seats if self.started_feasible else None
        self.feasible_fairness = self.fairness() if self.started_feasible else None  # (efficiency gap, mean-median)
        if self.started_feasible:
            self.feasible_compactness = self.start_compactness
        self.step_index = 0
        self.counts = {
            "proposed": 0,
            "accepted": 0,
            "skipped": 0,
            "no_split": 0,
            "rejected_strict": 0,
            "rejected": 0,
            "repair_moves": 0,
            "repair_idle": 0,
            "flip_tries": 0,
            "flip_accepted": 0,
        }
        self._best_key: tuple[int, float] | None = None
        self._best: NDArray[np.int32] = self.initial_assignment.copy()
        self._best_seats = self.initial_seats
        self._best_feasible = self.started_feasible
        self._best_step = 0
        self._best_value = self.objective_value()
        self._best_fairness = self.fairness()
        self._best_votes = (self.state.nda.copy(), self.state.india.copy())
        self._best_extra = self._best_value - self._smooth_part()  # everything but the part that depends on k
        self._update_best()

    def load_plan(self, assignment: NDArray[np.integer]) -> None:
        """Show another plan of the same grid (the projection of a coarse stage's plan): the state and everything
        derived from it are recomputed and the best seen is updated. The optimiser is not stepped afterwards."""
        self.state.assign[: self.inst.n] = assignment
        self.state.recompute()
        self._derive()
        self._update_best()

    @property
    def base_seats(self) -> int:
        return len(self.reference_count)

    @property
    def new_seats(self) -> int:
        return self.inst.seats - self.base_seats

    @property
    def parents(self) -> list[int]:
        return list(self.inst.parents)

    # -- derived quantities -------------------------------------------------------------------------------------

    def _derive(self) -> None:
        st = self.state
        self.seat_val = obj.seat_values(st.nda, st.india, self.k_now, self.sign)
        self.dev = st.deviation()
        self.exc = obj.excess(self.dev, self.p.tolerance)
        self.perimeter = obj.perimeter_sides(st.count, st.degree_sum, st.rowsum)
        self.pp = obj.polsby_popper(st.count, self.perimeter)
        if self.fair:
            self.waste = plan_metrics.soft_wasted_gap(st.nda, st.india, self.k_now)
            self.share = plan_metrics.district_shares(st.nda, st.india)
            self.fair_now = self._fair_loss(float(self.waste.sum()), self.share)
        if self.reserving:
            inst, a, s = self.inst, self.state.assignment, self.state.seats
            self.sc_sum = np.bincount(a, inst.sc, s).astype(np.float64) if inst.sc is not None else np.zeros(s)
            self.st_sum = np.bincount(a, inst.st, s).astype(np.float64) if inst.st is not None else np.zeros(s)
            self.res_now = self._reservation_score(self.sc_sum, self.st_sum, st.pop)
            self.res_ref = self.res_now

    def _fair_loss(self, waste_sum: float, share: NDArray[np.float64]) -> float:
        return obj.fair_loss(waste_sum, self.total_votes, share, self.p.fair_mean_median)

    def _reservation_score(self, sc: NDArray[np.float64], st: NDArray[np.float64], pop: NDArray[np.float64]) -> float:
        return resv.reserve(sc, st, pop, *self.reserved_counts).score()

    def _feasible(self) -> bool:
        return bool(self.exc.max() <= SLACK)

    def _seats(self, nda: NDArray | None = None, india: NDArray | None = None) -> dict[str, int]:
        who = plan_metrics.winners(self.state.nda if nda is None else nda, self.state.india if india is None else india)
        return {k: who.count(k) for k in (plan_metrics.NDA, plan_metrics.INDIA, plan_metrics.TIE)}

    def objective_value(self) -> float:
        penalty = self.compactness.penalty(self.state.cut_edges, float(self.pp.mean()))
        if self.fair:
            value = -self._fair_loss(float(self.waste.sum()), self.share) - penalty
        else:
            value = float(self.seat_val.sum()) - penalty
        if self.reserving:
            value += self.p.reservation_weight * (self._reservation_score(self.sc_sum, self.st_sum, self.state.pop) - self.res_ref)
        return value

    def fairness(self) -> tuple[float | None, float | None]:
        """(efficiency gap, mean-median difference) of the current plan, as districting.metrics defines them."""
        st = self.state
        return plan_metrics.efficiency_gap(st.nda, st.india), plan_metrics.mean_median(st.nda, st.india)

    def _update_best(self) -> None:
        feasible = self._feasible()
        value = self.objective_value()
        key = (1, value) if feasible else (0, -float(self.exc.sum()))
        if self._best_key is None or key > self._best_key:
            self._best_key = key
            self._best = self.state.assignment.copy()
            self._best_seats = self._seats()
            self._best_feasible = feasible
            self._best_value = value
            self._best_step = self.step_index
            self._best_fairness = self.fairness()
            self._best_votes = (self.state.nda.copy(), self.state.india.copy())
            self._best_extra = value - self._smooth_part()

    def _smooth_part(self, votes: tuple[NDArray[np.float64], NDArray[np.float64]] | None = None) -> float:
        """The part of the objective value that depends on k, for the current plan or for `votes` (a best plan's
        per-district NDA and INDIA votes), at the current k: the smooth seats, or minus the fair loss (its efficiency
        gap is smoothed with k)."""
        nda, india = (self.state.nda, self.state.india) if votes is None else votes
        if self.fair:
            waste = plan_metrics.soft_wasted_gap(nda, india, self.k_now)
            return -self._fair_loss(float(waste.sum()), plan_metrics.district_shares(nda, india))
        return float(obj.seat_values(nda, india, self.k_now, self.sign).sum())

    def _set_k(self) -> None:
        """Move the seat sigmoid's k to its value for this step (when `k_end` is set). The smooth seats of the current
        plan and of the best plan are measured again, so that a plan is always compared at the same k."""
        p = self.p
        if p.k_end is None:
            return
        frac = min(self.step_index / max(p.steps - 1, 1), 1.0)
        k = p.k * (p.k_end / p.k) ** frac
        if abs(k - self.k_now) <= 1e-9 * k:
            return
        self.k_now = k
        self.seat_val = obj.seat_values(self.state.nda, self.state.india, k, self.sign)
        if self.fair:
            self.waste = plan_metrics.soft_wasted_gap(self.state.nda, self.state.india, k)
            self.fair_now = self._fair_loss(float(self.waste.sum()), self.share)
        self._best_value = self._smooth_part(self._best_votes) + self._best_extra
        if self._best_feasible:
            self._best_key = (1, self._best_value)

    # -- schedule -----------------------------------------------------------------------------------------------

    @property
    def best_step(self) -> int:
        return self._best_step

    @property
    def done(self) -> bool:
        return self.step_index >= self.p.steps

    @property
    def best_assignment(self) -> NDArray[np.int32]:
        return self._best

    @property
    def temperature(self) -> float:
        i = min(self.step_index, self.p.steps - 1)
        return obj.temperature(i, self.p.steps, self.p.temp_start, self.p.temp_end, self.p.schedule)

    @property
    def strict(self) -> bool:
        return self.locked or self.step_index >= self.ramp_steps

    def _ramp_fraction(self) -> float:
        return min(self.step_index / max(self.ramp_steps - 1, 1), 1.0)

    @property
    def pop_weight(self) -> float:
        p = self.p
        if self.strict:
            return p.pop_weight_end
        return p.pop_weight_start * (p.pop_weight_end / p.pop_weight_start) ** self._ramp_fraction()

    @property
    def seat_scale(self) -> float:
        """How much the seat score and the compactness penalty count. A start that is outside the tolerance first has
        to be repaired, which takes many small moves, so they count for nothing at first and fully once the ramp is
        over; a feasible start always has full weight. After the repair has given up, the ramp is only there to finish
        the repair, so the seat score and the compactness penalty count for nothing until the plan is feasible: the
        plan at that moment is then the same whichever objective the run has."""
        if self.gave_up_repair and not self.locked:
            return 0.0
        return 1.0 if self.strict else self._ramp_fraction()

    @property
    def epsilon(self) -> float:
        p = self.p
        if self.strict:
            return p.tolerance
        return p.relaxed_tolerance * (p.tolerance / p.relaxed_tolerance) ** self._ramp_fraction()

    # -- the step -----------------------------------------------------------------------------------------------

    def step(self) -> StepState:
        st = self.state
        accepted = False
        if not self.done:
            ctx = Context(
                self.ideal,
                self.p.tolerance,
                self.epsilon,
                self.strict,
                self.exc,
                self.dev,
                0.0 if self._feasible() else self.p.focus,
                self.locked,
            )
            self._set_k()
            move = None
            forced = False
            if self.repair is not None and not self.locked:
                move = self.repair.next_move(st)
                forced = move is not None
                if self.repair.exhausted:
                    self._give_up_repair()
            if move is None and self.repair is not None and not self.locked:
                # While the repair is still working the plan changes only by repair moves, which look at no votes, so
                # the repaired plan is the same whichever objective the search has. The step is spent doing nothing.
                self.counts["repair_idle"] += 1
            elif move is None:
                move = self.proposal.propose(st, ctx, self.rng, self.gen)
                if move is None:
                    self.counts[self.proposal.last_failure] += 1
            if move is not None:
                self.counts["repair_moves" if forced else "proposed"] += 1
                accepted = self._consider(move, forced)
            if self.flipper is not None and self.locked:
                if self.flipper.batch(self.flips, self.temperature * self.flip_factor):
                    accepted = True
            self.step_index += 1
            if accepted:
                self._update_best()
            if self.repair is not None:
                total = float(self.exc.sum())
                if total < self._repair_best - 1e-9:
                    self._repair_best, self._repair_last = total, self.step_index
                elif self.step_index - self._repair_last > REPAIR_PATIENCE * self.inst.seats:
                    self._give_up_repair()
        return StepState(self.step_index, accepted, st.assignment)

    def _give_up_repair(self) -> None:
        """Leave the rest to the ramp, which starts now."""
        self.repair = None
        self.gave_up_repair = True
        self.ramp_steps = self.step_index + round(self.p.ramp_fraction * (self.p.steps - self.step_index))

    def _worsens(self, new_exc: NDArray[np.float64], ids: list[int]) -> bool:
        """The strict-phase veto. A district that is outside the tolerance must not get further out. While the plan is
        still infeasible a district inside may be pushed out, but only if the pair's total excess falls, which is
        how a deficit is passed along; once the plan is feasible nothing may leave the tolerance."""
        old = self.exc[ids]
        if bool(((old > SLACK) & (new_exc > old + SLACK)).any()):
            return True
        if self.locked:
            return bool((new_exc > old + SLACK).any())
        return bool(new_exc.sum() > old.sum() + SLACK)

    def _consider(self, move, forced: bool = False) -> bool:
        st, p = self.state, self.p
        a, b = move.a, move.b
        ids = [a, b]
        applied = st.apply(move)
        nda, india = np.array(applied.nda), np.array(applied.india)
        new_seat = obj.seat_values(nda, india, self.k_now, self.sign)
        new_exc = obj.excess(np.array(applied.pop) / self.ideal - 1.0, p.tolerance)
        cut = applied.cut
        new_perimeter = obj.perimeter_sides(np.array(applied.count), np.array(applied.degree_sum), np.array(cut))
        new_pp = obj.polsby_popper(np.array(applied.count), new_perimeter)

        cut_edges_new = (int(st.rowsum.sum()) - int(st.rowsum[a]) - int(st.rowsum[b]) + cut[0] + cut[1]) // 2
        pp_mean_new = (float(self.pp.sum()) - float(self.pp[ids].sum()) + float(new_pp.sum())) / st.seats
        penalty_change = self.compactness.penalty(cut_edges_new, pp_mean_new) - self.compactness.penalty(
            st.cut_edges, float(self.pp.mean())
        )
        if self.fair:
            new_waste = plan_metrics.soft_wasted_gap(nda, india, self.k_now)
            new_share_pair = plan_metrics.district_shares(nda, india)
            new_share = self.share.copy()
            new_share[ids] = new_share_pair
            new_waste_sum = float(self.waste.sum() - self.waste[ids].sum() + new_waste.sum())
            new_fair = self._fair_loss(new_waste_sum, new_share)
            seat_part = self.fair_now - new_fair
        else:
            seat_part = float(new_seat.sum() - self.seat_val[ids].sum())
        if self.reserving:
            nodes = move.nodes
            new_sc, new_st = self.sc_sum.copy(), self.st_sum.copy()
            for source, arr in ((self.inst.sc, new_sc), (self.inst.st, new_st)):
                if source is not None:
                    arr[a] = float(source[nodes[move.to_a]].sum())
                    arr[b] = float(source[nodes[~move.to_a]].sum())
            new_pop = self.state.pop.copy()
            new_pop[a], new_pop[b] = applied.pop
            new_res = self._reservation_score(new_sc, new_st, new_pop)
            seat_part += p.reservation_weight * (new_res - self.res_now)
        delta = (
            self.seat_scale * (seat_part - penalty_change)
            - self.pop_weight * float(new_exc.sum() - self.exc[ids].sum())
        )
        if not forced:
            draw = float(self.gen.random())
            if self.strict and self._worsens(new_exc, ids):
                self.counts["rejected_strict"] += 1
                st.undo(applied)
                return False
            t = self.temperature
            if delta < 0 and (delta / t < -40.0 or draw >= math.exp(delta / t)):
                self.counts["rejected"] += 1
                st.undo(applied)
                return False

        st.commit(applied)
        self.seat_val[ids] = new_seat
        if self.fair:
            self.waste[ids] = new_waste
            self.share = new_share
            self.fair_now = new_fair
        if self.reserving:
            self.sc_sum, self.st_sum, self.res_now = new_sc, new_st, new_res
        self.dev[ids] = np.array(applied.pop) / self.ideal - 1.0
        self.exc[ids] = new_exc
        self.perimeter[ids] = new_perimeter
        self.pp[ids] = new_pp
        self.counts["accepted"] += 1
        self.proposal.accepted(st, move)
        if self.flipper is not None:
            self.flipper.note(move.nodes, np.where(move.to_a, move.a, move.b))
        if not self.locked and self._feasible():
            self.locked = True
            self.feasible_step = self.step_index + 1
            self.feasible_seats = self._seats()
            self.feasible_fairness = self.fairness()
            self.feasible_compactness = (st.cut_edges, float(self.pp.mean()))
        return True

    def after_flips(self) -> None:
        """The flipper has written the plan back into `state`: bring every derived array in step with it."""
        self._derive()

    # -- reporting ----------------------------------------------------------------------------------------------

    def kept_area(self, assignment: NDArray[np.integer] | None = None) -> NDArray[np.float64]:
        """For each district, the share of the hexes it started with that it still holds, measured against the plan
        the run was asked to start from. A district added at the start has no starting area: NaN."""
        current = self.state.assignment if assignment is None else assignment
        kept = np.bincount(current[current == self.reference], minlength=len(self.reference_count))
        out = np.full(self.inst.seats, np.nan)
        out[: len(self.reference_count)] = kept[: len(self.reference_count)] / self.reference_count
        return out

    @staticmethod
    def _compactness_pair(pair: tuple[int, float]) -> dict[str, Any]:
        return {"cut_edges": int(pair[0]), "mean_polsby_popper": float(pair[1])}

    def metrics(self) -> dict[str, Any]:
        st = self.state
        eg, mm = self.fairness()
        out_of = np.flatnonzero(self.exc > SLACK)
        return {
            "step": self.step_index + self.step_offset,
            "steps": self.total_steps or self.p.steps,
            "temperature": self.temperature,
            "pop_weight": self.pop_weight,
            "phase": "strict" if self.strict else "relaxed",
            "objective": self.p.objective,
            "objective_value": self.objective_value(),
            "smooth_seats": float(self.seat_val.sum()),
            "compactness": {
                "kind": self.p.compactness,
                "penalty": self.compactness.penalty(st.cut_edges, float(self.pp.mean())),
                "cut_edges": st.cut_edges,
                "mean_polsby_popper": float(self.pp.mean()),
            },
            "seats": self._seats(),
            "initial_seats": self.initial_seats,
            "best_seats": self._best_seats,
            "best_step": self._best_step + self.step_offset,
            "best_objective_value": self._best_value,
            "efficiency_gap": eg,
            "mean_median": mm,
            "best_efficiency_gap": self._best_fairness[0],
            "best_mean_median": self._best_fairness[1],
            "feasible": self._feasible(),
            "best_feasible": self._best_feasible,
            "started_feasible": self.started_feasible,
            "max_deviation": float(self.dev.max()),
            "min_deviation": float(self.dev.min()),
            "out_of_tolerance": out_of.tolist(),
            "excess": float(self.exc.sum()),
            "counts": {**self.counts, "skipped_pairs": getattr(self.proposal, "skipped_pairs", 0)},
            "repair": {
                "enabled": self.p.repair and not self.started_feasible,
                "feasible_step": None if self.feasible_step is None else self.feasible_step + self.step_offset,
                "feasible_seats": self.feasible_seats,
                "feasible_efficiency_gap": None if self.feasible_fairness is None else self.feasible_fairness[0],
                "feasible_mean_median": None if self.feasible_fairness is None else self.feasible_fairness[1],
                "start_compactness": self._compactness_pair(self.start_compactness),
                "feasible_compactness": None if self.feasible_compactness is None else self._compactness_pair(self.feasible_compactness),
            },
            "flips_per_step": self.flips,
            "flip_temperature": self.flip_factor if self.flips else None,
            "k": self.k_now,
            "proposal": self.p.proposal,
            "kept_area": nullable(self.kept_area()),
            "mean_kept_area": float(np.nanmean(self.kept_area())),
            **self.report,
        }
