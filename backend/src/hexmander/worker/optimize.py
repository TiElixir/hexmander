"""An optimisation run, executed in a child process (see runs.PlanPool).

The loop takes steps until the plan has had `steps` of them or the run is cancelled, publishes a snapshot to Redis
about every half second, and stores a keyframe in run_results every K snapshots. Frame 0, the initial plan, is
stored and published before the first step. The best plan found is returned as the result.
"""

import logging
import time
from typing import Any

import numpy as np
from numpy.typing import NDArray

from hexmander.config import get_settings
from hexmander.db import connect
from hexmander.districting import metrics as plan_metrics
from hexmander.districting import report
from hexmander.districting import reservation as resv
from hexmander.districting import seed as seeding
from hexmander.districting import store
from hexmander.geo import plans as plan_store
from hexmander.geo import store as geo_store
from hexmander.optimize.anneal import SLACK, Annealer, AnnealParams, nullable
from hexmander.optimize.base import Instance
from hexmander.optimize.expand import add_seats
from hexmander.voters import store as voters_store
from hexmander.worker import pubsub

log = logging.getLogger("hexmander.optimize")

DEFAULT_SNAPSHOT_S = 0.5
DEFAULT_KEYFRAME_EVERY = 10
EXPAND_PAUSE_S = 0.8  # frame 0 stays on screen this long before the plan with the new seats replaces it
LIVE_KEYS = (
    "step", "steps", "temperature", "phase", "objective", "objective_value", "smooth_seats", "compactness", "seats",
    "initial_seats", "best_seats", "best_step", "feasible", "best_feasible", "max_deviation", "min_deviation",
    "excess", "out_of_tolerance", "counts", "mean_kept_area", "repair", "best_objective_value", "best_efficiency_gap",
    "best_mean_median",
)  # fmt: skip

_neighbours: dict[tuple[str, int], list[list[int]]] = {}


def _neighbour_lists(state: str, res: int) -> list[list[int]]:
    key = (state, res)
    if key not in _neighbours:
        with connect() as conn:
            _neighbours[key] = geo_store.load_neighbours(conn, state, res)
    return _neighbours[key]


def _start_kind(run: store.Run) -> str:
    return run.params.get("initial_plan", {}).get("kind", "random")


def _initial_assignment(conn: Any, run: store.Run, population: NDArray[np.floating]) -> NDArray[np.uint16]:
    kind = _start_kind(run)
    if kind == "baseline":
        assert run.plan_id is not None
        found = plan_store.load_assignment(conn, run.plan_id)
    elif kind == "run":
        assert run.start_run_id is not None
        latest = store.latest_result(conn, run.start_run_id, with_assignment=True)
        found = store.unpack_assignment(latest[3]) if latest and latest[3] else None
    else:
        raise seeding.PlanError("a random start is made by the caller")
    if found is None:
        raise seeding.PlanError("the plan this run starts from no longer exists")
    if len(found) != len(population):
        raise seeding.PlanError("the starting plan does not fit this scenario")
    return found


def _random_start(
    run: store.Run, state: str, res: int, population: NDArray[np.floating], limit_s: float, seats: int
) -> NDArray[np.uint16]:
    from hexmander.worker import runs

    assert run.tolerance is not None
    graph = runs._graph(state, res, population)
    with runs._alarm(limit_s):
        return seeding.initial_plan(graph, seats, run.tolerance, run.seed, deadline=time.monotonic() + limit_s).assignment


def _rounded(a: NDArray[np.floating], digits: int = 0) -> list[float] | list[int]:
    return (np.round(a, digits).astype(np.int64) if digits == 0 else np.round(a, digits)).tolist()


def _kept(values: list[float | None]) -> list[float | None]:
    return [None if v is None else round(v, 4) for v in values]


def header_metrics(
    nda: NDArray, india: NDArray, compactness: dict[str, Any], reservation: resv.Reservation, opt: Annealer
) -> dict[str, Any]:
    """The `metrics` block of a live header: the vote-based metrics of the plan (districting.metrics.electoral,
    including the seats-votes curve), its compactness and the simulated reservation. Everything else a stored frame has
    (the per-district columns beyond votes and population, `plan`, `run`) stays out of the header. The block is a few
    kilobytes: the curve is 31 points, the reserved list is the reserved districts only."""
    return {
        **plan_metrics.electoral(nda, india),
        "compactness": compactness,
        "reserved": reservation.summary(opt.p.reserve_sc, opt.p.reserve_st),
    }


def live_compactness(c: dict[str, Any]) -> dict[str, Any]:
    """The compactness block of a header from the optimiser's own running numbers (`Annealer.metrics()["compactness"]`)."""
    return {
        "kind": c["kind"],
        "score": c["cut_edges"] if c["kind"] == "cut_edges" else c["mean_polsby_popper"],
        "cut_edges": c["cut_edges"],
        "mean_polsby_popper": c["mean_polsby_popper"],
    }


def live_header(opt: Annealer, run_id: int, kind: str, status: str = "running", extra: dict[str, Any] | None = None) -> dict[str, Any]:
    m = opt.metrics()
    st = opt.state
    inst = opt.inst
    a = st.assignment
    seats = st.seats
    reservation = resv.reserve(
        None if inst.sc is None else np.bincount(a, inst.sc, seats),
        None if inst.st is None else np.bincount(a, inst.st, seats),
        st.pop,
        *opt.reserved_counts,
    )
    header: dict[str, Any] = {k: m[k] for k in LIVE_KEYS}
    header.update(
        v=1,
        kind=kind,
        status=status,
        run_id=run_id,
        n=opt.inst.n,
        districts=len(st.pop),
        tolerance=opt.p.tolerance,
        started_feasible=m["started_feasible"],
        metrics=header_metrics(st.nda, st.india, live_compactness(m["compactness"]), reservation, opt),
        fair_mean_median=opt.p.fair_mean_median,
        per_district={
            "population": _rounded(st.pop),
            **pubsub.votes_block(st.nda, st.india),
            "kept_area": _kept(m["kept_area"]),
        },
    )
    if opt.new_seats:
        header.update(base_districts=opt.base_seats, new_seats=opt.new_seats, parents=opt.parents)
    header.update(extra or {})
    return header


def start_header(opt: Annealer, run_id: int, plan: NDArray[np.integer], pop: NDArray, nda: NDArray, india: NDArray) -> dict[str, Any]:
    """Header of frame 0: the plan the run was asked to start from, with its own number of districts."""
    n = int(plan.max()) + 1
    P = np.bincount(plan, weights=pop, minlength=n)
    N, I = np.bincount(plan, weights=nda, minlength=n), np.bincount(plan, weights=india, minlength=n)
    dev = P / (float(pop.sum()) / n) - 1.0
    failing = np.flatnonzero(np.abs(dev) > opt.p.tolerance + SLACK)
    m = opt.metrics()
    start_metrics = report.full_metrics(opt.inst, plan, n, opt.p.reserve_sc, opt.p.reserve_st, opt.p.compactness)
    return live_header(
        opt,
        run_id,
        pubsub.KIND_SNAPSHOT,
        extra=dict(
            step=0,
            temperature=opt.p.temp_start,
            phase="relaxed",
            seats=m["initial_seats"],
            best_seats=m["initial_seats"],
            districts=n,
            feasible=bool(len(failing) == 0),
            best_feasible=bool(len(failing) == 0),
            out_of_tolerance=failing.tolist(),
            max_deviation=float(dev.max()),
            min_deviation=float(dev.min()),
            metrics=pubsub.stored_header_metrics(start_metrics),
            per_district={
                "population": _rounded(P),
                **pubsub.votes_block(N, I),
                "kept_area": _kept(nullable(opt.kept_area(plan)[:n])),
            },
        ),
    )


def frame_metrics(
    opt: Annealer,
    assignment: NDArray[np.integer],
    pop: NDArray,
    nda: NDArray,
    india: NDArray,
    best: bool,
    seats: int | None = None,
) -> dict[str, Any]:
    """The stored metrics of one frame: the usual plan metrics plus a `run` block about the optimisation. `seats` is
    the frame's own district count (frame 0 has fewer than the rest when seats are added)."""
    seats = opt.inst.seats if seats is None else seats
    out = report.full_metrics(opt.inst, assignment, seats, opt.p.reserve_sc, opt.p.reserve_st, opt.p.compactness)
    dev = np.asarray(out["districts"]["deviation"])
    tol = opt.p.tolerance
    failing = np.flatnonzero(np.abs(dev) > tol + SLACK)
    m = opt.metrics()
    out["plan"] = {
        "method": "anneal",
        "tolerance_enforced": bool(len(failing) == 0),
        "attempts": 0,
        "seconds": 0,
    }
    out["run"] = {
        "step": opt.best_step if best else m["step"],
        "steps": m["steps"],
        "temperature": m["temperature"],
        "objective": opt.p.objective,
        "objective_value": m["best_objective_value"] if best else m["objective_value"],
        "seats": out["seats"],
        "initial_seats": m["initial_seats"],
        "feasible": bool(len(failing) == 0),
        "failing": [{"district": int(d), "deviation": float(dev[d])} for d in failing],
        "tolerance": tol,
        "started_feasible": m["started_feasible"],
        "kept_area": nullable(opt.kept_area(assignment)[:seats]),
        "districts": seats,
        "base_seats": opt.base_seats,
        "new_seats": opt.new_seats,
        "parents": opt.parents if seats > opt.base_seats else [],
        "counts": m["counts"],
        "repair": m["repair"],
        "compactness": m["compactness"],
        "proposal": opt.p.proposal,
    }
    return out


def _note(failing: list[dict[str, Any]], tol: float) -> str:
    worst = sorted(failing, key=lambda f: -abs(f["deviation"]))[:8]
    listed = ", ".join(f"{f['district'] + 1} ({f['deviation']:+.1%})" for f in worst)
    more = f" and {len(failing) - len(worst)} more" if len(failing) > len(worst) else ""
    return f"{len(failing)} district(s) are still outside the {tol:.0%} population tolerance: {listed}{more}"


def optimize_run(run_id: int, time_limit_s: float) -> dict[str, Any]:
    """Run the optimiser for a run row and return the best plan, its metrics, the status to record and the next
    result sequence number."""
    settings = get_settings()
    with connect(autocommit=True) as conn:
        run = store.get_run(conn, run_id)
        if run is None:
            raise seeding.PlanError(f"run {run_id} no longer exists")
        arrays = voters_store.load_vote_arrays(conn, run.scenario_id)
        if arrays is None:
            raise seeding.PlanError(f"scenario {run.scenario_id} no longer exists")
        pop, nda, india = arrays
        neighbours = _neighbour_lists(run.state, run.res)
        new_seats = int(run.params.get("new_seats", 0))
        if _start_kind(run) == "random":
            initial = _random_start(run, run.state, run.res, pop, time_limit_s, run.seats - new_seats)
        else:
            initial = _initial_assignment(conn, run, pop)
        if run.tolerance is None:
            raise seeding.PlanError("an optimisation run needs a tolerance")
        params = AnnealParams.from_dict(
            {**run.params.get("anneal", {}), "tolerance": run.tolerance, "seed": run.seed, "objective": run.objective}
        )
        snapshot_s = float(run.params.get("snapshot_seconds", DEFAULT_SNAPSHOT_S))
        snapshot_steps = run.params.get("snapshot_steps")
        keyframe_every = int(run.params.get("keyframe_every", DEFAULT_KEYFRAME_EVERY))

        expanded, parents = initial, []
        if new_seats:
            if int(initial.max()) + 1 + new_seats != run.seats:
                raise seeding.PlanError("the starting plan does not have the seats this run was made for")
            grown = add_seats(neighbours, pop, initial, new_seats, run.seed)
            expanded, parents = grown.assignment, grown.parents
        groups = voters_store.load_group_arrays(conn, run.scenario_id) or {}
        opt = Annealer()
        opt.init(
            Instance.build(
                neighbours, pop, nda, india, expanded, run.seats, reference=initial, parents=parents,
                sc=groups.get(resv.SC), st=groups.get(resv.ST),
            ),
            params,
        )
        bus = pubsub.Publisher(settings.redis_url)
        try:
            seq = 0
            frame0 = frame_metrics(opt, initial, pop, nda, india, best=False, seats=opt.base_seats)
            store.add_frame(conn, run_id, seq, "initial", initial, frame0)
            bus.publish(run_id, pubsub.encode_frame(start_header(opt, run_id, initial, pop, nda, india), initial))
            if new_seats:
                time.sleep(EXPAND_PAUSE_S)
                seq += 1
                store.add_frame(conn, run_id, seq, "keyframe", expanded, frame_metrics(opt, expanded, pop, nda, india, best=False))
                bus.publish(run_id, pubsub.encode_frame(live_header(opt, run_id, pubsub.KIND_SNAPSHOT), expanded))

            snapshots = 0
            last = time.monotonic()
            cancelled = False
            stopped_by_time = False
            repaired_after: float | None = None
            began = last
            deadline = last + time_limit_s
            while not opt.done:
                if bus.cancelled(run_id):
                    cancelled = True
                    break
                opt.step()
                now = time.monotonic()
                if repaired_after is None and opt.feasible_step is not None and not opt.started_feasible:
                    repaired_after = now - began
                due = (
                    opt.step_index % snapshot_steps == 0
                    if snapshot_steps
                    else now - last >= snapshot_s
                ) or opt.done
                if now > deadline and not opt.done:
                    stopped_by_time = True
                if due or stopped_by_time:
                    last = now
                    snapshots += 1
                    current = opt.state.assignment.copy()
                    bus.publish(run_id, pubsub.encode_frame(live_header(opt, run_id, pubsub.KIND_SNAPSHOT), current))
                    if snapshots % keyframe_every == 0:
                        seq += 1
                        store.add_frame(conn, run_id, seq, "keyframe", current, frame_metrics(opt, current, pop, nda, india, best=False))
                if stopped_by_time:
                    break
            best = opt.best_assignment.copy()
            final = frame_metrics(opt, best, pop, nda, india, best=True)
            final["run"]["cancelled"] = cancelled
            final["run"]["steps_done"] = opt.step_index
            final["run"]["repair"] = {**opt.metrics()["repair"], "seconds": repaired_after}
            final["run"]["stopped_by_time"] = stopped_by_time
            final["run"]["time_limit_seconds"] = time_limit_s
            note = None if final["run"]["feasible"] else _note(final["run"]["failing"], params.tolerance)
            if stopped_by_time:
                stopped = f"Stopped at the {time_limit_s:.0f} s time limit after {opt.step_index} of {params.steps} steps"
                note = f"{stopped}. {note}" if note else f"{stopped}; this is the best plan found so far."
            final["run"]["note"] = note
            final["run"]["keyframes"] = seq
            return {
                "assignment": best,
                "metrics": final,
                "status": "cancelled" if cancelled else "done",
                "next_seq": seq + 1,
                "final_header": {
                    **live_header(opt, run_id, pubsub.KIND_FINAL),
                    "seats": final["seats"],
                    "metrics": pubsub.stored_header_metrics(final),
                    "best_efficiency_gap": final["efficiency_gap"],
                    "best_mean_median": final["mean_median"],
                    "feasible": final["run"]["feasible"],
                    "objective_value": final["run"]["objective_value"],
                    "step": opt.step_index,
                    "kept_area_mean": float(np.nanmean(opt.kept_area(best))),
                    "per_district": {
                        "population": _rounded(np.asarray(final["districts"]["population"])),
                        **pubsub.votes_block(np.asarray(final["districts"]["nda"]), np.asarray(final["districts"]["india"])),
                        "kept_area": _kept(final["run"]["kept_area"]),
                    },
                    "out_of_tolerance": [f["district"] for f in final["run"]["failing"]],
                    "max_deviation": final["population"]["max_deviation"],
                    "min_deviation": final["population"]["min_deviation"],
                    "note": final["run"]["note"],
                    "stopped_by_time": stopped_by_time,
                    "repair": opt.metrics()["repair"],
                },
            }
        finally:
            bus.close()
