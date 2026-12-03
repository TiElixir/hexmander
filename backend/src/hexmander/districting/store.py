"""SQL for runs and their results. The assignment is stored as zlib-compressed little-endian uint16."""

import json
import zlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import psycopg
from numpy.typing import NDArray

ZLIB_LEVEL = 3
KINDS = ("initial", "keyframe", "final")


@dataclass(frozen=True)
class Run:
    id: int
    scenario_id: int
    state: str
    res: int
    objective: str
    seats: int
    tolerance: float | None  # None for a run that starts from a real plan: no tolerance is enforced
    params: dict[str, Any]
    seed: int
    status: str
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    plan_id: int | None
    start_run_id: int | None = None


_COLUMNS = (
    "r.id, r.scenario_id, s.state, s.res, r.objective, r.seats, r.tolerance, r.params, r.seed, r.status, r.error, "
    "r.started_at, r.finished_at, r.created_at, r.plan_id, r.start_run_id"
)
_FROM = "FROM runs r JOIN scenarios s ON s.id = r.scenario_id"


def pack_assignment(assignment: NDArray[np.integer]) -> bytes:
    return zlib.compress(np.ascontiguousarray(assignment, dtype="<u2").tobytes(), ZLIB_LEVEL)


def unpack_assignment(blob: bytes) -> NDArray[np.uint16]:
    return np.frombuffer(zlib.decompress(blob), dtype="<u2")


def create_run(
    conn: psycopg.Connection,
    scenario_id: int,
    objective: str,
    seats: int,
    tolerance: float | None,
    seed: int,
    params: dict[str, Any] | None = None,
    plan_id: int | None = None,
    start_run_id: int | None = None,
) -> Run:
    row = conn.execute(
        "INSERT INTO runs (scenario_id, objective, seats, tolerance, seed, params, plan_id, start_run_id) "
        "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s) RETURNING id",
        (scenario_id, objective, seats, tolerance, seed, json.dumps(params or {}), plan_id, start_run_id),
    ).fetchone()
    assert row is not None
    run = get_run(conn, row[0])
    assert run is not None
    return run


def get_run(conn: psycopg.Connection, run_id: int) -> Run | None:
    row = conn.execute(f"SELECT {_COLUMNS} {_FROM} WHERE r.id = %s", (run_id,)).fetchone()
    return Run(*row) if row else None


def mark_running(conn: psycopg.Connection, run_id: int) -> bool:
    """queued -> running. False when the run was not queued (already taken, cancelled or finished)."""
    cur = conn.execute(
        "UPDATE runs SET status = 'running', started_at = now() WHERE id = %s AND status = 'queued'", (run_id,)
    )
    return cur.rowcount == 1


def mark_failed(conn: psycopg.Connection, run_id: int, error: str) -> None:
    conn.execute(
        "UPDATE runs SET status = 'failed', error = %s, finished_at = now() "
        "WHERE id = %s AND status IN ('queued', 'running')",
        (error[:2000], run_id),
    )


def finish_run(
    conn: psycopg.Connection, run_id: int, kind: str, assignment: NDArray[np.integer], metrics: dict[str, Any]
) -> None:
    """Store the first result of a run and mark it done, in one transaction."""
    assert kind in KINDS
    with conn.transaction():
        conn.execute(
            "INSERT INTO run_results (run_id, seq, kind, assignment, metrics) VALUES (%s, 0, %s, %s, %s::jsonb)",
            (run_id, kind, pack_assignment(assignment), json.dumps(metrics)),
        )
        conn.execute("UPDATE runs SET status = 'done', error = NULL, finished_at = now() WHERE id = %s", (run_id,))


def latest_result(
    conn: psycopg.Connection, run_id: int, with_assignment: bool = False
) -> tuple[int, str, dict[str, Any], bytes | None] | None:
    """(seq, kind, metrics, assignment or None) of the highest-seq result."""
    row = conn.execute(
        "SELECT seq, kind, metrics, " + ("assignment" if with_assignment else "NULL::bytea") +
        " FROM run_results WHERE run_id = %s ORDER BY seq DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    return (row[0], row[1], row[2], row[3]) if row else None


TERMINAL = ("done", "failed", "cancelled")


def add_frame(
    conn: psycopg.Connection, run_id: int, seq: int, kind: str, assignment: NDArray[np.integer], metrics: dict[str, Any]
) -> None:
    assert kind in KINDS
    conn.execute(
        "INSERT INTO run_results (run_id, seq, kind, assignment, metrics) VALUES (%s, %s, %s, %s, %s::jsonb)",
        (run_id, seq, kind, pack_assignment(assignment), json.dumps(metrics, allow_nan=False)),
    )


def finish_optimization(
    conn: psycopg.Connection,
    run_id: int,
    seq: int,
    assignment: NDArray[np.integer],
    metrics: dict[str, Any],
    status: str,
) -> None:
    """Store the final plan after the frames and set the run's last status, in one transaction."""
    assert status in ("done", "cancelled")
    with conn.transaction():
        add_frame(conn, run_id, seq, "final", assignment, metrics)
        conn.execute(
            "UPDATE runs SET status = %s, error = NULL, finished_at = now() WHERE id = %s AND status = 'running'",
            (status, run_id),
        )


def cancel_if_queued(conn: psycopg.Connection, run_id: int) -> bool:
    cur = conn.execute(
        "UPDATE runs SET status = 'cancelled', finished_at = now() WHERE id = %s AND status = 'queued'", (run_id,)
    )
    return cur.rowcount == 1


def list_frames(conn: psycopg.Connection, run_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT seq, kind, (metrics #>> '{run,step}')::int, metrics #> '{run,seats}', (metrics #>> '{run,objective_value}')::float, "
        "(metrics #>> '{run,feasible}')::boolean, (metrics #>> '{run,districts}')::int, jsonb_array_length(COALESCE(metrics #> '{run,failing}', '[]'::jsonb)) "
        "FROM run_results WHERE run_id = %s ORDER BY seq",
        (run_id,),
    ).fetchall()
    return [
        {"seq": r[0], "kind": r[1], "step": r[2], "seats": r[3], "objective_value": r[4], "feasible": r[5], "districts": r[6], "failing": r[7]}
        for r in rows
    ]


def load_frame(conn: psycopg.Connection, run_id: int, seq: int) -> tuple[str, dict[str, Any], bytes] | None:
    row = conn.execute(
        "SELECT kind, metrics, assignment FROM run_results WHERE run_id = %s AND seq = %s", (run_id, seq)
    ).fetchone()
    return (row[0], row[1], row[2]) if row else None


def list_runs(conn: psycopg.Connection, scenario_id: int, limit: int = 20) -> list[Run]:
    rows = conn.execute(
        f"SELECT {_COLUMNS} {_FROM} WHERE r.scenario_id = %s ORDER BY r.id DESC LIMIT %s", (scenario_id, limit)
    ).fetchall()
    return [Run(*r) for r in rows]


# --- compares: three runs started together from one plan -------------------------------------------------------------------

COMPARE_ROLES = (("favour_nda", "nda_run_id"), ("fair", "fair_run_id"), ("favour_india", "india_run_id"))


@dataclass(frozen=True)
class Compare:
    id: int
    scenario_id: int
    run_ids: dict[str, int]  # objective -> run id, in COMPARE_ROLES order
    params: dict[str, Any]
    created_at: datetime


_COMPARE_COLUMNS = "id, scenario_id, nda_run_id, fair_run_id, india_run_id, params, created_at"


def _compare(row: tuple[Any, ...]) -> Compare:
    return Compare(row[0], row[1], dict(zip((o for o, _ in COMPARE_ROLES), row[2:5], strict=True)), row[5], row[6])


def create_compare(conn: psycopg.Connection, scenario_id: int, run_ids: dict[str, int], params: dict[str, Any]) -> Compare:
    row = conn.execute(
        "INSERT INTO compares (scenario_id, nda_run_id, fair_run_id, india_run_id, params) "
        f"VALUES (%s, %s, %s, %s, %s::jsonb) RETURNING {_COMPARE_COLUMNS}",
        (scenario_id, *(run_ids[objective] for objective, _ in COMPARE_ROLES), json.dumps(params)),
    ).fetchone()
    assert row is not None
    return _compare(row)


def get_compare(conn: psycopg.Connection, compare_id: int) -> Compare | None:
    row = conn.execute(f"SELECT {_COMPARE_COLUMNS} FROM compares WHERE id = %s", (compare_id,)).fetchone()
    return _compare(row) if row else None


def list_compares(conn: psycopg.Connection, scenario_id: int | None, limit: int) -> list[Compare]:
    where, args = ("WHERE scenario_id = %s", (scenario_id, limit)) if scenario_id is not None else ("", (limit,))
    rows = conn.execute(f"SELECT {_COMPARE_COLUMNS} FROM compares {where} ORDER BY id DESC LIMIT %s", args).fetchall()
    return [_compare(r) for r in rows]
