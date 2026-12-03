"""Compare: the same plan, scenario, seats, tolerance, seed and step count optimised three ways (favour NDA, fair,
favour INDIA) at once. A compare is three ordinary runs plus a row that names them; everything about a run (frames,
live stream, cancel) is the run's own route. The runs are only queued here, never executed."""

from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request

from hexmander.api.deps import get_conn
from hexmander.api.routes import runs as run_routes
from hexmander.api.routes.runs import OptimiseBody, RunRequest
from hexmander.districting import store
from hexmander.voters import scenario

router = APIRouter(prefix="/compare", tags=["compare"])
CompareId = Annotated[int, Path(ge=1, le=2**63 - 1)]
OBJECTIVES = tuple(objective for objective, _ in store.COMPARE_ROLES)
SUMMARY_KEYS = ("seats", "vote_share", "efficiency_gap", "mean_median", "competitive_seats", "compactness")


class CompareRequest(OptimiseBody):
    """The settings of `POST /runs` except the objective, which is each of favour_nda, fair and favour_india. A random
    start needs `seats`, `tolerance` and `seed`; a real plan or `{"kind": "run"}` start takes its own. The three runs
    share every field, so they start from one plan: a stored plan or a finished run is the same one, and a random plan
    is drawn from the same seed, seats and tolerance, so it is the same plan too."""


def _variants(body: CompareRequest) -> list[RunRequest]:
    values = dict(body)
    return [RunRequest.model_construct(_fields_set={*body.model_fields_set, "objective"}, **values, objective=o) for o in OBJECTIVES]  # type: ignore[arg-type]


def _summary(run: store.Run, conn: psycopg.Connection) -> dict[str, Any]:
    """Status and the headline metrics of a run's latest stored plan (a keyframe while it runs, the final plan after)."""
    latest = store.latest_result(conn, run.id)
    out: dict[str, Any] = {
        "id": run.id,
        "objective": run.objective,
        "status": run.status,
        "error": run.error,
        "created_at": run.created_at.isoformat(),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "seconds": (run.finished_at - run.started_at).total_seconds() if run.started_at and run.finished_at else None,
        "frame": None,
        "step": None,
        "steps": run.params.get("anneal", {}).get("steps"),
        "feasible": None,
        "note": None,
        "initial_seats": None,
        "metrics": None,
    }
    if latest is None or run.status == "failed":
        return out
    seq, kind, metrics, _ = latest
    info = metrics.get("run") or {}
    out.update(
        frame={"seq": seq, "kind": kind},
        step=info.get("steps_done", info.get("step")),
        steps=info.get("steps", out["steps"]),
        feasible=info.get("feasible"),
        note=info.get("note"),
        initial_seats=info.get("initial_seats"),
        metrics={k: metrics[k] for k in SUMMARY_KEYS if k in metrics},
    )
    return out


def overall(statuses: list[str]) -> str:
    """One status for the three runs: done only when all are; running as soon as one is; failed beats cancelled."""
    if all(s == "done" for s in statuses):
        return "done"
    if any(s in ("queued", "running") for s in statuses):
        return "queued" if all(s == "queued" for s in statuses) else "running"
    return "failed" if "failed" in statuses else "cancelled"


def _view(compare: store.Compare, conn: psycopg.Connection) -> dict[str, Any]:
    runs = {objective: store.get_run(conn, run_id) for objective, run_id in compare.run_ids.items()}
    assert all(r is not None for r in runs.values())  # foreign keys
    any_run = next(iter(runs.values()))
    assert any_run is not None
    summaries = {objective: _summary(r, conn) for objective, r in runs.items() if r is not None}
    start = next((s["initial_seats"] for s in summaries.values() if s["initial_seats"]), None)
    return {
        "id": compare.id,
        "scenario_id": compare.scenario_id,
        "state": any_run.state,
        "res": any_run.res,
        "status": overall([s["status"] for s in summaries.values()]),
        "seats": any_run.seats,
        "base_seats": any_run.params.get("base_seats", any_run.seats),
        "new_seats": any_run.params.get("new_seats", 0),
        "tolerance": any_run.tolerance,
        "seed": any_run.seed,
        "steps": any_run.params.get("anneal", {}).get("steps"),
        "initial_plan": run_routes._start(any_run, conn),
        "start": {"seats": start, "districts": any_run.params.get("base_seats", any_run.seats)} if start else None,
        "request": compare.params,
        "created_at": compare.created_at.isoformat(),
        "notice": scenario.NOTICE,
        "runs": summaries,
    }


@router.post("", status_code=202)
async def create(body: CompareRequest, request: Request, conn: psycopg.Connection = Depends(get_conn)) -> dict[str, Any]:
    """Create the three runs and queue them. They are separate jobs, so the worker runs them side by side."""
    row = run_routes._scenario(conn, body.scenario_id)
    created: dict[str, store.Run] = {}
    try:
        for variant in _variants(body):
            created[variant.objective] = run_routes._create_optimization(conn, variant, row)
        compare = store.create_compare(
            conn, body.scenario_id, {o: r.id for o, r in created.items()}, body.model_dump(exclude_none=True)
        )
    except BaseException:
        conn.rollback()
        raise
    conn.commit()  # the worker must see the rows as soon as the jobs exist
    try:
        for run in created.values():
            await request.app.state.arq.enqueue_job("execute_run", run.id, _job_id=f"run-{run.id}")
    except Exception as exc:
        for run in created.values():
            store.mark_failed(conn, run.id, "the job queue is unavailable")
        conn.commit()
        raise HTTPException(status_code=503, detail="the job queue is unavailable") from exc
    return _view(compare, conn)


def _get(conn: psycopg.Connection, compare_id: int) -> store.Compare:
    compare = store.get_compare(conn, compare_id)
    if compare is None:
        raise HTTPException(status_code=404, detail=f"no compare {compare_id}")
    return compare


@router.get("")
def recent(
    scenario_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    conn: psycopg.Connection = Depends(get_conn),
) -> list[dict[str, Any]]:
    """The newest compares, newest first (of one scenario if `scenario_id` is given)."""
    out = []
    for compare in store.list_compares(conn, scenario_id, limit):
        view = _view(compare, conn)
        view["runs"] = {o: {k: r[k] for k in ("id", "status", "step", "steps")} for o, r in view["runs"].items()}
        out.append(view)
    return out


@router.get("/{compare_id}")
def read(compare_id: CompareId, conn: psycopg.Connection = Depends(get_conn)) -> dict[str, Any]:
    """The compare, with each run's status and headline metrics. `GET /runs/{id}` has a run in full."""
    return _view(_get(conn, compare_id), conn)


@router.post("/{compare_id}/cancel", status_code=202)
async def cancel(compare_id: CompareId, request: Request, conn: psycopg.Connection = Depends(get_conn)) -> dict[str, Any]:
    """Cancel the runs that have not ended. Each keeps the best plan it has. A compare whose runs have all ended is a 409."""
    compare = _get(conn, compare_id)
    open_runs = [rid for rid in compare.run_ids.values() if (r := store.get_run(conn, rid)) and r.status not in store.TERMINAL]
    if not open_runs:
        raise HTTPException(status_code=409, detail=f"compare {compare_id} has already ended")
    for run_id in open_runs:
        try:
            await run_routes.cancel(run_id, request, conn)
        except HTTPException as exc:
            if exc.status_code != 409:  # the run ended between the read and the cancel
                raise
    return _view(compare, conn)
