from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from hexmander.api.deps import get_conn
from hexmander.districting import reservation as resv
from hexmander.districting import seed as seeding
from hexmander.districting import store
from hexmander.geo import plans as plan_store
from hexmander.optimize.anneal import AnnealParams
from hexmander.voters import scenario
from hexmander.voters import store as voters_store
from hexmander.worker import pubsub

router = APIRouter(prefix="/runs", tags=["runs"])
RunId = Annotated[int, Path(ge=1, le=2**63 - 1)]
Tolerance = Annotated[float, Field(ge=seeding.TOLERANCE_MIN, le=seeding.TOLERANCE_MAX, allow_inf_nan=False)]


class RandomStart(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["random"]


class BaselineStart(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["baseline"]
    plan_id: int = Field(ge=1, le=2**63 - 1)


class RunStart(BaseModel):
    """Start from the final plan of another run on the same scenario."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["run"]
    run_id: int = Field(ge=1, le=2**63 - 1)


FAIR_K, FAIR_K_END = 0.02, 0.001
OPTIMISE_FIELDS = (
    "steps", "temp_start", "temp_end", "schedule", "k", "compactness_weight", "compactness", "proposal",
    "snapshot_seconds", "snapshot_steps", "keyframe_every", "ramp_fraction", "relaxed_tolerance", "repair",
    "time_limit_seconds", "fair_mean_median", "reservation_objective", "reservation_weight",
    "flips_per_step", "k_end", "flip_temperature", "coarse", "coarse_fraction",
)  # fmt: skip
STEPS_MAX = 500_000
TIME_LIMIT_MAX_S = 6 * 3600
DEFAULT_STEPS = 2000
DEFAULT_TOLERANCE = seeding.DEFAULT_TOLERANCE


class OptimiseBody(BaseModel):
    """The settings of a run that are not its objective. `RunRequest` adds the objective; `POST /compare` takes
    these as they are and makes one run per objective.

    `objective: "initial"` draws one plan. `seats`, `tolerance` and `seed` are required for a random start; a
    baseline start takes its seat count from the plan (a different `seats` is rejected) and enforces no tolerance,
    so `tolerance` and `seed` are ignored.

    `favour_nda` and `favour_india` optimise a starting plan with simulated annealing. The start is a random plan, a
    real plan, or `{"kind": "run", "run_id": N}`, the final plan of a run on the same scenario, so that both
    objectives can be compared from one starting plan. `tolerance` (default 10%) is the population tolerance the
    result must meet; the optimiser accepts a start outside it.

    `fair` minimises the efficiency gap, so it has no target alliance; `fair_mean_median: true` adds the absolute
    mean-median difference to what it minimises. Every kind of run takes `reserve_sc` and `reserve_st`, the fractions
    of seats to reserve for SC and ST in the simulated reservation (default 0, together at most 1); the optimisation
    runs can also treat that as a secondary objective (`reservation_objective`, `reservation_weight`).

    `new_seats` (optimisation only) adds that many districts to the starting plan before the search: the total is the
    starting plan's seats plus `new_seats`, whatever the start. The starting plan itself is frame 0 and the plan with
    the seats added is the next frame."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    scenario_id: int = Field(ge=1, le=2**63 - 1)
    seats: int | None = Field(default=None, ge=seeding.MIN_SEATS, le=65535)
    tolerance: Tolerance | None = None
    seed: int | None = Field(default=None, ge=0, le=scenario.SEED_MAX)
    initial_plan: Annotated[RandomStart | BaselineStart | RunStart, Field(discriminator="kind")] = RandomStart(
        kind="random"
    )
    steps: int | None = Field(default=None, ge=1, le=STEPS_MAX)
    temp_start: float | None = Field(default=None, gt=0, le=100)
    temp_end: float | None = Field(default=None, gt=0, le=100)
    schedule: Literal["geometric", "linear"] | None = None
    k: float | None = Field(default=None, gt=0, le=10)
    compactness_weight: float | None = Field(default=None, ge=0, le=100)
    compactness: Literal["cut_edges", "polsby_popper"] | None = None
    proposal: Literal["hybrid", "pair_recom", "recom"] | None = None
    flips_per_step: int | None = Field(default=None, ge=0, le=1_000_000)
    k_end: float | None = Field(default=None, gt=0, le=10)
    flip_temperature: float | None = Field(default=None, gt=0, le=100)
    coarse: bool | None = None
    coarse_fraction: float | None = Field(default=None, ge=0.05, le=0.95)
    snapshot_seconds: float | None = Field(default=None, ge=0.05, le=60)
    snapshot_steps: int | None = Field(default=None, ge=1, le=1_000_000)
    keyframe_every: int | None = Field(default=None, ge=1, le=100_000)
    ramp_fraction: float | None = Field(default=None, ge=0, le=1)
    relaxed_tolerance: float | None = Field(default=None, gt=0, lt=1)
    new_seats: int = Field(default=0, ge=0, le=65535)
    repair: bool | None = None
    time_limit_seconds: float | None = Field(default=None, ge=5, le=TIME_LIMIT_MAX_S)
    fair_mean_median: bool | None = None
    reserve_sc: float = Field(default=0.0, ge=0, le=1)
    reserve_st: float = Field(default=0.0, ge=0, le=1)
    reservation_objective: bool | None = None
    reservation_weight: float | None = Field(default=None, ge=0, le=100)


class RunRequest(OptimiseBody):
    objective: Literal["initial", "favour_nda", "favour_india", "fair"]


def _invalid(loc: list[str | int], msg: str, kind: str, ctx: dict[str, Any] | None = None) -> HTTPException:
    error: dict[str, Any] = {"loc": ["body", *loc], "msg": msg, "type": kind}
    if ctx:
        error["ctx"] = ctx
    return HTTPException(status_code=422, detail=[error])


def _scenario(conn: psycopg.Connection, scenario_id: int) -> voters_store.Stored:
    row = voters_store.get(conn, scenario_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no scenario {scenario_id}")
    return row


def _cap(row: voters_store.Stored, tolerance: float) -> seeding.SeatCap:
    return seeding.seat_cap(row.summary["n_hexes"], row.summary["total_population"], row.summary["max_hex_population"], tolerance)


@router.get("/seat-cap")
def seat_cap(
    scenario_id: Annotated[int, Query(ge=1, le=2**63 - 1)],
    tolerance: Annotated[float, Query(ge=seeding.TOLERANCE_MIN, le=seeding.TOLERANCE_MAX, allow_inf_nan=False)],
    conn: psycopg.Connection = Depends(get_conn),
) -> dict[str, Any]:
    """How many districts a scenario can be split into at this tolerance, and which limit binds."""
    cap = _cap(_scenario(conn, scenario_id), tolerance)
    return {"scenario_id": scenario_id, "tolerance": tolerance, **cap.as_dict()}


def _initial_plan(run: store.Run, conn: psycopg.Connection) -> dict[str, Any]:
    if run.plan_id is None:
        return {"kind": "random"}
    plan = plan_store.get(conn, run.plan_id)
    assert plan is not None  # plan_id is a foreign key
    return {"kind": "baseline", "plan_id": plan.id, "level": plan.level, "source": plan.source}


def _start(run: store.Run, conn: psycopg.Connection) -> dict[str, Any]:
    if run.start_run_id is not None:
        return {"kind": "run", "run_id": run.start_run_id}
    return _initial_plan(run, conn)


def _view(run: store.Run, conn: psycopg.Connection, with_metrics: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": run.id,
        "scenario_id": run.scenario_id,
        "state": run.state,
        "res": run.res,
        "objective": run.objective,
        "seats": run.seats,
        "tolerance": run.tolerance,
        "seed": run.seed,
        "params": run.params,
        "initial_plan": _start(run, conn),
        "status": run.status,
        "error": run.error,
        "created_at": run.created_at.isoformat(),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "notice": scenario.NOTICE,
        "result": None,
        "metrics": None,
        "feasible": None,
        "note": None,
        "new_seats": run.params.get("new_seats", 0),
        "base_seats": run.params.get("base_seats", run.seats),
        "reservation": dict(zip(("sc", "st"), resv.of_params(run.params), strict=True)),
    }
    # A failed run keeps the frames it stored (see /frames) but has no result: its latest keyframe is not a finished plan.
    if with_metrics and run.status != "failed":
        latest = store.latest_result(conn, run.id)
        if latest:
            out["result"] = {"seq": latest[0], "kind": latest[1]}
            out["metrics"] = latest[2]
            info = latest[2].get("run")
            if info:
                out["feasible"] = info["feasible"]
                out["note"] = info.get("note")
    return out


def _check_plan(conn: psycopg.Connection, plan_id: int, row: voters_store.Stored) -> plan_store.Plan:
    plan = plan_store.get(conn, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail=f"no plan {plan_id}")
    if (plan.state, plan.res) != (row.state, row.res):
        raise _invalid(
            ["initial_plan", "plan_id"],
            f"plan {plan.id} is for {plan.state} at res {plan.res}, but the scenario is for {row.state} at res {row.res}",
            "mismatch",
        )
    return plan


def _check_baseline_seats(body: RunRequest, plan: plan_store.Plan) -> None:
    if body.seats is not None and body.seats != plan.n_districts:
        raise _invalid(
            ["seats"],
            f"this real plan has {plan.n_districts} districts, so seats must be {plan.n_districts}",
            "baseline_seats",
            {"required": plan.n_districts},
        )


def _check_reservation(body: RunRequest) -> None:
    if body.reserve_sc + body.reserve_st > 1:
        raise _invalid(["reserve_st"], "reserve_sc and reserve_st are shares of the seats and must add up to at most 1", "value_error")


def _create_initial(conn: psycopg.Connection, body: RunRequest, row: voters_store.Stored) -> store.Run:
    _check_reservation(body)
    reservation = {"reservation": {"sc": body.reserve_sc, "st": body.reserve_st}}
    for name in OPTIMISE_FIELDS:
        if getattr(body, name) is not None:
            raise _invalid([name], f"{name} only applies to favour_nda and favour_india runs", "not_applicable")
    if body.new_seats:
        raise _invalid(["new_seats"], "new_seats only applies to favour_nda and favour_india runs", "not_applicable")
    start = body.initial_plan
    if isinstance(start, RunStart):
        raise _invalid(["initial_plan", "kind"], "an initial plan cannot start from another run", "not_applicable")
    if isinstance(start, BaselineStart):
        plan = _check_plan(conn, start.plan_id, row)
        _check_baseline_seats(body, plan)
        return store.create_run(
            conn, body.scenario_id, body.objective, plan.n_districts, None, body.seed or 0, reservation, plan_id=plan.id
        )
    for name in ("seats", "tolerance", "seed"):
        if getattr(body, name) is None:
            raise _invalid([name], f"{name} is required for a random plan", "missing")
    assert body.seats is not None and body.tolerance is not None and body.seed is not None
    cap = _cap(row, body.tolerance)
    if body.seats > cap.max_seats:
        raise _invalid(["seats"], cap.reason(body.seats), "infeasible", cap.as_dict())
    return store.create_run(conn, body.scenario_id, body.objective, body.seats, body.tolerance, body.seed, reservation)


def _create_optimization(conn: psycopg.Connection, body: RunRequest, row: voters_store.Stored) -> store.Run:
    _check_reservation(body)
    start = body.initial_plan
    seed = body.seed or 0
    tolerance = body.tolerance
    plan_id: int | None = None
    start_run_id: int | None = None
    if isinstance(start, BaselineStart):
        plan = _check_plan(conn, start.plan_id, row)
        _check_baseline_seats(body, plan)
        seats, plan_id = plan.n_districts, plan.id
        initial: dict[str, Any] = {"kind": "baseline", "plan_id": plan.id}
    elif isinstance(start, RunStart):
        source = store.get_run(conn, start.run_id)
        if source is None:
            raise HTTPException(status_code=404, detail=f"no run {start.run_id}")
        if source.scenario_id != body.scenario_id:
            raise _invalid(
                ["initial_plan", "run_id"],
                f"run {source.id} belongs to scenario {source.scenario_id}, not {body.scenario_id}",
                "mismatch",
            )
        if store.latest_result(conn, source.id) is None:
            raise HTTPException(status_code=409, detail=f"run {source.id} has no plan yet (status {source.status})")
        if body.seats is not None and body.seats != source.seats:
            raise _invalid(["seats"], f"run {source.id} has {source.seats} districts", "baseline_seats", {"required": source.seats})
        seats, start_run_id = source.seats, source.id
        tolerance = tolerance if tolerance is not None else source.tolerance
        initial = {"kind": "run", "run_id": source.id}
    else:
        for name in ("seats", "tolerance", "seed"):
            if getattr(body, name) is None:
                raise _invalid([name], f"{name} is required for a random start", "missing")
        assert body.seats is not None and body.tolerance is not None
        cap = _cap(row, body.tolerance)
        if body.seats > cap.max_seats:
            raise _invalid(["seats"], cap.reason(body.seats), "infeasible", cap.as_dict())
        seats, initial = body.seats, {"kind": "random"}
    tolerance = DEFAULT_TOLERANCE if tolerance is None else tolerance
    base_seats, seats = seats, seats + body.new_seats
    if body.new_seats:
        cap = _cap(row, tolerance)
        if seats > cap.max_seats:
            raise _invalid(["new_seats"], cap.reason(seats), "infeasible", {**cap.as_dict(), "base_seats": base_seats})

    given = {name: getattr(body, name) for name in OPTIMISE_FIELDS if getattr(body, name) is not None}
    schedule = {k: given[k] for k in ("steps", "temp_start", "temp_end", "schedule", "k", "compactness_weight", "compactness", "proposal", "ramp_fraction", "relaxed_tolerance", "repair", "fair_mean_median", "reservation_objective", "reservation_weight", "flips_per_step", "k_end", "flip_temperature", "coarse", "coarse_fraction") if k in given}
    schedule.update(reserve_sc=body.reserve_sc, reserve_st=body.reserve_st)
    if body.objective == "fair":
        # The efficiency gap of a fair run is smoothed with k, and it is measured to need a wide start and a narrow end
        # (fair EG 0.0008 to 0.002 at the end against 0.002 to 0.012 with a constant 0.005 on the benchmark plans).
        schedule.setdefault("k", FAIR_K)
        schedule.setdefault("k_end", FAIR_K_END)
    try:
        anneal = AnnealParams(**{**schedule, "objective": body.objective, "tolerance": tolerance, "seed": seed})
    except ValueError as exc:
        raise _invalid([], str(exc), "value_error") from exc
    resolved = {k: v for k, v in anneal.as_dict().items() if k not in ("tolerance", "seed", "objective")}
    params: dict[str, Any] = {"initial_plan": initial, "anneal": resolved, "base_seats": base_seats, "new_seats": body.new_seats}
    for name in ("snapshot_seconds", "snapshot_steps", "keyframe_every", "time_limit_seconds"):
        if name in given:
            params[name] = given[name]
    return store.create_run(
        conn, body.scenario_id, body.objective, seats, tolerance, seed, params, plan_id=plan_id, start_run_id=start_run_id
    )


@router.post("", status_code=202)
async def create(body: RunRequest, request: Request, conn: psycopg.Connection = Depends(get_conn)) -> dict[str, Any]:
    """Queue a run. The plan is made by the worker, never in this request."""
    row = _scenario(conn, body.scenario_id)
    run = _create_initial(conn, body, row) if body.objective == "initial" else _create_optimization(conn, body, row)
    conn.commit()  # the worker must be able to see the row as soon as the job exists
    try:
        await request.app.state.arq.enqueue_job("execute_run", run.id, _job_id=f"run-{run.id}")
    except Exception as exc:
        store.mark_failed(conn, run.id, "the job queue is unavailable")
        conn.commit()
        raise HTTPException(status_code=503, detail="the job queue is unavailable") from exc
    created = store.get_run(conn, run.id)
    assert created is not None
    return _view(created, conn)


def _get(conn: psycopg.Connection, run_id: int) -> store.Run:
    run = store.get_run(conn, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"no run {run_id}")
    return run


@router.get("/{run_id}")
def read(run_id: RunId, conn: psycopg.Connection = Depends(get_conn)) -> dict[str, Any]:
    return _view(_get(conn, run_id), conn)


@router.get("/{run_id}/assignment")
def assignment(
    run_id: RunId,
    if_none_match: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(get_conn),
) -> Response:
    """District of every hex, idx order: little-endian uint16, 2 bytes per hex, districts numbered from 0."""
    run = _get(conn, run_id)
    if run.status == "failed":
        raise HTTPException(status_code=409, detail=f"run {run_id} failed and has no plan; its stored frames are under /frames")
    latest = store.latest_result(conn, run_id, with_assignment=True)
    if latest is None:
        raise HTTPException(status_code=409, detail=f"run {run_id} has no plan yet (status {run.status})")
    seq, kind, _, blob = latest
    assert blob is not None
    etag = f'"run-{run_id}-{seq}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache", "X-Result-Kind": kind}
    if if_none_match and etag in [c.strip().removeprefix("W/") for c in if_none_match.split(",")]:
        return Response(status_code=304, headers=headers)
    return Response(store.unpack_assignment(blob).tobytes(), media_type="application/octet-stream", headers=headers)


@router.get("")
def recent(
    scenario_id: Annotated[int, Query(ge=1, le=2**63 - 1)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    conn: psycopg.Connection = Depends(get_conn),
) -> list[dict[str, Any]]:
    """The newest runs of a scenario, newest first, without their metrics."""
    return [_view(run, conn, with_metrics=False) for run in store.list_runs(conn, scenario_id, limit)]


@router.post("/{run_id}/cancel", status_code=202)
async def cancel(run_id: RunId, request: Request, conn: psycopg.Connection = Depends(get_conn)) -> dict[str, Any]:
    """Stop a run. A queued run is cancelled at once; a running one stops at its next step and keeps the best plan
    found so far. A run that has already ended is a 409."""
    run = _get(conn, run_id)
    if run.status in store.TERMINAL:
        raise HTTPException(status_code=409, detail=f"run {run_id} is already {run.status}")
    if run.objective == "initial":
        raise HTTPException(status_code=409, detail="only optimisation runs can be cancelled")
    if store.cancel_if_queued(conn, run_id):
        conn.commit()
    else:
        await pubsub.request_cancel(request.app.state.arq, run_id)
    return _view(_get(conn, run_id), conn)


@router.get("/{run_id}/frames")
def frames(run_id: RunId, conn: psycopg.Connection = Depends(get_conn)) -> list[dict[str, Any]]:
    """The stored frames of a run in order: frame 0 is the initial plan, then keyframes, then the final plan."""
    _get(conn, run_id)
    return store.list_frames(conn, run_id)


@router.get("/{run_id}/frames/{seq}/assignment")
def frame_assignment(run_id: RunId, seq: Annotated[int, Path(ge=0, le=2**31 - 1)], conn: psycopg.Connection = Depends(get_conn)) -> Response:
    _get(conn, run_id)
    frame = store.load_frame(conn, run_id, seq)
    if frame is None:
        raise HTTPException(status_code=404, detail=f"run {run_id} has no frame {seq}")
    kind, _, blob = frame
    return Response(
        store.unpack_assignment(blob).tobytes(),
        media_type="application/octet-stream",
        headers={"X-Result-Kind": kind, "Cache-Control": "public, max-age=31536000, immutable"},
    )


@router.get("/{run_id}/frames/{seq}/live")
def frame_live(run_id: RunId, seq: Annotated[int, Path(ge=0, le=2**31 - 1)], conn: psycopg.Connection = Depends(get_conn)) -> Response:
    """One stored frame as a wire frame of `WS /runs/{id}/live` (JSON header and uint16 assignment, see
    worker/pubsub.py), so a replay decodes it with the code that decodes the live stream. The header carries the
    frame's own seats, metrics and per-district votes, winners and margins."""
    run = _get(conn, run_id)
    frame = store.load_frame(conn, run_id, seq)
    if frame is None:
        raise HTTPException(status_code=404, detail=f"run {run_id} has no frame {seq}")
    kind, metrics, blob = frame
    data = pubsub.stored_frame(
        run_id,
        run.status if kind == "final" else "running",
        metrics,
        blob,
        kind=pubsub.KIND_FINAL if kind == "final" else pubsub.KIND_SNAPSHOT,
        extra={"frame": seq, "frame_kind": kind},
    )
    return Response(data, media_type="application/octet-stream", headers={"X-Result-Kind": kind, "Cache-Control": "public, max-age=31536000, immutable"})
