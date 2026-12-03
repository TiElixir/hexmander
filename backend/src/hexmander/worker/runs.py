"""Run a queued plan. The optimiser never runs in a web request; this is the only place that calls it.

The plan is computed in a child process: the event loop (and so arq's heartbeat and job timeout) stays responsive,
an attempt that will not finish can be stopped with an alarm, and a hard stop can kill the child.
"""

import asyncio
import logging
import multiprocessing
import signal
import threading
import time
from collections.abc import Iterator
from concurrent.futures import Future, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from typing import Any

import networkx as nx
import numpy as np
from numpy.typing import NDArray

from hexmander.config import get_settings
from hexmander.db import connect
from hexmander.districting import graph as graphs
from hexmander.districting import metrics as plan_metrics
from hexmander.districting import report, seed, store
from hexmander.districting import reservation as resv
from hexmander.geo import plans as plan_store
from hexmander.geo import store as geo_store
from hexmander.optimize.base import Instance
from hexmander.voters import store as voters_store
from hexmander.worker import pubsub

log = logging.getLogger("hexmander.runs")

PLAN_TIMEOUT_S = 900.0  # the whole initial plan, all attempts (UP at 403 seats takes 2 to 3 s by bisection, 7.5 min by recursive_tree_part)
KILL_GRACE_S = 30.0  # extra wait for the child to honour its own alarm before it is killed
OPT_TIMEOUT_S = 1800.0  # default limit of one optimisation run; a run may ask for another (up to OPT_TIMEOUT_MAX_S)
OPT_TIMEOUT_MAX_S = 6 * 3600.0
JOB_TIMEOUT_S = int(PLAN_TIMEOUT_S + KILL_GRACE_S + 30)  # arq's own limit for a plan, a backstop
OPT_JOB_TIMEOUT_S = int(OPT_TIMEOUT_MAX_S + KILL_GRACE_S + 60)

_graphs: dict[tuple[str, int], nx.Graph] = {}  # per process; topology only, population is reset for each run


def _graph(state: str, res: int, population: NDArray[np.floating]) -> nx.Graph:
    key = (state, res)
    cached = _graphs.get(key)
    if cached is None:
        with connect() as conn:
            neighbours = geo_store.load_neighbours(conn, state, res)
        cached = _graphs[key] = graphs.build_graph(neighbours, population)
    else:
        graphs.set_population(cached, population)
    return cached


@contextmanager
def _alarm(seconds: float) -> Iterator[None]:
    """Raise PlanTimeout in this thread after `seconds`. Only the main thread of a process can be interrupted."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def fire(*_: Any) -> None:
        raise seed.PlanTimeout(f"no plan was found within {seconds:.0f} s")

    previous = signal.signal(signal.SIGALRM, fire)
    signal.setitimer(signal.ITIMER_REAL, max(seconds, 0.001))
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def measure(
    state: str,
    res: int,
    scenario_id: int,
    assignment: NDArray[np.integer],
    seats: int,
    reservation: tuple[float, float],
) -> dict[str, Any]:
    """All the metrics of a plan (districting.report.full_metrics): votes, compactness and the simulated reservation."""
    from hexmander.worker import optimize

    with connect() as conn:
        arrays = voters_store.load_vote_arrays(conn, scenario_id)
        groups = voters_store.load_group_arrays(conn, scenario_id) or {}
    assert arrays is not None
    population, nda, india = arrays
    inst = Instance.build(
        optimize._neighbour_lists(state, res), population, nda, india, assignment, seats,
        sc=groups.get(resv.SC), st=groups.get(resv.ST),
    )  # fmt: skip
    return report.full_metrics(inst, assignment, seats, *reservation)


def baseline_plan(
    plan_id: int,
    seats: int,
    population: NDArray[np.floating],
    nda: NDArray[np.floating],
    india: NDArray[np.floating],
    measure_plan: Any = None,
) -> tuple[NDArray[np.uint16], dict[str, Any]]:
    """Measure a stored real plan on this scenario. Its district order is kept as stored. No tolerance is enforced:
    the population deviation is measured and recorded, and is expected to be large."""
    started = time.monotonic()
    with connect() as conn:
        plan = plan_store.get(conn, plan_id)
        assignment = plan_store.load_assignment(conn, plan_id) if plan else None
    if plan is None or assignment is None:
        raise seed.PlanError(f"plan {plan_id} no longer exists")
    if plan.n_districts != seats or len(assignment) != len(population):
        raise seed.PlanError(f"plan {plan_id} does not fit this scenario ({plan.n_districts} districts, {len(assignment)} hexes)")
    out = measure_plan(assignment) if measure_plan else plan_metrics.plan_metrics(assignment, seats, population, nda, india)
    out["plan"] = {
        "method": "baseline",
        "plan_id": plan.id,
        "level": plan.level,
        "source": plan.source,
        "tolerance_enforced": False,
        "attempts": 0,
        "seconds": round(time.monotonic() - started, 3),
    }
    return assignment, out


def compute_plan(
    state: str,
    res: int,
    scenario_id: int,
    seats: int,
    tolerance: float | None,
    plan_seed: int,
    time_limit_s: float = PLAN_TIMEOUT_S,
    plan_id: int | None = None,
    reservation: tuple[float, float] = (0.0, 0.0),
) -> tuple[NDArray[np.uint16], dict[str, Any]]:
    """Load the scenario, make the initial plan (or measure the stored real plan) and measure it. Runs in the child
    process."""
    started = time.monotonic()
    with connect() as conn:
        arrays = voters_store.load_vote_arrays(conn, scenario_id)
    if arrays is None:
        raise seed.PlanError(f"scenario {scenario_id} no longer exists")
    population, nda, india = arrays
    if plan_id is not None:
        return baseline_plan(
            plan_id, seats, population, nda, india, lambda a: measure(state, res, scenario_id, a, seats, reservation)
        )
    assert tolerance is not None
    cap = seed.seat_cap(len(population), float(population.sum()), float(population.max()), tolerance)
    if seats > cap.max_seats:
        raise seed.PlanError(cap.reason(seats))

    graph = _graph(state, res, population)
    with _alarm(time_limit_s):
        plan = seed.initial_plan(graph, seats, tolerance, plan_seed, deadline=started + time_limit_s)
    out = measure(state, res, scenario_id, plan.assignment, seats, reservation)
    out["plan"] = {
        "method": plan.method,
        "tolerance_enforced": True,
        "attempts": plan.attempts,
        "seconds": round(plan.seconds, 3),
    }
    return plan.assignment, out


class PlanPool:
    """Child processes for plans. A kill (timeout, crash) discards them; the next submit starts fresh ones."""

    def __init__(self, size: int = 2) -> None:
        self._size = size
        self._pool: ProcessPoolExecutor | None = None

    def submit(self, fn: Any, *args: Any) -> Future[Any]:
        if self._pool is None:
            self._pool = ProcessPoolExecutor(max_workers=self._size, mp_context=multiprocessing.get_context("spawn"))
        return self._pool.submit(fn, *args)

    def kill(self) -> None:
        pool, self._pool = self._pool, None
        if pool is None:
            return
        for process in list(getattr(pool, "_processes", {}).values()):
            process.kill()
        pool.shutdown(wait=False, cancel_futures=True)


def fail_interrupted_runs() -> int:
    """A run still 'running' when the worker starts lost its worker; it can never finish."""
    with connect(autocommit=True) as conn:
        cur = conn.execute(
            "UPDATE runs SET status = 'failed', finished_at = now(), "
            "error = 'the worker restarted while this run was in progress' WHERE status = 'running'"
        )
        return cur.rowcount


async def _fail_optimization(conn: Any, run_id: int, message: str) -> str:
    store.mark_failed(conn, run_id, message)
    frame = pubsub.encode_frame({"v": 1, "kind": pubsub.KIND_FINAL, "status": "failed", "run_id": run_id, "error": message}, None)
    try:
        await pubsub.publish_final(get_settings().redis_url, run_id, frame)
    except Exception:
        log.exception("run %s: could not publish the failure", run_id)
    return "failed"


async def _execute_optimization(conn: Any, run: store.Run, executor: PlanPool | None, limit_s: float) -> str:
    from hexmander.worker import optimize

    loop = asyncio.get_running_loop()
    started = time.monotonic()
    try:
        result = await asyncio.wait_for(
            loop.run_in_executor(executor, optimize.optimize_run, run.id, limit_s), timeout=limit_s + KILL_GRACE_S
        )
    except seed.PlanError as exc:
        log.warning("run %s failed: %s", run.id, exc)
        return await _fail_optimization(conn, run.id, str(exc))
    except TimeoutError:
        if executor is not None:
            executor.kill()
        return await _fail_optimization(conn, run.id, f"the run did not finish within {limit_s:.0f} s and was stopped")
    except asyncio.CancelledError:
        if executor is not None:
            executor.kill()
        store.mark_failed(conn, run.id, "the job was cancelled before it finished")
        raise
    except BrokenProcessPool:
        if executor is not None:
            executor.kill()
        log.error("run %s: optimiser process died", run.id)
        return await _fail_optimization(conn, run.id, "the optimiser process died, possibly out of memory")
    except Exception as exc:
        log.exception("run %s crashed", run.id)
        return await _fail_optimization(conn, run.id, f"unexpected error: {type(exc).__name__}: {exc}")

    status = result["status"]
    store.finish_optimization(conn, run.id, result["next_seq"], result["assignment"], result["metrics"], status)
    header = {**result["final_header"], "status": status}
    await pubsub.publish_final(get_settings().redis_url, run.id, pubsub.encode_frame(header, result["assignment"]))
    final = result["metrics"]["run"]
    log.info(
        "run %s %s: %s %s seats=%d %s steps=%d in %.1f s, NDA %d -> %d, INDIA %d -> %d, feasible=%s",
        run.id, status, run.state, f"res{run.res}", run.seats, run.objective, final["steps_done"],
        time.monotonic() - started, final["initial_seats"]["NDA"], final["seats"]["NDA"],
        final["initial_seats"]["INDIA"], final["seats"]["INDIA"], final["feasible"],
    )  # fmt: skip
    return status


async def execute(
    run_id: int,
    executor: PlanPool | None = None,
    time_limit_s: float = PLAN_TIMEOUT_S,
    opt_time_limit_s: float = OPT_TIMEOUT_S,
) -> str:
    """Take a queued run through running to done, cancelled or failed. Returns the final status; never leaves it
    'running'."""
    with connect(autocommit=True) as conn:
        run = store.get_run(conn, run_id)
        if run is None or not store.mark_running(conn, run_id):
            log.info("run %s skipped: %s", run_id, "missing" if run is None else run.status)
            return "skipped"
        if run.objective != "initial":
            limit = float(run.params.get("time_limit_seconds", opt_time_limit_s))
            return await _execute_optimization(conn, run, executor, limit)

        loop = asyncio.get_running_loop()
        started = time.monotonic()
        try:
            assignment, out = await asyncio.wait_for(
                loop.run_in_executor(
                    executor,
                    compute_plan,
                    run.state,
                    run.res,
                    run.scenario_id,
                    run.seats,
                    run.tolerance,
                    run.seed,
                    time_limit_s,
                    run.plan_id,
                    resv.of_params(run.params),
                ),
                timeout=time_limit_s + KILL_GRACE_S,
            )
        except seed.PlanError as exc:
            store.mark_failed(conn, run_id, str(exc))
            log.warning("run %s failed: %s", run_id, exc)
            return "failed"
        except TimeoutError:
            if executor is not None:
                executor.kill()
            store.mark_failed(conn, run_id, f"the plan did not finish within {time_limit_s:.0f} s and was stopped")
            log.warning("run %s stopped after %.0f s", run_id, time.monotonic() - started)
            return "failed"
        except asyncio.CancelledError:
            if executor is not None:
                executor.kill()
            store.mark_failed(conn, run_id, "the job was cancelled before it finished")
            raise
        except BrokenProcessPool:
            if executor is not None:
                executor.kill()
            store.mark_failed(conn, run_id, "the planner process died, possibly out of memory")
            log.error("run %s: planner process died", run_id)
            return "failed"
        except Exception as exc:
            log.exception("run %s crashed", run_id)
            store.mark_failed(conn, run_id, f"unexpected error: {type(exc).__name__}: {exc}")
            return "failed"

        store.finish_run(conn, run_id, "initial", assignment, out)
        log.info(
            "run %s done: %s %s seats=%d %s in %.1f s (plan %.1f s, %d attempts)",
            run_id, run.state, f"res{run.res}", run.seats,
            "real plan %d" % run.plan_id if run.plan_id else f"tol={run.tolerance:.3f}",
            time.monotonic() - started, out["plan"]["seconds"], out["plan"]["attempts"],
        )
        return "done"
