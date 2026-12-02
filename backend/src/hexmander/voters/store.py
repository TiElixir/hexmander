"""SQL for scenarios. Arrays are stored as zlib-compressed little-endian float32."""

import json
import zlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import h3.api.basic_int as h3
import numpy as np
import psycopg
from numpy.typing import NDArray

from hexmander.voters import wire
from hexmander.voters.scenario import Params, Result

ZLIB_LEVEL = 3


@dataclass(frozen=True)
class Stored:
    id: int
    state: str
    res: int
    seed: int
    params: dict[str, Any]
    params_hash: str
    created_at: datetime
    group_names: list[str]
    summary: dict[str, Any]


def load_geometry(conn: psycopg.Connection, state: str, res: int) -> tuple[NDArray[np.float64], NDArray[np.float64], float]:
    """Hex-centre latitude and longitude in idx order, and the mean cell area in km2 at this resolution."""
    rows = conn.execute(
        "SELECT ST_Y(centroid::geometry), ST_X(centroid::geometry) FROM hexes WHERE state = %s AND res = %s ORDER BY idx",
        (state, res),
    ).fetchall()
    arr = np.array(rows, dtype=np.float64).reshape(-1, 2)
    return arr[:, 0].copy(), arr[:, 1].copy(), float(h3.average_hexagon_area(res, "km^2"))


def _pack(a: NDArray[np.float32]) -> bytes:
    return zlib.compress(np.ascontiguousarray(a, dtype="<f4").tobytes(), ZLIB_LEVEL)


def _unpack(b: bytes) -> NDArray[np.float32]:
    return np.frombuffer(zlib.decompress(b), dtype="<f4")


_COLUMNS = "s.id, s.state, s.res, s.seed, s.params, s.params_hash, s.created_at, h.group_names, h.summary"


def _stored(row: tuple) -> Stored:
    return Stored(*row)


def find(conn: psycopg.Connection, state: str, res: int, seed: int, params_hash: str) -> Stored | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM scenarios s JOIN scenario_hexes h ON h.scenario_id = s.id "
        "WHERE s.state = %s AND s.res = %s AND s.seed = %s AND s.params_hash = %s",
        (state, res, seed, params_hash),
    ).fetchone()
    return _stored(row) if row else None


def get(conn: psycopg.Connection, scenario_id: int) -> Stored | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM scenarios s JOIN scenario_hexes h ON h.scenario_id = s.id WHERE s.id = %s",
        (scenario_id,),
    ).fetchone()
    return _stored(row) if row else None


def save(
    conn: psycopg.Connection, state: str, res: int, seed: int, params: Params, params_hash: str, result: Result
) -> tuple[Stored, bool]:
    """Insert the scenario and its arrays; returns (row, created). A concurrent identical insert wins and is returned."""
    population, nda, india = result.wire_arrays()
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO scenarios (state, res, seed, params, params_hash) VALUES (%s, %s, %s, %s::jsonb, %s) "
            "ON CONFLICT (state, res, seed, params_hash) DO NOTHING RETURNING id",
            (state, res, seed, json.dumps(params.model_dump(mode="json")), params_hash),
        ).fetchone()
        if row is not None:
            conn.execute(
                "INSERT INTO scenario_hexes (scenario_id, n_hexes, group_names, population, nda_votes, india_votes, summary) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)",
                (
                    row[0],
                    len(nda),
                    list(result.names),
                    _pack(population),
                    _pack(nda),
                    _pack(india),
                    json.dumps(result.summary()),
                ),
            )
    stored = find(conn, state, res, seed, params_hash)
    assert stored is not None
    return stored, row is not None


def load_wire(conn: psycopg.Connection, scenario_id: int) -> bytes | None:
    row = conn.execute(
        "SELECT group_names, n_hexes, population, nda_votes, india_votes FROM scenario_hexes WHERE scenario_id = %s",
        (scenario_id,),
    ).fetchone()
    if row is None:
        return None
    names, n, population, nda, india = row
    return wire.encode(names, _unpack(population).reshape(len(names), n), _unpack(nda), _unpack(india))


def load_vote_arrays(
    conn: psycopg.Connection, scenario_id: int
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]] | None:
    """(population, NDA votes, INDIA votes) per hex in idx order, summed over groups, as float64."""
    row = conn.execute(
        "SELECT group_names, n_hexes, population, nda_votes, india_votes FROM scenario_hexes WHERE scenario_id = %s",
        (scenario_id,),
    ).fetchone()
    if row is None:
        return None
    names, n, population, nda, india = row
    pop = _unpack(population).reshape(len(names), n).astype(np.float64).sum(axis=0)
    return pop, _unpack(nda).astype(np.float64), _unpack(india).astype(np.float64)


def load_group_arrays(conn: psycopg.Connection, scenario_id: int, wanted: tuple[str, ...] = ("SC", "ST")) -> dict[str, NDArray[np.float64]] | None:
    """Per-hex population of the named groups (idx order, float64). A group the scenario does not have is left out.
    None when the scenario has no arrays."""
    row = conn.execute(
        "SELECT group_names, n_hexes, population FROM scenario_hexes WHERE scenario_id = %s", (scenario_id,)
    ).fetchone()
    if row is None:
        return None
    names, n, population = row
    by_group = _unpack(population).reshape(len(names), n)
    return {name: by_group[names.index(name)].astype(np.float64) for name in wanted if name in names}
