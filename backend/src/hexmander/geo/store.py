"""SQL for grids and hexes."""

import json
from dataclasses import dataclass
from datetime import datetime

import h3.api.basic_int as h3
import psycopg

from hexmander.geo.grid import Grid


@dataclass(frozen=True)
class GridInfo:
    state: str
    res: int
    n_hexes: int
    built_at: datetime


def grid_exists(conn: psycopg.Connection, state: str, res: int) -> bool:
    return conn.execute("SELECT 1 FROM grids WHERE state = %s AND res = %s", (state, res)).fetchone() is not None


def save_grid(conn: psycopg.Connection, state: str, res: int, grid: Grid) -> None:
    """Insert hexes and the grids row in one transaction; the caller commits."""
    with conn.transaction():
        with conn.cursor().copy(
            "COPY hexes (state, res, idx, h3, centroid, neighbours, bridge_neighbours) FROM STDIN"
        ) as copy:
            for idx, cell in enumerate(grid.cells):
                lat, lng = h3.cell_to_latlng(cell)
                copy.write_row(
                    (
                        state,
                        res,
                        idx,
                        h3.int_to_str(cell),
                        f"SRID=4326;POINT({lng!r} {lat!r})",
                        _array(grid.neighbours[idx]),
                        _array(grid.bridge_neighbours[idx]),
                    )
                )
        conn.execute(
            "INSERT INTO grids (state, res, n_hexes, bbox, log) "
            "SELECT %s, %s, count(*), ST_Envelope(ST_Collect(centroid::geometry)), %s::jsonb "
            "FROM hexes WHERE state = %s AND res = %s",
            (state, res, json.dumps(grid.log), state, res),
        )


def _array(values: tuple[int, ...]) -> str:
    return "{" + ",".join(map(str, values)) + "}"


def get_grid_info(conn: psycopg.Connection, state: str, res: int) -> GridInfo | None:
    row = conn.execute(
        "SELECT state, res, n_hexes, built_at FROM grids WHERE state = %s AND res = %s", (state, res)
    ).fetchone()
    return GridInfo(*row) if row else None


def list_grids(conn: psycopg.Connection) -> list[GridInfo]:
    rows = conn.execute("SELECT state, res, n_hexes, built_at FROM grids ORDER BY state, res").fetchall()
    return [GridInfo(*row) for row in rows]


def load_hex_ids(conn: psycopg.Connection, state: str, res: int) -> list[str]:
    rows = conn.execute("SELECT h3::text FROM hexes WHERE state = %s AND res = %s ORDER BY idx", (state, res))
    return [r[0] for r in rows]


def load_neighbours(conn: psycopg.Connection, state: str, res: int) -> list[list[int]]:
    """neighbours[idx] for every hex, bridge edges included."""
    rows = conn.execute("SELECT neighbours FROM hexes WHERE state = %s AND res = %s ORDER BY idx", (state, res))
    return [r[0] for r in rows]
