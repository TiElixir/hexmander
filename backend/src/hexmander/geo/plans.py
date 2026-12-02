"""SQL for baseline plans. The assignment is stored like a run's: zlib-compressed little-endian uint16."""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import psycopg
from numpy.typing import NDArray

from hexmander.districting.store import pack_assignment, unpack_assignment

LEVELS = ("AC", "PC")
_COLUMNS = "id, state, res, level, source, n_districts, names, log, created_at"


@dataclass(frozen=True)
class Plan:
    id: int
    state: str
    res: int
    level: str
    source: str
    n_districts: int
    names: list[dict[str, Any]]
    log: dict[str, Any]
    created_at: datetime


def exists(conn: psycopg.Connection, state: str, res: int, level: str, source: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM plans WHERE state = %s AND res = %s AND level = %s AND source = %s", (state, res, level, source)
    ).fetchone()
    return row is not None


def save(
    conn: psycopg.Connection,
    state: str,
    res: int,
    level: str,
    source: str,
    assignment: NDArray[np.integer],
    names: list[dict[str, Any]],
    log: dict[str, Any],
) -> int:
    assert level in LEVELS and len(names) == int(assignment.max()) + 1
    row = conn.execute(
        "INSERT INTO plans (state, res, level, source, n_districts, assignment, names, log) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb) RETURNING id",
        (state, res, level, source, len(names), pack_assignment(assignment), json.dumps(names), json.dumps(log)),
    ).fetchone()
    assert row is not None
    return row[0]


def get(conn: psycopg.Connection, plan_id: int) -> Plan | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM plans WHERE id = %s", (plan_id,)).fetchone()
    return Plan(*row) if row else None


def list_for(conn: psycopg.Connection, state: str | None, res: int | None) -> list[Plan]:
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM plans WHERE (%s::text IS NULL OR state = %s) AND (%s::int IS NULL OR res = %s) "
        "ORDER BY state, res, level, id",
        (state, state, res, res),
    ).fetchall()
    return [Plan(*r) for r in rows]


def load_assignment(conn: psycopg.Connection, plan_id: int) -> NDArray[np.uint16] | None:
    row = conn.execute("SELECT assignment FROM plans WHERE id = %s", (plan_id,)).fetchone()
    return unpack_assignment(row[0]) if row else None
